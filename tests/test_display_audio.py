"""Unit tests for Display Audio (latInfo + Mobis zip) support."""

import io
from pathlib import Path
import zipfile

import httpx
import pytest

from backend import display_audio
from backend.display_audio import _safe_extract_zip, fetch_display_audio_models, search_by_vin


@pytest.fixture(autouse=True)
def _clear_display_audio_caches() -> None:
    display_audio._models_cache.clear()
    display_audio._meta_cache.clear()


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


@pytest.mark.anyio
async def test_fetch_display_audio_models_au_legacy_popup_on_403() -> None:
    notice_list_html = """
    <html><body>
      <a href="/AU/EN/updateNoticeView/oTxv3R">2026 December Infotainment Update</a>
      <a href="/AU/EN/updateNoticeView/Owj7Ml">Display Audio Software Update</a>
    </body></html>
    """
    popup_html = """
    <html><body><table>
      <tr><th>Vehicle</th><th>Model</th><th>New SW version</th><th>Download</th></tr>
      <tr>
        <td rowspan="2"><img src="https://files.map-care.com/car/niro.png" />NIRO</td>
        <td>2020 - 21 NIRO Electric</td>
        <td>DE_EV.AUS.D2V.003.001.221205</td>
        <td rowspan="2"><a href="https://mobis-sw.haecdn.com/d2v_aus_2301sw_wirelesspp/DE.zip">Download</a></td>
      </tr>
      <tr>
        <td></td>
        <td>DEPE_HEV.AUS.D2V.003.001.221205</td>
      </tr>
      <tr>
        <td>TUCSON</td>
        <td>2021 TUCSON</td>
        <td>NX4.AUS.D2V.003.001.221205</td>
        <td><a href="https://mobis-sw.haecdn.com/d2v_aus_2301sw_wirelesspp/NX4.zip">Download</a></td>
      </tr>
    </table></body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/s3/static/latInfo/HM/AU/EN.json"):
            return httpx.Response(403, text="Forbidden")
        if request.url.path.endswith("/AU/EN/updateNoticeList"):
            return httpx.Response(200, text=notice_list_html)
        if request.url.path.endswith("/AU/EN/updateNoticePopup2/Owj7Ml"):
            return httpx.Response(200, text=popup_html)
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        region, models = await fetch_display_audio_models("hyundai", "AU", http_client=http)
        assert region == "AU"
        assert len(models) == 3

        assert models[0].name == "NIRO Electric"
        assert models[0].years == "2020–2021"
        assert models[0].version == "DE_EV.AUS.D2V.003.001.221205"
        assert models[0].dvs == "Gen2V"
        assert models[0].generation == "Display Audio"
        assert models[0].download_url.endswith("/DE.zip")
        assert models[0].image_url == "https://files.map-care.com/car/niro.png"

        # Row with empty Model cell inherits Vehicle name + rowspan download URL
        assert models[1].name == "NIRO"
        assert models[1].version == "DEPE_HEV.AUS.D2V.003.001.221205"
        assert models[1].download_url.endswith("/DE.zip")
        assert models[1].model != models[0].model

        assert models[2].name == "TUCSON"
        assert models[2].years == "2021"
        assert models[2].download_url.endswith("/NX4.zip")


@pytest.mark.anyio
async def test_fetch_display_audio_models_kr_non_pfm00() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/s3/static/latInfo/KM/KR/KO.json"):
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "SUV",
                        "mdlList": [
                            {
                                "genRepList": [
                                    {
                                        "genList": [
                                            {
                                                "genNm": "셀토스 2020~2022",
                                                "carImg": "/s3/img/seltos.png",
                                                "fileNm": "/s3/static/latInfo/kr_seltos.json",
                                                "genGrp": [{"pfmCd": "PFM14", "mcd": "1412", "img": "/pfm14.png"}],
                                            },
                                            {
                                                "genNm": "EV9 2024",
                                                "fileNm": "/s3/static/latInfo/kr_ev9.json",
                                                "genGrp": [{"pfmCd": "PFM23", "mcd": "2001", "img": "/pfm23.png"}],
                                            },
                                        ]
                                    }
                                ]
                            }
                        ],
                    }
                ],
            )
        if request.url.path.endswith("/s3/static/latInfo/kr_seltos.json"):
            return httpx.Response(
                200,
                json={
                    "genNm": "셀토스 2020~2022",
                    "swInfo": [
                        {
                            "mcd": 1412,
                            "pfmNm": "표준형 5W세대 Kia Connect",
                            "dvs": "KOR",
                            "swVer": ["SP2.KOR.D2V.002.001.191114"],
                            "downInfo": ["https://oem-nsumkr.map-care.com/upsn/DAUDIO_SW/HMC_KMC/system_update.zip"],
                        }
                    ],
                },
            )
        if request.url.path.endswith("/s3/static/latInfo/kr_ev9.json"):
            return httpx.Response(
                200,
                json={
                    "genNm": "EV9 2024",
                    "swInfo": [
                        {
                            "mcd": 2001,
                            "pfmNm": "ccNC",
                            "dvs": "KOR",
                            "swVer": ["MV1.KOR.ccNC.001"],
                            "downInfo": ["com.kia.update.nau://?encrypted"],
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        region, models = await fetch_display_audio_models("kia", "KR", http_client=http)
        assert region == "KR"
        assert len(models) == 1
        assert models[0].name == "셀토스"
        assert models[0].years == "2020–2022"
        assert models[0].model == "SP2_2020_2022_1412"
        assert models[0].dvs == "Gen2V"
        assert models[0].generation == "Display Audio"
        assert models[0].download_url.endswith("/system_update.zip")
        assert models[0].image_url == "https://update.kia.com/s3/img/seltos.png"


@pytest.mark.anyio
async def test_fetch_display_audio_models_403_no_legacy_notice_returns_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/s3/static/latInfo/HM/IN/EN.json"):
            return httpx.Response(403, text="Forbidden")
        if request.url.path.endswith("/IN/E1/updateNoticeList"):
            return httpx.Response(
                200,
                text='<a href="/IN/E1/updateNoticeView/fFHos4">2026 July Infotainment Update</a>',
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        region, models = await fetch_display_audio_models("hyundai", "IN", http_client=http)
        assert region == "IN"
        assert models == []
