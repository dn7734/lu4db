"""Unit tests for windowless server launcher and free-hosting deploy configs."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND_DIR = os.path.join(REPO_ROOT, "v2", "backend")
APP_DIR = os.path.join(REPO_ROOT, "app")
for _p in (APP_DIR, BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class TestLauncherAndDeployConfig(unittest.TestCase):
    def test_ensure_windowless_stdio_allows_uvicorn_logging(self) -> None:
        from app.launcher import ensure_windowless_stdio
        import uvicorn

        orig_stdout = sys.stdout
        orig_stderr = sys.stderr
        opened = None
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, "nested", "server.log")
            try:
                sys.stdout = None
                sys.stderr = None
                opened = ensure_windowless_stdio(log_path)
                self.assertIsNotNone(opened)
                self.assertIs(sys.stdout, opened)
                self.assertIs(sys.stderr, opened)

                cfg = uvicorn.Config(
                    "app.main:app",
                    host="127.0.0.1",
                    port=8099,
                    use_colors=False,
                )
                cfg.configure_logging()
                sys.stderr.write("[TEST] windowless uvicorn logging ok\n")
                sys.stderr.flush()
            finally:
                sys.stdout = orig_stdout
                sys.stderr = orig_stderr
                if opened is not None:
                    opened.close()

            self.assertTrue(os.path.isfile(log_path))
            with open(log_path, "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("[TEST] windowless uvicorn logging ok", content)

    def test_start_lu4_bat_uses_windowless_entrypoint_detached(self) -> None:
        bat_path = os.path.join(REPO_ROOT, "START_LU4.bat")
        with open(bat_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("run_server.pyw", text)
        self.assertIn("--open", text)
        self.assertNotIn("-m uvicorn", text)
        self.assertNotIn("/B %PY_GUI%", text)
        self.assertIn('start "" %PY_GUI%', text)

    def test_schedule_browser_open_waits_for_health_200(self) -> None:
        from app.launcher import schedule_browser_open

        ok_resp = MagicMock(status=200)
        ok_resp.read.return_value = b'{"ok":true}'
        ok_conn = MagicMock()
        ok_conn.getresponse.return_value = ok_resp

        with patch("app.launcher.http.client.HTTPConnection", return_value=ok_conn), patch(
            "app.launcher.webbrowser.open"
        ) as mock_open:
            th = schedule_browser_open(
                "http://127.0.0.1:8000/",
                "http://127.0.0.1:8000/api/v2/health",
                timeout_sec=1.0,
            )
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive())
            mock_open.assert_called_once_with("http://127.0.0.1:8000/")

    def test_schedule_browser_open_skips_when_unhealthy(self) -> None:
        from app.launcher import schedule_browser_open

        bad_conn = MagicMock()
        bad_conn.request.side_effect = OSError("refused")

        with patch("app.launcher.http.client.HTTPConnection", return_value=bad_conn), patch(
            "app.launcher.webbrowser.open"
        ) as mock_open:
            th = schedule_browser_open(
                "http://127.0.0.1:8000/",
                "http://127.0.0.1:8000/api/v2/health",
                timeout_sec=0.5,
            )
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive())
            mock_open.assert_not_called()

    def test_start_v2_local_bat_uses_run_server_pyw(self) -> None:
        bat_path = os.path.join(REPO_ROOT, "START_V2_LOCAL.bat")
        with open(bat_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("run_server.pyw", text)

    def test_dockerfiles_safe_for_hf_spaces_and_sqlite(self) -> None:
        for rel in ("Dockerfile", os.path.join("v2", "backend", "Dockerfile")):
            path = os.path.join(REPO_ROOT, rel)
            self.assertTrue(os.path.isfile(path), f"Missing {rel}")
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("alembic upgrade head", text, rel)
            self.assertIn("useradd -m -u 1000 user", text, rel)
            self.assertIn("chown -R user:user /workspace/v2/data", text, rel)
            self.assertIn("USER user", text, rel)
            self.assertIn("PORT=7860", text, rel)
            self.assertIn("EXPOSE 7860", text, rel)
            self.assertIn("v2/data/lu4_v2.db", text, rel)
            self.assertIn("v2/data/knowledge", text, rel)
            self.assertIn("v2/data/maps", text, rel)
            self.assertIn("${PORT:-7860}", text, rel)

    def test_dockerignore_excludes_wal_and_node_modules(self) -> None:
        path = os.path.join(REPO_ROOT, ".dockerignore")
        with open(path, "r", encoding="utf-8") as fh:
            lines = {ln.strip() for ln in fh if ln.strip()}
        for required in (
            "node_modules",
            "v2/frontend/node_modules",
            "v2/data/lu4_v2.db-wal",
            "v2/data/lu4_v2.db-shm",
            "tests",
            "tavern_extension",
        ):
            self.assertIn(required, lines)

    def test_render_yaml_free_tier_and_healthcheck(self) -> None:
        path = os.path.join(REPO_ROOT, "render.yaml")
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("plan: free", text)
        self.assertIn("runtime: docker", text)
        self.assertIn("dockerfilePath: ./Dockerfile", text)
        self.assertIn("healthCheckPath: /api/v2/health", text)

    def test_extension_manifest_bumped_with_cloud_hosts(self) -> None:
        path = os.path.join(REPO_ROOT, "tavern_extension", "manifest.json")
        with open(path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertEqual(manifest.get("version"), "1.9.5")
        self.assertEqual(manifest.get("version_name"), "1.9.5 (2026-12-30)")
        hosts = manifest.get("host_permissions", [])
        self.assertIn("https://*.hf.space/*", hosts)
        self.assertIn("https://*.onrender.com/*", hosts)
        self.assertIn("https://*.run.app/*", hosts)


if __name__ == "__main__":
    unittest.main()
