"""Compatibility bridge reusing proven v1 business modules without modifying v1 runtime files."""

import os
import sys

from app.config import settings


def ensure_legacy_app_on_path() -> str:
    app_dir = settings.legacy_app_dir
    if os.path.isdir(app_dir) and app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    return app_dir


ensure_legacy_app_on_path()
