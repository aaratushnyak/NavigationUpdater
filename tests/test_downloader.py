"""Unit tests for split-zip extraction, CRC32 verification, and .ver formatting."""

import io
from pathlib import Path
import zipfile
import zlib

from backend.downloader import extract_and_verify_sync, format_version_file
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

    import pytest
    with pytest.raises(ValueError):
        resolve_output_dir("../outside")
