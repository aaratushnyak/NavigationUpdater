"""Cross-platform Desktop entrypoint with embedded FastAPI server."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any
import webbrowser

# Default to ~/Downloads/NavigationUpdater when running outside Docker.
os.environ.setdefault("DOWNLOAD_DIR", str(Path.home() / "Downloads" / "NavigationUpdater"))

# PyInstaller --windowed on Windows sets sys.stdout/sys.stderr to None,
# which crashes uvicorn's logging formatter (sys.stdout.isatty()).
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import uvicorn

from backend.config import settings
from backend.main import app, set_browser_exit_handler


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DesktopApi:
    """JS-accessible bridge for native OS dialogs."""

    def __init__(self, folder_dialog_type: Any) -> None:
        self._folder_dialog_type = folder_dialog_type
        self._window: Any = None

    def attach(self, window: Any) -> None:
        self._window = window

    def choose_download_dir(self) -> str | None:
        if self._window is None:
            return None
        selected = self._window.create_file_dialog(
            self._folder_dialog_type,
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


def _open_linux_browser(url: str) -> None:
    """Open the UI in a Chromium app window if available, otherwise default browser."""
    _restore_ld_library_path()
    for browser_bin in (
        "google-chrome",
        "chromium",
        "chromium-browser",
        "brave-browser",
        "microsoft-edge",
    ):
        exe = shutil.which(browser_bin)
        if exe:
            try:
                subprocess.Popen(
                    [exe, f"--app={url}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            except OSError:
                continue
    webbrowser.open(url)


def _wait_for_server_exit(thread: threading.Thread) -> None:
    try:
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        pass


def main() -> None:
    settings.download_dir.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
        use_colors=False,
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)

    url = f"http://127.0.0.1:{port}"
    try:
        if sys.platform.startswith("linux"):
            set_browser_exit_handler(lambda: setattr(server, "should_exit", True))
            print(f"NavigationUpdater running at {url} (Press Ctrl+C or close browser to quit)")
            _open_linux_browser(url)
            _wait_for_server_exit(thread)
        else:
            import webview

            api = DesktopApi(webview.FOLDER_DIALOG)
            window = webview.create_window(
                "NavigationUpdater",
                url,
                width=1440,
                height=920,
                min_size=(1100, 760),
                js_api=api,
            )
            api.attach(window)
            try:
                webview.start()
            except Exception as exc:
                set_browser_exit_handler(lambda: setattr(server, "should_exit", True))
                print(f"Native WebView unavailable ({exc}); opening browser at {url}")
                _restore_ld_library_path()
                webbrowser.open(url)
                _wait_for_server_exit(thread)
    finally:
        server.should_exit = True
        thread.join(timeout=2.0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
