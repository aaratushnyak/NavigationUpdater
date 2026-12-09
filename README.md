# HyundaiUpdaterLinux

Pure Python + Docker Web UI client for downloading official **Hyundai**, **Kia**, and **Genesis** navigation and infotainment updates on **Linux** (and any platform with Docker).

No Windows/macOS official app, no Wine, and no external CLI binaries required.

---

## Features

- **Direct HMG API Integration (`backend/hmg_client.py`):**
  - Talks directly to `api.map-care.com` / `apieu.map-care.com` (`/region/status`, `/guid`, `/car/list`, `/car/download`).
  - Handles AES-256-CBC request authentication (`Authorization: Basic ...`) and regional routing (`AUTO` GeoIP, `EU`, `US`, `CA`, `KR`, `AU`, `BR`, `IN`, `ID`, `JP`, `RU`, `TR`).
- **Parallel, Resumable Downloads (`backend/downloader.py`):**
  - Concurrent HTTP `Range` downloads with automatic retries and resume support (`.part` files).
  - Virtual `JoinedSplitFile` reader extracts split archives (`.z01`..`.zip` and legacy `001`.. schemes) without duplicating gigabytes of data on disk.
  - Verifies `CRC32` checksums for every extracted file, cleans up temporary archives, and writes the `.ver` manifest expected by the car head unit.
- **Web UI (`frontend/`):**
  - Filter by brand (`Hyundai`, `Kia`, `Genesis`) and region.
  - Search models by code, name, or firmware version.
  - Monitor live download progress, logs, and downloaded folder sizes.

---

## Quick Start (Docker)

```bash
git clone git@github.com:aaratushnyak/HyundaiUpdaterLinux.git
cd HyundaiUpdaterLinux
docker compose up -d --build
```

Open **http://localhost:8080** in your browser.

### Preparing the USB Drive for Your Car

1. Format your USB flash drive as **exFAT** (recommended for multi-GB firmware files).
2. Either:
   - Copy the **contents** of `./downloads/<brand>_<model>/` into the root of the USB drive, **or**
   - Mount your USB drive directly to `/downloads` in `docker-compose.yml` (e.g. `/media/user/USB_DRIVE:/downloads`) and set **Subfolder** to `.` in the Web UI.

---

## Local Development (without Docker)

Requires Python 3.11+:

```bash
uv venv
uv pip install -e ".[dev]"
DOWNLOAD_DIR=./downloads .venv/bin/uvicorn backend.main:app --reload --port 8080
```

### Running Tests

```bash
.venv/bin/pytest -v
```

---

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health and `DOWNLOAD_DIR` status |
| `GET` | `/api/meta` | Supported brands, regions, and defaults |
| `GET` | `/api/models?brand=hyundai&region=EU` | List available vehicle models and latest versions |
| `GET` | `/api/downloads` | List active and completed download jobs |
| `POST` | `/api/downloads` | Start a new firmware download job |
| `DELETE` | `/api/downloads/{job_id}` | Cancel an active job or remove a finished job |
| `GET` | `/api/files` | List downloaded folders/files and sizes |

---

## Project Structure

```text
HyundaiUpdaterLinux/
├── backend/
│   ├── config.py        # Environment configuration
│   ├── downloader.py    # Async Range downloader, JoinedSplitFile, CRC32 & .ver writer
│   ├── hmg_client.py    # Pure Python HMG map-care API client (AES-256-CBC auth)
│   ├── main.py          # FastAPI app & static Web UI serving
│   └── manager.py       # Background download job manager
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── tests/
│   ├── test_api.py
│   ├── test_downloader.py
│   └── test_hmg_client.py
├── Dockerfile
├── docker-compose.yml
└── pyproject.toml
```
