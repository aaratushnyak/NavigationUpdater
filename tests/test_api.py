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
    assert "Navigation Updater Web UI" in res.text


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

    res = client.get("/api/files")
    assert res.status_code == 200
    entries = res.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["name"] == "hyundai_nx4"
    assert entries[0]["size_bytes"] == 6
