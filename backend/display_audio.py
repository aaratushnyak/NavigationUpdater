"""Display Audio (non-navigation) client and downloader via update.*.com latInfo + Mobis CDN."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re
import time
import zipfile

import httpx

from backend.downloader import DownloadCancelledError
from backend.hmg_client import BRAND_CODES, HmgClient

PORTAL_HOSTS: dict[str, str] = {
    "hyundai": "https://update.hyundai.com",
    "kia": "https://update.kia.com",
    "genesis": "https://update.genesis.com",
}

WEB_USER_AGENT = "Mozilla/5.0"
_CACHE_TTL_SECONDS = 600.0
_models_cache: dict[tuple[str, str], tuple[float, list[DisplayAudioModel]]] = {}


@dataclass(frozen=True)
class DisplayAudioModel:
    """Normalized Display Audio (non-navigation) firmware entry."""

    model: str
    name: str
    version: str
    versions: list[str]
    platform: str
    dvs: str
    brand: str
    region: str
    download_url: str
    image_url: str = ""
    platform_image_url: str = ""
    years: str = ""
    generation: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "model": self.model,
            "name": self.name,
            "version": self.version,
            "versions": self.versions,
            "sw_ver_idxs": [],
            "platform": self.platform,
            "dvs": self.dvs,
            "brand": self.brand,
            "region": self.region,
            "download_code": "",
            "download_url": self.download_url,
            "image_url": self.image_url,
            "platform_image_url": self.platform_image_url,
            "years": self.years,
            "generation": self.generation,
            "source": "display_audio",
        }


def _slugify(name: str, mcd: object) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    return f"{slug}_{mcd}" if mcd else slug


@dataclass(frozen=True)
class LatInfoMeta:
    """Cached metadata extracted per `mcode` from brand `latInfo` JSON."""

    image_url: str = ""
    platform_image_url: str = ""
    gen_name: str = ""
    pfm_code: str = ""


_YEAR_RANGE_RE = re.compile(r"\b(19\d{2}|20\d{2})\s*[~\-–]\s*(19\d{2}|20\d{2}|\d{2})\b")
_SINGLE_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def extract_years(*names: str) -> str:
    """Extract normalized model years (e.g. '2021–2025' or '2026') from candidate names."""
    for name in names:
        text = str(name or "").strip()
        if not text:
            continue
        m = _YEAR_RANGE_RE.search(text)
        if m:
            start, end = m.group(1), m.group(2)
            if len(end) == 2:
                end = f"{start[:2]}{end}"
            return f"{start}–{end}"
        m_single = _SINGLE_YEAR_RE.search(text)
        if m_single:
            return m_single.group(1)
    return ""


def strip_years_from_name(name: str) -> str:
    """Remove year ranges or standalone 4-digit years from a vehicle display name."""
    cleaned = _YEAR_RANGE_RE.sub("", name)
    cleaned = _SINGLE_YEAR_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" -–~")
    return cleaned or name


def infer_generation(
    *,
    pfm_code: str = "",
    platform_code: str = "",
    version: str = "",
    default_platform: str = "",
) -> str:
    """Infer human-readable head unit generation from platform codes and SW version."""
    ver_upper = version.upper()
    pfm = pfm_code.upper().strip()
    pcode = platform_code.strip()

    if "CCNC_LITE" in ver_upper:
        return "ccNC Lite"
    if "CCNC" in ver_upper or pfm == "PFM23" or pcode == "23":
        return "ccNC"
    if pfm in ("PFM00", "PFM01") or "D2V" in ver_upper or "DAUDIO" in ver_upper:
        return "Display Audio"
    if pfm == "PFM19" or pcode == "19":
        return "Gen6"
    if pfm in ("PFM13", "PFM14") or "S5W" in ver_upper or pcode in ("13", "14"):
        return "Gen5W"
    if pfm in ("PFM09", "PFM11") or pcode in ("9", "11"):
        return "Compact Gen5"
    if pfm in ("PFM07", "PFM08") or pcode in ("7", "8"):
        return "Gen4 / Gen5"
    if pfm in ("PFM03", "PFM04") or pcode in ("3", "4"):
        return "Gen1 / Gen2"
    if default_platform:
        return default_platform
    if pfm:
        return pfm
    return f"Gen ({pcode})" if pcode else ""


def _full_portal_url(portal: str, path: object) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    if raw.startswith("http"):
        return raw
    return f"{portal}{raw}"


def _extract_meta_map(
    portal: str, index_data: list[dict[str, object]]
) -> dict[str, LatInfoMeta]:
    """Map mcode (`mcd`) -> `LatInfoMeta` from latInfo JSON."""
    meta_map: dict[str, LatInfoMeta] = {}
    for category in index_data:
        for mdl in category.get("mdlList", []) or []:
            rep_img = _full_portal_url(portal, mdl.get("repImg"))
            for gen_rep in mdl.get("genRepList", []) or []:
                for gen in gen_rep.get("genList", []) or []:
                    car_img = _full_portal_url(portal, gen.get("carImg")) or rep_img
                    gen_nm = " ".join(str(gen.get("genNm") or "").split())
                    for grp in gen.get("genGrp", []) or []:
                        mcd = str(grp.get("mcd") or "").strip()
                        if not mcd:
                            continue
                        pfm_img = _full_portal_url(portal, grp.get("img"))
                        pfm_cd = str(grp.get("pfmCd") or "").strip()
                        meta_map[mcd] = LatInfoMeta(
                            image_url=car_img,
                            platform_image_url=pfm_img,
                            gen_name=gen_nm,
                            pfm_code=pfm_cd,
                        )
    return meta_map


_meta_cache: dict[tuple[str, str], tuple[float, dict[str, LatInfoMeta]]] = {}


async def fetch_vehicle_meta(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> dict[str, LatInfoMeta]:
    """Fetch cached `LatInfoMeta` keyed by `mcode`."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        return {}

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    cache_key = (normalized_brand, resolved_region)
    cached = _meta_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"
    index_url = f"{portal}/s3/static/latInfo/{brand_code}/{resolved_region}/{lang}.json"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        idx_resp = await client.get(index_url)
        if idx_resp.status_code != 200:
            _meta_cache[cache_key] = (time.monotonic(), {})
            return {}
        index_data = idx_resp.json()
        if not isinstance(index_data, list):
            _meta_cache[cache_key] = (time.monotonic(), {})
            return {}
        meta_map = _extract_meta_map(portal, index_data)
        _meta_cache[cache_key] = (time.monotonic(), meta_map)
        return meta_map
    finally:
        if own_client:
            await client.aclose()


async def fetch_vehicle_images(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> dict[str, tuple[str, str]]:
    """Fetch cached `(car_image_url, platform_image_url)` keyed by `mcode`."""
    meta_map = await fetch_vehicle_meta(
        brand, region, http_client=http_client, timeout=timeout
    )
    return {mcd: (m.image_url, m.platform_image_url) for mcd, m in meta_map.items()}


def _extract_candidate_paths(index_data: list[dict[str, object]]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for category in index_data:
        for mdl in category.get("mdlList", []) or []:
            for gen_rep in mdl.get("genRepList", []) or []:
                for gen in gen_rep.get("genList", []) or []:
                    file_nm = str(gen.get("fileNm") or "")
                    if not file_nm or file_nm in seen:
                        continue
                    grps = gen.get("genGrp", []) or []
                    is_display_audio = any(
                        str(g.get("pfmCd", "")) in ("PFM00", "PFM01")
                        or "pfm00" in str(g.get("img", "")).lower()
                        for g in grps
                    )
                    if is_display_audio:
                        seen.add(file_nm)
                        paths.append(file_nm)
    return paths


async def fetch_display_audio_models(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
) -> tuple[str, list[DisplayAudioModel]]:
    """Fetch Display Audio (PFM00) models from the brand's static latInfo JSON."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        raise ValueError(f"Unsupported brand: {brand}")

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    cache_key = (normalized_brand, resolved_region)
    cached = _models_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return resolved_region, cached[1]

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"
    index_url = f"{portal}/s3/static/latInfo/{brand_code}/{resolved_region}/{lang}.json"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        idx_resp = await client.get(index_url)
        if idx_resp.status_code == 404:
            return resolved_region, []
        idx_resp.raise_for_status()
        index_data = idx_resp.json()
        if not isinstance(index_data, list):
            return resolved_region, []

        meta_by_mcd = _extract_meta_map(portal, index_data)
        _meta_cache[cache_key] = (time.monotonic(), meta_by_mcd)

        detail_paths = _extract_candidate_paths(index_data)
        if not detail_paths:
            _models_cache[cache_key] = (time.monotonic(), [])
            return resolved_region, []

        sem = asyncio.Semaphore(12)

        async def _load_detail(path: str) -> list[DisplayAudioModel]:
            async with sem:
                url = path if path.startswith("http") else f"{portal}{path}"
                resp = await client.get(url)
                if resp.status_code != 200:
                    return []
                payload = resp.json()
                gen_nm = " ".join(str(payload.get("genNm", "")).split())
                found: list[DisplayAudioModel] = []
                for sw in payload.get("swInfo", []) or []:
                    down_info = sw.get("downInfo") or []
                    http_urls = [u for u in down_info if isinstance(u, str) and u.startswith("http")]
                    if not http_urls:
                        continue
                    sw_vers = [str(v) for v in (sw.get("swVer") or []) if v]
                    version = sw_vers[0] if sw_vers else ""
                    mcd = str(sw.get("mcd", "")).strip()
                    meta = meta_by_mcd.get(mcd)
                    platform_str = str(sw.get("pfmNm") or "Display Audio")
                    found.append(
                        DisplayAudioModel(
                            model=_slugify(gen_nm, sw.get("mcd", "")),
                            name=strip_years_from_name(gen_nm) if gen_nm else "Display Audio",
                            version=version,
                            versions=sw_vers,
                            platform=platform_str,
                            dvs=str(sw.get("dvs") or ""),
                            brand=normalized_brand,
                            region=resolved_region,
                            download_url=http_urls[0],
                            image_url=meta.image_url if meta else "",
                            platform_image_url=meta.platform_image_url if meta else "",
                            years=extract_years(meta.gen_name if meta else "", gen_nm),
                            generation=infer_generation(
                                pfm_code=meta.pfm_code if meta else "",
                                version=version,
                                default_platform=platform_str,
                            ),
                        )
                    )
                return found

        results = await asyncio.gather(*[_load_detail(p) for p in detail_paths])
        models = [item for sublist in results for item in sublist]
        _models_cache[cache_key] = (time.monotonic(), models)
        return resolved_region, models
    finally:
        if own_client:
            await client.aclose()


def _safe_extract_zip(zip_path: Path, output_dir: Path) -> int:
    """Extract a Display Audio zip safely into `output_dir` without path traversal."""
    base = output_dir.resolve()
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (base / member.filename).resolve()
            if target != base and base not in target.parents:
                raise RuntimeError(f"Unsafe zip entry path: {member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                while True:
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    dst.write(buf)
            count += 1
    return count


async def download_display_audio(
    *,
    url: str,
    model_name: str,
    output_dir: Path,
    log_cb: Callable[[str], None],
    progress_cb: Callable[[float], None],
    cancel_event: asyncio.Event,
) -> None:
    """Download a Display Audio `.zip` from Mobis CDN and extract it to `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_name = Path(url.split("?")[0]).name or "display_audio.zip"
    zip_path = output_dir / archive_name
    partial = zip_path.with_name(zip_path.name + ".part")
    existing = partial.stat().st_size if partial.exists() else 0

    log_cb(f"Downloading Display Audio package for {model_name}...")
    log_cb(f"Source: {url}")

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=30.0),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    ) as client:
        headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 416 and existing > 0:
                partial.replace(zip_path)
            else:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length", "0"))
                if resp.status_code == 206 and existing > 0:
                    total += existing
                    mode = "ab"
                else:
                    existing = 0
                    mode = "wb"

                with open(partial, mode) as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        if cancel_event.is_set():
                            raise DownloadCancelledError()
                        fh.write(chunk)
                        existing += len(chunk)
                        if total > 0:
                            progress_cb(min(95.0, existing * 95.0 / total))
                partial.replace(zip_path)

    log_cb(f"Extracting {archive_name} to {output_dir}...")
    extracted = await asyncio.to_thread(_safe_extract_zip, zip_path, output_dir)
    zip_path.unlink(missing_ok=True)
    progress_cb(100.0)
    log_cb(f"Extracted {extracted} file(s). Copy contents to a FAT32 USB drive.")


async def search_by_vin(
    *,
    brand: str,
    region: str,
    vin: str,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
) -> dict[str, object]:
    """Query the brand's official `/api/search/vin` endpoint for a 17-char VIN."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        raise ValueError(f"Unsupported brand: {brand}")

    cleaned_vin = vin.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{17}", cleaned_vin):
        raise ValueError("VIN must be exactly 17 alphanumeric characters.")

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        resp = await client.post(
            f"{portal}/api/search/vin",
            json={
                "commonCode": {"brand": brand_code, "reg": resolved_region, "lang": lang},
                "vin": cleaned_vin,
            },
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        resp.raise_for_status()
        payload = resp.json()
    finally:
        if own_client:
            await client.aclose()

    status = int(payload.get("status", 0) or 0)
    data = payload.get("data")
    raw_msg = re.sub(r"<[^>]+>", " ", str(payload.get("message", ""))).strip()
    if status != 200 or not data:
        return {
            "found": False,
            "vin": cleaned_vin,
            "brand": normalized_brand,
            "region": resolved_region,
            "status": status,
            "message": raw_msg or "No public update found for this VIN.",
            "models": [],
        }

    items = data if isinstance(data, list) else [data]
    models: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        gen_nm = " ".join(str(item.get("genNm") or item.get("carNm") or cleaned_vin).split())
        sw_list = item.get("swInfo") or []
        if sw_list:
            for sw in sw_list:
                down_info = sw.get("downInfo") or []
                http_urls = [u for u in down_info if isinstance(u, str) and u.startswith("http")]
                sw_vers = [str(v) for v in (sw.get("swVer") or []) if v]
                models.append(
                    {
                        "model": _slugify(gen_nm, sw.get("mcd", "")),
                        "name": gen_nm,
                        "version": sw_vers[0] if sw_vers else "",
                        "platform": str(sw.get("pfmNm") or ""),
                        "dvs": str(sw.get("dvs") or ""),
                        "source": "display_audio" if http_urls else "navigation",
                        "download_url": http_urls[0] if http_urls else "",
                    }
                )
        else:
            models.append(
                {
                    "model": str(item.get("destPath") or item.get("carNo") or gen_nm),
                    "name": gen_nm,
                    "version": str(item.get("swVer") or ""),
                    "platform": str(item.get("pfmNm") or ""),
                    "dvs": str(item.get("dvs") or ""),
                    "source": "navigation",
                    "download_url": "",
                }
            )

    return {
        "found": len(models) > 0,
        "vin": cleaned_vin,
        "brand": normalized_brand,
        "region": resolved_region,
        "status": status,
        "message": raw_msg or "Vehicle found.",
        "models": models,
    }
