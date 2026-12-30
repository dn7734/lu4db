"""Unit & integration tests for shared settings, custom price corridors, and Flask API."""

import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app_settings
import market_filters
import server


class TestSettingsNormalization(unittest.TestCase):
    def test_defaults_and_clamping(self) -> None:
        s = app_settings.normalize_settings(
            {
                "market_city": "InvalidCity",
                "new_seller_days": 999,
                "hud_width": 100,
                "hud_alpha": 0.05,
                "auto_scan_interval_sec": 0.1,
                "exp_on_color": "not-a-color",
                "exp_off_color": "#112233",
                "tg_cooldown_sec": 1,
                "price_corridors": {
                    "Proof of Loyalty": [60000, 250000],
                    "BadOne": ["oops", 10],
                },
                "tg_watchlist": [
                    {"item": "Proof of Loyalty", "mode": "sell", "targetPrice": 140000},
                    {"item": "Proof of Loyalty", "mode": "Sell", "targetPrice": 120000},  # duplicate
                    {"item": "Varnish", "mode": "buy", "targetPrice": 1200},
                    {"item": "", "mode": "Sell", "targetPrice": 100},
                ],
            }
        )
        self.assertEqual(s["market_city"], "Глудіо")
        self.assertEqual(s["new_seller_days"], 3)
        self.assertEqual(s["new_seller_hours"], 72)
        self.assertEqual(s["hud_width"], 260)
        self.assertAlmostEqual(s["hud_alpha"], 0.35)
        self.assertAlmostEqual(s["auto_scan_interval_sec"], 0.8)
        self.assertEqual(s["exp_on_color"], "#3ddc84")
        self.assertEqual(s["exp_off_color"], "#112233")
        self.assertEqual(s["tg_cooldown_sec"], 15)
        self.assertEqual(s["price_corridors"], {"Proof of Loyalty": [60000, 250000]})
        self.assertEqual(len(s["tg_watchlist"]), 2)
        self.assertEqual(s["tg_watchlist"][0]["targetPrice"], 140000)
        self.assertEqual(s["tg_watchlist"][1]["mode"], "Buy")

    def test_new_seller_hours_clamping_and_legacy_fallback(self) -> None:
        self.assertEqual(app_settings.normalize_settings(None)["new_seller_hours"], 3)
        self.assertEqual(app_settings.normalize_settings({"new_seller_hours": 1})["new_seller_hours"], 3)
        self.assertEqual(app_settings.normalize_settings({"new_seller_hours": 120})["new_seller_hours"], 72)
        s6 = app_settings.normalize_settings({"new_seller_hours": 6})
        self.assertEqual(s6["new_seller_hours"], 6)
        self.assertEqual(s6["new_seller_days"], 1)
        s48 = app_settings.normalize_settings({"new_seller_hours": 48})
        self.assertEqual(s48["new_seller_hours"], 48)
        self.assertEqual(s48["new_seller_days"], 2)
        s_leg = app_settings.normalize_settings({"new_seller_days": 2})
        self.assertEqual(s_leg["new_seller_hours"], 48)
        self.assertEqual(s_leg["new_seller_days"], 2)

    def test_custom_corridors_override_market_filter(self) -> None:
        # Default Proof of Loyalty corridor is (50_000, 300_000)
        ok_def, _ = market_filters.is_sane_market_price("Proof of Loyalty", 350_000)
        self.assertFalse(ok_def)

        custom = app_settings.get_effective_corridors({"price_corridors": {"Proof of Loyalty": [50_000, 400_000]}})
        ok_custom, _ = market_filters.is_sane_market_price("Proof of Loyalty", 350_000, custom_corridors=custom)
        self.assertTrue(ok_custom)
        ok_too_high, reason = market_filters.is_sane_market_price("Proof of Loyalty", 450_000, custom_corridors=custom)
        self.assertFalse(ok_too_high)
        self.assertIn("400,000", reason)


class TestServerSettingsAndTelegramAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = server.DB_PATH
        server.DB_PATH = os.path.join(self._tmp.name, "test_lu4_db.json")
        server._invalidate_db_cache()
        server.write_db(server._default_db())
        self.client = server.app.test_client()

    def tearDown(self) -> None:
        server.DB_PATH = self._orig_db_path
        server._invalidate_db_cache()
        self._tmp.cleanup()

    def test_index_has_settings_tab_and_header_gear(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('id="hdr-settings-btn"', html)
        self.assertIn('id="tab-btn-settings"', html)
        self.assertIn('id="tab-settings"', html)
        self.assertIn('id="set-new-seller-hours"', html)
        self.assertIn("Авто-визначити Chat ID", html)

    def test_get_and_save_settings_persist_to_disk(self) -> None:
        r0 = self.client.get("/api/settings")
        self.assertEqual(r0.status_code, 200)
        d0 = r0.get_json()
        self.assertTrue(d0["ok"])
        self.assertEqual(d0["settings"]["new_seller_hours"], 3)
        self.assertEqual(d0["settings"]["new_seller_days"], 1)
        self.assertIn("proof of loyalty", d0["defaultCorridors"])

        r1 = self.client.post(
            "/api/settings",
            json={
                "settings": {
                    "hud_width": 340,
                    "hud_alpha": 0.80,
                    "new_seller_hours": 12,
                    "broker_hide_fresh": False,
                    "tg_enabled": True,
                    "tg_bot_token": "123:ABC",
                    "tg_chat_id": "999888",
                    "price_corridors": {"Proof of Loyalty": [40000, 420000]},
                }
            },
        )
        self.assertEqual(r1.status_code, 200)
        d1 = r1.get_json()
        self.assertEqual(d1["settings"]["hud_width"], 340)
        self.assertEqual(d1["settings"]["new_seller_hours"], 12)
        self.assertEqual(d1["settings"]["new_seller_days"], 1)
        self.assertFalse(d1["settings"]["broker_hide_fresh"])

        # Re-read directly from disk to verify persistence
        with open(server.DB_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["settings"]["hud_width"], 340)
        self.assertEqual(raw["settings"]["new_seller_hours"], 12)
        self.assertEqual(raw["settings"]["tg_chat_id"], "999888")

        # Market API should now accept Proof of Loyalty at 390,000 due to custom corridor
        rm = self.client.post(
            "/api/market",
            json={"item": "Proof of Loyalty", "type": "Sell", "price": 390000, "qty": 1, "seller": "RealTrader"},
        )
        self.assertEqual(rm.status_code, 200)
        self.assertTrue(rm.get_json()["ok"])

        # Reset restores default 3h freshness window and default corridor -> 390,000 is rejected again
        rr = self.client.post("/api/settings", json={"reset": True})
        self.assertEqual(rr.status_code, 200)
        self.assertEqual(rr.get_json()["settings"]["new_seller_hours"], 3)
        self.assertEqual(rr.get_json()["settings"]["new_seller_days"], 1)

        rm2 = self.client.post(
            "/api/market",
            json={"item": "Proof of Loyalty", "type": "Sell", "price": 390000, "qty": 1, "seller": "RealTrader2"},
        )
        self.assertEqual(rm2.status_code, 400)
        self.assertTrue(rm2.get_json()["rejected"])

    def test_telegram_detect_and_test_endpoints(self) -> None:
        with patch.object(server, "detect_telegram_chat_id", return_value=(True, "777555", "@mybox_uk")):
            r = self.client.post("/api/telegram/detect_chat_id", json={"botToken": "111:TOK", "save": True})
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertEqual(body["chatId"], "777555")
            self.assertEqual(body["label"], "@mybox_uk")

        saved = server.read_db()["settings"]
        self.assertEqual(saved["tg_chat_id"], "777555")

        with patch.object(server, "send_telegram_message", return_value=(True, "Надіслано")):
            rt = self.client.post("/api/telegram/test", json={})
            self.assertEqual(rt.status_code, 200)
            self.assertTrue(rt.get_json()["ok"])

    def test_npc_prices_api_and_catalog_sync_merge(self) -> None:
        import catalog_sync

        # 1. /api/npc_prices saves separately from marketData
        r_save = self.client.post(
            "/api/npc_prices",
            json={"item": "Soul Ore", "id": 1785, "price": 275, "cat": "Supplies", "grade": "NG"},
        )
        self.assertEqual(r_save.status_code, 200)
        self.assertEqual(r_save.get_json()["count"], 1)

        r_get = self.client.get("/api/npc_prices")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.get_json()["map"]["Soul Ore"]["price"], 275)
        self.assertEqual(len(server.read_db()["marketData"]), 0)

        # 2. catalog_sync.merge_catalog_and_ref_bands cleans broken Tier stubs & never injects fake market lots
        mock_db = {
            "catalogItems": [
                {"id": 6001, "name": "Argent Reagent Cache Tier A", "cat": "Alchemy", "grade": "A", "aliases": ["Argent Reagent Cache Tie"]},
                {"id": 0, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "npcPriceVerified": True, "aliases": []},
            ],
            "marketData": [
                {"id": 1, "item": "Argent Reagent Cache Tier A", "type": "Sell", "price": 250, "qty": 100, "seller": "Sellltem"},
                {"id": 2, "item": "Varnish", "type": "Buy", "price": 1200, "qty": 500, "seller": "RealBuyer"},
            ],
        }
        fetched = {
            39455: {"id": 39455, "name": "Ashen Reagent Cache Tier D", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
            39456: {"id": 39456, "name": "Argent Reagent Cache Tier C", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
            1865: {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 0, "aliases": []},
        }
        ref_prices = {39455: [300, 450], 39456: [700, 900], 1865: [1200, 1800]}
        merged_db, ref_bands, stats = catalog_sync.merge_catalog_and_ref_bands(mock_db, fetched, ref_prices)
        names = {c["name"] for c in merged_db["catalogItems"]}
        self.assertIn("Ashen Reagent Cache Tier D", names)
        self.assertIn("Argent Reagent Cache Tier C", names)
        self.assertNotIn("Argent Reagent Cache Tier A", names)
        # Corrupted lot removed, real Varnish lot preserved, zero fake lots injected from ref_prices
        self.assertEqual([m["item"] for m in merged_db["marketData"]], ["Varnish"])
        self.assertEqual(stats["purged_corrupted_lots"], 1)
        # Verified npcPrice preserved on Varnish and real ID linked
        varnish_ci = next(c for c in merged_db["catalogItems"] if c["name"] == "Varnish")
        self.assertEqual(varnish_ci["id"], 1865)
        self.assertEqual(varnish_ci["npcPrice"], 200)
        self.assertTrue(varnish_ci["npcPriceVerified"])
        self.assertIn("ashen reagent cache tier d", ref_bands)

    def test_tavern_sync_known_ids_tasks_and_sold_detection(self) -> None:
        # Seed minimal catalog + 3 consistent live prices for Blessed Spiritshot (C-Grade)
        now_ts = int(time.time())
        db = server.read_db()
        db["catalogItems"] = [
            {"id": 673, "name": "Avadon Shield", "cat": "Armor", "grade": "B", "npcPrice": 286000},
            {"id": 3949, "name": "Blessed Spiritshot (C-Grade)", "cat": "Supplies", "grade": "C", "npcPrice": 0},
            {"id": 2582, "name": "Crimson Sword*Elven Long Sword", "cat": "Weapon", "grade": "C", "npcPrice": 1500000},
        ]
        db["marketData"] = [
            {"id": 1001, "ts": now_ts, "item": "Blessed Spiritshot (C-Grade)", "baseItem": "Blessed Spiritshot (C-Grade)", "variantKey": "base", "type": "Sell", "price": 92, "qty": 5000, "seller": "ShotA"},
            {"id": 1002, "ts": now_ts, "item": "Blessed Spiritshot (C-Grade)", "baseItem": "Blessed Spiritshot (C-Grade)", "variantKey": "base", "type": "Sell", "price": 95, "qty": 5000, "seller": "ShotB"},
            {"id": 1003, "ts": now_ts, "item": "Blessed Spiritshot (C-Grade)", "baseItem": "Blessed Spiritshot (C-Grade)", "variantKey": "base", "type": "Sell", "price": 98, "qty": 5000, "seller": "ShotC"},
        ]
        server.write_db(db)

        # 1. Sync a live scanned Tavern lot (based on real shop_id=848529)
        sync_payload = {
            "server": "Lu4 - Black",
            "source": "page_scan",
            "visibleIds": [848529, 848530],
            "isDefaultPage1": True,
            "lots": [
                {
                    "shopId": 848529,
                    "title": "Темний Ельф — Старійшина Шилен (Lv. 56)",
                    "lvl": 56,
                    "mcPrice": 950,
                    "purchaseUrl": "https://lu4.org/panel/market/purchase-character/848529",
                    "inventoryItems": [
                        {"name": "Adena", "qty": 488430, "tab": "coins"},
                        {"name": "Blessed Spiritshot (C-Grade)", "qty": 2746, "tab": "other"},
                        {"name": "Crimson Sword*Elven Long Sword", "enchant": 6, "grade": "C", "qty": 1, "tab": "weapon"},
                        {"name": "Avadon Shield", "enchant": 0, "grade": "B", "qty": 1, "tab": "armor"},
                        {"name": "Personal Greater Healing Potion", "qty": 50, "tab": "other", "isPersonal": True},
                    ],
                }
            ],
        }
        r_sync = self.client.post("/api/tavern/sync", json=sync_payload)
        self.assertEqual(r_sync.status_code, 200)
        body = r_sync.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["newCount"], 1)
        self.assertIn("848529", body["evaluations"])
        ev = body["evaluations"]["848529"]
        self.assertEqual(ev["confirmedAdena"], 488430)

        # 2. known_ids returns 848529 and /api/tasks contains Avadon Shield (NOT +6 duals!)
        r_known = self.client.get("/api/tavern/known_ids")
        self.assertEqual(r_known.status_code, 200)
        self.assertIn(848529, r_known.get_json()["knownIds"])

        r_tasks = self.client.get("/api/tasks")
        self.assertEqual(r_tasks.status_code, 200)
        t_names = [t["item"] for t in r_tasks.get_json()["tasks"]]
        self.assertIn("Avadon Shield", t_names)
        self.assertNotIn("Crimson Sword*Elven Long Sword", t_names)

        # 3. Defer & Ignore Avadon Shield via /api/tasks/defer and /api/tasks/ignore
        r_def = self.client.post("/api/tasks/defer", json={"item": "Avadon Shield"})
        self.assertEqual(r_def.status_code, 200)
        self.assertTrue(r_def.get_json()["deferred"])
        self.assertTrue(r_def.get_json()["tasks"][0]["deferred"])

        r_ign = self.client.post("/api/tasks/ignore", json={"item": "Avadon Shield"})
        self.assertEqual(r_ign.status_code, 200)
        self.assertNotIn("Avadon Shield", [t["item"] for t in r_ign.get_json()["tasks"]])

        # 4. Disappearance from default page 1 marks 848529 as 'sold'
        r_sold = self.client.post(
            "/api/tavern/sync",
            json={
                "server": "Lu4 - Black",
                "source": "online_poll",
                "visibleIds": [848900, 848800, 848700, 848600, 848500],
                "isDefaultPage1": True,
                "lots": [],
            },
        )
        self.assertEqual(r_sold.status_code, 200)
        self.assertEqual(r_sold.get_json()["soldCount"], 1)
        saved_lot = next(l for l in server.read_db()["tavernLots"] if l.get("shopId") == 848529)
        self.assertEqual(saved_lot["status"], "sold")

        # 5. /api/market stores variant metadata separately from +0 base lot
        r_m0 = self.client.post("/api/market", json={"item": "Crimson Sword*Elven Long Sword", "type": "Sell", "price": 2400000, "qty": 1, "seller": "DualTrader"})
        r_m6 = self.client.post("/api/market", json={"item": "+6 Crimson Sword*Elven Long Sword", "enchant": 6, "type": "Sell", "price": 9200000, "qty": 1, "seller": "DualTrader"})
        self.assertEqual(r_m0.status_code, 200)
        self.assertEqual(r_m6.status_code, 200)
        duals = [m for m in server.read_db()["marketData"] if m.get("baseItem") == "Crimson Sword*Elven Long Sword"]
        self.assertEqual(len(duals), 2)
        self.assertEqual({m["variantKey"] for m in duals}, {"base", "+6"})

    def test_backend_15s_analyzer_ingests_inbox_tags_outliers_and_never_clobbers_concurrent_hud_scan(self) -> None:
        now_ts = int(time.time())
        db = server.read_db()
        db["catalogItems"] = [
            {"id": 2411, "name": "Brigandine Helmet", "cat": "Armor", "grade": "D", "npcPrice": 86100, "crystals": 159},
            {"id": 7883, "name": "Guardian Sword", "cat": "Weapon", "grade": "B", "npcPrice": 0, "crystals": 1346},
        ]
        # 3 normal +0 Brigandine Helmet prices + 1 extreme +0 typo outlier + 1 +4 enchanted Guardian Sword (must NEVER be flagged!)
        db["marketData"] = [
            {"id": now_ts * 1000 + 1, "ts": now_ts, "item": "Brigandine Helmet", "type": "Sell", "price": 170000, "qty": 1, "seller": "SellerA", "source": "tooltip"},
            {"id": now_ts * 1000 + 2, "ts": now_ts, "item": "Brigandine Helmet", "type": "Sell", "price": 180000, "qty": 1, "seller": "SellerB", "source": "tooltip"},
            {"id": now_ts * 1000 + 3, "ts": now_ts, "item": "Brigandine Helmet", "type": "Sell", "price": 185000, "qty": 1, "seller": "SellerC", "source": "tooltip"},
            {"id": now_ts * 1000 + 4, "ts": now_ts, "item": "Brigandine Helmet", "type": "Sell", "price": 99999999, "qty": 1, "seller": "TypoSeller", "source": "tooltip"},
            {"id": now_ts * 1000 + 5, "ts": now_ts, "item": "+4 Guardian Sword", "baseItem": "Guardian Sword", "enchant": 4, "variantKey": "+4", "type": "Sell", "price": 69999555, "qty": 1, "seller": "Pohs0", "source": "tooltip"},
        ]
        server.write_db(db)
        server._ANALYTICS_STATE["last_sig"] = None

        # Simulate raw HUD crash-safe inbox entry not yet merged into lu4_db.json
        inbox_path = server._get_scan_inbox_path()
        with open(inbox_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "id": now_ts * 1000 + 6,
                "ts": now_ts,
                "item": "Brigandine Helmet",
                "baseItem": "Brigandine Helmet",
                "variantKey": "base",
                "type": "Sell",
                "price": 180000,
                "qty": 1,
                "seller": "ColdWater",
                "source": "tooltip",
            }) + "\n")

        # Simulate HUD concurrently writing another brand-new lot to DB_PATH *while* backend computes analytics!
        orig_compute_tasks = server.compute_research_tasks

        def _compute_tasks_with_concurrent_hud_write(cur_db):
            res = orig_compute_tasks(cur_db)
            with open(server.DB_PATH, "r", encoding="utf-8") as rfh:
                live = json.load(rfh)
            live["marketData"].insert(0, {
                "id": (now_ts + 5) * 1000,
                "ts": now_ts + 5,
                "item": "Brigandine Helmet",
                "baseItem": "Brigandine Helmet",
                "variantKey": "base",
                "type": "Sell",
                "price": 160000,
                "qty": 1,
                "seller": "ConcurrentHudSeller",
                "source": "tooltip",
            })
            with open(server.DB_PATH, "w", encoding="utf-8") as wfh:
                json.dump(live, wfh, ensure_ascii=False)
            return res

        with patch.object(server, "compute_research_tasks", side_effect=_compute_tasks_with_concurrent_hud_write):
            res = server.run_backend_analytics_cycle(force=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["ran"])
        self.assertEqual(res["inboxMerged"], 1)
        self.assertGreaterEqual(res["flaggedOutliers"], 1)
        self.assertFalse(os.path.exists(inbox_path))

        after = server.read_db()
        by_seller = {m.get("seller"): m for m in after["marketData"]}
        # Every single lot MUST remain in marketData — ZERO deletions, including concurrent HUD scan & inbox scan!
        self.assertIn("ColdWater", by_seller)
        self.assertIn("ConcurrentHudSeller", by_seller)
        self.assertIn("TypoSeller", by_seller)
        self.assertIn("Pohs0", by_seller)
        # Outlier tagged as metadata only; +4 enchanted Guardian Sword NEVER flagged!
        self.assertEqual(by_seller["TypoSeller"]["backendPriceFlag"], "outlier")
        self.assertEqual(by_seller["ColdWater"]["backendPriceFlag"], "ok")
        self.assertEqual(by_seller["Pohs0"]["backendPriceFlag"], "ok")
        # Standalone +4 Guardian Sword auto-registered into catalogItems
        self.assertTrue(any(c.get("name") == "+4 Guardian Sword" for c in after["catalogItems"]))
        self.assertGreater(int(after.get("lastBackendAnalysisTs") or 0), 0)

        # Verify status & on-demand endpoints
        r_st = self.client.get("/api/analytics/status")
        self.assertEqual(r_st.status_code, 200)
        self.assertEqual(r_st.get_json()["intervalSec"], 15.0)
        r_run = self.client.post("/api/analytics/run", json={"force": False})
        self.assertEqual(r_run.status_code, 200)
        self.assertFalse(r_run.get_json()["ran"])

        # Tooltip npcPrice populates catalogItems[].npcPrice as unverified (never setting npcPriceVerified=True)
        db2 = server.read_db()
        db2["catalogItems"].append({"id": 7777, "name": "Test Armor Piece", "cat": "Armor", "grade": "D", "npcPrice": 0})
        db2["marketData"].insert(0, {
            "id": (now_ts + 20) * 1000,
            "ts": now_ts + 20,
            "item": "Test Armor Piece",
            "baseItem": "Test Armor Piece",
            "variantKey": "base",
            "type": "Sell",
            "price": 120000,
            "qty": 1,
            "seller": "ArmorGuy",
            "npcPrice": 86100,
            "source": "tooltip",
        })
        server.write_db(db2)
        server.run_backend_analytics_cycle(force=True)
        after2 = server.read_db()
        ci_armor = next(c for c in after2["catalogItems"] if c.get("name") == "Test Armor Piece")
        self.assertEqual(ci_armor["npcPrice"], 86100)
        self.assertFalse(bool(ci_armor.get("npcPriceVerified")))

        # Website displays shop price column + unverified shop price badge + escapes '<...>' in modal title
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertIn("getItemShopPriceInfo", html_txt)
        self.assertIn("🏪 Ціна в магазині", html_txt)
        self.assertIn("Магазин (неперев.)", html_txt)
        self.assertIn("escHtml(catItem.name)", html_txt)
        self.assertIn("SIGNAL_MAX_AGE_HOURS = 72", html_txt)
        self.assertIn("🕰️ Стара ціна", html_txt)

    def test_20_lot_cap_npc_crystal_price_calc_and_3day_signal_cutoff(self) -> None:
        from enrich_images_and_uk import compute_trade_signals

        now_ts = int(time.time())
        # 1. Per-item 20-lot cap: never deletes by age when <= 20; evicts ONLY oldest when > 20!
        lots = [
            {
                "id": (now_ts - 86400 * (30 - i)) * 1000,
                "ts": now_ts - 86400 * (30 - i),  # up to 30 days old!
                "item": "Varnish",
                "baseItem": "Varnish",
                "variantKey": "base",
                "type": "Sell",
                "price": 1000 + i,
                "qty": 10,
                "seller": f"Seller{i:02d}",
                "source": "tooltip",
            }
            for i in range(20)
        ]
        # Separate Buy lot (even 25 days old) has its own 20-lot cap
        lots.append({
            "id": (now_ts - 86400 * 25) * 1000,
            "ts": now_ts - 86400 * 25,
            "item": "Varnish",
            "baseItem": "Varnish",
            "variantKey": "base",
            "type": "Buy",
            "price": 900,
            "qty": 100,
            "seller": "OldBuyer",
            "source": "tooltip",
        })
        self.assertEqual(market_filters.prune_excess_lots_per_item(lots, 20), 0)
        self.assertEqual(len(lots), 21)

        # Add 2 newer Sell lots (total 22 Sell lots) -> ONLY the 2 oldest Sell lots (Seller00, Seller01) are evicted!
        for j in (20, 21):
            lots.insert(0, {
                "id": (now_ts + j) * 1000,
                "ts": now_ts + j,
                "item": "Varnish",
                "baseItem": "Varnish",
                "variantKey": "base",
                "type": "Sell",
                "price": 1050 + j,
                "qty": 50,
                "seller": f"Seller{j:02d}",
                "source": "tooltip",
            })
        evicted = market_filters.prune_excess_lots_per_item(lots, 20)
        self.assertEqual(evicted, 2)
        sell_sellers = {m["seller"] for m in lots if m["type"] == "Sell"}
        self.assertEqual(len(sell_sellers), 20)
        self.assertNotIn("Seller00", sell_sellers)
        self.assertNotIn("Seller01", sell_sellers)
        self.assertIn("Seller21", sell_sellers)
        self.assertTrue(any(m["seller"] == "OldBuyer" for m in lots))

        # 2. Cheapest NPC Crystal (D-Grade) calculation ignores OCR glitches (Scale Mail 123a, Cestus 136.5k/582)
        db = server.read_db()
        db["catalogItems"] = [
            {"id": 1458, "name": "Crystal (D-Grade)", "cat": "Crafting", "grade": "D", "npcPrice": 650},
            {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200},
        ]
        db["npcShopPrices"] = {
            "Scale Mail": {"item": "Scale Mail", "price": 123, "crystals": 189, "grade": "D", "currency": "Adena"},
            "Cestus": {"item": "Cestus", "price": 136500, "crystals": 582, "grade": "D", "currency": "Adena"},
            "Crafted Leather Gloves": {"item": "Crafted Leather Gloves", "price": 19320, "crystals": 30, "grade": "D", "currency": "Adena"},
            "Puma Skin Gaiters": {"item": "Puma Skin Gaiters", "price": 36120, "crystals": 56, "grade": "D", "currency": "Adena"},
            "Aspis": {"item": "Aspis", "price": 32280, "crystals": 50, "grade": "D", "currency": "Adena"},
        }
        # 3. 4-day-old profitable pair must STAY in DB, but NEVER produce trade signals (strict 3-day cutoff!)
        old_4d = now_ts - 96 * 3600
        db["marketData"] = [
            {"id": old_4d * 1000 + 1, "ts": old_4d, "item": "Varnish", "type": "Sell", "price": 1000, "qty": 100, "seller": "OldSeller", "source": "tooltip"},
            {"id": old_4d * 1000 + 2, "ts": old_4d, "item": "Varnish", "type": "Buy", "price": 1500, "qty": 100, "seller": "OldBuyer2", "source": "tooltip"},
        ]
        server.write_db(db)
        server.run_backend_analytics_cycle(force=True)
        after = server.read_db()

        # Crystal (D-Grade) derived shop price = 644a from Crafted Leather Gloves
        self.assertEqual(after["npcShopPrices"]["Crystal (D-Grade)"]["price"], 644)
        self.assertIn("Crafted Leather Gloves", after["npcShopPrices"]["Crystal (D-Grade)"]["derivedFrom"])
        ci_cry_d = next(c for c in after["catalogItems"] if c["name"] == "Crystal (D-Grade)")
        self.assertEqual(ci_cry_d["npcPrice"], 644)
        self.assertTrue(ci_cry_d["npcPriceVerified"])

        # 4-day-old Varnish lots remain intact in marketData, while signals are empty even with max_age_hours=0!
        self.assertEqual(len(after["marketData"]), 2)
        self.assertEqual(compute_trade_signals(after, max_age_hours=0), [])

        # 4. Regression guard: running backend cycle 3x in a row on SA weapon ('Soulfire Dirk Acumen [Acumen]')
        #    MUST NEVER duplicate the same lot!
        after["marketData"].insert(0, {
            "id": 1795394214771,
            "ts": now_ts,
            "item": "Soulfire Dirk Acumen [Acumen]",
            "baseItem": "Soulfire Dirk Acumen",
            "enchant": 0,
            "sa": "",
            "variantKey": "SA: Acumen",
            "type": "Sell",
            "price": 6000000,
            "qty": 1,
            "seller": "Torgarien",
            "source": "tooltip",
        })
        server.write_db(after)
        for _ in range(3):
            server.run_backend_analytics_cycle(force=True)
        final_sa = [m for m in server.read_db()["marketData"] if "soulfire dirk" in str(m.get("item", "")).lower()]
        self.assertEqual(len(final_sa), 1)

    def test_signal_history_ledger_api_profit_stats_and_fixed_wiki_links(self) -> None:
        now_ts = int(time.time())
        # 1. Record 1 successful flip today (+50,000a), 1 successful crystal deal 5 days ago (+120,000a),
        #    and 1 missed signal today (0a)
        r1 = self.client.post(
            "/api/signals/history",
            json={
                "status": "success",
                "kind": "flip",
                "item": "Blessed Scroll: Enchant Armor (D-Grade)",
                "buyPrice": 100000,
                "sellPrice": 102000,
                "qty": 25,
                "profitUnit": 2000,
                "totalProfit": 50000,
                "buySeller": "AndyMarik",
                "sellBuyer": "godhand",
                "ts": now_ts - 3600,
            },
        )
        self.assertEqual(r1.status_code, 200)
        e1_id = r1.get_json()["entry"]["id"]

        r2 = self.client.post(
            "/api/signals/history",
            json={
                "status": "success",
                "kind": "crystal",
                "item": "Brigandine Helmet",
                "buyPrice": 100000,
                "sellPrice": 220000,
                "qty": 1,
                "profitUnit": 120000,
                "totalProfit": 120000,
                "buySeller": "ColdWater",
                "sellBuyer": "CryBuyer",
                "ts": now_ts - 5 * 86400,
            },
        )
        self.assertEqual(r2.status_code, 200)

        r3 = self.client.post(
            "/api/signals/history",
            json={
                "status": "missed",
                "kind": "flip",
                "item": "Varnish",
                "buyPrice": 900,
                "sellPrice": 1200,
                "qty": 1,
                "profitUnit": 300,
                "totalProfit": 9999,  # backend MUST force 0 profit on missed!
                "buySeller": "GoneShop",
                "sellBuyer": "BuyerA",
                "ts": now_ts - 1800,
            },
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.get_json()["entry"]["totalProfit"], 0)

        # 2. Verify period stats (today vs week vs allTime)
        r_get = self.client.get("/api/signals/history")
        self.assertEqual(r_get.status_code, 200)
        st = r_get.get_json()["stats"]
        self.assertEqual(st["today"]["profit"], 50000)
        self.assertEqual(st["today"]["successCount"], 1)
        self.assertEqual(st["today"]["missedCount"], 1)
        self.assertEqual(st["week"]["profit"], 170000)
        self.assertEqual(st["week"]["successCount"], 2)
        self.assertEqual(st["allTime"]["profit"], 170000)
        self.assertAlmostEqual(st["allTime"]["successRatePct"], 66.7, places=1)

        # 3. Backend 15s cycle MUST preserve signalHistory intact!
        server.run_backend_analytics_cycle(force=True)
        self.assertEqual(len(server.read_db().get("signalHistory") or []), 3)

        # 4. Delete single history entry works and recalculates stats
        r_del = self.client.delete(f"/api/signals/history/{e1_id}")
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(r_del.get_json()["stats"]["today"]["profit"], 0)
        self.assertEqual(r_del.get_json()["stats"]["allTime"]["profit"], 120000)

        # 5. Website wiki/lu4.click link fixes & dedicated Signals tab presence
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertNotIn('href="https://lu4.click/items/"', html_txt)
        self.assertIn("buildItemExternalLinks", html_txt)
        self.assertIn("https://lu4.store/black/item/", html_txt)
        self.assertIn('id="tab-signals"', html_txt)
        self.assertIn("completeArbSignal", html_txt)
        self.assertIn("failArbSignal", html_txt)
        self.assertIn("renderSignalsPage", html_txt)

    def test_website_clickable_nicks_everywhere_and_no_macro_columns(self) -> None:
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        # No overflowing Macro columns anywhere in tables
        self.assertNotIn("<th>Макрос</th>", html_txt)
        self.assertNotIn("<th>Макрос у гру</th>", html_txt)
        # No redundant player /target buttons in Item Modal, Spoiler, Clan Basket, or All-Lots table
        self.assertNotIn(">${escHtml(o.seller)}</button>", html_txt)
        self.assertNotIn("/target ${escHtml(o.seller)}</button>", html_txt)
        self.assertNotIn("🎯 /target ${escHtml(stats.maxBuy.seller)}", html_txt)
        self.assertNotIn("/target ${escHtml(b.seller)}</button>", html_txt)
        self.assertNotIn("/target ${seller.seller}</button>", html_txt)
        # All character/trader nicknames rendered via nickLinkHtml(...)
        for expected in (
            "nickLinkHtml(o.seller)",
            "nickLinkHtml(stats.maxBuy.seller)",
            "nickLinkHtml(stats.minSell.seller)",
            "nickLinkHtml(m.seller)",
            "nickLinkHtml(s.seller)",
            "nickLinkHtml(b.seller)",
            "nickLinkHtml(seller.seller)",
            "nickLinkHtml(sel.minSell.seller)",
            "nickLinkHtml(sel.maxBuy.seller)",
            "nickLinkHtml(r.buySeller)",
            "nickLinkHtml(r.sellBuyer)",
        ):
            self.assertIn(expected, html_txt, f"Expected clickable nickname helper {expected} in index.html")

    def test_atomic_db_writes_unique_temp_and_catalog_full_width_search(self) -> None:
        import glob
        import threading

        errors = []

        def _writer(wid: int) -> None:
            try:
                for step in range(4):
                    d = server.read_db()
                    d.setdefault("marketData", []).insert(
                        0,
                        {
                            "id": int(time.time() * 1000) + wid * 100 + step,
                            "ts": int(time.time()),
                            "item": f"Iron Ore",
                            "type": "Sell",
                            "price": 270 + wid,
                            "qty": 100,
                            "seller": f"TraderW{wid}_{step}",
                        },
                    )
                    server.write_db(d)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
        self.assertEqual(errors, [], f"Concurrent atomic DB writes raised errors: {errors}")
        leftover_tmps = glob.glob(server.DB_PATH + "*.tmp")
        self.assertEqual(leftover_tmps, [], f"Orphan temp files left behind: {leftover_tmps}")
        final_db = server.read_db()
        self.assertIsInstance(final_db.get("marketData"), list)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertIn('id="catalog-search-bar"', html_txt)
        self.assertIn('id="market-search-count"', html_txt)
        self.assertIn('id="catalog-load-more"', html_txt)
        self.assertIn('onclick="clearMarketSearch()"', html_txt)
        self.assertIn('value="newest"', html_txt)
        self.assertIn('id="btn-force-sync"', html_txt)
        self.assertIn("syncFromServer(false)", html_txt)
        self.assertIn("6000", html_txt)
        self.assertIn("function fmtAgeTagHtml", html_txt)
        # Ensure stale badge no longer duplicates the 24h..72h hourglass right next to fmtAgeTagHtml
        stale_fn = html_txt.split("function getLotStaleBadgeHtml", 1)[1].split("const CRYSTAL_ITEM_BY_GRADE", 1)[0]
        self.assertNotIn("⏳ ${fmtAgeUk(m)}", stale_fn)
        # Rare & Epic variant UI support on website
        self.assertIn("function normalizeRarityJs", html_txt)
        self.assertIn("✨ RARE", html_txt)
        self.assertIn("👑 EPIC", html_txt)
        self.assertIn("rareEffect", html_txt)

    def test_backend_keeps_rare_and_normal_lots_separate_without_outlier_flag(self) -> None:
        now_ts = int(time.time())
        db = server.read_db()
        db["catalogItems"] = [
            {"id": 864, "name": "Earring of Black Ore", "cat": "Accessory", "grade": "B", "npcPrice": 711000, "crystals": 95},
        ]
        db["marketData"] = [
            {"id": now_ts * 1000 + 1, "ts": now_ts, "item": "Earring of Black Ore", "type": "Sell", "price": 6500000, "qty": 1, "seller": "neeko", "source": "tooltip"},
            {"id": now_ts * 1000 + 2, "ts": now_ts, "item": "Earring of Black Ore", "type": "Sell", "price": 6000000, "qty": 1, "seller": "Guamacho", "source": "tooltip"},
            {"id": now_ts * 1000 + 3, "ts": now_ts, "item": "Earring of Black Ore", "type": "Sell", "price": 7000000, "qty": 1, "seller": "JustTraderka", "source": "tooltip"},
            {
                "id": now_ts * 1000 + 4,
                "ts": now_ts,
                "item": "Earring of Black Ore [Rare]",
                "baseItem": "Earring of Black Ore",
                "rarity": "Rare",
                "rareEffect": "Shock/Mental Resistance +4%.",
                "variantKey": "Rare",
                "itemId": 11578,
                "type": "Sell",
                "price": 30000000,
                "qty": 1,
                "seller": "JustTraderka",
                "source": "tooltip",
            },
        ]
        server.write_db(db)
        server._ANALYTICS_STATE["last_sig"] = None
        res = server.run_backend_analytics_cycle(force=True)
        self.assertTrue(res["ok"])
        after = server.read_db()
        jt_lots = [m for m in after["marketData"] if m.get("seller") == "JustTraderka"]
        self.assertEqual(len(jt_lots), 2)
        by_vk = {m["variantKey"]: m for m in jt_lots}
        self.assertEqual(by_vk["base"]["price"], 7000000)
        self.assertEqual(by_vk["Rare"]["price"], 30000000)
        self.assertEqual(by_vk["Rare"]["backendPriceFlag"], "ok")
        rare_ci = next(c for c in after["catalogItems"] if c.get("name") == "Earring of Black Ore [Rare]")
        self.assertEqual(rare_ci["id"], 11578)
        self.assertEqual(rare_ci["rarity"], "Rare")


if __name__ == "__main__":
    unittest.main()
