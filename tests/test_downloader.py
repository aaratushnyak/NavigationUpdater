"""Unit tests for split-zip extraction, CRC32 verification, and .ver formatting."""

import builtins
import io
from pathlib import Path
import zipfile
import zlib

import pytest

from backend import downloader
from backend.downloader import JoinedSplitFile, extract_and_verify_sync, format_version_file
from backend.hmg_client import FileInfo, FirmwareInfo, VehicleModel, ZipNamingScheme
from backend.manager import resolve_output_dir


def test_split_zip_extraction_and_crc32(tmp_path: Path) -> None:
    payload = b"hyundai-firmware-payload-" * 500
    expected_crc = zlib.crc32(payload) & 0xFFFFFFFF

    buf = io.BytesIO()
    buf.write(b"PK\x07\x08")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("system.tar", payload)
    raw_zip = buf.getvalue()

    # Split zip bytes into 3 parts (.z01, .z02, .zip)
    split1 = len(raw_zip) // 3
    split2 = (2 * len(raw_zip)) // 3
    p1 = tmp_path / "pkg.z01"
    p2 = tmp_path / "pkg.z02"
    p3 = tmp_path / "pkg.zip"
    p1.write_bytes(raw_zip[:split1])
    p2.write_bytes(raw_zip[split1:split2])
    p3.write_bytes(raw_zip[split2:])

    info = FileInfo(
        crc32=expected_crc,
        directory="HU",
        name="system.tar",
        size=len(payload),
        server_path="/files",
        version="1.0",
        zip_count=3,
        zip_size=len(raw_zip),
        zip_naming=ZipNamingScheme.parse("pkg.zip", "pkg.z02", 3),
    )

    out_file = tmp_path / "out" / "HU" / "system.tar"
    logs: list[str] = []
    extract_and_verify_sync(info, [p1, p2, p3], out_file, logs.append)

    assert out_file.read_bytes() == payload
    assert not p1.exists() and not p2.exists() and not p3.exists()


def test_joined_split_file_keeps_at_most_one_handle_open(tmp_path: Path, monkeypatch) -> None:
    parts: list[Path] = []
    expected = bytearray()
    for i in range(25):
        chunk = f"part-{i:02d}-payload-".encode("ascii") * (i % 4 + 1)
        p = tmp_path / f"chunk.{i:03d}"
        p.write_bytes(chunk)
        parts.append(p)
        expected.extend(chunk)

    open_handles: set[int] = set()
    peak_open = 0
    real_open = builtins.open

    class TrackedFile:
        def __init__(self, fh):
            self._fh = fh
            open_handles.add(id(fh))
            nonlocal peak_open
            peak_open = max(peak_open, len(open_handles))

        def seek(self, *args, **kwargs):
            return self._fh.seek(*args, **kwargs)

        def read(self, *args, **kwargs):
            return self._fh.read(*args, **kwargs)

        def close(self):
            open_handles.discard(id(self._fh))
            return self._fh.close()

    def tracking_open(file, mode="r", *args, **kwargs):
        fh = real_open(file, mode, *args, **kwargs)
        if Path(file) in parts:
            return TrackedFile(fh)
        return fh

    monkeypatch.setattr(downloader, "open", tracking_open, raising=False)

    with JoinedSplitFile(parts) as joined:
        assert peak_open == 0  # Lazy: no files opened in __init__
        assert joined.read(10) == bytes(expected[:10])
        assert peak_open == 1

        joined.seek(0)
        full = joined.read()
        assert full == bytes(expected)
        assert peak_open == 1

        joined.seek(-32, io.SEEK_END)
        assert joined.read(32) == bytes(expected[-32:])
        joined.seek(-16, io.SEEK_CUR)
        assert joined.read(16) == bytes(expected[-16:])
        assert peak_open == 1

    assert len(open_handles) == 0
    with pytest.raises(ValueError):
        joined.read(1)


def test_split_zip_extraction_exceeding_1024_parts(tmp_path: Path) -> None:
    payload = b"kia-niro-large-image-block-" * 4000
    expected_crc = zlib.crc32(payload) & 0xFFFFFFFF

    buf = io.BytesIO()
    buf.write(b"PK\x07\x08")
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("system.tar", payload)
    raw_zip = buf.getvalue()

    num_parts = 1200
    part_size = len(raw_zip) // num_parts
    naming = ZipNamingScheme.parse("pkg.zip", f"pkg.z{num_parts - 1:02d}", num_parts)
    part_paths: list[Path] = []
    for idx in range(num_parts):
        start = idx * part_size
        end = len(raw_zip) if idx == num_parts - 1 else (idx + 1) * part_size
        p = tmp_path / naming.filename(idx)
        p.write_bytes(raw_zip[start:end])
        part_paths.append(p)

    info = FileInfo(
        crc32=expected_crc,
        directory="HU",
        name="system.tar",
        size=len(payload),
        server_path="/files",
        version="1.0",
        zip_count=num_parts,
        zip_size=len(raw_zip),
        zip_naming=naming,
    )

    out_file = tmp_path / "out" / "HU" / "system.tar"
    logs: list[str] = []
    extract_and_verify_sync(info, part_paths, out_file, logs.append)

    assert out_file.read_bytes() == payload
    assert not any(p.exists() for p in part_paths)


def test_format_version_file() -> None:
    car = VehicleModel(
        model="NX4_EU",
        name="Tucson (NX4)",
        vcl_name="Tucson",
        version="NX4_E.EUR.001",
        versions=["NX4_E.EUR.001"],
        sw_ver_idxs=["NX4_E.EUR.???"],
        brand="hyundai",
        brand_code="HM",
        region="EU",
        download_code="DL1",
        mcode="99",
    )
    fw = FirmwareInfo(
        size=100,
        base_url="https://cdn.example.com",
        update_version="25Q1",
        files=[
            FileInfo(
                crc32=0xFFFFFFFF,
                directory="HU",
                name="system.tar",
                size=100,
                server_path="/files",
                version="1.0",
                zip_count=0,
                zip_size=0,
                zip_naming=ZipNamingScheme(kind="not_zip"),
            )
        ],
    )
    text = format_version_file(car, fw)
    lines = text.strip().splitlines()
    assert lines[0] == "+|25Q1|NX4_E.EUR.001|HM|NX4_EU|99|1"
    assert lines[1] == "NX4_EU\\HU|system.tar|1.0|-1|100|1"


def test_resolve_output_dir_prevents_traversal(tmp_path: Path, monkeypatch) -> None:
    from backend import config, manager

    monkeypatch.setattr(manager, "settings", config.Settings(download_dir=tmp_path))
    assert resolve_output_dir(".") == tmp_path.resolve()
    assert resolve_output_dir("tucson").is_dir()

    with pytest.raises(ValueError):
        resolve_output_dir("../outside")
