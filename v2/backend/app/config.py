"""Configuration for LU4 Black Companion v2 Backend (Python 3.9+ & 3.12+ compatible)."""

from dataclasses import dataclass, field
import os
import secrets
from typing import List


_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_HERE, ".."))
_V2_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, ".."))
_REPO_ROOT = os.path.abspath(os.path.join(_V2_DIR, ".."))
_DEFAULT_SQLITE_PATH = os.path.join(_V2_DIR, "data", "lu4_v2.db").replace("\\", "/")


def _split_csv(val: str) -> List[str]:
    return [x.strip() for x in str(val or "").split(",") if x.strip()]


@dataclass
class Settings:
    repo_root: str = _REPO_ROOT
    legacy_app_dir: str = os.path.join(_REPO_ROOT, "app")
    database_url: str = field(
        default_factory=lambda: os.environ.get("DATABASE_URL") or f"sqlite:///{_DEFAULT_SQLITE_PATH}"
    )
    redis_url: str = field(default_factory=lambda: os.environ.get("REDIS_URL") or "")
    centrifugo_api_url: str = field(default_factory=lambda: os.environ.get("CENTRIFUGO_API_URL") or "")
    centrifugo_api_key: str = field(default_factory=lambda: os.environ.get("CENTRIFUGO_API_KEY") or "")
    centrifugo_hmac_secret: str = field(
        default_factory=lambda: os.environ.get("CENTRIFUGO_TOKEN_HMAC_SECRET") or secrets.token_urlsafe(32)
    )
    app_secret_key: str = field(default_factory=lambda: os.environ.get("APP_SECRET_KEY") or secrets.token_urlsafe(32))
    allowed_origins: List[str] = field(
        default_factory=lambda: _split_csv(
            os.environ.get("ALLOWED_ORIGINS")
            or "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000,https://lu4.org"
        )
    )
    max_lots_per_item_side: int = 20
    signal_max_age_hours: int = 72
    default_server_name: str = "Lu4 - Grey"


settings = Settings()
