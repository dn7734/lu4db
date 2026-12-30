"""Phase 3 tests: native WinRT in-memory OCR, SQLite WAL outbox + v2 sync, HUD hook, and Tavern extension v1.6.0."""

import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(REPO_ROOT, "app")
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")

for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import app_settings  # noqa: E402
import lu4_hud_overlay  # noqa: E402
import v2_hud_client  # noqa: E402
import winrt_ocr_native  # noqa: E402

from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings as v2_settings  # noqa: E402
from app.db.models import ApiKey, Base, CatalogItem, MarketLot, User  # noqa: E402
from app.db.session import configure_database  # noqa: E402
from app.main import app as v2_fastapi_app  # noqa: E402


class TestNativeWinrtOcr(unittest.TestCase):
    def test_in_memory_ocr_writes_zero_bmps(self) -> None:
        self.assertTrue(winrt_ocr_native.is_native_winrt_available())
        self.assertIn(winrt_ocr_native.backend_name(), ("winrt", "winsdk"))

        img = Image.new("RGB", (520, 120), (15, 18, 25))
        ImageDraw.Draw(img).text((24, 42), "Varnish 1,250 Adena", fill=(255, 255, 255))
        up = img.resize((img.width * 2, img.height * 2))

        with patch.object(lu4_hud_overlay, "_save_ocr_bmp_safe") as mock_save:
            lines, boxes, err, code = winrt_ocr_native.run_in_memory_ocr(up, with_boxes=True)
            mock_save.assert_not_called()

        self.assertEqual(code, 0, msg=f"OCR failed: {err}")
        joined = " ".join(lines).lower()
        self.assertIn("varnish", joined)
        self.assertTrue(len(boxes) >= 2)
        for bx in boxes:
            for key in ("x", "y", "w", "h", "text"):
                self.assertIn(key, bx)

    def test_cleanup_legacy_ocr_bmps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("last_capture.bmp", "last_broker_alt1.bmp", "keep_me.txt"):
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(b"123")
            removed = winrt_ocr_native.cleanup_legacy_ocr_bmps(tmp)
            self.assertEqual(removed, 2)
            self.assertFalse(os.path.exists(os.path.join(tmp, "last_capture.bmp")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "keep_me.txt")))

    def test_hud_ocr_pil_image_preserves_mocks_and_uses_ram_when_unmocked(self) -> None:
        hud = lu4_hud_overlay.LU4HudOverlay.__new__(lu4_hud_overlay.LU4HudOverlay)
        hud._ocr_frames_done = 0
        hud._force_legacy_ocr = False
        img = Image.new("RGB", (320, 80), (12, 14, 20))
        ImageDraw.Draw(img).text((20, 24), "Coal 450 Adena", fill=(255, 255, 255))

        with patch.object(lu4_hud_overlay, "_save_ocr_bmp_safe") as mock_bmp:
            lines, boxes, _err, code = hud._ocr_pil_image(img, with_boxes=False)
            mock_bmp.assert_not_called()
        self.assertEqual(code, 0)
        self.assertGreaterEqual(hud._ocr_frames_done, 1)

        with tempfile.TemporaryDirectory() as tmp:
            hud._run_persistent_ocr = MagicMock(return_value=(["Mocked Line"], "", 0))
            fallback_path = os.path.join(tmp, "mock_cap.bmp")
            m_lines, m_boxes, m_err, m_code = hud._ocr_pil_image(
                img, with_boxes=False, fallback_path=fallback_path
            )
            self.assertEqual(m_code, 0)
            self.assertEqual(m_err, "")
            self.assertEqual(m_lines, ["Mocked Line"])
            self.assertEqual(m_boxes, [])
            hud._run_persistent_ocr.assert_called_once()


class TestAppSettingsV2(unittest.TestCase):
    def test_v2_settings_normalization_and_url_safety(self) -> None:
        s_bad = app_settings.normalize_settings({
            "v2_sync_enabled": True,
            "v2_api_url": "javascript:alert(1)",
            "v2_api_key": "  lu4_hud_secret123  ",
        })
        self.assertTrue(s_bad["v2_sync_enabled"])
        self.assertEqual(s_bad["v2_api_url"], "http://127.0.0.1:8000")
        self.assertEqual(s_bad["v2_api_key"], "lu4_hud_secret123")

        s_file = app_settings.normalize_settings({"v2_api_url": "file:///C:/Windows/win.ini"})
        self.assertEqual(s_file["v2_api_url"], "http://127.0.0.1:8000")

        s_https = app_settings.normalize_settings({"v2_api_url": "https://lu4.example.org/api/"})
        self.assertEqual(s_https["v2_api_url"], "https://lu4.example.org/api")


class TestHudV2OutboxAndSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = v2_settings.database_url
        db_file = os.path.join(self._tmp.name, "test_phase3_v2.db").replace("\\", "/")
        self._engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            user = User(username="hud_tester", display_name="HUD Tester", role="trusted_scanner", trust_score=1.0)
            db.add(user)
            db.flush()
            self.api_key = generate_api_key("lu4_hud")
            db.add(
                ApiKey(
                    user_id=user.id,
                    name="phase3-hud",
                    key_prefix=self.api_key[:12],
                    key_hash=hash_api_key(self.api_key),
                    scopes=["market:ingest", "tavern:ingest"],
                )
            )
            db.add(
                CatalogItem(
                    external_l2_id=1865,
                    name="Varnish",
                    name_norm="varnish",
                    base_item_norm="varnish",
                    category="Crafting",
                    is_equipment=False,
                    grade="NG",
                    npc_price=200,
                    lu4db_price=1500,
                )
            )
            db.commit()

        self.client = TestClient(v2_fastapi_app)

    def tearDown(self) -> None:
        from app.db import session as sess_mod

        try:
            self.client.close()
        except Exception:
            pass
        for eng_obj in (self._engine, sess_mod.engine):
            try:
                eng_obj.dispose()
            except Exception:
                pass
        configure_database(self._orig_db_url)
        self._tmp.cleanup()

    def test_outbox_persistence_retry_and_payload_validation(self) -> None:
        self.assertIsNone(v2_hud_client.build_market_event_payload({"item": "", "price": 100}))
        self.assertIsNone(v2_hud_client.build_market_event_payload({"item": "Varnish", "price": 0}))

        payload = v2_hud_client.build_market_event_payload({
            "event_id": "evt_test_001",
            "item": "Varnish",
            "type": "Buy",
            "price": 1200,
            "qty": 50,
            "seller": "GludioBuyer",
            "city": "Глудіо",
        })
        self.assertIsNotNone(payload)
        outbox_path = os.path.join(self._tmp.name, "hud_outbox.db")

        ob1 = v2_hud_client.HudV2Outbox(outbox_path)
        self.assertEqual(ob1.enqueue(payload), 1)
        self.assertEqual(ob1.enqueue(payload), 0)  # event_id deduplicated
        self.assertEqual(ob1.pending_count(), 1)
        ob1.close()

        # Reopen after simulated crash: event persists
        ob2 = v2_hud_client.HudV2Outbox(outbox_path)
        self.assertEqual(ob2.pending_count(), 1)
        ob2.mark_retry(["evt_test_001"], "Connection refused", now=1000.0, base_backoff=2.0, max_backoff=60.0)
        self.assertEqual(ob2.fetch_due_batch(now=1001.0), [])
        due = ob2.fetch_due_batch(now=1003.0)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["attempts"], 1)
        ob2.ack(["evt_test_001"])
        self.assertEqual(ob2.pending_count(), 0)
        ob2.close()

    def test_sync_client_end_to_end_with_fastapi_and_idempotency(self) -> None:
        outbox_path = os.path.join(self._tmp.name, "sync_outbox.db")
        sync_client = v2_hud_client.HudV2SyncClient(
            outbox_path=outbox_path,
            enabled=True,
            api_url="http://127.0.0.1:8000",
            api_key=self.api_key,
            device_id="hud-test-rig",
            http_client=self.client,
        )
        try:
            lot_ev = {
                "event_id": "hud_e2e_varnish_1",
                "item": "Varnish",
                "type": "Buy",
                "price": 1350,
                "qty": 100,
                "seller": "E2ESeller",
                "city": "Глудіо",
                "observed_ts": 1765000000,
            }
            self.assertEqual(sync_client.enqueue_entry(lot_ev), 1)
            res = sync_client.flush_once()
            self.assertTrue(res["ok"], msg=res)
            self.assertEqual(res["accepted"], 1)
            self.assertEqual(res["duplicates"], 0)
            self.assertEqual(sync_client.outbox.pending_count(), 0)

            # Re-enqueue exact same event_id -> FastAPI idempotency marks duplicate, 1 row in DB
            lot_dup = dict(lot_ev)
            sync_client.outbox.enqueue(v2_hud_client.build_market_event_payload(lot_dup))
            res2 = sync_client.flush_once()
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["accepted"], 0)
            self.assertEqual(res2["duplicates"], 1)

            from app.db import session as sess_mod

            with sess_mod.SessionLocal() as db:
                rows = db.query(MarketLot).filter(MarketLot.seller == "E2ESeller").all()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].price, 1350)
        finally:
            sync_client.stop(flush_timeout=0.0)


class TestTavernExtensionV160(unittest.TestCase):
    def test_manifest_background_and_content_v160(self) -> None:
        ext_dir = os.path.join(REPO_ROOT, "tavern_extension")
        with open(os.path.join(ext_dir, "manifest.json"), "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        ver = str(manifest.get("version") or "")
        self.assertRegex(ver, r"^1\.(6|7|8|9)\.\d+$")
        self.assertTrue(
            re.match(rf"^{re.escape(ver)} \(\d{{4}}-\d{{2}}-\d{{2}}\)$", str(manifest.get("version_name", ""))),
            msg=manifest.get("version_name"),
        )
        hosts = manifest.get("host_permissions", [])
        self.assertIn("http://127.0.0.1:8000/*", hosts)
        self.assertIn("http://localhost:8000/*", hosts)

        with open(os.path.join(ext_dir, "background.js"), "r", encoding="utf-8") as fh:
            bg = fh.read()
        self.assertIn("sender.id !== chrome.runtime.id", bg)
        for msg_type in ("LU4_CLAIM_TAVERN", "LU4_GET_V2_CONFIG", "LU4_SET_V2_CONFIG"):
            self.assertIn(msg_type, bg)
        self.assertIn("/api/v2/tavern/claim", bg)
        self.assertIn("/api/v2/tavern/sync", bg)

        with open(os.path.join(ext_dir, "content.js"), "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("escapeHtml(getActiveServerName())", cs)
        self.assertIn("LU4_CLAIM_TAVERN", cs)
        self.assertIn("lu4-btn-v2", cs)
