"""Cross-platform Desktop entrypoint using pywebview + embedded FastAPI server."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import threading
import time
import webbrowser

# Default to ~/Downloads/NavigationUpdater when running outside Docker.
os.environ.setdefault("DOWNLOAD_DIR", str(Path.home() / "Downloads" / "NavigationUpdater"))

import uvicorn
import webview

from backend.config import settings
from backend.main import app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DesktopApi:
    """JS-accessible bridge for native OS dialogs."""

    def __init__(self) -> None:
        self._window: webview.Window | None = None

    def attach(self, window: webview.Window) -> None:
        self._window = window

    def choose_download_dir(self) -> str | None:
        if self._window is None:
            return None
        selected = self._window.create_file_dialog(
            webview.FOLDER_DIALOG,
            directory=str(settings.download_dir),
        )
        if not selected:
            return None
        chosen = Path(selected[0]).resolve()
        chosen.mkdir(parents=True, exist_ok=True)
        settings.download_dir = chosen
        return str(chosen)


def _restore_ld_library_path() -> None:
    """Restore original LD_LIBRARY_PATH so external browsers/xdg-open work under PyInstaller."""
    if "LD_LIBRARY_PATH_ORIG" in os.environ:
        os.environ["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH_ORIG"]
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def main() -> None:
    settings.download_dir.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)

    url = f"http://127.0.0.1:{port}"
    api = DesktopApi()
    window = webview.create_window(
        "NavigationUpdater",
        url,
        width=1440,
        height=920,
        min_size=(1100, 760),
        js_api=api,
    )
    api.attach(window)
    fallback_browser = False
    try:
        webview.start()
    except Exception as exc:
        fallback_browser = True
        print(f"Native WebView unavailable ({exc}); opening browser at {url}")
        _restore_ld_library_path()
        webbrowser.open(url)
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True
        thread.join(timeout=2.0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
