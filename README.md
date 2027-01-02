# NavigationUpdater

Pure Python cross-platform client (**Desktop App**, **Docker**, and **Web UI**) for downloading official **Hyundai**, **Kia**, and **Genesis** navigation and infotainment updates on **Linux**, **macOS** (Apple Silicon & Intel), and **Windows**.

No official Windows/macOS desktop app, no Wine, no Qt/GTK on Linux, and no external CLI binaries required.

![NavigationUpdater UI](assets/screenshot.png)

---

## Features

- **Navigation Updates:** Downloads official map & firmware packages from HMG's regional `map-care.com` API across 15 regions (`EU`, `US`, `CA`, `KR`, `AU`, `NZ`, `ME`, `BR`, `MX`, `IN`, `ID`, `SG`, `JP`, `RU`, `TR`) for **Hyundai**, **Kia**, and **Genesis** (including legacy Genesis models separated into the Genesis tab).
- **Display Audio (No Nav • FAT32):** Supports public Display Audio packages from official portal `latInfo` JSONs (US, CA, KR) and legacy notice popups (AU) with automatic ZIP extraction and resumable retries.
- **Vehicle & Head Unit Previews:** Shows model years, head unit generation (`ccNC`, `ccNC Lite`, `ccIC`, `ccIC27`, `Pleos Connect`, `Gen6`, `Gen5W`, `Compact Gen5`, `Gen4 / Gen5`, `Gen1 / Gen2`, `Display Audio`), and clickable full-size car & head unit preview images.
- **Search by VIN & SW Version:** Match your car by 17-character VIN or by head unit software version (`swVerIdxs` patterns).
- **Release Notes:** View official regional release announcements directly in the UI.

---

## How the Data & Protocol Were Obtained

The official Hyundai/Kia/Genesis *Navigation Updater* desktop application is only distributed for Windows and macOS. To build a native Linux/cross-platform Python client:

1. **Official Client Inspection:** The official macOS `/Applications/Navigation Updater.app` bundle was inspected to identify the backend regional API hosts (`https://api.map-care.com` and `https://apieu.map-care.com`).
2. **Protocol Implementation (informed by [`chenxiaolong/nudl`](https://github.com/chenxiaolong/nudl)):**
   - **Authentication:** `POST /api/v3/car/list` and `GET /api/v3/car/download/{code}` require a `Basic` `Authorization` header containing the current `YYYYMMDDHHMMSS` timestamp encrypted with **AES-256-CBC (PKCS7)** and Base64-encoded.
   - **GeoIP & Regions:** `GET /api/v3/region/status/KR` detects the country code; EU/EEA and non-EEA European countries (e.g., `CH`, `GB`, `UA`) are mapped to `EU` (`apieu.map-care.com`).
   - **Session & Manifest:** `GET /api/v3/guid/{region}` returns a session GUID used to query `/car/list` (brand codes: `HM` = Hyundai, `KM` = Kia, `GN` = Genesis), and `/car/download/{downloadCode}` returns the CDN base URL, file list, sizes, split-zip naming pattern, and CRC32 checksums.
   - **Split-Zip Streaming & Verification:** Multi-part archives (`PK\x07\x08` `.z01`..`.zip` and legacy `001`.. schemes) are streamed through `JoinedSplitFile` directly into decompression (`Deflate` / `Store` / `ZIP64`) without duplicating files on disk — opening at most one part handle at a time (`O(1)` open file descriptors, so 1,000+ part images never hit OS `ulimit -n` / `EMFILE` limits) — verified against `CRC32`, and accompanied by the `.ver` manifest expected by the car head unit.

---

## Ways to Run

### Option 1: Pre-built Desktop App (No Python or Docker required)

Download the binary for your OS from the **[GitHub Releases](https://github.com/aaratushnyak/NavigationUpdater/releases)** page:

- **Linux (`x86_64`):** `NavigationUpdater-linux-x86_64` (`chmod +x NavigationUpdater-linux-x86_64 && ./NavigationUpdater-linux-x86_64`)
- **macOS (Apple Silicon):** `NavigationUpdater-macos-arm64.zip`
- **macOS (Intel):** `NavigationUpdater-macos-x86_64.zip`
- **Windows (`x86_64`):** `NavigationUpdater-windows-x86_64.zip` (extract and run `NavigationUpdater.exe`)

> **macOS Gatekeeper Note:** Because the macOS `.app` bundle is not signed with a paid Apple Developer ID, macOS may show a warning on first launch. To open it, either run `xattr -cr ~/Downloads/NavigationUpdater.app` in Terminal, or go to **System Settings → Privacy & Security** and click **Open Anyway**.

The desktop app saves updates to `~/Downloads/NavigationUpdater` by default:
- **macOS & Windows:** Opens a native OS WebView window (`pywebview` using WKWebView / Edge WebView2) and includes a **Choose Folder / USB** button to pick a USB drive directly.
- **Linux:** Zero Qt or GTK dependencies — launches the local server and opens the UI in a Chromium/Chrome/Brave/Edge `--app` window (or your default browser), and automatically exits 3 seconds after all browser tabs are closed (or on `Ctrl+C`).

---

### Option 2: Docker (Recommended for Linux / NAS / Home Server)

**Pre-built multi-arch image (`linux/amd64`, `linux/arm64`) from GHCR (no git clone required):**

```bash
docker run -d \
  --name navigation-updater-webui \
  -p 8080:8080 \
  -v ./downloads:/downloads \
  -e DOWNLOAD_CONCURRENCY=4 \
  --restart unless-stopped \
  ghcr.io/aaratushnyak/navigationupdater:latest
```

**Or build locally with Docker Compose:**

```bash
git clone git@github.com:aaratushnyak/NavigationUpdater.git
cd NavigationUpdater
docker compose up -d --build
```

Open **http://localhost:8080** in your browser.

To stop the container:

```bash
docker compose down
```

---

### Option 3: From Source — Desktop App

Requires Python 3.13+ (no Qt or GTK required on Linux):

```bash
git clone git@github.com:aaratushnyak/NavigationUpdater.git
cd NavigationUpdater
uv venv
uv pip install -e ".[desktop]"
.venv/bin/python -m backend.desktop
```

---

### Option 4: From Source — Web Server (`uvicorn`)

```bash
git clone git@github.com:aaratushnyak/NavigationUpdater.git
cd NavigationUpdater
uv venv
uv pip install -e .
DOWNLOAD_DIR=./downloads .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8080
```

Open **http://localhost:8080** in your browser.

---

## Preparing the USB Drive for Your Car

1. Format your USB flash drive as **exFAT** for Navigation updates (required for multi-GB firmware files), or **FAT32** for Display Audio (`No Nav • FAT32`) updates.

   There should be no partitions on the drive, i.e on Linux, for a drive that is available as /dev/sdX, run `mkfs -t exfat /dev/sdX` to format it.
2. Either:
   - Copy the **contents** of `./downloads/<brand>_<model>/` (including the `.ver` file) into the root of the USB drive, **or**
   - In Desktop mode, click **Choose Folder / USB** and select the USB drive directly (set **Subfolder** to `.`), **or**
   - In `docker-compose.yml`, mount your USB drive to `/downloads` (e.g. `/media/user/USB_DRIVE:/downloads`) and set **Subfolder** to `.`.

Regardless of method, ensure that **all files**, including any hidden ones such as `.lge.upgrade.xml` are copied to the flash drive,
or the drive will not be recognized by the car.

---

## Running Tests

```bash
uv pip install -e ".[dev]"
.venv/bin/python -m pytest -v
```

---

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Service health and `DOWNLOAD_DIR` status |
| `GET` | `/api/meta` | Supported brands, regions, and defaults |
| `GET` | `/api/models?brand=hyundai&region=AUTO` | List available Navigation models, years, generation, and preview URLs |
| `GET` | `/api/models/match?sw_ver=...` | Match Navigation and Display Audio models by head unit software version |
| `GET` | `/api/display-audio/models?brand=hyundai&region=AUTO` | List public Display Audio (No Nav) models and regional resources |
| `GET` | `/api/display-audio/resources?brand=hyundai&region=EU` | Get curated EU / regional Display Audio (`EUR.D2V`) service portals & community resources |
| `GET` | `/api/search/vin?vin=...&brand=hyundai&region=AUTO` | Search updates by 17-character VIN (`US`, `CA`, `EU`, `KR`, `AU`) |
| `GET` | `/api/notices?brand=hyundai&region=AUTO` | Fetch official release notes |
| `GET` | `/api/desktop/events` | Keep-alive SSE stream for browser-mode auto-exit |
| `GET` | `/api/downloads` | List active and completed download jobs |
| `POST` | `/api/downloads` | Start a new firmware download job |
| `DELETE` | `/api/downloads/{job_id}` | Cancel an active job or remove a finished job |
| `GET` | `/api/files` | List downloaded folders/files, sizes, and `USB Ready` (`.ver`) status |
| `DELETE` | `/api/files/{name}` | Delete a downloaded folder or file from `DOWNLOAD_DIR` |

---

## Project Structure

```text
NavigationUpdater/
├── .github/workflows/
│   └── build-desktop.yml  # Cross-platform PyInstaller builds & GitHub Releases
├── backend/
│   ├── config.py          # Environment & runtime configuration
│   ├── desktop.py         # Cross-platform launcher (native WebView on macOS/Win, browser on Linux)
│   ├── display_audio.py   # Display Audio (latInfo), VIN search & vehicle/head-unit metadata
│   ├── downloader.py      # Async Range downloader, JoinedSplitFile, CRC32 & .ver writer
│   ├── hmg_client.py      # Pure Python HMG map-care API client (AES-256-CBC auth)
│   ├── main.py            # FastAPI app, no-cache static middleware & Web UI serving
│   └── manager.py         # Background download job manager
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── tests/
│   ├── test_api.py
│   ├── test_display_audio.py
│   ├── test_downloader.py
│   └── test_hmg_client.py
├── Dockerfile
├── docker-compose.yml
└── pyproject.toml
```

---

## Disclaimer, Attribution & Distribution

- **Unofficial Tool:** This project is an independent, unofficial client and is **not affiliated with, endorsed by, or supported by Hyundai Motor Group, Hyundai, Kia, or Genesis**. All trademarks, firmware images, and map data remain the property of their respective owners.
- **Official Original Software & Protocol References:**
  - Official update portals & desktop software: [update.hyundai.com](https://update.hyundai.com/), [update.kia.com](https://update.kia.com/), [update.genesis.com](https://update.genesis.com/).
  - Protocol research & inspiration: [`chenxiaolong/nudl`](https://github.com/chenxiaolong/nudl).
  - Original repository of this client: [github.com/aaratushnyak/NavigationUpdater](https://github.com/aaratushnyak/NavigationUpdater).
- **No Warranty / Limitation of Liability:** This software is provided **"AS IS"**, without warranty of any kind, express or implied. **The author assumes no responsibility or liability** for any direct or indirect damages, data loss, bricked/malfunctioning vehicle infotainment units, or any other issues arising from the use of this software or the installation of firmware updates. You use this tool entirely at your own risk.
- **Copying & Distribution:** You may copy, fork, modify, and redistribute the source code and binaries of **NavigationUpdater** under the **MIT License**, **provided that you include a clear attribution/link to the original repository ([github.com/aaratushnyak/NavigationUpdater](https://github.com/aaratushnyak/NavigationUpdater))**, preserve the copyright/license notice, and keep this disclaimer intact. This repository does **not** host or redistribute any proprietary Hyundai, Kia, or Genesis firmware files — the client downloads official unmodified packages directly from HMG's public update servers for your own personal use.

---

## Support / Donate

If you find **NavigationUpdater** useful, you can support the author here:
- **Monobank Jar:** https://send.monobank.ua/jar/8UXC7GaKjq


