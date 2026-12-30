"""Unit tests for Display Audio (latInfo + Mobis zip) support."""

import asyncio
import io
from pathlib import Path
import zipfile

import httpx
import pytest

from backend import display_audio
from backend.display_audio import (
    DisplayAudioModel,
    _safe_extract_zip,
    download_display_audio,
    fetch_display_audio_models,
    get_display_audio_resources,
    infer_generation,
    search_by_vin,
)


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


def test_infer_generation_covers_extended_platforms() -> None:
    assert infer_generation(pfm_code="PFM22") == "ccIC"
    assert infer_generation(platform_code="25") == "ccIC27"
    assert infer_generation(version="RG3.EUR.ccIC2.001.012.260901") == "ccIC27"
    assert infer_generation(pfm_code="PFM36") == "Pleos Connect"
    assert infer_generation(platform_code="37") == "Pleos Connect"
    assert infer_generation(pfm_code="PFM15") == "Premium Gen6"
    assert infer_generation(platform_code="16") == "Premium Gen5"
    assert infer_generation(platform_code="12") == "Gen5"
    assert infer_generation(platform_code="20") == "Gen5W"
    assert infer_generation(pfm_code="PFM10") == "Harman DIS2"
    assert infer_generation(platform_code="5") == "Gen3"
    assert infer_generation(platform_code="6") == "Premium Gen1"
    assert infer_generation(platform_code="2") == "Gen1 / Gen2"


def test_display_audio_model_matches_sw_version() -> None:
    model = DisplayAudioModel(
        model="TUCSON_NX4",
        name="TUCSON",
        version="NX4.AUS.D2V.003.001.221205",
        versions=["NX4.AUS.D2V.003.001.221205"],
        platform="Display Audio",
        dvs="Gen2V",
        brand="hyundai",
        region="AU",
        download_url="https://mobis-sw.haecdn.com/d2v_aus_2301sw_wirelesspp/NX4.zip",
    )
    assert model.matches_sw_version("NX4.AUS.D2V.003.001.221205") is True
    assert model.matches_sw_version("nx4.aus.d2v.001.001.210601") is True
    assert model.matches_sw_version("NX4.AUS.D2V") is True
    assert model.matches_sw_version("CN7.USA.D2V.003.001.221205") is False


@pytest.mark.anyio
async def test_search_by_vin_unsupported_region_and_korean_error_normalization() -> None:
    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Should not call portal for unsupported region: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_if_called)) as http:
        res = await search_by_vin(
            brand="hyundai",
            region="NZ",
            vin="TMAH3813ALJ000001",
            http_client=http,
        )
        assert res["found"] is False
        assert res["status"] == 4104
        assert "not supported for region NZ" in str(res["message"])

    def korean_not_found(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": 4413,
                "message": "입력하신 정보에 맞는 차량을 찾을 수 없습니다.<br/>확인 후 다시 입력해 주세요.",
                "data": None,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(korean_not_found)) as http:
        res_eu = await search_by_vin(
            brand="hyundai",
            region="EU",
            vin="TMAH3813ALJ000001",
            http_client=http,
        )
        assert res_eu["found"] is False
        assert res_eu["status"] == 4413
        assert res_eu["message"] == "No vehicle matching this VIN was found for this brand/region."


@pytest.mark.anyio
async def test_fetch_display_audio_localized_legacy_title() -> None:
    notice_html = '<a href="/RU/RU/updateNoticeView/xyz123">Обновление ПО Дисплей Аудио</a>'
    popup_html = """
    <table>
      <tr><th>Vehicle</th><th>Model</th><th>Version</th><th>Download</th></tr>
      <tr><td>SOLARIS</td><td>2021 SOLARIS</td><td>HCR.RUS.D2V.001.001.220101</td>
          <td><a href="https://mobis-sw.haecdn.com/d2v_rus/HCR.zip">Download</a></td></tr>
    </table>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/s3/static/latInfo/HM/RU/EN.json"):
            return httpx.Response(403)
        if request.url.path.endswith("/RU/RU/updateNoticeList"):
            return httpx.Response(200, text=notice_html)
        if request.url.path.endswith("/RU/RU/updateNoticePopup2/xyz123"):
            return httpx.Response(200, text=popup_html)
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        region, models = await fetch_display_audio_models("hyundai", "RU", http_client=http)
        assert region == "RU"
        assert len(models) == 1
        assert models[0].download_url.endswith("/HCR.zip")


@pytest.mark.anyio
async def test_download_display_audio_retries_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload_bytes = b"A" * 80000
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("fw/update.bin", payload_bytes)
    zip_bytes = buf.getvalue()
    split_at = 65536

    attempts = 0
    seen_ranges: list[str | None] = []

    class FlakyStream(httpx.AsyncByteStream):
        def __init__(self, chunk: bytes, fail_after: bool) -> None:
            self._chunk = chunk
            self._fail_after = fail_after

        async def __aiter__(self):
            yield self._chunk
            if self._fail_after:
                raise httpx.ReadError("simulated network drop")

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        rng = request.headers.get("Range")
        seen_ranges.append(rng)
        if attempts == 1:
            return httpx.Response(
                200,
                headers={"Content-Length": str(len(zip_bytes))},
                stream=FlakyStream(zip_bytes[:split_at], fail_after=True),
            )
        assert rng == f"bytes={split_at}-"
        rem = zip_bytes[split_at:]
        return httpx.Response(
            206,
            headers={"Content-Length": str(len(rem))},
            stream=FlakyStream(rem, fail_after=False),
        )

    real_async_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(display_audio.httpx, "AsyncClient", patched_client)
    monkeypatch.setattr(display_audio.asyncio, "sleep", no_sleep)

    logs: list[str] = []
    progresses: list[float] = []
    await download_display_audio(
        url="https://mobis-sw.haecdn.com/d2v_test/TEST.zip",
        model_name="Test Car",
        output_dir=tmp_path / "out",
        log_cb=logs.append,
        progress_cb=progresses.append,
        cancel_event=asyncio.Event(),
    )

    assert attempts == 2
    assert seen_ranges == [None, f"bytes={split_at}-"]
    assert (tmp_path / "out" / "fw" / "update.bin").read_bytes() == payload_bytes
    assert progresses[-1] == 100.0
    assert any("Retry 1/3" in line for line in logs)


def test_get_display_audio_resources_filters_by_brand_and_region() -> None:
    hm = get_display_audio_resources("hyundai", "EU")
    assert hm["region"] == "EU"
    assert "EUR.D2V" in str(hm["summary"])
    hm_official_urls = {r["url"] for r in hm["official_portals"]}  # type: ignore[index]
    assert "https://update.hyundai.com/EU/EN/home" in hm_official_urls
    assert "https://service.hyundai-motor.com" in hm_official_urls
    assert "https://www.kia-hotline.com" not in hm_official_urls
    assert any(r["url"] == "https://www.hyundaiboard.de" for r in hm["community_resources"])  # type: ignore[index]

    km = get_display_audio_resources("kia", "EU")
    km_official_urls = {r["url"] for r in km["official_portals"]}  # type: ignore[index]
    assert "https://update.kia.com/EU/EN/home" in km_official_urls
    assert "https://www.kia-hotline.com" in km_official_urls
    assert "https://service.hyundai-motor.com" not in km_official_urls
    assert any(r["url"] == "https://forum.kia-motors.pl" for r in km["community_resources"])  # type: ignore[index]

    assert [r["code"] for r in hm["public_regions"]] == ["US", "CA", "AU", "KR"]  # type: ignore[index]

    # Verify each non-public region returns region-specific official portals and communities
    regional_checks = [
        ("hyundai", "NZ", "https://www.hyundai.co.nz", "https://www.hyundai-forums.com"),
        ("kia", "ME", "https://www.kia-uae.com", "https://www.kia-forums.com"),
        ("hyundai", "BR", "https://www.hyundai.com.br", "https://clubehb20.com.br"),
        ("hyundai", "MX", "https://www.hyundai.com.mx", "https://www.hyundai-forums.com"),
        ("hyundai", "IN", "https://www.hyundai.co.in", "https://www.team-bhp.com"),
        ("kia", "IN", "https://www.kia.com/in", "https://www.team-bhp.com"),
        ("hyundai", "ID", "https://www.hyundai.com/id", "https://www.serayamotor.com"),
        ("kia", "SG", "https://www.kia.com/sg", "https://www.mycarforum.com"),
        ("hyundai", "JP", "https://www.hyundai.com/jp", "https://minkara.carview.co.jp"),
        ("hyundai", "RU", "https://update.hyundai.com/RU/RU/Main", "https://4pda.to"),
        ("hyundai", "TR", "https://www.hyundai.com/tr", "https://www.hyundaiclubtr.com"),
        ("kia", "TR", "https://www.kia.com.tr", "https://www.kiaclubtr.com"),
    ]
    for brand, region, expected_official, expected_community in regional_checks:
        data = get_display_audio_resources(brand, region)
        off_urls = {r["url"] for r in data["official_portals"]}  # type: ignore[index]
        com_urls = {r["url"] for r in data["community_resources"]}  # type: ignore[index]
        assert expected_official in off_urls, f"Missing {expected_official} for {brand}/{region}"
        assert expected_community in com_urls, f"Missing {expected_community} for {brand}/{region}"
