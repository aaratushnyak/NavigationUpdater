"""Unit tests for Display Audio (latInfo + Mobis zip) support."""

import io
from pathlib import Path
import zipfile

import httpx
import pytest

from backend.display_audio import _safe_extract_zip, fetch_display_audio_models, search_by_vin


@pytest.mark.anyio
async def test_fetch_display_audio_models_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/s3/static/latInfo/HM/US/EN.json"):
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "SEDAN",
                        "mdlList": [
                            {
                                "genRepList": [
                                    {
                                        "genList": [
                                            {
                                                "genNm": "Accent 2018~2020",
                                                "fileNm": "/s3/static/latInfo/detail1.json",
                                                "genGrp": [{"pfmCd": "PFM00", "img": "/pfm00.png"}],
                                            },
                                            {
                                                "genNm": "Ioniq 5",
                                                "fileNm": "/s3/static/latInfo/nav1.json",
                                                "genGrp": [{"pfmCd": "PFM14", "img": "/pfm14.png"}],
                                            },
                                        ]
                                    }
                                ]
                            }
                        ],
                    }
                ],
            )
        if request.url.path.endswith("/s3/static/latInfo/detail1.json"):
            return httpx.Response(
                200,
                json={
                    "genNm": "Accent 2018~2020",
                    "swInfo": [
                        {
                            "mcd": 1960,
                            "swTp": "2",
                            "pfmCd": "PFM00",
                            "pfmNm": "Display Audio",
                            "dvs": "Gen1",
                            "swVer": ["HC.USA.SOP.V115.221007"],
                            "downInfo": ["https://mobis-sw.haecdn.com/d1_usa_2211sw_3gpp/HC.zip"],
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        region, models = await fetch_display_audio_models("hyundai", "US", http_client=http)
        assert region == "US"
        assert len(models) == 1
        assert models[0].name == "Accent"
        assert models[0].years == "2018–2020"
        assert models[0].dvs == "Gen1"
        assert models[0].download_url.endswith("/HC.zip")


def test_safe_extract_zip(tmp_path: Path) -> None:
    zip_path = tmp_path / "daudio.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("update/firmware.bin", b"display-audio-fw")
    zip_path.write_bytes(buf.getvalue())

    out_dir = tmp_path / "usb"
    count = _safe_extract_zip(zip_path, out_dir)
    assert count == 1
    assert (out_dir / "update" / "firmware.bin").read_bytes() == b"display-audio-fw"


@pytest.mark.anyio
async def test_search_by_vin_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/search/vin"):
            return httpx.Response(
                200,
                json={
                    "status": 200,
                    "message": "success",
                    "data": {
                        "genNm": "i30 2020",
                        "swInfo": [
                            {
                                "mcd": 123,
                                "pfmNm": "Display Audio",
                                "dvs": "Gen2V",
                                "swVer": ["PDe_PE.EUR.D2V.001.001.210621"],
                                "downInfo": ["https://mobis-sw.haecdn.com/d2v/PDe.zip"],
                            }
                        ],
                    },
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        res = await search_by_vin(
            brand="hyundai",
            region="EU",
            vin="TMAH3813ALJ000001",
            http_client=http,
        )
        assert res["found"] is True
        assert res["models"][0]["name"] == "i30 2020"
        assert res["models"][0]["download_url"].endswith("/PDe.zip")
