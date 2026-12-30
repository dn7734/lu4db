"""Windowless entrypoint for launching LU4 Black Companion v2 via pyw.exe."""

import os
import sys


_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
_LEGACY_APP_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, "..", "..", "app"))

for _path in (_LEGACY_APP_DIR, _BACKEND_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.launcher import run_local_server  # noqa: E402


if __name__ == "__main__":
    _host = os.environ.get("LU4_HOST", "0.0.0.0")
    _port = int(os.environ.get("LU4_PORT", "8000"))
    _open_browser = "--open" in sys.argv[1:] or os.environ.get("LU4_OPEN_BROWSER") == "1"
    run_local_server(host=_host, port=_port, open_browser=_open_browser)
