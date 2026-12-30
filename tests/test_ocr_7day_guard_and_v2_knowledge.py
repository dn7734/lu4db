"""Unit & integration tests for 7-day OCR dropped-digit guard and v2 knowledge/map/RB/@GiranInfo_bot features."""

from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(REPO_ROOT, "app")
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")
for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import lu4_hud_overlay as hud_mod  # noqa: E402
import market_filters  # noqa: E402
from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.models import (  # noqa: E402
    ApiKey,
    Base,
    CatalogItem,
    MarketLot,
    RaidBossStatus,
    TradeSignal,
    User,
)
from app.db.session import configure_database  # noqa: E402
from app.main import app  # noqa: E402
from app.services.knowledge_service import parse_giran_bot_messages  # noqa: E402
from app.services.tavern_service import clear_in_memory_claims  # noqa: E402


class TestOcr7DayGuard(unittest.TestCase):
    def test_dropped_leading_digit_rejected_with_code_1(self) -> None:
        now_ts = int(time.time())
        lots = [
            {"item": "Blue Wolf Breastplate", "type": "Sell", "price": 4_900_000, "seller": "TraderOne", "ts": now_ts - 3600},
            {"item": "Blue Wolf Breastplate", "type": "Sell", "price": 4_850_000, "seller": "TraderTwo", "ts": now_ts - 7200},
        ]
        ok, code, reason, ref_price = market_filters.check_ocr_price_vs_7d_market(
            item_name="Blue Wolf Breastplate",
            price=900_000,
            side="Sell",
            market_lots=lots,
            now_ts=now_ts,
            seller="OcrSuspicious",
        )
        self.assertFalse(ok)
        self.assertEqual(code, 1)
        self.assertGreater(ref_price, 4_000_000)
        self.assertIn("Повторіть", reason)

        # Also catch 4,000,000 -> 900,000 (>65% drop against 7d median)
        lots2 = [{"item": "Avadon Boots", "type": "Sell", "price": 4_000_000, "seller": "SellerA", "ts": now_ts - 1800}]
        ok2, code2, _, _ = market_filters.check_ocr_price_vs_7d_market(
            item_name="Avadon Boots",
            price=900_000,
            side="Sell",
            market_lots=lots2,
            now_ts=now_ts,
            seller="OcrGlitch",
        )
        self.assertFalse(ok2)
        self.assertEqual(code2, 1)

    def test_corroborated_low_price_by_two_sellers_is_allowed(self) -> None:
        now_ts = int(time.time())
        lots = [
            {"item": "Blue Wolf Boots", "type": "Sell", "price": 4_000_000, "seller": "OldHigh", "ts": now_ts - 3600},
            {"item": "Blue Wolf Boots", "type": "Sell", "price": 900_000, "seller": "MarketDrop1", "ts": now_ts - 600},
        ]
        ok, code, _, _ = market_filters.check_ocr_price_vs_7d_market(
            item_name="Blue Wolf Boots",
            price=900_000,
            side="Sell",
            market_lots=lots,
            now_ts=now_ts,
            seller="MarketDrop2",
        )
        self.assertTrue(ok)
        self.assertEqual(code, 0)

    def test_crystal_floor_blocks_dropped_digit_even_without_7d_lots(self) -> None:
        now_ts = int(time.time())
        # Crystal value = 2000 * 2400 = 4,800,000 adena; 900,000 is an obvious OCR drop
        ok, code, _, _ = market_filters.check_ocr_price_vs_7d_market(
            item_name="Demon Dagger",
            price=900_000,
            side="Sell",
            market_lots=[],
            catalog_meta={"crystals": 2000, "grade": "B", "cat": "Weapon"},
            crystal_buy_price=2400,
            now_ts=now_ts,
            seller="CrystalGlitch",
        )
        self.assertFalse(ok)
        self.assertEqual(code, 1)

    def test_tooltip_recovers_spaced_price_and_total_price(self) -> None:
        cat = [{"id": 1880, "name": "Steel", "cat": "Crafting", "grade": "NG", "npcPrice": 2000}]
        lines = [
            "Private Store: Adena (Sell) - HonestShop",
            "Steel (1)",
            "Price : 4 900 000 Adena",
            "(For Each 4 Million 900 Thousand Adena)",
            "ID: 1880",
        ]
        off = hud_mod.extract_tooltip_offer(lines, catalog_items=cat, check_sanity=False)
        self.assertIsNotNone(off)
        self.assertEqual(off["price"], 4_900_000)

        lines_total = [
            "Private Store: Adena (Sell) - HonestShop",
            "Steel (1)",
            "Price : 900,000 Adena",
            "Total Price : 4,900,000 Adena",
            "ID: 1880",
        ]
        off2 = hud_mod.extract_tooltip_offer(lines_total, catalog_items=cat, check_sanity=False)
        self.assertIsNotNone(off2)
        self.assertEqual(off2["price"], 4_900_000)

    def test_hud_upsert_returns_code_1_without_adding_suspicious_lot(self) -> None:
        now_ts = int(time.time())
        ov = object.__new__(hud_mod.LU4HudOverlay)
        ov.db = {
            "marketData": [
                {"item": "Blue Wolf Tunic", "type": "Sell", "price": 4_900_000, "qty": 1, "seller": "LegitSeller", "ts": now_ts - 600},
            ],
            "priceHistory": [],
            "catalogItems": [{"id": 2398, "name": "Blue Wolf Tunic", "cat": "Armor", "grade": "B", "npcPrice": 0, "crystals": 540}],
            "tavernLots": [],
            "signalHistory": [],
            "settings": {},
        }
        ov._catalog_by_name = {"blue wolf tunic": ov.db["catalogItems"][0]}
        ov._catalog_by_id = {2398: ov.db["catalogItems"][0]}
        ov._last_upsert_reject_code = 0
        ov._last_upsert_rescan_info = None

        changed = ov._upsert_market_offer(
            {"item": "Blue Wolf Tunic", "type": "Sell", "price": 900_000, "qty": 1, "seller": "BuggedOcr"},
            source_note="HUD",
        )
        self.assertFalse(changed)
        self.assertEqual(ov._last_upsert_reject_code, 1)
        self.assertIsNotNone(ov._last_upsert_rescan_info)
        self.assertEqual(len(ov.db["marketData"]), 1)


class TestV2KnowledgeMapsAndGiranBot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = settings.database_url
        db_file = os.path.join(self._tmp.name, "test_knowledge_v2.db").replace("\\", "/")
        self._engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)
        clear_in_memory_claims()

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            self.u = User(username="scanner1", display_name="Scanner 1", role="trusted_scanner", trust_score=1.0)
            db.add(self.u)
            db.flush()

            self.k_hud = generate_api_key("lu4_hud")
            db.add(
                ApiKey(
                    user_id=self.u.id,
                    name="scanner-hud",
                    key_prefix=self.k_hud[:12],
                    key_hash=hash_api_key(self.k_hud),
                    scopes=["market:ingest", "settings:read"],
                )
            )
            db.add_all([
                CatalogItem(external_l2_id=6570, name="Blessed Scroll: Enchant Armor (C)", name_norm="blessed scroll: enchant armor (c)", base_item_norm="blessed scroll: enchant armor (c)", category="Enchant", grade="C", is_equipment=False),
                CatalogItem(external_l2_id=1880, name="Steel", name_norm="steel", base_item_norm="steel", category="Crafting", grade="NG", is_equipment=False),
                CatalogItem(external_l2_id=2398, name="Blue Wolf Tunic", name_norm="blue wolf tunic", base_item_norm="blue wolf tunic", category="Armor", grade="B", is_equipment=True, crystals=540),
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

    def test_v2_ingest_returns_code_1_and_blocks_false_signal(self) -> None:
        headers = {"Authorization": f"Bearer {self.k_hud}"}
        now_ts = int(time.time())
        r1 = self.client.post(
            "/api/v2/ingest/market-batch",
            headers=headers,
            json={
                "device_id": "hud-test-1",
                "events": [
                    {"event_id": "ev-legit-sell-1", "item": "Blue Wolf Tunic", "type": "Sell", "price": 4_900_000, "qty": 1, "seller": "Legit7d", "city": "Giran", "observed_ts": now_ts - 3600},
                    {"event_id": "ev-live-buy-1", "item": "Blue Wolf Tunic", "type": "Buy", "price": 2_200_000, "qty": 1, "seller": "LiveBuyer", "city": "Giran", "observed_ts": now_ts - 600},
                ],
            },
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["code"], 0)

        # Now send OCR glitch 900,000 Sell -> must return code=1 & no INSTANT_FLIP created
        r2 = self.client.post(
            "/api/v2/ingest/market-batch",
            headers=headers,
            json={
                "device_id": "hud-test-1",
                "events": [
                    {"event_id": "ev-glitch-sell-1", "item": "Blue Wolf Tunic", "type": "Sell", "price": 900_000, "qty": 1, "seller": "GlitchedShop", "city": "Giran", "observed_ts": now_ts},
                ],
            },
        )
        self.assertEqual(r2.status_code, 200)
        body2 = r2.json()
        self.assertEqual(body2["code"], 1)
        self.assertGreaterEqual(len(body2["rescanRequired"]), 1)

        from app.db import session as sess_mod
        from sqlalchemy import select

        with sess_mod.SessionLocal() as db:
            sigs = list(db.scalars(select(TradeSignal).where(TradeSignal.base_item_norm == "blue wolf tunic")))
            for s in sigs:
                self.assertNotEqual(s.signal_type, "INSTANT_FLIP")

    def test_knowledge_endpoints_and_map_assets_security(self) -> None:
        r_mob = self.client.get("/api/v2/mobmap?q=Zaken")
        self.assertEqual(r_mob.status_code, 200)
        d_mob = r_mob.json()
        self.assertGreater(d_mob["totalMatched"], 0)
        self.assertIn("devil-s-isle", d_mob["dungeons"])

        r_spoil = self.client.get("/api/v2/spoil?min_lvl=40&max_lvl=52&mode=spoil&sort=chance")
        self.assertEqual(r_spoil.status_code, 200)
        d_spoil = r_spoil.json()
        self.assertGreater(d_spoil["totalMatched"], 0)
        for m in d_spoil["mobs"]:
            self.assertGreaterEqual(m["level"], 40)
            self.assertLessEqual(m["level"], 52)
            self.assertGreater(len(m["spoils"]), 0)

        r_books = self.client.get("/api/v2/books?class_slug=bounty-hunter")
        self.assertEqual(r_books.status_code, 200)
        self.assertGreater(len(r_books.json()["classes"]), 20)

        r_alch = self.client.get("/api/v2/alchemy?only_recipes=true")
        self.assertEqual(r_alch.status_code, 200)
        d_alch = r_alch.json()
        self.assertGreaterEqual(len(d_alch["caches"]), 5)
        self.assertGreater(d_alch["matchedItemsCount"], 0)

        r_guides = self.client.get("/api/v2/guides")
        self.assertEqual(r_guides.status_code, 200)
        self.assertGreaterEqual(r_guides.json()["totalMatched"], 5)

        # Map static assets & path traversal protection
        r_map = self.client.get("/maps/map-lu4.webp")
        self.assertEqual(r_map.status_code, 200)
        r_dun = self.client.get("/maps/dungeons/devil-s-isle.webp")
        self.assertEqual(r_dun.status_code, 200)
        r_trav = self.client.get("/maps/../lu4_v2.db")
        self.assertIn(r_trav.status_code, (400, 404))

    def test_raidboss_status_lifecycle_killed_window_alive(self) -> None:
        r0 = self.client.get("/api/v2/raidbosses?q=Discarded")
        self.assertEqual(r0.status_code, 200)
        bosses = r0.json()["bosses"]
        self.assertGreater(len(bosses), 0)
        boss_id = bosses[0]["id"]

        # Mark killed just now -> killed
        r_kill = self.client.post(f"/api/v2/raidbosses/{boss_id}/status", json={"status": "killed", "note": "CP Test"})
        self.assertEqual(r_kill.status_code, 200)
        self.assertEqual(r_kill.json()["tracker"]["status"], "killed")

        # Shift DB timestamps back 5h (inside 4-8h window for 6h +- 2h) -> window
        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            row = db.get(RaidBossStatus, boss_id)
            self.assertIsNotNone(row)
            row.killed_at = datetime.now(timezone.utc) - timedelta(hours=5)
            row.respawn_start_at = row.killed_at + timedelta(hours=4)
            row.respawn_end_at = row.killed_at + timedelta(hours=8)
            db.commit()

        r_win = self.client.get(f"/api/v2/raidbosses?q=Discarded")
        self.assertEqual(r_win.json()["bosses"][0]["tracker"]["status"], "window")

        # Shift past end -> effective alive
        with sess_mod.SessionLocal() as db:
            row = db.get(RaidBossStatus, boss_id)
            row.respawn_end_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            db.commit()

        r_alive = self.client.get(f"/api/v2/raidbosses?q=Discarded")
        self.assertEqual(r_alive.json()["bosses"][0]["tracker"]["status"], "alive")

    def test_giran_bot_parser_and_import_never_adds_market_lots(self) -> None:
        sample = """
        🏷️ Blessed Enchant Armor (C): ⚫ Black (на 13.12.2026)

        1 087 500 аден — медіанна ціна продажу
        1 800 000 аден — медіанна з урахуванням об'єму

        1 073 000 аден — найкращий реальний продаж (з урахуванням обсягу)

        поодинокі лоти поза смугою: продаж 990 000 (2 шт.)

        🏷️ Steel: ⚫ Black (на 13.12.2026)

        10 000 аден — медіанна ціна продажу
        9 990 аден — медіанна з урахуванням об'єму

        8 000 аден — найкращий реальний продаж (з урахуванням обсягу)
        """
        parsed = parse_giran_bot_messages(sample)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["bestRealSell"], 1_073_000)
        self.assertEqual(parsed[1]["bestRealSell"], 8_000)

        res = self.client.post("/api/v2/market/import-giran-bot", json={"raw_text": sample})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["matchedCount"], 2)

        from app.db import session as sess_mod
        from sqlalchemy import func, select

        with sess_mod.SessionLocal() as db:
            self.assertEqual(int(db.scalar(select(func.count()).select_from(MarketLot)) or 0), 0)
            self.assertEqual(int(db.scalar(select(func.count()).select_from(TradeSignal)) or 0), 0)

        r_cat = self.client.get("/api/v2/catalog?q=Steel")
        self.assertEqual(r_cat.status_code, 200)
        steel = r_cat.json()["items"][0]
        self.assertEqual(steel["giranInfoPrice"], 8_000)

    def test_pure_ukrainian_no_russian_letters_in_new_ui_and_guides(self) -> None:
        forbidden = re.compile(r"[ыэъёЫЭЪЁ]")
        targets = [
            os.path.join(REPO_ROOT, "v2", "data", "knowledge", "guides_lu4_uk.json"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "components", "Lu4CanvasMap.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "MobMapTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "SpoilTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "RaidBossesTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "BooksTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "AlchemyTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "GuidesTab.tsx"),
            os.path.join(REPO_ROOT, "v2", "frontend", "src", "App.tsx"),
        ]
        for path in targets:
            with open(path, "r", encoding="utf-8") as f:
                txt = f.read()
            hits = forbidden.findall(txt)
            self.assertEqual(hits, [], f"Found forbidden Cyrillic chars in {path}: {hits}")


if __name__ == "__main__":
    unittest.main()
