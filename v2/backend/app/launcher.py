"""Windowless-safe launcher helpers for LU4 Black Companion v2 server."""

from datetime import datetime, timezone
import http.client
import os
import sys
import threading
import time
import traceback
from typing import Optional, TextIO
from urllib.parse import urlparse
import webbrowser


_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_HERE, ".."))
_V2_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, ".."))
_REPO_ROOT = os.path.abspath(os.path.join(_V2_DIR, ".."))
_LEGACY_APP_DIR = os.path.join(_REPO_ROOT, "app")


def default_log_path() -> str:
    """Return the default persistent log file path for windowless local runs."""
    return os.path.join(_V2_DIR, "data", "server.log")


def ensure_windowless_stdio(log_path: str) -> Optional[TextIO]:
    """Attach a UTF-8 append log file to sys.stdout/sys.stderr when either is None.

    Under Windows pyw.exe/pythonw.exe, sys.stdout and sys.stderr are None, which
    causes uvicorn's DefaultFormatter to crash on sys.stderr.isatty().
    """
    if sys.stdout is not None and sys.stderr is not None:
        return None
    parent = os.path.dirname(os.path.abspath(log_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    stream = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    return stream


def _ensure_paths_and_cwd() -> None:
    for path in (_LEGACY_APP_DIR, _BACKEND_DIR):
        if path not in sys.path:
            sys.path.insert(0, path)
    os.chdir(_BACKEND_DIR)


def schedule_browser_open(
    url: str,
    health_url: str,
    timeout_sec: float = 12.0,
) -> threading.Thread:
    """Poll health_url in a background daemon thread and open url once HTTP 200 is returned."""
    parsed = urlparse(health_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/api/v2/health"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    def _wait_and_open() -> None:
        deadline = time.monotonic() + max(0.5, float(timeout_sec))
        while time.monotonic() < deadline:
            conn = None
            try:
                conn_cls = (
                    http.client.HTTPSConnection
                    if parsed.scheme == "https"
                    else http.client.HTTPConnection
                )
                conn = conn_cls(host, port, timeout=1.5)
                conn.request("GET", path)
                resp = conn.getresponse()
                resp.read()
                if resp.status == 200:
                    webbrowser.open(url)
                    return
            except Exception:
                pass
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
            time.sleep(0.25)

    thread = threading.Thread(target=_wait_and_open, name="lu4-browser-open", daemon=True)
    thread.start()
    return thread


def run_local_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    log_path: Optional[str] = None,
    open_browser: bool = False,
) -> None:
    """Start the FastAPI v2 server safely in both console and windowless modes."""
    _ensure_paths_and_cwd()
    target_log = log_path or default_log_path()
    ensure_windowless_stdio(target_log)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    try:
        sys.stderr.write(f"[LU4] ({stamp}) Starting server on http://{host}:{port}\n")
        sys.stderr.flush()
    except Exception:
        pass
    if open_browser:
        browser_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        schedule_browser_open(
            f"http://{browser_host}:{port}/",
            f"http://{browser_host}:{port}/api/v2/health",
        )
    try:
        import uvicorn

        uvicorn.run(
            "app.main:app",
            host=host,
            port=port,
            log_level="info",
            use_colors=False,
        )
    except Exception:
        traceback.print_exc()
        try:
            sys.stderr.flush()
        except Exception:
            pass
        raise
