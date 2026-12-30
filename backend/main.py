"""FastAPI entrypoint for pure-Python Hyundai Updater Linux Web UI."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
import shutil
import sys
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from backend.config import settings
from backend.display_audio import (
    extract_years,
    fetch_display_audio_models,
    fetch_vehicle_meta,
    get_display_audio_resources,
    infer_generation,
    search_by_vin,
    strip_years_from_name,
)
from backend.hmg_client import (
    SUPPORTED_BRANDS,
    SUPPORTED_REGIONS,
    HmgApiError,
    HmgClient,
)
from backend.manager import DownloadManager

def _resolve_frontend_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "frontend"
    return Path(__file__).resolve().parent.parent / "frontend"


FRONTEND_DIR = _resolve_frontend_dir()

app = FastAPI(
    title="NavigationUpdater",
    description="Pure Python Web UI downloader for Hyundai, Kia, and Genesis infotainment updates.",
    version="1.0.9",
)

manager = DownloadManager()

_browser_exit_handler: Callable[[], None] | None = None
_active_browser_clients = 0
_seen_browser_client = False
_browser_shutdown_task: asyncio.Task[None] | None = None


def set_browser_exit_handler(handler: Callable[[], None] | None) -> None:
    """Register a callback invoked when all desktop browser tabs disconnect."""
    global _browser_exit_handler
    _browser_exit_handler = handler


async def _delayed_browser_exit() -> None:
    await asyncio.sleep(3.0)
    if _active_browser_clients <= 0 and _browser_exit_handler is not None:
        _browser_exit_handler()


class DownloadRequest(BaseModel):
    brand: str = Field(..., examples=["hyundai"])
    model: str = Field(..., min_length=1, examples=["2022_Ioniq_5_EU"])
    region: str = Field(default="AUTO", examples=["EU"])
    subdir: str | None = Field(default=None, description="Subdirectory inside DOWNLOAD_DIR")
    concurrency: int = Field(default=4, ge=1, le=16)
    download_code: str | None = Field(default=None, description="Optional HMG downloadCode")
    download_url: str | None = Field(default=None, description="Direct URL for Display Audio")
    source: Literal["navigation", "display_audio"] = Field(default="navigation")
    version: str | None = Field(default=None, description="Optional firmware version")


async def fetch_models(brand: str, region: str) -> list[dict[str, object]]:
    """Fetch vehicle models directly from HMG's map-care API."""
    async with HmgClient(timeout=settings.request_timeout_seconds) as client:
        cars = await client.get_cars(brand=brand, region=region)
    if not cars:
        return []

    resolved_region = cars[0].region
    try:
        meta_by_mcd = await fetch_vehicle_meta(brand=brand, region=resolved_region)
    except Exception:
        meta_by_mcd = {}

    result: list[dict[str, object]] = []
    for car in cars:
        item = car.to_dict()
        meta = meta_by_mcd.get(car.mcode)
        item["name"] = strip_years_from_name(car.name)
        item["image_url"] = meta.image_url if meta else ""
        item["platform_image_url"] = meta.platform_image_url if meta else ""
        item["years"] = extract_years(meta.gen_name if meta else "", car.name)
        item["generation"] = infer_generation(
            pfm_code=meta.pfm_code if meta else "",
            platform_code=car.platform_code,
            version=car.version,
        )
        result.append(item)
    return result


async def fetch_notices(brand: str, region: str) -> list[dict[str, str]]:
    """Fetch official release notices from HMG's map-care API."""
    async with HmgClient(timeout=settings.request_timeout_seconds) as client:
        notices = await client.get_notices(brand=brand, region=region)
        return [n.to_dict() for n in notices]


@app.get("/api/health")
async def health() -> dict[str, object]:
    return {
        "status": "ok",
        "version": app.version,
        "mode": "native-python",
        "download_dir": str(settings.download_dir),
        "browser_lifecycle": _browser_exit_handler is not None,
    }


@app.get("/api/desktop/events")
async def desktop_events(request: Request) -> Response:
    """Keep-alive SSE stream used to detect when all desktop browser tabs close."""
    if _browser_exit_handler is None:
        return Response(status_code=204)

    async def event_stream() -> AsyncIterator[str]:
        global _active_browser_clients, _seen_browser_client, _browser_shutdown_task
        _active_browser_clients += 1
        _seen_browser_client = True
        if _browser_shutdown_task is not None:
            _browser_shutdown_task.cancel()
            _browser_shutdown_task = None
        try:
            yield ": connected\n\n"
            while not await request.is_disconnected():
                await asyncio.sleep(1.0)
                yield ": ping\n\n"
        finally:
            _active_browser_clients = max(0, _active_browser_clients - 1)
            if _active_browser_clients == 0 and _seen_browser_client and _browser_exit_handler is not None:
                _browser_shutdown_task = asyncio.create_task(_delayed_browser_exit())

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/meta")
async def metadata() -> dict[str, object]:
    return {
        "version": app.version,
        "brands": list(SUPPORTED_BRANDS),
        "regions": list(SUPPORTED_REGIONS),
        "default_concurrency": settings.default_concurrency,
        "download_dir": str(settings.download_dir),
    }


@app.get("/api/models")
async def list_models(
    brand: str = Query(default="hyundai"),
    region: str = Query(default="AUTO"),
) -> dict[str, object]:
    try:
        models = await fetch_models(brand=brand, region=region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    resolved_region = str(models[0]["region"]) if models else region.upper()
    return {
        "brand": brand.lower(),
        "region": resolved_region,
        "count": len(models),
        "models": models,
    }


@app.get("/api/models/match")
async def match_model_by_sw_version(
    sw_ver: str = Query(..., min_length=3, description="Software version string from car head unit"),
    brand: str = Query(default="hyundai"),
    region: str = Query(default="AUTO"),
) -> dict[str, object]:
    try:
        async with HmgClient(timeout=settings.request_timeout_seconds) as client:
            cars = await client.get_cars(brand=brand, region=region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    matched: list[dict[str, object]] = [
        {**c.to_dict(), "source": "navigation"} for c in cars if c.matches_sw_version(sw_ver)
    ]
    resolved_region = cars[0].region if cars else region.upper()

    try:
        da_region, da_models = await fetch_display_audio_models(
            brand=brand,
            region=resolved_region,
            timeout=settings.request_timeout_seconds,
        )
        if not cars:
            resolved_region = da_region
        matched.extend(m.to_dict() for m in da_models if m.matches_sw_version(sw_ver))
    except Exception:
        pass

    return {
        "brand": brand.lower(),
        "region": resolved_region,
        "sw_ver": sw_ver,
        "count": len(matched),
        "models": matched,
    }


@app.get("/api/display-audio/models")
async def list_display_audio_models(
    brand: str = Query(default="hyundai"),
    region: str = Query(default="AUTO"),
) -> dict[str, object]:
    try:
        resolved_region, models = await fetch_display_audio_models(
            brand=brand, region=region, timeout=settings.request_timeout_seconds
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "brand": brand.lower(),
        "region": resolved_region,
        "count": len(models),
        "models": [m.to_dict() for m in models],
        "resources": get_display_audio_resources(brand=brand, region=resolved_region),
    }


@app.get("/api/display-audio/resources")
async def list_display_audio_resources(
    brand: str = Query(default="hyundai"),
    region: str = Query(default="EU"),
) -> dict[str, object]:
    try:
        resolved_region = region.upper().strip()
        if not resolved_region or resolved_region == "AUTO":
            async with HmgClient(timeout=settings.request_timeout_seconds) as client:
                resolved_region = await client.resolve_region(region)
        return get_display_audio_resources(brand=brand, region=resolved_region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/search/vin")
async def lookup_vin(
    vin: str = Query(..., min_length=17, max_length=17, description="17-character VIN"),
    brand: str = Query(default="hyundai"),
    region: str = Query(default="AUTO"),
) -> dict[str, object]:
    try:
        return await search_by_vin(
            brand=brand,
            region=region,
            vin=vin,
            timeout=settings.request_timeout_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/notices")
async def list_notices(
    brand: str = Query(default="hyundai"),
    region: str = Query(default="AUTO"),
) -> dict[str, object]:
    try:
        notices = await fetch_notices(brand=brand, region=region)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (HmgApiError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "brand": brand.lower(),
        "region": region.upper(),
        "count": len(notices),
        "notices": notices,
    }


@app.get("/api/downloads")
async def list_downloads() -> dict[str, object]:
    return {"jobs": manager.list_jobs()}


@app.get("/api/downloads/{job_id}")
async def get_download(job_id: str) -> dict[str, object]:
    job = manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Download job not found")
    return job


@app.post("/api/downloads", status_code=202)
async def start_download(payload: DownloadRequest) -> dict[str, object]:
    try:
        job = await manager.start_download(
            brand=payload.brand,
            model=payload.model,
            region=payload.region,
            subdir=payload.subdir,
            concurrency=payload.concurrency,
            download_code=payload.download_code,
            download_url=payload.download_url,
            source=payload.source,
            version=payload.version,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return job.to_dict()


@app.delete("/api/downloads/{job_id}")
async def delete_download(job_id: str) -> dict[str, str]:
    removed = await manager.cancel_or_remove(job_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Download job not found")
    return {"status": "ok"}


@app.get("/api/files")
async def list_downloaded_files() -> dict[str, object]:
    base = settings.download_dir
    base.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, object]] = []
    for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith("."):
            continue
        is_dir = entry.is_dir()
        size_bytes = _dir_size(entry) if is_dir else entry.stat().st_size
        has_ver = is_dir and any(entry.glob("*.ver"))
        entries.append(
            {
                "name": entry.name,
                "is_dir": is_dir,
                "size_bytes": size_bytes,
                "has_ver": has_ver,
            }
        )
    return {"download_dir": str(base), "entries": entries}


@app.delete("/api/files/{name}")
async def delete_downloaded_file(name: str) -> dict[str, str]:
    base = settings.download_dir
    target = (base / name).resolve()
    if target == base or target.parent != base:
        raise HTTPException(status_code=400, detail="Invalid file or folder name")
    if not target.exists():
        raise HTTPException(status_code=404, detail="File or folder not found")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"status": "ok"}


def _dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


if FRONTEND_DIR.exists():
    @app.middleware("http")
    async def no_cache_frontend(request: Request, call_next) -> Response:
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")
