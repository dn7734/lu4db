"""Unit & integration tests for broken/404 Tavern links and automatic sold tracking (extension + v1 + v2)."""

import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(REPO_ROOT, "app")
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")
for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import server  # noqa: E402
from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.models import ApiKey, Base, TavernLot, User  # noqa: E402
from app.db.session import configure_database  # noqa: E402
from app.main import app  # noqa: E402
from app.services.tavern_service import clear_in_memory_claims  # noqa: E402


class TestTavernExtensionVersionAnd404Hooks(unittest.TestCase):
    def test_extension_version_bumped_and_404_guards_present(self) -> None:
        ext_dir = os.path.join(REPO_ROOT, "tavern_extension")
        with open(os.path.join(ext_dir, "manifest.json"), "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertEqual(manifest.get("version"), "1.9.5")
        self.assertEqual(manifest.get("version_name"), "1.9.5 (2026-12-30)")

        with open(os.path.join(ext_dir, "content.js"), "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("function isPurchasePageNotFound", cs)
        self.assertIn("function isUnfilteredTavernListUrl", cs)
        self.assertIn("invResp.status === 404", cs)
        self.assertIn("soldIds", cs)

        with open(os.path.join(ext_dir, "background.js"), "r", encoding="utf-8") as fh:
            bg = fh.read()
        self.assertIn("sold_ids", bg)
        self.assertIn("is_unfiltered_list", bg)


class TestV2Tavern404AndSoldSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = settings.database_url
        db_file = os.path.join(self._tmp.name, "test_tavern_404.db").replace("\\", "/")
        self._engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)
        clear_in_memory_claims()

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            u = User(username="t_scanner", display_name="Tavern Scanner", role="member", trust_score=0.9)
            db.add(u)
            db.flush()
            self.api_key = generate_api_key("lu4_ext")
            db.add(
                ApiKey(
                    user_id=u.id,
                    name="t-ext",
                    key_prefix=self.api_key[:12],
                    key_hash=hash_api_key(self.api_key),
                    scopes=["tavern:ingest"],
                )
            )
            db.add_all([
                TavernLot(shop_id=850010, title="Elven Knight (Lv. 45)", main_class="Elven Knight", lvl=45, mc_price=500, purchase_url="https://lu4.org/panel/market/purchase-character/850010", status="active"),
                TavernLot(shop_id=850008, title="Bounty Hunter (Lv. 52)", main_class="Bounty Hunter", lvl=52, mc_price=900, purchase_url="https://lu4.org/panel/market/purchase-character/850008", status="active"),
                TavernLot(shop_id=850005, title="Bishop (Lv. 60)", main_class="Bishop", lvl=60, mc_price=1200, purchase_url="https://lu4.org/panel/market/purchase-character/850005", status="active"),
                TavernLot(shop_id=850001, title="Warsmith (Lv. 55)", main_class="Warsmith", lvl=55, mc_price=700, purchase_url="https://lu4.org/panel/market/purchase-character/850001", status="active"),
                TavernLot(shop_id=849436, title="Deleted Char (Lv. 50)", main_class="Hawkeye", lvl=50, mc_price=600, purchase_url="https://lu4.org/panel/market/purchase-character/849436", status="active"),
            ])
            db.commit()

        self.client = TestClient(app)

    def tearDown(self) -> None:
        from app.db import session as sess_mod

        clear_in_memory_claims()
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

    def test_v2_sync_marks_explicit_sold_and_unfiltered_disappeared_only(self) -> None:
        headers = {"Authorization": f"Bearer {self.api_key}"}

        # 1. Filtered list view MUST NOT auto-mark 850008 as sold when absent from visible_ids
        r_filt = self.client.post(
            "/api/v2/tavern/sync",
            headers=headers,
            json={
                "lots": [],
                "visible_ids": [850010, 850005, 850004, 850003, 850001],
                "is_default_page1": False,
                "is_unfiltered_list": False,
            },
        )
        self.assertEqual(r_filt.status_code, 200)
        self.assertEqual(r_filt.json()["sold"], 0)

        # 2. Unfiltered page 2+ window (850001..850010): missing 850008 inside window -> marked sold!
        #    AND explicit sold_ids=[849436] -> marked sold!
        r_unfilt = self.client.post(
            "/api/v2/tavern/sync",
            headers=headers,
            json={
                "lots": [],
                "visible_ids": [850010, 850009, 850005, 850002, 850001],
                "sold_ids": [849436],
                "is_default_page1": False,
                "is_unfiltered_list": True,
            },
        )
        self.assertEqual(r_unfilt.status_code, 200)
        self.assertEqual(r_unfilt.json()["sold"], 2)

        active = self.client.get("/api/v2/tavern/lots?status=active").json()["items"]
        active_ids = {it["shopId"] for it in active}
        self.assertNotIn(850008, active_ids)
        self.assertNotIn(849436, active_ids)
        self.assertIn(850010, active_ids)
        self.assertIn(850001, active_ids)

    def test_v2_mark_sold_endpoint_hides_404_lot_from_active(self) -> None:
        r_mark = self.client.post("/api/v2/tavern/lots/850005/mark-sold")
        self.assertEqual(r_mark.status_code, 200)
        self.assertEqual(r_mark.json()["status"], "sold")

        active = self.client.get("/api/v2/tavern/lots?status=active").json()["items"]
        self.assertNotIn(850005, {it["shopId"] for it in active})

        r_missing = self.client.post("/api/v2/tavern/lots/99999999/mark-sold")
        self.assertEqual(r_missing.status_code, 404)


class TestV1Tavern404SyncAndProtection(unittest.TestCase):
    def test_v1_sync_marks_sold_ids_and_ignores_empty_404_resurrection(self) -> None:
        mem_db = {
            "catalogItems": [],
            "marketData": [],
            "npcShopPrices": {},
            "tavernLots": [
                {"shopId": 849436, "title": "Old Char", "mcPrice": 600, "lvl": 50, "status": "sold", "inventoryItems": []},
                {"shopId": 850010, "title": "Char A", "mcPrice": 500, "lvl": 50, "status": "active", "inventoryItems": []},
                {"shopId": 850008, "title": "Char Gone", "mcPrice": 700, "lvl": 55, "status": "active", "inventoryItems": []},
                {"shopId": 850001, "title": "Char B", "mcPrice": 800, "lvl": 60, "status": "active", "inventoryItems": []},
            ],
            "settings": {},
            "researchTasks": [],
        }

        def fake_read():
            return mem_db

        def fake_write(d):
            mem_db.update(d)

        with patch.object(server, "read_db", side_effect=fake_read), patch.object(server, "write_db", side_effect=fake_write):
            res = server._sync_tavern_lots_into_db(
                incoming_lots=[{"shopId": 849436, "mcPrice": 0, "inventoryItems": [], "skills": []}],
                visible_ids=[850010, 850009, 850005, 850002, 850001],
                sold_ids=[849436],
                is_default_p1=False,
                is_unfiltered_list=True,
            )

        by_id = {x["shopId"]: x for x in mem_db["tavernLots"]}
        self.assertEqual(by_id[849436]["status"], "sold")
        self.assertEqual(by_id[850008]["status"], "sold")
        self.assertEqual(by_id[850010]["status"], "active")
        self.assertGreaterEqual(res["soldCount"], 1)

    def test_v1_sync_never_truncates_active_lots_at_350(self) -> None:
        # Simulate 500 active + 100 sold lots (total 600 > old 350 cap!)
        lots_seed = [
            {"shopId": 900000 + i, "title": f"Active {i}", "mcPrice": 500, "lvl": 50, "status": "active", "inventoryItems": []}
            for i in range(500)
        ] + [
            {"shopId": 800000 + i, "title": f"Sold {i}", "mcPrice": 500, "lvl": 50, "status": "sold", "inventoryItems": []}
            for i in range(100)
        ]
        mem_db = {
            "catalogItems": [],
            "marketData": [],
            "npcShopPrices": {},
            "tavernLots": lots_seed,
            "settings": {},
            "researchTasks": [],
        }

        with patch.object(server, "read_db", side_effect=lambda: mem_db), patch.object(server, "write_db", side_effect=lambda d: mem_db.update(d)):
            res = server._sync_tavern_lots_into_db(
                incoming_lots=[
                    {"shopId": 990001, "title": "New Active", "mcPrice": 600, "lvl": 55, "status": "active", "inventoryItems": []}
                ]
            )

        self.assertEqual(res["totalTracked"], 601)
        active_kept = [x for x in mem_db["tavernLots"] if x.get("status") == "active"]
        self.assertEqual(len(active_kept), 501)

    def test_sync_v1_tavern_into_v2_idempotent_merge(self) -> None:
        from scripts.migrate_v1_json import sync_v1_tavern_into_v2

        td = tempfile.mkdtemp()
        src_json = os.path.join(td, "tavern_src.json")
        with open(src_json, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "tavernLots": [
                        {"shopId": 771001, "title": "V1 Only 1", "mcPrice": 500, "lvl": 44, "status": "active", "inventoryItems": [{"name": "Cursed Dagger", "grade": "C", "tab": "weapon", "qty": 1}]},
                        {"shopId": 771002, "title": "V1 Only 2", "mcPrice": 900, "lvl": 52, "status": "sold", "inventoryItems": []},
                    ]
                },
                fh,
            )
        db_url = f"sqlite:///{os.path.join(td, 'v2_merge.db').replace(chr(92), '/')}"
        orig_url = settings.database_url
        try:
            res1 = sync_v1_tavern_into_v2(src_json, target_db_url=db_url)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["added"], 2)
            self.assertEqual(res1["totalV2TavernLots"], 2)

            # Second run must be idempotent (0 added, still 2 total)
            res2 = sync_v1_tavern_into_v2(src_json, target_db_url=db_url)
            self.assertEqual(res2["added"], 0)
            self.assertEqual(res2["totalV2TavernLots"], 2)
        finally:
            import shutil
            from app.db import session as db_sess
            try:
                db_sess.engine.dispose()
            except Exception:
                pass
            configure_database(orig_url)
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
