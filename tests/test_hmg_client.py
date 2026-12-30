"""Unit tests for the pure Python HMG API client."""

from datetime import datetime
import json

import httpx
import pytest

from backend.hmg_client import (
    NOTICE_LANGS,
    SUPPORTED_REGIONS,
    FileInfo,
    HmgClient,
    ZipNamingScheme,
    base_url_for_region,
    make_authorization_header,
)


def test_make_authorization_header_known_vector() -> None:
    ts = datetime(2024, 1, 1, 20, 30, 40)
    assert make_authorization_header(ts) == "Basic y4KNGY3f0lkJ/GWYoxnmRQ=="


def test_base_url_for_region() -> None:
    assert base_url_for_region("EU").startswith("https://apieu.")
    assert base_url_for_region("US").startswith("https://api.")


def test_zip_naming_schemes() -> None:
    not_zip = ZipNamingScheme.parse("", "", 0)
    assert not_zip.kind == "not_zip"

    single = ZipNamingScheme.parse("update.zip", "update.zip", 1)
    assert single.filename(0) == "update.zip"

    standard = ZipNamingScheme.parse("pkg.zip", "pkg.z02", 3)
    assert [standard.filename(i) for i in range(3)] == ["pkg.z01", "pkg.z02", "pkg.zip"]

    legacy = ZipNamingScheme.parse("pkg_.zip", "pkg_003.zip", 3)
    assert [legacy.filename(i) for i in range(3)] == ["pkg_001.zip", "pkg_002.zip", "pkg_003.zip"]


def test_file_info_signed_overflow_and_crc() -> None:
    raw = {
        "destPath": "HU",
        "fileCrc": "-1",
        "fileName": "firmware.tar",
        "filePath": "/path/to/files/",
        "fileSize": "-2",
        "version": "1.0",
        "zipFileCnt": "1",
        "zipFileFirstName": "firmware.zip",
        "zipFileLastName": "firmware.zip",
        "zipFileSize": "1024",
    }
    info = FileInfo.from_api(raw)
    assert info.crc32 == 0xFFFFFFFF
    assert info.size == 0xFFFFFFFE
    assert info.remote_path(0) == "path/to/files/firmware.zip"


@pytest.mark.anyio
async def test_hmg_client_get_cars_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/region/status/KR"):
            return httpx.Response(
                200,
                json={"respCode": "0000", "respMsg": "OK", "data": {"region": "CH", "serviceYn": "Y"}},
            )
        if request.url.path.endswith("/guid/EU"):
            return httpx.Response(
                200,
                json={"respCode": "0000", "respMsg": "OK", "data": {"guid": "20261209130000"}},
            )
        if request.url.path.endswith("/car/list"):
            body = json.loads(request.content.decode())
            assert body["region"] == "EU"
            assert request.headers["Authorization"].startswith("Basic ")
            if body["brand"] == "GN":
                return httpx.Response(
                    200,
                    json={
                        "respCode": "0000",
                        "respMsg": "OK",
                        "data": {
                            "cars": [
                                {
                                    "destPath": "G80_EU",
                                    "downloadCode": "G80CODE",
                                    "dvcName": "G80",
                                    "vclName": "G80",
                                    "swVers": ["RG3.EUR.S5W_L.001"],
                                    "swVerIdxs": ["RG3.EUR.S5W_L.???"],
                                    "mcode": "50",
                                }
                            ]
                        },
                    },
                )
            assert body["brand"] == "HM"
            return httpx.Response(
                200,
                json={
                    "respCode": "0000",
                    "respMsg": "OK",
                    "data": {
                        "cars": [
                            {
                                "destPath": "NX4_EU",
                                "downloadCode": "CODE123",
                                "dvcName": "Tucson\u00a0(NX4)",
                                "vclName": "Tucson",
                                "swVers": ["NX4_E.EUR.S5W_L.001"],
                                "swVerIdxs": ["NX4_E.EUR.S5W_L.???"],
                                "mcode": "42",
                            },
                            {
                                "destPath": "2017_Genesis_G80_EU",
                                "downloadCode": "DHPECODE",
                                "dvcName": "2017 Genesis G80",
                                "vclName": "Genesis",
                                "swVers": ["DHPE.EUR.SOP.XX.013"],
                                "swVerIdxs": ["DHPE.EUR.SOP.XX.???"],
                                "mcode": "11",
                            },
                        ]
                    },
                },
            )
        if request.url.path.endswith("/notice/HM/EU/EN"):
            return httpx.Response(
                200,
                json={
                    "respCode": "0000",
                    "respMsg": "success",
                    "data": [
                        {
                            "title": "2026 November infotainment update",
                            "pubDate": "2026-11-26",
                            "noticeUrl": "https://update.hyundai.com/EU/EN/updateNoticeView/Oyg7MO",
                            "noticeListUrl": "https://update.hyundai.com/EU/EN/updateNoticeList",
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected URL: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = HmgClient(http_client=http)
        cars = await client.get_cars("hyundai", "AUTO")
        assert len(cars) == 1
        assert cars[0].model == "NX4_EU"
        assert cars[0].name == "Tucson (NX4)"
        assert cars[0].download_code == "CODE123"
        assert cars[0].matches_sw_version("NX4_E.EUR.S5W_L.999") is True
        assert cars[0].matches_sw_version("PD.EUR.SOP.017") is False

        genesis_cars = await client.get_cars("genesis", "EU")
        assert [c.model for c in genesis_cars] == ["G80_EU", "2017_Genesis_G80_EU"]
        assert genesis_cars[1].brand_code == "HM"

        notices = await client.get_notices("hyundai", "EU")
        assert len(notices) == 1
        assert notices[0].title == "2026 November infotainment update"


def test_supported_regions_include_nz_me_mx_sg() -> None:
    codes = {r["code"] for r in SUPPORTED_REGIONS}
    assert {"NZ", "ME", "MX", "SG"}.issubset(codes)


@pytest.mark.anyio
async def test_get_notices_uses_regional_language_codes() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "respCode": "0000",
                "respMsg": "success",
                "data": [{"title": "Update", "pubDate": "2026-12-01", "noticeUrl": "", "noticeListUrl": ""}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = HmgClient(http_client=http)
        for region, expected_lang in NOTICE_LANGS.items():
            notices = await client.get_notices("hyundai", region)
            assert len(notices) == 1
            assert seen_paths[-1].endswith(f"/notice/HM/{region}/{expected_lang}")

        # Explicit lang overrides regional default
        await client.get_notices("hyundai", "IN", lang="EN")
        assert seen_paths[-1].endswith("/notice/HM/IN/EN")
