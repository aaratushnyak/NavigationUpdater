"""Async download job manager for pure-Python HMG firmware downloads."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import uuid

from backend.config import settings
from backend.display_audio import download_display_audio, fetch_display_audio_models
from backend.downloader import DownloadCancelledError, download_firmware
from backend.hmg_client import SUPPORTED_BRANDS, HmgClient, VehicleModel

JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
DownloadSource = Literal["navigation", "display_audio"]


def resolve_output_dir(subdir: str | None) -> Path:
    """Resolve a user-provided subdirectory safely within `settings.download_dir`."""
    base = settings.download_dir
    base.mkdir(parents=True, exist_ok=True)
    if not subdir or subdir.strip() in ("", ".", "/"):
        return base

    cleaned = subdir.strip().lstrip("/")
    target = (base / cleaned).resolve()
    if target != base and base not in target.parents:
        raise ValueError("Target directory must stay inside the configured downloads directory.")
    target.mkdir(parents=True, exist_ok=True)
    return target


@dataclass
class DownloadJob:
    """State and log buffer for a single firmware download task."""

    id: str
    brand: str
    model: str
    region: str
    output_dir: Path
    concurrency: int
    download_code: str | None = None
    download_url: str | None = None
    source: DownloadSource = "navigation"
    version: str | None = None
    status: JobStatus = "queued"
    progress: float = 0.0
    error: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=250))
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "brand": self.brand,
            "model": self.model,
            "source": self.source,
            "version": self.version,
            "region": self.region,
            "output_dir": str(self.output_dir),
            "concurrency": self.concurrency,
            "status": self.status,
            "progress": round(self.progress, 1),
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs),
        }


class DownloadManager:
    """Manages concurrent firmware download background jobs."""

    def __init__(self) -> None:
        self._jobs: dict[str, DownloadJob] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def list_jobs(self) -> list[dict[str, object]]:
        return [job.to_dict() for job in reversed(self._jobs.values())]

    def get_job(self, job_id: str) -> dict[str, object] | None:
        job = self._jobs.get(job_id)
        return job.to_dict() if job else None

    async def start_download(
        self,
        brand: str,
        model: str,
        region: str = "AUTO",
        subdir: str | None = None,
        concurrency: int | None = None,
        download_code: str | None = None,
        download_url: str | None = None,
        source: DownloadSource = "navigation",
        version: str | None = None,
    ) -> DownloadJob:
        normalized_brand = brand.lower().strip()
        if normalized_brand not in SUPPORTED_BRANDS:
            raise ValueError(f"Unsupported brand: {brand}")

        output_dir = resolve_output_dir(subdir or f"{normalized_brand}_{model}")
        job_id = uuid.uuid4().hex[:10]
        job = DownloadJob(
            id=job_id,
            brand=normalized_brand,
            model=model.strip(),
            region=region.upper().strip() or "AUTO",
            output_dir=output_dir,
            concurrency=concurrency or settings.default_concurrency,
            download_code=download_code.strip() if download_code else None,
            download_url=download_url.strip() if download_url else None,
            source=source,
            version=version.strip() if version else None,
        )
        self._jobs[job_id] = job
        self._tasks[job_id] = asyncio.create_task(self._run_job(job))
        return job

    async def cancel_or_remove(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job:
            return False

        if job.status in ("queued", "running"):
            job.status = "cancelled"
            job.cancel_event.set()
            task = self._tasks.get(job_id)
            if task and not task.done():
                task.cancel()
            job.finished_at = datetime.now(timezone.utc).isoformat()
            job.logs.append("Download cancelled by user.")
            return True

        del self._jobs[job_id]
        self._tasks.pop(job_id, None)
        return True

    async def _resolve_vehicle(self, client: HmgClient, job: DownloadJob) -> VehicleModel:
        cars = await client.get_cars(job.brand, job.region)
        for car in cars:
            if job.download_code and car.download_code == job.download_code:
                return car
            if car.model.lower() == job.model.lower():
                if not job.version or job.version in car.versions:
                    return car
        raise ValueError(f"Vehicle model '{job.model}' not found for {job.brand} ({job.region}).")

    async def _run_job(self, job: DownloadJob) -> None:
        job.status = "running"

        def log_cb(msg: str) -> None:
            job.logs.append(msg)

        def progress_cb(pct: float) -> None:
            job.progress = max(job.progress, pct)

        try:
            if job.source == "display_audio":
                url = job.download_url
                name = job.model
                if not url:
                    _, da_models = await fetch_display_audio_models(
                        job.brand, job.region, timeout=settings.request_timeout_seconds
                    )
                    match = next(
                        (m for m in da_models if m.model.lower() == job.model.lower()),
                        None,
                    )
                    if not match:
                        raise ValueError(
                            f"Display Audio model '{job.model}' not found for {job.brand} ({job.region})."
                        )
                    url = match.download_url
                    name = match.name
                    job.version = match.version

                await download_display_audio(
                    url=url,
                    model_name=name,
                    output_dir=job.output_dir,
                    log_cb=log_cb,
                    progress_cb=progress_cb,
                    cancel_event=job.cancel_event,
                )
            else:
                async with HmgClient(timeout=settings.request_timeout_seconds) as client:
                    car = await self._resolve_vehicle(client, job)
                    job.version = car.version
                    await download_firmware(
                        client=client,
                        car=car,
                        output_dir=job.output_dir,
                        concurrency=job.concurrency,
                        log_cb=log_cb,
                        progress_cb=progress_cb,
                        cancel_event=job.cancel_event,
                    )

            if job.status != "cancelled":
                job.status = "completed"
                job.progress = 100.0
        except (asyncio.CancelledError, DownloadCancelledError):
            job.status = "cancelled"
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.logs.append(f"Error: {exc}")
        finally:
            if not job.finished_at:
                job.finished_at = datetime.now(timezone.utc).isoformat()
