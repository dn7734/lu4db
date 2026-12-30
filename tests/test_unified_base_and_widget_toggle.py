"""Unit tests for unified Base search (items/resources/craft/Rare/mobs/spoil), widget toggle, and Chrome ext v1.9.0."""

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

from app.config import settings  # noqa: E402
from app.db.models import (  # noqa: E402
    Base,
    CatalogCraftIngredient,
    CatalogItem,
    MarketLot,
    Mob,
    MobDrop,
    TavernLot,
)
from app.db.session import configure_database  # noqa: E402
from app.main import app as v2_app  # noqa: E402


class TestUnifiedBaseSearchAndWidgetToggle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp()
        self._orig_db_url = settings.database_url
        db_file = os.path.join(self._tmp, "unified_test.db").replace("\\", "/")
        self.engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self.engine)
        Base.metadata.create_all(bind=self.engine)
        self.client = TestClient(v2_app)

        from app.db import session as sess_mod

        db = sess_mod.SessionLocal()
        try:
            bw = CatalogItem(
                external_l2_id=358,
                name="Blue Wolf Breastplate",
                name_norm="blue wolf breastplate",
                base_item_norm="blue wolf breastplate",
                variant_key="base",
                category="Armor",
                is_equipment=True,
                grade="B",
                npc_price=1_000_000,
                lu4db_price=1_500_000,
                craft_chance="60%",
                craft_output_qty=1,
                armor_set_meta={
                    "setName": "Blue Wolf Heavy Set",
                    "hasRare": True,
                    "rareItemName": "Blue Wolf Breastplate [Rare]",
                    "rareBonus": "STR +1, Фіз. захист +5%",
                    "searchTags": "blue wolf heavy rare",
                },
            )
            sop = CatalogItem(
                external_l2_id=1875,
                name="Stone of Purity",
                name_norm="stone of purity",
                base_item_norm="stone of purity",
                variant_key="base",
                category="Crafting",
                grade="NG",
                npc_price=3_000,
            )
            db.add_all([bw, sop])
            db.flush()

            db.add(
                CatalogCraftIngredient(
                    product_item_id=bw.item_id,
                    ingredient_name_norm="stone of purity",
                    ingredient_name="Stone of Purity",
                    qty=10,
                )
            )
            db.add(
                MarketLot(
                    item_name="Stone of Purity",
                    base_item_norm="stone of purity",
                    variant_key="base",
                    category="Crafting",
                    side="sell",
                    price=20_000,
                    qty=100,
                    seller="Crafter",
                    seller_norm="crafter",
                    backend_price_flag="ok",
                )
            )
            db.add(
                MarketLot(
                    item_name="Blue Wolf Breastplate",
                    base_item_norm="blue wolf breastplate",
                    variant_key="base",
                    category="Armor",
                    side="sell",
                    price=2_000_000,
                    qty=1,
                    seller="Armorer",
                    seller_norm="armorer",
                    backend_price_flag="ok",
                )
            )
            db.add(
                Mob(
                    mob_id=20793,
                    name="Nos",
                    name_norm="nos",
                    lvl=40,
                    loc="Plains of the Lizardmen",
                )
            )
            db.add(
                MobDrop(
                    mob_id=20793,
                    kind="spoil",
                    item_name="Stone of Purity",
                    item_name_norm="stone of purity",
                    chance=15.0,
                    avg_qty=1.0,
                )
            )
            db.add(
                TavernLot(
                    shop_id=700100,
                    title="Гном — Мисливець (Lv. 55)",
                    mc_price=700.0,
                    purchase_url="https://lu4.org/panel/market/purchase-character/700100",
                    lvl=55,
                    status="active",
                    skills=[],
                    evaluation={"verdictCode": "fair", "verdictLabel": "⚖️ Ринкова"},
                )
            )
            db.commit()
        finally:
            db.close()

    def tearDown(self) -> None:
        self.engine.dispose()
        configure_database(self._orig_db_url)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_unified_base_search_craft_rare_and_spoil(self) -> None:
        r_all = self.client.get("/api/v2/base/search?q=Blue%20Wolf&mode=all")
        self.assertEqual(r_all.status_code, 200)
        d_all = r_all.json()
        self.assertGreaterEqual(d_all["totalItems"], 1)
        bw = d_all["items"][0]
        self.assertEqual(bw["name"], "Blue Wolf Breastplate")
        self.assertIsNotNone(bw["craftSummary"])
        self.assertEqual(bw["craftSummary"]["craftCostAdena"], 200_000)
        self.assertGreater(bw["craftSummary"]["expectedCraftCostAdena"], 300_000)
        self.assertTrue(bw["rareInfo"]["hasRareOption"])
        self.assertTrue(bw["rareInfo"]["hasSetRare"])
        self.assertGreater(bw["rareInfo"]["rareApproxPrice"], bw["minSell"])

        r_rare = self.client.get("/api/v2/base/search?mode=rare&grade=B")
        self.assertEqual(r_rare.status_code, 200)
        self.assertEqual(r_rare.json()["items"][0]["name"], "Blue Wolf Breastplate")

        r_mob = self.client.get("/api/v2/base/search?q=Stone%20of%20Purity&mode=all")
        self.assertEqual(r_mob.status_code, 200)
        self.assertGreaterEqual(r_mob.json()["totalMobs"], 1)

        # Catalog detail includes both craftSummary and rareInfo
        item_id = bw["itemId"]
        r_det = self.client.get(f"/api/v2/catalog/{item_id}")
        self.assertEqual(r_det.status_code, 200)
        det = r_det.json()
        self.assertIn("craftSummary", det)
        self.assertIn("rareInfo", det)
        self.assertEqual(det["rareInfo"]["rareItemName"], "Blue Wolf Breastplate [Rare]")

    def test_widget_config_defaults_on_and_toggles_cleanly(self) -> None:
        r0 = self.client.get("/api/v2/widget/config")
        self.assertEqual(r0.status_code, 200)
        self.assertTrue(r0.json()["tavernWidgetEnabled"])
        self.assertTrue(r0.json()["enabledModules"]["tavern"])

        r_off = self.client.put("/api/v2/widget/config", json={"tavern_widget_enabled": False})
        self.assertEqual(r_off.status_code, 200)
        self.assertFalse(r_off.json()["tavernWidgetEnabled"])

        r_check = self.client.get("/api/v2/widget/config")
        self.assertFalse(r_check.json()["tavernWidgetEnabled"])

        r_on = self.client.put("/api/v2/widget/config", json={"tavern_widget_enabled": True})
        self.assertEqual(r_on.status_code, 200)
        self.assertTrue(r_on.json()["tavernWidgetEnabled"])

    def test_tavern_known_ids_endpoint(self) -> None:
        r = self.client.get("/api/v2/tavern/known-ids")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["knownIds"], [700100])
        self.assertEqual(d["missingSkillsIds"], [700100])
        self.assertEqual(d["totalTracked"], 1)


class TestUnifiedExtensionLaunchersAndUkUi(unittest.TestCase):
    def test_extension_v193_grey_server_visible_by_default_and_toggleable(self) -> None:
        ext_dir = Path(ROOT) / "tavern_extension"
        mf = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf["version"], "1.9.5")
        self.assertEqual(mf["version_name"], "1.9.5 (2026-12-30)")
        self.assertIn("LU4 Grey", mf["name"])

        bg = (ext_dir / "background.js").read_text(encoding="utf-8")
        self.assertIn("LU4_CHECK_WIDGET_ENABLED", bg)
        self.assertIn("/api/v2/widget/config", bg)
        self.assertIn("/api/v2/tavern/known-ids", bg)
        self.assertIn("src.v2Enabled === undefined ? DEFAULT_V2_CFG.v2Enabled : Boolean(src.v2Enabled)", bg)
        self.assertIn("offline: true", bg)
        self.assertIn("Lu4 - Grey", bg)
        self.assertIn("augment: String(it.augment || \"\").trim().slice(0, 120)", bg)
        self.assertIn("subjob: String(sk.subjob || \"\").trim().slice(0, 80)", bg)

        cs = (ext_dir / "content.js").read_text(encoding="utf-8")
        self.assertIn("pollWidgetActivation", cs)
        self.assertIn("unmountControlBar", cs)
        self.assertIn("LU4_CHECK_WIDGET_ENABLED", cs)
        self.assertIn("res.enabled === false", cs)
        self.assertIn("Сервер не запущено", cs)
        self.assertIn('srvLow.includes("grey")', cs)
        self.assertIn('srvLow.includes("gray")', cs)
        self.assertIn("замість Lu4 - Grey", cs)
        self.assertNotIn("замість Lu4 - Black", cs)
        self.assertIn("Lu4 - Grey", cs)
        self.assertIn("const failedIds = [];", cs)
        self.assertIn("sessionFailCounts", cs)
        self.assertIn(".length - syncedLots.length - soldIds.length", cs)
        self.assertIn("Зайнято іншим сканом", cs)
        self.assertIn("Завершено з пропусками", cs)

    def test_primary_server_defaults_to_grey_and_giran_bot_parses_grey(self) -> None:
        from app.services.knowledge_service import parse_giran_bot_messages

        self.assertIn('default_server_name: str = "Lu4 - Grey"', (Path(ROOT) / "v2/backend/app/config.py").read_text(encoding="utf-8"))
        self.assertIn('default="Lu4 - Grey"', (Path(ROOT) / "v2/backend/app/schemas.py").read_text(encoding="utf-8"))
        self.assertIn('default="Lu4 - Grey"', (Path(ROOT) / "v2/backend/app/db/models.py").read_text(encoding="utf-8"))
        self.assertIn('default_server: str = "Lu4 - Grey"', (Path(ROOT) / "app/tavern_engine.py").read_text(encoding="utf-8"))

        sample = (
            "🏷️ Steel: 🔘 Grey (на 30.12.2026)\n"
            "10 000 аден — медіанна ціна продажу\n"
            "8 500 аден — найкращий реальний продаж (з урахуванням обсягу)\n"
        )
        parsed = parse_giran_bot_messages(sample)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["server"], "Grey")
        self.assertEqual(parsed[0]["bestRealSell"], 8500)

    def test_silent_launchers_mobile_tavern_and_pure_ukrainian_ui(self) -> None:
        start_lu4 = (Path(ROOT) / "START_LU4.bat").read_text(encoding="utf-8")
        self.assertIn("run_server.pyw", start_lu4)
        self.assertIn("--open", start_lu4)
        self.assertNotIn("/B %PY_GUI%", start_lu4)
        self.assertNotIn("http://127.0.0.1:8000", start_lu4)

        start_hud = (Path(ROOT) / "START_HUD.bat").read_text(encoding="utf-8")
        self.assertNotIn("http://127.0.0.1:5000", start_hud)

        settings_tsx = (Path(ROOT) / "v2/frontend/src/tabs/SettingsTab.tsx").read_text(encoding="utf-8")
        self.assertIn("tavern: true", settings_tsx)

        tavern_tsx = (Path(ROOT) / "v2/frontend/src/tabs/TavernTab.tsx").read_text(encoding="utf-8")
        self.assertIn("md:hidden", tavern_tsx)
        self.assertIn("showMobileFilters", tavern_tsx)

        bad_chars = set("ыэъёЫЭЪЁ")
        for rel in (
            "v2/frontend/src/App.tsx",
            "v2/frontend/src/tabs/BaseTab.tsx",
            "v2/frontend/src/tabs/TavernTab.tsx",
            "v2/frontend/src/tabs/SettingsTab.tsx",
            "v2/frontend/src/components/ItemDetailModal.tsx",
            "tavern_extension/content.js",
            "tavern_extension/background.js",
        ):
            txt = (Path(ROOT) / rel).read_text(encoding="utf-8")
            self.assertFalse(any(ch in txt for ch in bad_chars), f"Found forbidden letter in {rel}")


if __name__ == "__main__":
    unittest.main()
