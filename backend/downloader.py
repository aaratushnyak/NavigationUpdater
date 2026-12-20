"""Pure Python async firmware downloader, split-zip extractor, and CRC32 verifier."""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections.abc import Callable
import io
from pathlib import Path
import struct
from typing import BinaryIO
import zipfile
import zlib

import httpx

from backend.hmg_client import (
    USER_AGENT,
    FileInfo,
    FirmwareInfo,
    HmgClient,
    VehicleModel,
)

CHUNK_SIZE = 1024 * 1024  # 1 MiB


class DownloadCancelledError(Exception):
    """Raised when a download job is cancelled."""


class JoinedSplitFile(io.RawIOBase):
    """Read-only seekable virtual file joining split zip parts without extra disk space.

    Opens at most one underlying part file at a time so archives with thousands of
    split parts never hit OS open-file descriptor limits (`EMFILE` / `ulimit -n`).
    """

    def __init__(self, part_paths: list[Path]) -> None:
        super().__init__()
        self._paths = list(part_paths)
        self._sizes = [p.stat().st_size for p in self._paths]
        self._offsets: list[int] = []
        total = 0
        for sz in self._sizes:
            self._offsets.append(total)
            total += sz
        self._total_size = total
        self._pos = 0
        self._current_idx: int | None = None
        self._current_handle: BinaryIO | None = None

    def _close_current(self) -> None:
        if self._current_handle is not None:
            try:
                self._current_handle.close()
            except OSError:
                pass
            self._current_handle = None
            self._current_idx = None

    def _get_handle(self, idx: int) -> BinaryIO:
        if self._current_idx != idx or self._current_handle is None:
            self._close_current()
            self._current_handle = open(self._paths[idx], "rb")
            self._current_idx = idx
        return self._current_handle

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        self._checkClosed()
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._checkClosed()
        if whence == io.SEEK_SET:
            target = offset
        elif whence == io.SEEK_CUR:
            target = self._pos + offset
        elif whence == io.SEEK_END:
            target = self._total_size + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")

        if target < 0:
            raise ValueError("Negative seek position")
        self._pos = min(target, self._total_size)
        return self._pos

    def read(self, size: int = -1) -> bytes:
        self._checkClosed()
        if self._pos >= self._total_size or size == 0:
            return b""
        remaining = (self._total_size - self._pos) if size < 0 else min(size, self._total_size - self._pos)
        chunks: list[bytes] = []

        while remaining > 0 and self._pos < self._total_size:
            idx = bisect_right(self._offsets, self._pos) - 1
            part_offset = self._pos - self._offsets[idx]
            part_avail = self._sizes[idx] - part_offset
            if part_avail <= 0:
                break
            to_read = min(remaining, part_avail)
            handle = self._get_handle(idx)
            handle.seek(part_offset)
            data = handle.read(to_read)
            if not data:
                break
            chunks.append(data)
            self._pos += len(data)
            remaining -= len(data)

        return b"".join(chunks)

    def close(self) -> None:
        self._close_current()
        super().close()


def _signed_i32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


def format_version_file(car: VehicleModel, firmware: FirmwareInfo) -> str:
    """Generate the `.ver` manifest file expected by HMG infotainment units."""
    lines = [
        f"+|{firmware.update_version}|{car.version}|{car.brand_code}|{car.model}|{car.mcode}|1"
    ]
    for f in firmware.files:
        prefix = car.model
        if f.directory:
            subdir = f.directory.replace("/", "\\")
            prefix = f"{prefix}\\{subdir}"
        lines.append(
            f"{prefix}|{f.name}|{f.version}|{_signed_i32(f.crc32)}|{f.size}|1"
        )
    return "\n".join(lines) + "\n"


def compute_crc32(path: Path) -> int:
    """Compute unsigned CRC32 checksum of a file."""
    crc = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def _parse_zip64_size(extra: bytes, csize: int, usize: int) -> tuple[int, int]:
    """Extract 64-bit compressed/uncompressed sizes from ZIP64 extra field if needed."""
    if csize != 0xFFFFFFFF and usize != 0xFFFFFFFF:
        return csize, usize
    pos = 0
    while pos + 4 <= len(extra):
        header_id, data_size = struct.unpack_from("<HH", extra, pos)
        pos += 4
        if header_id == 0x0001 and pos + data_size <= len(extra):
            field = extra[pos : pos + data_size]
            offset = 0
            if usize == 0xFFFFFFFF and offset + 8 <= len(field):
                usize = struct.unpack_from("<Q", field, offset)[0]
                offset += 8
            if csize == 0xFFFFFFFF and offset + 8 <= len(field):
                csize = struct.unpack_from("<Q", field, offset)[0]
            return csize, usize
        pos += data_size
    return csize, usize


def _extract_split_zip(part_paths: list[Path], tmp_out: Path) -> int:
    """Stream-extract a split zip archive (.z01..zip) without multi-disk offset bugs."""
    with JoinedSplitFile(part_paths) as joined:
        if joined.read(4) != b"PK\x07\x08":
            joined.seek(0)
        hdr = joined.read(30)
        if len(hdr) < 30:
            raise RuntimeError("Truncated split zip local file header")
        magic, _ver, _flags, method, _mt, _md, _crc, csize, usize, flen, elen = struct.unpack(
            "<4sHHHHHIIIHH", hdr
        )
        if magic != b"PK\x03\x04":
            raise RuntimeError(f"Unexpected split zip header magic: {magic!r}")
        joined.read(flen)
        extra = joined.read(elen)
        csize, _usize = _parse_zip64_size(extra, csize, usize)

        crc = 0
        with open(tmp_out, "wb") as dst:
            if method == 8:
                decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                while not decomp.eof:
                    chunk = joined.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out = decomp.decompress(chunk)
                    if out:
                        dst.write(out)
                        crc = zlib.crc32(out, crc)
                tail = decomp.flush()
                if tail:
                    dst.write(tail)
                    crc = zlib.crc32(tail, crc)
            elif method == 0:
                remaining = csize
                while remaining > 0:
                    chunk = joined.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    dst.write(chunk)
                    crc = zlib.crc32(chunk, crc)
                    remaining -= len(chunk)
            else:
                raise RuntimeError(f"Unsupported zip compression method: {method}")
        return crc & 0xFFFFFFFF


def extract_and_verify_sync(
    file_info: FileInfo,
    part_paths: list[Path],
    output_file: Path,
    log_cb: Callable[[str], None],
) -> None:
    """Extract split/single zip (if zipped) and verify CRC32 checksum."""
    output_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_file.with_name(output_file.name + ".extracting")

    if file_info.is_split:
        log_cb(f"Extracting {file_info.name} from {len(part_paths)} archive part(s)...")
        if len(part_paths) > 1:
            actual_crc = _extract_split_zip(part_paths, tmp_out)
        else:
            with zipfile.ZipFile(part_paths[0], "r") as zf:
                members = [m for m in zf.infolist() if not m.is_dir()]
                if not members:
                    raise RuntimeError(f"Archive for {file_info.name} is empty")
                target_member = next(
                    (m for m in members if Path(m.filename).name == file_info.name),
                    members[0],
                )
                crc = 0
                with zf.open(target_member, "r") as src, open(tmp_out, "wb") as dst:
                    while True:
                        buf = src.read(CHUNK_SIZE)
                        if not buf:
                            break
                        dst.write(buf)
                        crc = zlib.crc32(buf, crc)
                actual_crc = crc & 0xFFFFFFFF
    else:
        # Raw (uncompressed) file: part_paths[0] is the downloaded file itself
        part_paths[0].replace(tmp_out)
        actual_crc = compute_crc32(tmp_out)

    if actual_crc != file_info.crc32:
        tmp_out.unlink(missing_ok=True)
        raise RuntimeError(
            f"CRC32 mismatch for {file_info.name}: expected {file_info.crc32:#010x}, got {actual_crc:#010x}"
        )

    tmp_out.replace(output_file)
    if file_info.is_split:
        for p in part_paths:
            p.unlink(missing_ok=True)
    log_cb(f"Verified {file_info.name} (CRC32 {actual_crc:#010x})")


async def download_firmware(
    *,
    client: HmgClient,
    car: VehicleModel,
    output_dir: Path,
    concurrency: int,
    log_cb: Callable[[str], None],
    progress_cb: Callable[[float], None],
    cancel_event: asyncio.Event,
) -> None:
    """Download, extract, and verify all firmware files for a vehicle."""
    log_cb(f"Fetching firmware manifest for {car.name} ({car.model})...")
    firmware = await client.get_firmware_info(car.region, car.download_code)
    if not firmware.files:
        raise RuntimeError("Server returned an empty firmware file list.")

    total_download_bytes = sum(f.total_download_size for f in firmware.files)
    log_cb(
        f"Manifest ready: {len(firmware.files)} file(s), "
        f"total download ~{total_download_bytes / (1024 ** 3):.2f} GiB"
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    ver_path = output_dir / f"{car.model}.ver"
    ver_path.write_text(format_version_file(car, firmware), encoding="utf-8")

    downloaded_bytes = 0
    bytes_lock = asyncio.Lock()
    sem = asyncio.Semaphore(max(1, concurrency))

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=30.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as dl_http:

        async def _download_part(file_info: FileInfo, index: int, dest: Path) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError()

            url = f"{firmware.base_url}/{file_info.remote_path(index)}"
            partial = dest.with_name(dest.name + ".part")

            if dest.exists():
                async with bytes_lock:
                    nonlocal downloaded_bytes
                    downloaded_bytes += dest.stat().st_size
                    if total_download_bytes > 0:
                        progress_cb(min(99.0, downloaded_bytes * 100.0 / total_download_bytes))
                return

            existing = partial.stat().st_size if partial.exists() else 0
            if existing > 0:
                async with bytes_lock:
                    downloaded_bytes += existing
                    if total_download_bytes > 0:
                        progress_cb(min(99.0, downloaded_bytes * 100.0 / total_download_bytes))

            async with sem:
                for attempt in range(1, 4):
                    if cancel_event.is_set():
                        raise DownloadCancelledError()
                    try:
                        headers = {"Range": f"bytes={existing}-"}
                        async with dl_http.stream("GET", url, headers=headers) as resp:
                            if resp.status_code == 416:
                                head = await dl_http.head(url)
                                head.raise_for_status()
                                remote_len = int(head.headers.get("Content-Length", "0"))
                                if remote_len == existing:
                                    partial.replace(dest)
                                    return
                            resp.raise_for_status()
                            mode = "ab" if resp.status_code == 206 and existing > 0 else "wb"
                            if mode == "wb" and existing > 0:
                                async with bytes_lock:
                                    downloaded_bytes = max(0, downloaded_bytes - existing)
                                existing = 0

                            dest.parent.mkdir(parents=True, exist_ok=True)
                            with open(partial, mode) as fh:
                                async for chunk in resp.aiter_bytes(chunk_size=65536):
                                    if cancel_event.is_set():
                                        raise DownloadCancelledError()
                                    fh.write(chunk)
                                    existing += len(chunk)
                                    async with bytes_lock:
                                        downloaded_bytes += len(chunk)
                                        if total_download_bytes > 0:
                                            progress_cb(
                                                min(
                                                    99.0,
                                                    downloaded_bytes * 100.0 / total_download_bytes,
                                                )
                                            )
                        partial.replace(dest)
                        return
                    except DownloadCancelledError:
                        raise
                    except Exception as exc:
                        if attempt == 3:
                            raise RuntimeError(
                                f"Failed downloading {file_info.download_name(index)}: {exc}"
                            ) from exc
                        log_cb(f"Retry {attempt}/3 for {file_info.download_name(index)}: {exc}")
                        await asyncio.sleep(1.5 * attempt)

        for file_info in firmware.files:
            if cancel_event.is_set():
                raise DownloadCancelledError()

            target_subdir = output_dir / file_info.directory if file_info.directory else output_dir
            final_file = target_subdir / file_info.name
            if final_file.exists() and final_file.stat().st_size == file_info.size:
                log_cb(f"Skipping existing {file_info.name}")
                async with bytes_lock:
                    downloaded_bytes += file_info.total_download_size
                    if total_download_bytes > 0:
                        progress_cb(min(99.0, downloaded_bytes * 100.0 / total_download_bytes))
                continue

            part_paths = [
                target_subdir / file_info.download_name(idx)
                for idx in range(file_info.download_count)
            ]
            log_cb(
                f"Downloading {file_info.name} ({file_info.download_count} part(s))..."
            )
            await asyncio.gather(
                *[
                    _download_part(file_info, idx, part_paths[idx])
                    for idx in range(file_info.download_count)
                ]
            )

            await asyncio.to_thread(
                extract_and_verify_sync, file_info, part_paths, final_file, log_cb
            )

    progress_cb(100.0)
    log_cb(f"All files downloaded and verified in {output_dir}")
