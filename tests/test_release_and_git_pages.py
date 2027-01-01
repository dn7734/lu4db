"""Unit tests for v2.0.0 Git release, GitHub Pages workflow, and remote API CORS."""

import os
from pathlib import Path
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(ROOT, "app")
V2_BACKEND = os.path.join(ROOT, "v2", "backend")
for _p in (APP_DIR, V2_BACKEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app as v2_app  # noqa: E402


class TestReleaseAndGitPages(unittest.TestCase):
    def test_deploy_pages_workflow_configured(self) -> None:
        wf = Path(ROOT) / ".github" / "workflows" / "deploy-pages.yml"
        self.assertTrue(wf.is_file())
        text = wf.read_text(encoding="utf-8")
        self.assertIn('branches: ["main"]', text)
        self.assertIn('VITE_BASE_PATH: "./"', text)
        self.assertIn("actions/deploy-pages@v4", text)
        self.assertIn("export_static_snapshot.py", text)
        self.assertIn("v2/frontend/dist", text)

    def test_security_hashing_secrets_and_response_headers(self) -> None:
        hud_cli = (Path(ROOT) / "app/v2_hud_client.py").read_text(encoding="utf-8")
        self.assertNotIn("hashlib.sha1", hud_cli)
        self.assertIn("hashlib.sha256", hud_cli)

        cfg_py = (Path(ROOT) / "v2/backend/app/config.py").read_text(encoding="utf-8")
        self.assertNotIn("dev_secret_change_me", cfg_py)
        self.assertNotIn("dev_hmac_secret_change_me", cfg_py)
        self.assertIn("secrets.token_urlsafe(32)", cfg_py)

        auth_py = (Path(ROOT) / "v2/backend/app/auth.py").read_text(encoding="utf-8")
        self.assertIn("hashlib.sha256", auth_py)
        self.assertIn("hmac.compare_digest", auth_py)

        client = TestClient(v2_app)
        r = client.get("/api/v2/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r.headers.get("referrer-policy"), "strict-origin-when-cross-origin")

    def test_gitignore_excludes_runtime_noise_and_keeps_seed_db(self) -> None:
        gi = (Path(ROOT) / ".gitignore").read_text(encoding="utf-8")
        for line in (
            "node_modules/",
            "v2/frontend/node_modules/",
            "v2/data/server.log",
            "v2/data/lu4_v2.db-wal",
            "app/lu4_db.json",
            "Покупка персонажа.html",
        ):
            self.assertIn(line, gi)
        self.assertNotIn("v2/data/lu4_v2.db\n", gi)

    def test_cors_allows_github_pages_and_free_cloud_origins(self) -> None:
        client = TestClient(v2_app)
        for origin in ("https://myclan.github.io", "https://lu4-grey.hf.space", "https://lu4-grey.onrender.com"):
            r = client.options(
                "/api/v2/raidbosses",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            self.assertEqual(r.status_code, 200, origin)
            self.assertEqual(r.headers.get("access-control-allow-origin"), origin)

    def test_frontend_remote_api_helpers_and_pure_ukrainian(self) -> None:
        client_ts = (Path(ROOT) / "v2/frontend/src/api/client.ts").read_text(encoding="utf-8")
        for sym in ("getApiBaseUrl", "saveApiBaseUrl", "resolveApiUrl", "resolveAssetUrl"):
            self.assertIn(f"export function {sym}", client_ts)

        vite_cfg = (Path(ROOT) / "v2/frontend/vite.config.ts").read_text(encoding="utf-8")
        self.assertIn("VITE_BASE_PATH", vite_cfg)

        stream_ts = (Path(ROOT) / "v2/frontend/src/hooks/useRealtimeStream.ts").read_text(encoding="utf-8")
        self.assertIn("resolveApiUrl(", stream_ts)

        settings_tsx = (Path(ROOT) / "v2/frontend/src/tabs/SettingsTab.tsx").read_text(encoding="utf-8")
        self.assertIn("Онлайн-сервер API", settings_tsx)
        self.assertIn("Посилання для команди", settings_tsx)

        bad_chars = set("ыэъёЫЭЪЁ")
        self.assertFalse(any(ch in settings_tsx for ch in bad_chars))


if __name__ == "__main__":
    unittest.main()
