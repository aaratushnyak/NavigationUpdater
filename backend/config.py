"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass
class Settings:
    """Runtime settings for the NavigationUpdater Web UI and Desktop app."""

    download_dir: Path = Path(os.environ.get("DOWNLOAD_DIR", "/downloads")).resolve()
    host: str = os.environ.get("HOST", "0.0.0.0")
    port: int = int(os.environ.get("PORT", "8080"))
    default_concurrency: int = int(os.environ.get("DOWNLOAD_CONCURRENCY", "4"))
    request_timeout_seconds: float = float(os.environ.get("REQUEST_TIMEOUT_SECONDS", "60.0"))


settings = Settings()
