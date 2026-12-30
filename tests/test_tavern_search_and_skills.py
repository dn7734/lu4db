"""Unit & integration tests for Tavern character skills parsing and inventory/skills search (v1 + v2 + extension)."""

import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(REPO_ROOT, "app")
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")

for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import server  # noqa: E402
import tavern_engine  # noqa: E402

from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings as v2_settings  # noqa: E402
from app.db.models import ApiKey, Base, CatalogItem, User  # noqa: E402
from app.db.session import configure_database, ensure_v2_schema_upgrades  # noqa: E402
from app.main import app as v2_fastapi_app  # noqa: E402


class TestTavernSkillsParserAndSearchEngine(unittest.TestCase):
    def test_parse_real_saved_purchase_html_extracts_active_passive_and_subjobs(self) -> None:
        html_path = os.path.join(REPO_ROOT, "Покупка персонажа.html")
        self.assertTrue(os.path.exists(html_path))
        with open(html_path, "r", encoding="utf-8") as fh:
            raw_html = fh.read()

        lot = tavern_engine.parse_tavern_purchase_html(raw_html)
        self.assertEqual(lot.get("shopId"), 849436)
        self.assertGreaterEqual(len(lot.get("inventoryItems") or []), 100)

        skills = lot.get("skills") or []
        self.assertGreaterEqual(len(skills), 100)
        kinds = {s["kind"] for s in skills}
        self.assertEqual(kinds, {"active", "passive"})
        subjobs = {(s["subjob"], s["isMain"]) for s in skills}
        self.assertIn(("Харциз", True), subjobs)
        self.assertIn(("Гладіатор", False), subjobs)
        self.assertIn(("Стрілець", False), subjobs)

        ps = next((s for s in skills if s["name"] == "Power Strike" and s["skillId"] == 3), None)
        self.assertIsNotNone(ps)
        self.assertEqual(ps["lvl"], 3)
        self.assertEqual(ps["kind"], "active")

    def test_search_tavern_lots_inventory_skills_or_and_scope(self) -> None:
        lots = [
            {
                "shopId": 1001,
                "title": "Людина — Стрілець (Lv. 79)",
                "race": "Людина",
                "mainClass": "Стрілець",
                "lvl": 79,
                "status": "active",
                "inventoryItems": [
                    {"name": "Spellbook: Archer's Will", "qty": 1, "grade": "NG", "tab": "other"},
                    {"name": "Adena", "qty": 50000, "grade": "NG", "tab": "coins"},
                ],
                "skills": [
                    {"name": "Archer's Will", "lvl": 1, "enchant": 0, "kind": "passive", "subjob": "Стрілець", "isMain": True, "skillId": 759},
                    {"name": "Snipe", "lvl": 8, "enchant": 0, "kind": "active", "subjob": "Стрілець", "isMain": True, "skillId": 313},
                ],
            },
            {
                "shopId": 1002,
                "title": "Ельф — Співець Заклинань (Lv. 78)",
                "race": "Ельф",
                "mainClass": "Співець Заклинань",
                "lvl": 78,
                "status": "active",
                "inventoryItems": [
                    {"name": "Spellbook: Magician's Will", "qty": 1, "grade": "NG", "tab": "other"},
                ],
                "skills": [],
            },
            {
                "shopId": 1003,
                "title": "Орк — Титан (Lv. 80)",
                "race": "Орк",
                "mainClass": "Титан",
                "lvl": 80,
                "status": "sold",
                "inventoryItems": [
                    {"name": "Draconic Bow", "sa": "Focus", "enchant": 7, "qty": 1, "grade": "S", "tab": "weapon"},
                ],
                "skills": [
                    {"name": "Fighter's Will", "lvl": 1, "enchant": 0, "kind": "passive", "subjob": "Титан", "isMain": True, "skillId": 758},
                ],
            },
        ]

        # Multi-OR across items and skills
        res_all = tavern_engine.search_tavern_lots(
            lots,
            query="Archer's Will | Fighter's Will | Magician's Will",
            scope="all",
            status="all",
        )
        self.assertEqual([r["lot"]["shopId"] for r in res_all], [1001, 1002, 1003])
        self.assertEqual(res_all[0]["matchedItems"][0]["name"], "Spellbook: Archer's Will")
        self.assertEqual(res_all[0]["matchedSkills"][0]["name"], "Archer's Will")
        self.assertEqual(res_all[1]["matchedSkills"], [])

        # Scope isolation: skills only -> skips 1002 (has only Spellbook, no learned skills)
        res_sk = tavern_engine.search_tavern_lots(
            lots,
            query="Will",
            scope="skills",
            status="active",
        )
        self.assertEqual([r["lot"]["shopId"] for r in res_sk], [1001])

        # Search by skillId (#758)
        res_sid = tavern_engine.search_tavern_lots(lots, query="758", scope="skills", status="all")
        self.assertEqual([r["lot"]["shopId"] for r in res_sid], [1003])

        # has_skills filter without query
        res_has_sk = tavern_engine.search_tavern_lots(lots, query="", scope="all", status="all", has_skills=True)
        self.assertEqual([r["lot"]["shopId"] for r in res_has_sk], [1001, 1003])


class TestV1ServerTavernSearchAndSkills(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = server.DB_PATH
        server.DB_PATH = os.path.join(self._tmp.name, "test_v1_tavern.json")
        server._invalidate_db_cache()
        server.write_db(server._default_db())
        self.client = server.app.test_client()

    def tearDown(self) -> None:
        server.DB_PATH = self._orig_db_path
        server._invalidate_db_cache()
        self._tmp.cleanup()

    def test_v1_sync_preserves_skills_and_search_endpoint(self) -> None:
        payload = {
            "server": "Lu4 - Black",
            "visibleIds": [901001, 901002],
            "lots": [
                {
                    "shopId": 901001,
                    "title": "Людина — Стрілець (Lv. 79)",
                    "mcPrice": 2500,
                    "inventoryItems": [{"name": "Spellbook: Archer's Will", "qty": 1, "tab": "other"}],
                    "skills": [
                        {"name": "Archer's Will", "lvl": 1, "kind": "passive", "subjob": "Стрілець", "isMain": True, "skillId": 759}
                    ],
                },
                {
                    "shopId": 901002,
                    "title": "Людина — Чарівник (Lv. 65)",
                    "mcPrice": 1100,
                    "inventoryItems": [{"name": "Spellbook: Magician's Will", "qty": 1, "tab": "other"}],
                    "skills": [],
                },
            ],
        }
        r = self.client.post("/api/tavern/sync", json=payload)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

        # Re-syncing 901001 with empty skills (e.g. from inventory modal only) preserves previously scanned skills!
        r_pres = self.client.post(
            "/api/tavern/sync",
            json={
                "server": "Lu4 - Black",
                "lots": [
                    {
                        "shopId": 901001,
                        "title": "Людина — Стрілець (Lv. 79)",
                        "mcPrice": 2500,
                        "inventoryItems": [{"name": "Spellbook: Archer's Will", "qty": 1, "tab": "other"}],
                        "skills": [],
                    }
                ],
            },
        )
        self.assertEqual(r_pres.status_code, 200)

        r_known = self.client.get("/api/tavern/known_ids").get_json()
        self.assertIn(901002, r_known["missingSkillsIds"])
        self.assertNotIn(901001, r_known["missingSkillsIds"])
        self.assertEqual(r_known["withSkillsCount"], 1)

        r_det = self.client.get("/api/tavern/lot/901001").get_json()
        self.assertEqual(len(r_det["skills"]), 1)
        self.assertEqual(r_det["skills"][0]["name"], "Archer's Will")

        r_srch_sk = self.client.get("/api/tavern/search?q=759&scope=skills").get_json()
        self.assertEqual(r_srch_sk["total"], 1)
        self.assertEqual(r_srch_sk["items"][0]["shopId"], 901001)
        self.assertEqual(r_srch_sk["items"][0]["matchedSkills"][0]["skillId"], 759)

        r_srch_inv = self.client.get("/api/tavern/search?q=Magician's Will&scope=inventory").get_json()
        self.assertEqual(r_srch_inv["total"], 1)
        self.assertEqual(r_srch_inv["items"][0]["shopId"], 901002)
        self.assertEqual(r_srch_inv["items"][0]["matchedItems"][0]["name"], "Spellbook: Magician's Will")


class TestV2TavernSearchAndSchemaUpgrade(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = v2_settings.database_url
        db_file = os.path.join(self._tmp.name, "test_tavern_v2.db").replace("\\", "/")
        self._engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            user = User(username="tav_tester", display_name="Tavern Tester", role="trusted_scanner", trust_score=1.0)
            db.add(user)
            db.flush()
            self.ext_key = generate_api_key("lu4_ext")
            db.add(
                ApiKey(
                    user_id=user.id,
                    name="ext-key",
                    key_prefix=self.ext_key[:12],
                    key_hash=hash_api_key(self.ext_key),
                    scopes=["tavern:ingest"],
                )
            )
            db.add(
                CatalogItem(
                    external_l2_id=10553,
                    name="Spellbook: Archer's Will",
                    name_norm="spellbook: archer's will",
                    base_item_norm="spellbook: archer's will",
                    category="Other",
                    is_equipment=False,
                    grade="NG",
                    npc_price=0,
                    lu4db_price=500000,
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

    def test_v2_tavern_sync_skills_and_search_api(self) -> None:
        headers = {"Authorization": f"Bearer {self.ext_key}"}
        r_sync = self.client.post(
            "/api/v2/tavern/sync",
            headers=headers,
            json={
                "lots": [
                    {
                        "shopId": 777001,
                        "title": "Людина — Стрілець (Lv. 79)",
                        "mcPrice": 3200,
                        "lvl": 79,
                        "race": "Людина",
                        "mainClass": "Стрілець",
                        "inventoryItems": [
                            {"name": "Spellbook: Archer's Will", "qty": 1, "grade": "NG", "tab": "other"}
                        ],
                        "skills": [
                            {"name": "Archer's Will", "lvl": 1, "enchant": 0, "kind": "passive", "subjob": "Стрілець", "isMain": True, "skillId": 759}
                        ],
                    },
                    {
                        "shopId": 777002,
                        "title": "Людина — Полководець (Lv. 78)",
                        "mcPrice": 2100,
                        "lvl": 78,
                        "race": "Людина",
                        "mainClass": "Полководець",
                        "inventoryItems": [],
                        "skills": [
                            {"name": "Fighter's Will", "lvl": 1, "enchant": 0, "kind": "passive", "subjob": "Полководець", "isMain": True, "skillId": 758}
                        ],
                    },
                ]
            },
        )
        self.assertEqual(r_sync.status_code, 200)
        self.assertTrue(r_sync.json()["ok"])

        r_q_inv = self.client.get("/api/v2/tavern/lots?q=Spellbook:+Archer&scope=inventory")
        self.assertEqual(r_q_inv.status_code, 200)
        d_inv = r_q_inv.json()
        self.assertEqual(d_inv["total"], 1)
        self.assertEqual(d_inv["items"][0]["shopId"], 777001)
        self.assertEqual(d_inv["items"][0]["matchedItems"][0]["name"], "Spellbook: Archer's Will")

        r_q_sk = self.client.get("/api/v2/tavern/lots?q=Fighter's+Will&scope=skills&has_skills=true")
        self.assertEqual(r_q_sk.status_code, 200)
        d_sk = r_q_sk.json()
        self.assertEqual(d_sk["total"], 1)
        self.assertEqual(d_sk["withSkillsCount"], 2)
        self.assertEqual(d_sk["items"][0]["shopId"], 777002)
        self.assertEqual(d_sk["items"][0]["matchedSkills"][0]["skillId"], 758)

        r_det = self.client.get("/api/v2/tavern/lots/777001")
        self.assertEqual(r_det.status_code, 200)
        self.assertEqual(r_det.json()["skills"][0]["name"], "Archer's Will")

    def test_ensure_v2_schema_upgrades_adds_missing_skills_column(self) -> None:
        legacy_db = os.path.join(self._tmp.name, "legacy_v2_noskills.db")
        con = sqlite3.connect(legacy_db)
        con.execute("CREATE TABLE tavern_lots (shop_id BIGINT PRIMARY KEY, title VARCHAR(220) NOT NULL)")
        con.commit()
        con.close()

        eng_tmp = configure_database(f"sqlite:///{legacy_db.replace(chr(92), '/')}")
        try:
            ensure_v2_schema_upgrades(eng_tmp)
            con2 = sqlite3.connect(legacy_db)
            cols = [row[1] for row in con2.execute("PRAGMA table_info(tavern_lots)").fetchall()]
            con2.close()
            self.assertIn("skills", cols)
        finally:
            eng_tmp.dispose()


class TestExtensionAndWebHooks(unittest.TestCase):
    def test_extension_v170_and_index_html_hooks(self) -> None:
        ext_dir = os.path.join(REPO_ROOT, "tavern_extension")
        with open(os.path.join(ext_dir, "manifest.json"), "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        ver = str(manifest.get("version") or "")
        self.assertRegex(ver, r"^1\.(7|8|9)\.\d+$")
        self.assertRegex(str(manifest.get("version_name") or ""), rf"^{re.escape(ver)} \(\d{{4}}-\d{{2}}-\d{{2}}\)$")

        with open(os.path.join(ext_dir, "content.js"), "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("function parseSkillsDocument", cs)
        self.assertIn("missingSkillsIds", cs)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            idx_html = fh.read()
        self.assertIn('id="tav-filter-scope"', idx_html)
        self.assertIn('id="tav-filter-has-skills"', idx_html)
        self.assertIn("applyTavernQuickSearch", idx_html)
        self.assertIn("renderTavernSkillsHtml", idx_html)
