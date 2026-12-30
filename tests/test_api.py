"""API integration tests using FastAPI TestClient."""

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import config, main, manager


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    test_settings = config.Settings(download_dir=tmp_path)
    monkeypatch.setattr(main, "settings", test_settings)
    monkeypatch.setattr(manager, "settings", test_settings)
    main.manager = manager.DownloadManager()
    return TestClient(main.app)


def test_health_and_meta(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["mode"] == "native-python"

    meta = client.get("/api/meta")
    assert meta.status_code == 200
    assert "hyundai" in meta.json()["brands"]


def test_index_served(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    assert "NavigationUpdater" in res.text
    assert "disclaimer-modal" in res.text


def test_models_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_fetch_models(brand: str, region: str) -> list[dict[str, object]]:
        return [
            {
                "model": "NX4_EU",
                "name": "Tucson (NX4)",
                "version": "NX4_E.EUR.S5W_L.001",
                "brand": brand,
                "region": region,
                "download_code": "CODE123",
            }
        ]

    monkeypatch.setattr(main, "fetch_models", fake_fetch_models)
    res = client.get("/api/models?brand=hyundai&region=EU")
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 1
    assert data["models"][0]["model"] == "NX4_EU"
    assert data["models"][0]["download_code"] == "CODE123"


def test_models_invalid_brand(client: TestClient) -> None:
    res = client.get("/api/models?brand=unknown")
    assert res.status_code == 400


def test_files_endpoint(client: TestClient, tmp_path: Path) -> None:
    folder = tmp_path / "hyundai_nx4"
    folder.mkdir()
    (folder / "update.tar").write_bytes(b"123456")
    (folder / "NX4_EU.ver").write_text("+|1|1|HM|NX4_EU|1|1\n")

    res = client.get("/api/files")
    assert res.status_code == 200
    entries = res.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["name"] == "hyundai_nx4"
    assert entries[0]["has_ver"] is True

    del_res = client.delete("/api/files/hyundai_nx4")
    assert del_res.status_code == 200
    assert not folder.exists()


def test_notices_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_fetch_notices(brand: str, region: str) -> list[dict[str, str]]:
        return [
            {
                "title": "2026 November update",
                "pub_date": "2026-11-26",
                "notice_url": "https://update.hyundai.com/EU/EN/updateNoticeView/1",
                "notice_list_url": "",
            }
        ]

    monkeypatch.setattr(main, "fetch_notices", fake_fetch_notices)
    res = client.get("/api/notices?brand=hyundai&region=EU")
    assert res.status_code == 200
    assert res.json()["count"] == 1
    assert res.json()["notices"][0]["title"] == "2026 November update"


def test_match_models_includes_display_audio(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.display_audio import DisplayAudioModel

    class FakeHmgClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def get_cars(self, brand: str, region: str):
            return []

    async def fake_fetch_da(brand: str, region: str, **_kwargs):
        return (
            "AU",
            [
                DisplayAudioModel(
                    model="TUCSON_NX4",
                    name="TUCSON",
                    version="NX4.AUS.D2V.003.001.221205",
                    versions=["NX4.AUS.D2V.003.001.221205"],
                    platform="Display Audio",
                    dvs="Gen2V",
                    brand=brand,
                    region="AU",
                    download_url="https://mobis-sw.haecdn.com/d2v_aus_2301sw_wirelesspp/NX4.zip",
                )
            ],
        )

    monkeypatch.setattr(main, "HmgClient", FakeHmgClient)
    monkeypatch.setattr(main, "fetch_display_audio_models", fake_fetch_da)

    res = client.get("/api/models/match?sw_ver=NX4.AUS.D2V.001.001.210601&brand=hyundai&region=AU")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 1
    assert body["models"][0]["source"] == "display_audio"
    assert body["models"][0]["model"] == "TUCSON_NX4"


def test_display_audio_resources_endpoint(client: TestClient) -> None:
    res = client.get("/api/display-audio/resources?brand=kia&region=EU")
    assert res.status_code == 200
    body = res.json()
    assert body["brand"] == "kia"
    assert body["region"] == "EU"
    assert any("kia-hotline.com" in r["url"] for r in body["official_portals"])
    assert any("kia-motors.pl" in r["url"] for r in body["community_resources"])
    assert len(body["public_regions"]) == 4

    bad = client.get("/api/display-audio/resources?brand=unknown&region=EU")
    assert bad.status_code == 400
