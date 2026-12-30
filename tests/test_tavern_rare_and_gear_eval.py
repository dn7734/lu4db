"""Unit tests for Gear/Rare/Will-only Tavern evaluation, `has_rare` filter, v2/v1 APIs, and Chrome extension v1.8.2."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(ROOT, "app")
V2_BACKEND = os.path.join(ROOT, "v2", "backend")
for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402

import app.auth as v2_auth  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.models import ApiKey, Base, User  # noqa: E402
from app.db.session import configure_database  # noqa: E402
from app.main import app as v2_app  # noqa: E402
from app.services.tavern_service import clear_in_memory_claims  # noqa: E402
import tavern_engine  # noqa: E402


class TestGearRareWillEvaluation(unittest.TestCase):
    def _empty_db(self):
        return {"catalogItems": [], "marketData": [], "npcShopPrices": {}}

    def test_combat_rare_gear_is_jackpot_even_without_market_price(self) -> None:
        lot = {
            "shopId": 852901,
            "title": "Гном — Мисливець за Винагородою (Lv. 61)",
            "lvl": 61,
            "mcPrice": 1500,
            "inventoryItems": [
                {"name": "Adamantite Necklace", "grade": "B", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1},
                {"name": "Kris", "grade": "B", "tab": "weapon", "rarity": "", "enchant": 0, "qty": 1},
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(lot, self._empty_db())
        self.assertEqual(ev["verdictCode"], "jackpot")
        self.assertIn("RARE", ev["verdictLabel"])
        self.assertTrue(ev["hasRareGear"])
        self.assertEqual(ev["rareGearCount"], 1)
        self.assertIn("Adamantite Necklace", ev["rareGearPreview"])

    def test_ng_cosmetic_hats_and_arrows_are_not_combat_rare_or_enchanted(self) -> None:
        lot = {
            "shopId": 990001,
            "title": "Людина — Гладіатор (Lv. 60)",
            "lvl": 60,
            "mcPrice": 1200,
            "inventoryItems": [
                {"name": "Ashen Witch Hat", "grade": "NG", "tab": "accessory", "rarity": "Rare", "enchant": 6, "qty": 1},
                {"name": "Silent Warrior Hat", "grade": "NG", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1},
                {"name": "Draconic Visage", "grade": "NG", "tab": "accessory", "rarity": "Epic", "enchant": 0, "qty": 1},
                {"name": "Silver Arrow", "grade": "B", "tab": "armor", "rarity": "", "enchant": 0, "qty": 1000},
                {"name": "Potion of Alacrity", "grade": "NG", "tab": "other", "rarity": "", "enchant": 5, "qty": 50},
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(lot, self._empty_db())
        self.assertFalse(ev["hasRareGear"])
        self.assertFalse(ev["hasEnchantedGear"])
        self.assertNotEqual(ev["verdictCode"], "jackpot")

    def test_will_book_and_learned_will_skill_trigger_jackpot(self) -> None:
        lot_book = {
            "shopId": 990002,
            "title": "Людина — Стрілець (Lv. 70)",
            "lvl": 70,
            "mcPrice": 2000,
            "inventoryItems": [
                {"name": "Spellbook: Archer's Will", "grade": "NG", "tab": "other", "qty": 1},
            ],
        }
        ev_book = tavern_engine.evaluate_tavern_lot(lot_book, self._empty_db())
        self.assertTrue(ev_book["hasWillSkillOrBook"])
        self.assertEqual(ev_book["verdictCode"], "jackpot")
        self.assertIn("WILL", ev_book["verdictLabel"])

        lot_skill = {
            "shopId": 990003,
            "title": "Орк — Руйнівник (Lv. 72)",
            "lvl": 72,
            "mcPrice": 2200,
            "inventoryItems": [],
            "skills": [
                {"name": "Fighter's Will", "lvl": 1, "kind": "passive", "skillId": 758, "subjob": "Руйнівник"}
            ],
        }
        ev_skill = tavern_engine.evaluate_tavern_lot(lot_skill, self._empty_db())
        self.assertTrue(ev_skill["hasWillSkillOrBook"])
        self.assertEqual(ev_skill["verdictCode"], "jackpot")
        self.assertIn("Fighter's Will", ev_skill["willPreview"])

    def test_full_plus6_set_triggers_jackpot_and_excludes_body_resale_and_junk(self) -> None:
        lot = {
            "shopId": 990004,
            "title": "Гном — Мисливець за Винагородою (Lv. 65)",
            "lvl": 65,
            "mcPrice": 1500,
            "subclasses": [{"cls": "Руйнівник", "lvl": 60}],
            "inventoryItems": [
                {"name": "Full Plate Helmet", "grade": "C", "tab": "armor", "enchant": 6, "qty": 1},
                {"name": "Full Plate Armor", "grade": "C", "tab": "armor", "enchant": 6, "qty": 1},
                {"name": "Full Plate Gauntlets", "grade": "C", "tab": "armor", "enchant": 6, "qty": 1},
                {"name": "Full Plate Boots", "grade": "C", "tab": "armor", "enchant": 6, "qty": 1},
                {"name": "Greater Healing Potion", "grade": "NG", "tab": "other", "qty": 100},
                {"name": "Stem", "grade": "NG", "tab": "resource", "qty": 200},
            ],
        }
        db = {
            "catalogItems": [
                {"id": 1061, "name": "Greater Healing Potion", "cat": "Supplies", "grade": "NG", "npcPrice": 200},
                {"id": 1864, "name": "Stem", "cat": "Crafting", "grade": "NG", "npcPrice": 100},
            ],
            "marketData": [
                {"id": 1, "item": "Stem", "baseItem": "Stem", "variantKey": "base", "type": "Sell", "price": 50000, "qty": 500, "seller": "A"},
                {"id": 2, "item": "Stem", "baseItem": "Stem", "variantKey": "base", "type": "Sell", "price": 50000, "qty": 500, "seller": "B"},
                {"id": 3, "item": "Stem", "baseItem": "Stem", "variantKey": "base", "type": "Sell", "price": 50000, "qty": 500, "seller": "C"},
            ],
            "npcShopPrices": {"Greater Healing Potion": {"price": 200}},
        }
        ev = tavern_engine.evaluate_tavern_lot(lot, db)
        # Resources & consumables MUST NOT inflate confirmedAdena or equipment profit; body resale NOT added
        self.assertEqual(ev["confirmedAdena"], 0)
        self.assertEqual(ev["netProfitConfirmedMc"], -1500.0)
        self.assertTrue(ev["hasEnchantedGear"])
        self.assertEqual(ev["equipPlus6Count"], 4)
        self.assertEqual(ev["verdictCode"], "jackpot")
        self.assertIn("+6", ev["verdictLabel"])


class TestV2RareFilterAndApiKey(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp()
        self._orig_db_url = settings.database_url
        db_file = os.path.join(self._tmp, "v2_rare_test.db").replace("\\", "/")
        self.engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self.engine)
        Base.metadata.create_all(bind=self.engine)
        clear_in_memory_claims()

        from app.db import session as sess_mod

        self.client = TestClient(v2_app)
        db = sess_mod.SessionLocal()
        try:
            u = User(id="u_owner", username="owner", display_name="Owner", role="admin", is_active=True)
            db.add(u)
            self.raw_key = v2_auth.generate_api_key("lu4_ext")
            db.add(
                ApiKey(
                    user_id=u.id,
                    name="Test Ext",
                    key_prefix=self.raw_key[:12],
                    key_hash=v2_auth.hash_api_key(self.raw_key),
                    scopes=["tavern:ingest"],
                    device_id="dev1",
                )
            )
            db.commit()
        finally:
            db.close()

    def tearDown(self) -> None:
        clear_in_memory_claims()
        self.engine.dispose()
        configure_database(self._orig_db_url)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_v2_sync_recompute_rare_filter_and_api_key_claim(self) -> None:
        headers = {"Authorization": f"Bearer {self.raw_key}"}
        r_claim = self.client.post("/api/v2/tavern/claim", headers=headers, json={"shop_ids": [852901], "max_claim": 4, "ttl_sec": 30})
        self.assertEqual(r_claim.status_code, 200)
        self.assertEqual(r_claim.json()["claimed"], [852901])

        r_sync = self.client.post(
            "/api/v2/tavern/sync",
            headers=headers,
            json={
                "lots": [
                    {
                        "shopId": 852901,
                        "race": "Гном",
                        "title": "Гном — Мисливець за Винагородою (Lv. 61)",
                        "mainClass": "Мисливець за Винагородою",
                        "lvl": 61,
                        "mcPrice": 1500,
                        "inventoryItems": [
                            {"name": "Adamantite Necklace", "grade": "B", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1},
                        ],
                    },
                    {
                        "shopId": 852902,
                        "race": "Людина",
                        "title": "Людина — Гладіатор (Lv. 60)",
                        "mainClass": "Гладіатор",
                        "lvl": 60,
                        "mcPrice": 900,
                        "inventoryItems": [
                            {"name": "Ashen Witch Hat", "grade": "NG", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1},
                        ],
                    },
                ],
            },
        )
        self.assertEqual(r_sync.status_code, 200)

        r_rare = self.client.get("/api/v2/tavern/lots?has_rare=true&status=active")
        self.assertEqual(r_rare.status_code, 200)
        data = r_rare.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["shopId"], 852901)
        self.assertTrue(data["items"][0]["evaluation"]["hasRareGear"])
        self.assertEqual(data["items"][0]["matchedItems"][0]["name"], "Adamantite Necklace")


class TestExtensionV182ManifestAndBadges(unittest.TestCase):
    def test_extension_manifest_and_rare_will_badges(self) -> None:
        mf_path = Path(ROOT) / "tavern_extension" / "manifest.json"
        mf = json.loads(mf_path.read_text(encoding="utf-8"))
        self.assertEqual(mf["version"], "1.9.5")
        self.assertEqual(mf["version_name"], "1.9.5 (2026-12-30)")

        cs_path = Path(ROOT) / "tavern_extension" / "content.js"
        cs = cs_path.read_text(encoding="utf-8")
        self.assertIn("lu4-rare-badge", cs)
        self.assertIn("lu4-will-badge", cs)
        self.assertIn("hasRareGear", cs)
        self.assertIn("const queueDelay = 2200 + Math.floor(Math.random() * 1000);", cs)
        self.assertIn("isQueueContinue = false", cs)
        self.assertIn("parseNextPageUrl", cs)
        self.assertIn("activeAutoPageUrl", cs)
        self.assertIn("LU4_TEST_V2_CONFIG", cs)
        self.assertIn("v2 ✅", cs)
        self.assertIn("▶ Авто (2-3с)", cs)

        bg = (Path(ROOT) / "tavern_extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn("LU4_TEST_V2_CONFIG", bg)
        self.assertIn("/api/v2/me/settings", bg)

        bat = (Path(ROOT) / "START_HUD.bat").read_text(encoding="utf-8")
        self.assertIn("app\\server.py", bat)
        self.assertIn("Stop-Process", bat)

    def test_v1_search_has_rare_endpoint_and_index_hooks(self) -> None:
        import server as v1_server

        tmp = tempfile.TemporaryDirectory()
        orig_db = v1_server.DB_PATH
        try:
            v1_server.DB_PATH = os.path.join(tmp.name, "v1_rare.json")
            v1_server._invalidate_db_cache()
            v1_server.write_db(v1_server._default_db())
            c = v1_server.app.test_client()
            c.post(
                "/api/tavern/sync",
                json={
                    "server": "Lu4 - Black",
                    "lots": [
                        {
                            "shopId": 852901,
                            "race": "Гном",
                            "title": "Гном — Мисливець за Винагородою (Lv. 61)",
                            "mainClass": "Мисливець за Винагородою",
                            "lvl": 61,
                            "mcPrice": 1500,
                            "inventoryItems": [
                                {"name": "Adamantite Necklace", "grade": "B", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1}
                            ],
                        },
                        {
                            "shopId": 852902,
                            "race": "Людина",
                            "title": "Людина — Гладіатор (Lv. 60)",
                            "mainClass": "Гладіатор",
                            "lvl": 60,
                            "mcPrice": 900,
                            "inventoryItems": [
                                {"name": "Plague Mask", "grade": "NG", "tab": "accessory", "rarity": "Rare", "enchant": 0, "qty": 1}
                            ],
                        },
                    ],
                },
            )
            r = c.get("/api/tavern/search?has_rare=true&status=active")
            self.assertEqual(r.status_code, 200)
            payload = r.get_json()
            self.assertEqual(payload["total"], 1)
            self.assertEqual(payload["items"][0]["shopId"], 852901)

            idx_html = (Path(APP_DIR) / "index.html").read_text(encoding="utf-8")
            self.assertIn("tav-flt-has-rare", idx_html)
            self.assertIn("💎 RARE", idx_html)
        finally:
            v1_server.DB_PATH = orig_db
            v1_server._invalidate_db_cache()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
