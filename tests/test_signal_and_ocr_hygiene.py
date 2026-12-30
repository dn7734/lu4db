import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(ROOT_DIR, "app")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import lu4_hud_overlay as hud_mod  # noqa: E402
import market_filters  # noqa: E402
import server  # noqa: E402


class TestSignalPinningAndOcrHygiene(unittest.TestCase):
    def test_is_plausible_item_name_rejects_chat_bleed_and_clips(self) -> None:
        for bad in (
            "n adena if you let me",
            "Sealed Helm of Nightm",
            "+7 Sealed Helm of Nightm",
            "sealed Helm of Nightn Head staff [Acumen]",
            "TobinFrost: WTT TYR 66 FOR DAGGER",
            "Enter to Chat",
            "Assist Manager",
            "Detailed Info",
            "Sell Refund",
            "Weig",
        ):
            self.assertFalse(market_filters.is_plausible_item_name(bad), f"Should reject {bad!r}")

        for good in (
            "Recipe: Sealed Majestic Boots(60%)",
            "Sealed Helm of Nightmare Design",
            "Zubei's Breastplate",
            "+4 Blue Wolf Breastplate",
            "Blue Wolf Tunic [Rare]",
            "Amulet: Chant of Combat",
            "Crystal (B-Grade)",
        ):
            self.assertTrue(market_filters.is_plausible_item_name(good), f"Should accept {good!r}")

    def test_tooltip_parses_recipe_percent_and_comma_id_and_rejects_chat_bleed(self) -> None:
        cat = [
            {"id": 5382, "name": "Recipe: Sealed Majestic Boots 60", "cat": "Recipe", "grade": "NG", "npcPrice": 35200},
            {"id": 6, "name": "n adena if you let me", "cat": "Supplies", "grade": "NG", "npcPrice": 52000},
        ]
        lines_ok = [
            "Private Store: Adena (Sell) - Jol",
            "Recipe: Sealed Majestic Boots(60%) (1)",
            "Price : 1,050,000 Adena",
            "(For Each 1 Million 50 Thousand Adena)",
            "ID: 5,382",
            "Price (adena): 35,200",
        ]
        off = hud_mod.extract_tooltip_offer(lines_ok, catalog_items=cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off)
        self.assertEqual(off["item"], "Recipe: Sealed Majestic Boots 60")
        self.assertEqual(off["itemId"], 5382)
        self.assertEqual(off["price"], 1050000)

        lines_bad = [
            "Private Store: Adena (Sell) - Jol",
            "n adena if you let me (2)",
            "Price : 500,000 Adena",
            "ID: 6",
        ]
        self.assertIsNone(hud_mod.extract_tooltip_offer(lines_bad, catalog_items=cat, check_sanity=False, allow_unknown=True))

    def test_hud_signal_only_banner_pinned_and_dual_dismiss_tombstones(self) -> None:
        import time
        import tkinter as tk

        now_ts = int(time.time())
        app = object.__new__(hud_mod.LU4HudOverlay)
        app.root = tk.Tk()
        app.root.withdraw()
        try:
            app._hud_width = 340
            app.body = tk.Frame(app.root)
            app.body.pack()
            app.tabs = tk.Frame(app.body)
            app.tabs.pack()
            app.status_var = tk.StringVar(value="")
            app.settings = {"show_mission_banner": False, "craft_hints_enabled": True}
            app.db = {
                "catalogItems": [{"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200}],
                "marketData": [
                    {"id": 10001, "ts": now_ts, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Sell", "price": 900, "qty": 10, "seller": "SellerA"},
                    {"id": 10002, "ts": now_ts, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Buy", "price": 1200, "qty": 10, "seller": "BuyerB"},
                    {"id": 10003, "ts": now_ts, "item": "Coal", "baseItem": "Coal", "variantKey": "base", "type": "Sell", "price": 500, "qty": 10, "seller": "SellerC"},
                ],
            }
            app._deal_target_nick = None
            app._deal_sell_nick = None
            app._deal_buy_nick = None
            app._deal_sell_entry = None
            app._deal_buy_entry = None
            app._deal_dismiss_entry = None
            app.deal_alert_frame = tk.Frame(app.body)
            app.deal_alert_lbl = tk.Label(app.deal_alert_frame, text="")
            app.deal_alert_lbl.pack()
            app.deal_btns_row = tk.Frame(app.deal_alert_frame)
            app.deal_btns_row.pack()
            app.deal_sell_btn = tk.Button(app.deal_btns_row, text="")
            app.deal_sell_btn.pack(side=tk.LEFT)
            app.deal_dismiss_sell_btn = tk.Button(app.deal_btns_row, text="✕")
            app.deal_dismiss_sell_btn.pack(side=tk.LEFT)
            app.deal_dismiss_btn = app.deal_dismiss_sell_btn
            app.deal_buy_btn = tk.Button(app.deal_btns_row, text="")
            app.deal_buy_btn.pack(side=tk.LEFT)
            app.deal_dismiss_buy_btn = tk.Button(app.deal_btns_row, text="✕")
            app.deal_dismiss_buy_btn.pack(side=tk.LEFT)

            # Scanning a non-signal item ("Coal") MUST keep the active Varnish signal pinned!
            app._evaluate_lot_alert("Coal", play_sound=False)
            self.assertIn("Varnish", app.deal_alert_lbl.cget("text"))
            self.assertEqual(app.deal_alert_frame.winfo_manager(), "pack")

            # Dismissing Buyer side removes BuyerB (10002), records tombstone, and hides banner since 0 signals remain
            with patch.object(app, "_save_db"):
                app._dismiss_hud_deal_side("buy")
            self.assertIn(10002, app.db.get("deletedLotIds", []))
            self.assertNotIn(10002, [m["id"] for m in app.db["marketData"]])
            self.assertEqual(app.deal_alert_frame.winfo_manager(), "")
        finally:
            app.root.destroy()

    def test_server_delete_market_tombstones_and_index_html_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            tmp_db = os.path.join(tmpd, "lu4_db.json")
            orig_db = server.DB_PATH
            try:
                server.DB_PATH = tmp_db
                server._DB_CACHE["mtime"] = -1.0
                server._DB_CACHE["text"] = None
                server._SECTION_CACHE["mtime"] = -1.0
                server._SECTION_CACHE["parts"] = {}
                server.write_db({
                    "version": 2,
                    "catalogItems": [{"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG"}],
                    "marketData": [
                        {"id": 999111, "ts": 1700000000, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Buy", "price": 1200, "qty": 5, "seller": "BuyerX"}
                    ],
                })
                client = server.app.test_client()
                res = client.delete("/api/market/999111")
                self.assertEqual(res.status_code, 200)
                db_after = server.read_db()
                self.assertIn(999111, db_after.get("deletedLotIds", []))
                self.assertEqual(db_after["marketData"], [])
            finally:
                server.DB_PATH = orig_db

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("const _recentlyDeletedIds = new Set()", html)
        self.assertIn("Нема у продавця", html)
        self.assertIn("Нема у скупника", html)

    def test_extract_tooltip_offer_recovers_dropped_first_digit(self) -> None:
        catalog = [
            {"id": 6353, "name": "Sealed Dark Crystal Gloves", "cat": "Armor", "grade": "A"},
            {"id": 1882, "name": "Leather", "cat": "Crafting", "grade": "NG"},
        ]
        # 1) Missing leading '2' on Price line recovered via (For Each 23 Million Adena)
        res1 = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Sell) - TestTrader",
                "Sealed Dark Crystal Gloves [A]",
                "Price : 3,000,000 Adena",
                "(For Each 23 Million Adena)",
            ],
            catalog_items=catalog,
            check_sanity=False,
            allow_unknown=True,
        )
        self.assertIsNotNone(res1)
        self.assertEqual(res1["price"], 23000000)

        # 2) Leading comma after colon recovered via (For Each 1 Million 50 Thousand Adena)
        res2 = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Sell) - TestTrader",
                "Sealed Dark Crystal Gloves [A]",
                "Price : ,050,000 Adena",
                "(For Each 1 Million 50 Thousand Adena)",
            ],
            catalog_items=catalog,
            check_sanity=False,
            allow_unknown=True,
        )
        self.assertIsNotNone(res2)
        self.assertEqual(res2["price"], 1050000)

        # 3) Stackable item: Unit Price missing leading '1' recovered from Total Price / Quantity
        res3 = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Sell) - TestTrader",
                "Leather (10)",
                "Unit Price : 500 Adena",
                "Total Price : 15,000 Adena",
                "Quantity : 10",
            ],
            catalog_items=catalog,
            check_sanity=False,
            allow_unknown=True,
        )
        self.assertIsNotNone(res3)
        self.assertEqual(res3["price"], 1500)

    def test_tavern_excludes_shots_from_character_evaluation(self) -> None:
        import time
        import tavern_engine

        now_ts = int(time.time())
        db = {
            "catalogItems": [
                {"id": 3950, "name": "Blessed Spiritshot (B-Grade)", "cat": "Supplies", "grade": "B", "price": 500},
                {"id": 1463, "name": "Soulshot: D-grade", "cat": "Supplies", "grade": "D", "price": 20},
                {"id": 1806, "name": "Recipe: Soulshot (C-Grade)", "cat": "Recipe", "grade": "C", "price": 10000},
                {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "price": 200},
            ],
            "marketData": [
                {"id": 101, "ts": now_ts, "item": "Blessed Spiritshot (B-Grade)", "baseItem": "Blessed Spiritshot (B-Grade)", "variantKey": "base", "type": "Buy", "price": 450, "qty": 10000, "seller": "ShotBuyer1"},
                {"id": 102, "ts": now_ts, "item": "Blessed Spiritshot (B-Grade)", "baseItem": "Blessed Spiritshot (B-Grade)", "variantKey": "base", "type": "Buy", "price": 450, "qty": 10000, "seller": "ShotBuyer2"},
                {"id": 103, "ts": now_ts, "item": "Blessed Spiritshot (B-Grade)", "baseItem": "Blessed Spiritshot (B-Grade)", "variantKey": "base", "type": "Buy", "price": 450, "qty": 10000, "seller": "ShotBuyer3"},
                {"id": 201, "ts": now_ts, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Buy", "price": 500, "qty": 100, "seller": "VarnishBuyer1"},
                {"id": 202, "ts": now_ts, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Buy", "price": 500, "qty": 100, "seller": "VarnishBuyer2"},
                {"id": 203, "ts": now_ts, "item": "Varnish", "baseItem": "Varnish", "variantKey": "base", "type": "Buy", "price": 500, "qty": 100, "seller": "VarnishBuyer3"},
                {"id": 301, "ts": now_ts, "item": "Recipe: Soulshot (C-Grade)", "baseItem": "Recipe: Soulshot (C-Grade)", "variantKey": "base", "type": "Buy", "price": 12000, "qty": 2, "seller": "RecBuyer1"},
                {"id": 302, "ts": now_ts, "item": "Recipe: Soulshot (C-Grade)", "baseItem": "Recipe: Soulshot (C-Grade)", "variantKey": "base", "type": "Buy", "price": 12000, "qty": 2, "seller": "RecBuyer2"},
                {"id": 303, "ts": now_ts, "item": "Recipe: Soulshot (C-Grade)", "baseItem": "Recipe: Soulshot (C-Grade)", "variantKey": "base", "type": "Buy", "price": 12000, "qty": 2, "seller": "RecBuyer3"},
            ],
        }
        lot = {
            "shopId": 777001,
            "title": "CharWithShots",
            "mcPrice": 100,
            "inventoryItems": [
                {"name": "Blessed Spiritshot (B-Grade)", "qty": 5000},
                {"name": "Soulshot: D-grade", "qty": 10000},
                {"name": "Recipe: Soulshot (C-Grade)", "qty": 1},
                {"name": "Varnish", "qty": 10},
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(lot, db)
        by_name = {r["name"]: r for r in ev["items"]}
        self.assertEqual(by_name["Blessed Spiritshot (B-Grade)"]["confirmedAdena"], 0)
        self.assertEqual(by_name["Blessed Spiritshot (B-Grade)"]["estimatedAdena"], 0)
        self.assertEqual(by_name["Blessed Spiritshot (B-Grade)"]["priceSource"], "🔋 соски (не врахов.)")
        self.assertEqual(by_name["Soulshot: D-grade"]["confirmedAdena"], 0)
        self.assertEqual(by_name["Recipe: Soulshot (C-Grade)"]["confirmedAdena"], 12000)
        self.assertEqual(by_name["Varnish"]["confirmedAdena"], 500 * 10)
        # Recipes and raw materials are excluded from lot-level gear/Will valuation
        self.assertEqual(ev["confirmedAdena"], 0)

    def test_index_html_has_sortable_table_hooks(self) -> None:
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        for token in (".sortable-th", "_catalogColSort", "_lotsColSort", "_dbColSort", "decorateSortableTables"):
            self.assertIn(token, html)

    def test_capture_and_ocr_worker_no_name_error_on_hover_and_normal(self) -> None:
        import queue
        from PIL import Image

        app = object.__new__(hud_mod.LU4HudOverlay)
        app._ocr_result_q = queue.Queue()
        app._active_scan_hover_only = True
        app._last_mkt_ocr_ts = 0.0
        app._last_broker_ocr_ts = 0.0
        app._last_chat_ocr_ts = 0.0
        app._prev_chat_thumb = None
        app._prev_broker_thumb = None
        app._prev_cursor_pos = None
        app._prev_mkt_thumb = None

        fake_img = Image.new("RGB", (600, 400), (10, 20, 30))
        with patch.object(hud_mod, "_save_ocr_bmp_safe", side_effect=lambda im, p: p), \
             patch.object(hud_mod, "find_lu4_window", return_value=("LU4 - Test", (0, 0, 600, 400))), \
             patch.object(hud_mod, "_get_cursor_pos_physical", return_value=(300, 200)), \
             patch.object(app, "_run_persistent_ocr", return_value=(["Test Line"], "", 0)), \
             patch.object(app, "_run_persistent_ocr_boxes", return_value=([], [], "", 0)):
            app._ocr_worker("market", "TestTarget", fake_img.copy())
            msg1 = app._ocr_result_q.get_nowait()
            self.assertEqual(msg1[0], "done")
            self.assertEqual(msg1[4], 0, f"Unexpected OCR error: {msg1[3]}")

            with patch.object(hud_mod.ImageGrab, "grab", return_value=fake_img.copy()):
                app._capture_and_ocr_worker(
                    mode="market",
                    is_auto=True,
                    want_chat=False,
                    want_broker=False,
                    restore_hud=False,
                )
            msg2 = app._ocr_result_q.get_nowait()
            self.assertEqual(msg2[0], "done")
            self.assertEqual(msg2[4], 0, f"Unexpected capture OCR error: {msg2[3]}")

    def test_tavern_extension_versioning_and_rules(self) -> None:
        import json
        import re

        root_dir = os.path.dirname(APP_DIR)
        mf_path = os.path.join(root_dir, "tavern_extension", "manifest.json")
        cs_path = os.path.join(root_dir, "tavern_extension", "content.js")
        gemini_path = os.path.join(root_dir, "GEMINI.md")

        with open(mf_path, "r", encoding="utf-8") as fh:
            mf = json.load(fh)
        ver = str(mf.get("version") or "")
        ver_name = str(mf.get("version_name") or "")
        self.assertRegex(ver, r"^\d+\.\d+\.\d+$")
        self.assertRegex(ver_name, rf"^{re.escape(ver)}\s+\(\d{{4}}-\d{{2}}-\d{{2}}\)$")

        with open(cs_path, "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("getManifest", cs)
        self.assertIn("lu4-ext-version", cs)
        self.assertIn("`${jackpotIcon}${bodyMc} MC · ${itemCnt} предм.`", cs)
        self.assertIn("lu4-enchant-plus", cs)
        self.assertIn("hasEnchantedGear", cs)
        self.assertIn("▶ Авто (2-3с)", cs)
        self.assertNotIn("в Завд. HUD`", cs)

        with open(gemini_path, "r", encoding="utf-8") as fh:
            gm = fh.read()
        self.assertIn("tavern_extension/", gm)
        self.assertIn("version_name", gm)

    def test_deal_alert_repeats_beep_every_3s_for_60s_and_stops_on_action(self) -> None:
        import time

        app = object.__new__(hud_mod.LU4HudOverlay)
        scheduled = []
        cancelled = []
        beeps = []

        class _FakeRoot:
            def after(self, ms, fn):
                aid = f"aid_{len(scheduled) + 1}"
                scheduled.append((aid, ms, fn))
                return aid

            def after_cancel(self, aid):
                cancelled.append(aid)

        class _FakeFrame:
            def winfo_manager(self):
                return "pack"

        app.root = _FakeRoot()
        app.deal_alert_frame = _FakeFrame()
        app.settings = {"deal_sound_enabled": True, "hud_only_when_lu4_running": True}
        app._is_lu4_running = lambda: True
        app._play_deal_alert_beep = lambda: beeps.append(time.monotonic())

        app._start_deal_alert_repeat(duration_sec=60.0, interval_ms=3000)
        self.assertEqual(len(beeps), 1)
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][1], 3000)
        self.assertGreater(app._deal_beep_until, time.monotonic() + 55.0)

        # Simulate next 3s tick while signal banner is still visible
        scheduled[0][2]()
        self.assertEqual(len(beeps), 2)
        self.assertEqual(len(scheduled), 2)

        # Stopping (e.g. user clicked /target or dismissed signal) cancels pending timer and silences ticks
        app._stop_deal_alert_repeat()
        self.assertIn("aid_2", cancelled)
        app._tick_deal_alert_repeat(3000)
        self.assertEqual(len(beeps), 2)

    def test_tavern_enchanted_gear_plus_flag_and_ui_hooks(self) -> None:
        import tavern_engine

        db = {
            "catalogItems": [
                {"id": 2400, "name": "Blue Wolf Boots", "cat": "Armor", "grade": "B"},
                {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG"},
            ],
            "marketData": [],
        }
        lot_ench = {
            "shopId": 888001,
            "title": "CharWithEnch",
            "mcPrice": 500,
            "inventoryItems": [
                {"name": "Blue Wolf Boots", "enchant": 3, "qty": 1},
                {"name": "Varnish", "qty": 5},
            ],
        }
        ev_ench = tavern_engine.evaluate_tavern_lot(lot_ench, db)
        self.assertTrue(ev_ench["hasEnchantedGear"])
        self.assertEqual(ev_ench["enchantedGearCount"], 1)
        self.assertIn("+3 Blue Wolf Boots", ev_ench["enchantedGearPreview"])

        lot_plain = {
            "shopId": 888002,
            "title": "CharPlain",
            "mcPrice": 500,
            "inventoryItems": [{"name": "Varnish", "qty": 5}],
        }
        ev_plain = tavern_engine.evaluate_tavern_lot(lot_plain, db)
        self.assertFalse(ev_plain["hasEnchantedGear"])
        self.assertEqual(ev_plain["enchantedGearCount"], 0)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("hasEnchantedGear", html)
        self.assertIn("enchPlusHtml", html)

    def test_overlay_and_tavern_isolation_and_separate_sound_settings(self) -> None:
        import app_settings

        s = app_settings.normalize_settings({
            "capture_sound_enabled": False,
            "deal_sound_enabled": True,
            "deal_sound_repeat": False,
            "tavern_sound_enabled": False,
            "hud_only_when_lu4_running": True,
            "hud_tavern_tasks_enabled": False,
        })
        self.assertFalse(s["capture_sound_enabled"])
        self.assertTrue(s["deal_sound_enabled"])
        self.assertFalse(s["deal_sound_repeat"])
        self.assertFalse(s["tavern_sound_enabled"])
        self.assertTrue(s["hud_only_when_lu4_running"])
        self.assertFalse(s["hud_tavern_tasks_enabled"])

        # When LU4 window is not running, _auto_scan_tick skips OCR and stops repeat beeps
        app = object.__new__(hud_mod.LU4HudOverlay)
        app._closing = False
        app.settings = dict(s)
        app._deal_beep_until = 9999999999.0
        app._deal_beep_after_id = None
        ocr_calls = []
        scheduled = []

        class _FakeStatus:
            def __init__(self):
                self.val = ""
            def get(self):
                return self.val
            def set(self, v):
                self.val = v

        class _FakeRoot:
            def after(self, ms, fn):
                scheduled.append(ms)
                return "aid"
            def after_cancel(self, _aid):
                pass

        app.status_var = _FakeStatus()
        app.root = _FakeRoot()
        app._run_ocr_capture = lambda *a, **kw: ocr_calls.append(a)
        with patch.object(hud_mod, "find_lu4_window", return_value=None):
            app._auto_scan_tick()
        self.assertEqual(ocr_calls, [])
        self.assertEqual(app._deal_beep_until, 0.0)
        self.assertEqual(app.status_var.get(), "⏸ Очікую запуск LU4...")
        self.assertEqual(scheduled, [2000])

        root_dir = os.path.dirname(APP_DIR)
        self.assertTrue(os.path.exists(os.path.join(root_dir, "START_TAVERN_SERVER.bat")))
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        for tok in ("set-deal-sound-enabled", "set-deal-sound-repeat", "set-tavern-sound-enabled", "set-hud-only-lu4"):
            self.assertIn(tok, html)
        with open(os.path.join(root_dir, "tavern_extension", "content.js"), "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("playTavernBell", cs)

    def test_lu4db_sync_preserves_live_market_and_adds_ext_price_and_lore(self) -> None:
        import lu4db_sync

        db = {
            "catalogItems": [{"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200}],
            "marketData": [{"id": 5001, "item": "Varnish", "type": "Sell", "price": 900, "qty": 10, "seller": "LiveSeller"}],
            "tavernLots": [{"shopId": 850001, "title": "MyChar", "mcPrice": 500}],
            "mobs": [],
            "quests": [],
        }
        payloads = {
            "prices": {"updatedAt": "2026-12-04", "prices": {"Varnish": 1150, "Adamantite Nugget": 2500}},
            "craft": {
                "itemRecipes": [
                    {
                        "itemName": "Adamantite Earring",
                        "craftChance": "70%",
                        "outputQty": 1,
                        "ingredients": [{"name": "Adamantite Nugget (Адамантит)", "qty": 5}],
                    }
                ],
                "materialRecipes": {},
            },
            "wiki": {
                "itemWiki": {
                    "Akat Long Bow": {"kind": "weapon", "name": "Akat Long Bow", "physAtk": 316, "weaponClass": "Луки"}
                }
            },
            "monsters": {
                "monsters": [
                    {
                        "id": "20481",
                        "name": "Bearded Keltir",
                        "level": 1,
                        "locations": ["Talking Island"],
                        "hp": 61,
                        "drop": [{"name": "Adena", "qty": "13 - 25", "chance": 70}],
                        "spoil": [{"name": "Thread", "qty": 1, "chance": 3.82}],
                    }
                ]
            },
            "quests": {"published": [{"id": 368, "levelFrom": 1, "levelTo": 85, "title": "Test Quest", "reward": "Adena", "content": "<p>Step 1</p>"}]},
            "locations": {"locations": {"ti": {"name": "Talking Island", "levelMin": 1, "levelMax": 15}}, "spots": [{"locationId": "ti", "name": "East Spot"}]},
            "alchemy": {"milestones": [], "intro": "ok"},
            "leveling": {"sections": [{"title": "1-20", "range": "1-20"}]},
        }
        stats = lu4db_sync.merge_lu4db_into_db(db, payloads)
        self.assertEqual(len(db["marketData"]), 1)
        self.assertEqual(db["marketData"][0]["price"], 900)
        self.assertEqual(len(db["tavernLots"]), 1)
        varnish = next(c for c in db["catalogItems"] if c["name"] == "Varnish")
        self.assertEqual(varnish["lu4dbPrice"], 1150)
        earring = next(c for c in db["catalogItems"] if c["name"] == "Adamantite Earring")
        self.assertEqual(earring["craftIngredients"][0]["name"], "Adamantite Nugget")
        self.assertEqual(stats["mobsAdded"], 1)
        self.assertEqual(stats["questsAdded"], 1)
        self.assertEqual(stats["locsCount"], 1)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        for tok in ("renderLu4dbExtPriceHtml", "lu4db-ext-price", "btn-sync-lu4db", "spoiler-quests-box", "findMatchingQuestsForMob", "рецепт — без оцінки"):
            self.assertIn(tok, html)

    def test_distinct_sound_tones_for_arbitrage_crystal_and_error(self) -> None:
        app = object.__new__(hud_mod.LU4HudOverlay)
        played = []
        app._play_tone_sequence = lambda notes: played.append(list(notes))

        app._play_deal_alert_beep("arbitrage")
        app._play_deal_alert_beep("crystal")
        app._last_error_beep_ts = 0.0
        app._play_error_beep()

        self.assertEqual(len(played), 3)
        self.assertNotEqual(played[0], played[1])
        self.assertNotEqual(played[0], played[2])
        self.assertNotEqual(played[1], played[2])
        # Error tone descends (lower second frequency), deal/crystal tones ascend
        self.assertGreater(played[0][-1][0], played[0][0][0])
        self.assertGreater(played[1][-1][0], played[1][0][0])
        self.assertLess(played[2][-1][0], played[2][0][0])

    def test_path4052_tab_and_craft_vs_buy_hooks_present(self) -> None:
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        for tok in (
            "tab-btn-path4052",
            "tab-path4052",
            "path-smart-search",
            "path-mob-inspector",
            "detectPathSearchIntent",
            "findNearbyMobsForMob",
            "findSharedBhQuestsForMobAndNeighbors",
            "isBountyHunterRepeatableQuestJs",
            "renderPath4052",
            "PATH4052_BLUEPRINTS",
            "Cursed Dagger",
            "Crystal Dagger",
            "Plated Leather Shirt",
            "Coins of Magic",
            "PATH4052_RESOURCES",
            "PATH4052_KEY_QUESTS_40",
            "isOneTimeQuestJs",
            "questTypeBadgeHtmlJs",
            "isEquipmentCategoryJs",
            "copyNpcTargetAndName",
            "extractPureNpcName",
            "path4052-levels",
            "Мін. вимоги",
        ):
            self.assertIn(tok, html)
        path_start = html.find('<section id="tab-path4052"')
        path_end = html.find("</section>", path_start)
        self.assertGreater(path_start, 0)
        self.assertGreater(path_end, path_start)
        path_html = html[path_start:path_end]
        for forbidden in ("p40-onetime", "path4052-gear-calc", "path4052-resources"):
            self.assertNotIn(forbidden, path_html)
        for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
            self.assertNotIn(bad, path_html, f"Russian char {bad!r} found in #tab-path4052 HTML")
        # Ensure B-Grade Black Ore is strictly labeled Lv.52+ B-Grade and NOT inside C-Grade section
        self.assertIn("5. B-Grade Біжутерія на виріст (Lv. 52+", html)
        live_price_fn = html.split("function getValidLivePriceInfo", 1)[1].split("function findMobsForItemInRange", 1)[0]
        self.assertIn("(st.sells || [])", live_price_fn)
        self.assertNotIn("(st.allSells", live_price_fn)

    def test_non_equipment_cannot_receive_enchants_sa_augment_or_rare(self) -> None:
        v_varnish = hud_mod.parse_item_variant("+7 Varnish", cat="Crafting")
        self.assertEqual(v_varnish["baseItem"], "Varnish")
        self.assertEqual(v_varnish["enchant"], 0)
        self.assertEqual(v_varnish["variantKey"], "base")

        v_ls = hud_mod.parse_item_variant("Mid-Grade Life Stone (Аугм.)", cat="Supplies", augment="Item Skill: Heal")
        self.assertEqual(v_ls["baseItem"], "Mid-Grade Life Stone")
        self.assertEqual(v_ls["augment"], "")
        self.assertEqual(v_ls["variantKey"], "base")

        v_sb = hud_mod.parse_item_variant("Spellbook: Resist Wind", cat="Spellbook")
        self.assertEqual(v_sb["baseItem"], "Spellbook: Resist Wind")
        self.assertEqual(v_sb["sa"], "")
        self.assertEqual(v_sb["variantKey"], "base")

        v_wpn = hud_mod.parse_item_variant("+6 Berserker Blade", cat="Weapon")
        self.assertEqual(v_wpn["baseItem"], "Berserker Blade")
        self.assertEqual(v_wpn["enchant"], 6)
        self.assertEqual(v_wpn["variantKey"], "+6")

        catalog = [
            {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "aliases": []},
            {"id": 8742, "name": "Mid-Grade Life Stone", "cat": "Armor", "grade": "NG", "npcPrice": 0, "aliases": []},
            {"id": 1413, "name": "Spellbook: Resist Wind", "cat": "Spellbook", "grade": "NG", "npcPrice": 3200, "aliases": []},
            {"id": 5286, "name": "Berserker Blade", "cat": "Keys", "grade": "C", "npcPrice": 2880000, "aliases": []},
        ]
        # Tooltip for Varnish with stray '+7' line nearby must NEVER store +7 variant
        off_varnish = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Buy) - NaGaR",
                "+7",
                "Varnish",
                "Unit Price : 1,201 Adena",
                "ID: 1,865",
            ],
            catalog_items=catalog,
            check_sanity=False,
        )
        self.assertIsNotNone(off_varnish)
        self.assertEqual(off_varnish["enchant"], 0)
        self.assertEqual(off_varnish["variantKey"], "base")
        self.assertEqual(off_varnish["item"], "Varnish")

        # Tooltip for Life Stone with 'Item Skill:' description must NEVER get (Аугм.)
        off_ls = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Sell) - SickDuck",
                "Mid-Grade Life Stone",
                "Unit Price : 850,000 Adena",
                "Item Skill: Augmentation Lv. 46",
                "ID: 8,742",
            ],
            catalog_items=catalog,
            check_sanity=False,
        )
        self.assertIsNotNone(off_ls)
        self.assertEqual(off_ls["augment"], "")
        self.assertEqual(off_ls["variantKey"], "base")
        self.assertEqual(off_ls["cat"], "Supplies")

        # Garbage OCR non-catalog '+8 OFFER ONLY 1 DONT' must be rejected even when allow_unknown=True
        off_garbage = hud_mod.extract_tooltip_offer(
            [
                "Private Store: Adena (Sell) - Kuskishmuski",
                "+8 OFFER ONLY 1 DONT",
                "Unit Price : 666,666 Adena",
            ],
            catalog_items=catalog,
            check_sanity=False,
            allow_unknown=True,
        )
        self.assertIsNone(off_garbage)

    def test_tavern_non_equip_manacles_and_db_sanitizer(self) -> None:
        import tavern_engine as te

        lot = {
            "id": 999001,
            "lvl": 55,
            "mcPrice": 600.0,
            "title": "Spoiler Lv.55",
            "inventoryItems": [
                {"name": "Penitent's Manacles", "enchant": 56, "sa": "", "grade": "NG", "qty": 1, "tab": "other"},
                {"name": "Varnish", "enchant": 0, "sa": "", "grade": "NG", "qty": 10, "tab": "other"},
            ],
        }
        ev = te.evaluate_tavern_lot(lot, {"marketData": [], "catalogItems": []})
        self.assertFalse(ev["hasEnchantedGear"])
        self.assertEqual(ev["enchantedGearCount"], 0)

        fake_db = {
            "catalogItems": [
                {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG"},
                {"id": 1865, "name": "+7 Varnish", "baseItem": "Varnish", "cat": "Crafting", "enchant": 7, "variantKey": "+7", "isVariantEntry": True},
                {"id": 5286, "name": "Berserker Blade", "cat": "Keys", "grade": "C"},
                {"id": 1883, "name": "Steel Mold", "cat": "Armor", "grade": "NG"},
            ],
            "marketData": [
                {"id": 1001, "ts": 1796085385, "item": "+7 Varnish", "baseItem": "Varnish", "enchant": 7, "variantKey": "+7", "cat": "Crafting", "type": "Buy", "price": 1201, "seller": "NaGaR"},
                {"id": 1002, "ts": 1796085386, "item": "Varnish", "baseItem": "Varnish", "enchant": 0, "variantKey": "base", "cat": "Crafting", "type": "Sell", "price": 1190, "seller": "Spoilerka"},
                {"id": 1003, "ts": 1795396763, "item": "+6 Berserker Blade", "baseItem": "Berserker Blade", "enchant": 6, "variantKey": "+6", "cat": "Keys", "type": "Sell", "price": 40000000, "seller": "aarka"},
                {"id": 1004, "ts": 1795844776, "item": "Spellbook: Resist Wind", "baseItem": "Spellbook: Resist", "sa": "Wind", "variantKey": "SA: Wind", "cat": "Spellbook", "type": "Sell", "price": 900000, "seller": "Hemans"},
            ],
            "priceHistory": [{"ts": 1, "item": "+7 Varnish", "price": 1201}],
            "tavernLots": [lot],
        }
        stats = te.sanitize_non_equip_variants_in_db(fake_db)
        self.assertGreaterEqual(stats["lotsRemoved"], 1)
        self.assertIn(1001, fake_db["deletedLotIds"])
        rem_items = [m["item"] for m in fake_db["marketData"]]
        self.assertNotIn("+7 Varnish", rem_items)
        self.assertIn("Varnish", rem_items)
        self.assertIn("+6 Berserker Blade", rem_items)
        # Spellbook restored cleanly to base without SA
        sb_lot = next(m for m in fake_db["marketData"] if m["id"] == 1004)
        self.assertEqual(sb_lot["baseItem"], "Spellbook: Resist Wind")
        self.assertEqual(sb_lot["variantKey"], "base")
        # Misclassified Steel Mold & Berserker Blade fixed
        steel_ci = next(c for c in fake_db["catalogItems"] if c["name"] == "Steel Mold")
        self.assertEqual(steel_ci["cat"], "Crafting")
        bb_ci = next(c for c in fake_db["catalogItems"] if c["name"] == "Berserker Blade")
        self.assertEqual(bb_ci["cat"], "Weapon")
        # Real Varnish history removed for bogus +7 Varnish
        self.assertEqual(len(fake_db["priceHistory"]), 0)

    def test_launchers_hidden_pyw_and_escaped_ampersand(self) -> None:
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for bat_name in ("START_HUD.bat", "START_TAVERN_SERVER.bat"):
            bat_path = os.path.join(root_dir, bat_name)
            with open(bat_path, "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("^&", content, f"{bat_name} must escape & in title")
            self.assertIn("pyw", content, f"{bat_name} must launch windowless via pyw/pythonw")
            self.assertIn("pythonw", content)
            self.assertIn("exit /b 0", content)

        vbs_path = os.path.join(root_dir, "START_HUD_SILENT.vbs")
        self.assertTrue(os.path.exists(vbs_path))
        with open(vbs_path, "r", encoding="utf-8") as fh:
            vbs = fh.read()
        self.assertIn("server.py", vbs)
        self.assertIn("lu4_hud_overlay.py", vbs)
        self.assertIn(", 0, False", vbs)

        server_py = os.path.join(root_dir, "app", "server.py")
        with open(server_py, "r", encoding="utf-8") as fh:
            srv_src = fh.read()
        self.assertIn("_ensure_windowless_stdio", srv_src)
        self.assertIn("_is_local_port_in_use", srv_src)

    def test_lu4db_hunt_sync_parses_spots_dict_spawns_quests_and_sa(self) -> None:
        import lu4db_sync as ls
        import server as srv

        # Ukrainian translator must leave no Russian letters (ы, э, ё, ъ)
        for sample in (
            "Остров Дьявола: В начале",
            "Долина Охотников: Дальний",
            "Башня Крумы: 1-й этаж",
            "Школа Сэдрика",
            "Топи Крумы",
        ):
            uk = ls.translate_lu4db_text_uk(sample)
            self.assertTrue(uk)
            for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
                self.assertNotIn(bad, uk)

        fake_db = {
            "catalogItems": [],
            "marketData": [
                {"id": 777, "item": "Varnish", "type": "Buy", "price": 1400, "seller": "BuyerX", "ts": 1796000000},
            ],
            "mobs": [],
            "quests": [],
            "locations": [],
        }
        payloads = {
            "prices": {"prices": {"Varnish": 1500}},
            "craft": {"itemRecipes": [], "materialRecipes": {}},
            "wiki": {"itemWiki": {}},
            "questsIndex": {
                "byMonsterId": {
                    "21001": [{"title": "Тестовий квест"}],
                }
            },
            "soulCrystals": {
                "21001": {"levelTo": 5, "chance": "2.5%"},
            },
            "monsters": {
                "monsters": [
                    {
                        "id": 21001,
                        "name": "Zaken's Pikeman",
                        "level": 43,
                        "hp": 3482,
                        "exp": 3983,
                        "sp": 398,
                        "patk": 391,
                        "matk": 169,
                        "pdef": 246,
                        "mdef": 236,
                        "hpMultiplier": 2,
                        "respawn": "40s",
                        "skills": ["Undead", "Grumpy", "HP Increase (2x)", "Aggression"],
                        "locations": ["Остров Дьявола: В начале"],
                        "spoil": [{"name": "Metal Hardener", "chance": 5.07, "qty": "1"}],
                        "drop": [{"name": "Varnish", "chance": 12.0, "qty": "1-2"}],
                    }
                ]
            },
            "quests": {"published": []},
            "locations": {
                "spots": {
                    "Остров Дьявола: В начале": {
                        "location": "Остров Дьявола",
                        "label": "В начале",
                        "minLevel": 43,
                        "maxLevel": 44,
                        "party": ["solo", "small", "group"],
                    }
                }
            },
        }
        ls.merge_lu4db_into_db(fake_db, payloads)

        # marketData must never be touched
        self.assertEqual(len(fake_db["marketData"]), 1)
        self.assertEqual(fake_db["marketData"][0]["id"], 777)

        # huntSpots & enriched mob checks
        self.assertEqual(len(fake_db["huntSpots"]), 1)
        hs = fake_db["huntSpots"][0]
        self.assertIn("Острів Диявола", hs["displayUk"])
        self.assertEqual(hs["party"], ["solo", "small", "group"])

        mob = fake_db["mobs"][0]
        self.assertEqual(mob["mob"], "Zaken's Pikeman")
        self.assertEqual(mob["hpMultiplier"], 2)
        self.assertEqual(mob["respawn"], "40s")
        self.assertEqual(mob["saLevel"], 5)
        self.assertEqual(mob["questCount"], 1)
        self.assertIn("Undead", mob["skills"])

        compact = ls.build_compact_spawns_payload({
            "map": {"width": 3004, "height": 3004},
            "spawns": {"21001": {"points": [{"left": 1234.56, "top": 2345.67}, [999.2, 888.4]]}},
        })
        self.assertEqual(compact["map"]["url"], "/assets/detail_map.webp")
        self.assertEqual(compact["spawns"]["21001"], [[1234.6, 2345.7], [999.2, 888.4]])

        client = srv.app.test_client()
        sp_resp = client.get("/api/spawns")
        self.assertEqual(sp_resp.status_code, 200)
        sp_json = sp_resp.get_json()
        self.assertIn("spawns", sp_json)
        map_resp = client.get("/assets/detail_map.webp")
        self.assertEqual(map_resp.status_code, 200)
        self.assertGreater(len(map_resp.data), 100000)

    def test_hunt_tab_hover_map_and_modern_theme_hooks(self) -> None:
        html_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "index.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            html = fh.read()

        for marker in (
            'id="tab-btn-hunt"',
            'id="tab-hunt"',
            'id="hunt-hover-card"',
            'id="btn-theme-toggle"',
            'data-theme="dark"',
            "lu4_theme_v1",
            "toggleSiteTheme",
            "/api/spawns",
            "/assets/detail_map.webp",
            "renderMobSkillIconsHtml",
            "showHuntMobHover",
            "evalHuntMobMetrics",
            "huntSpotsData",
        ):
            self.assertIn(marker, html, f"Missing expected Hunt/Theme UI hook: {marker}")

        hunt_start = html.find('<section id="tab-hunt"')
        hunt_end = html.find('<!-- ==================== TAB 3: CRAFT CALCULATOR', hunt_start)
        self.assertGreater(hunt_start, 0)
        self.assertGreater(hunt_end, hunt_start)
        hunt_html = html[hunt_start:hunt_end]
        for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
            self.assertNotIn(bad, hunt_html, f"Russian char {bad!r} found in #tab-hunt HTML")

        js_hunt_start = html.find("// ==================== HUNT TAB (MONSTERS / SPOTS / HOVER SPAWN MAP)")
        self.assertGreater(js_hunt_start, 0)
        js_hunt = html[js_hunt_start:html.find("initSiteTheme();", js_hunt_start)]
        for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
            self.assertNotIn(bad, js_hunt, f"Russian char {bad!r} found in Hunt JS")

    def test_quest_merge_no_id_collision_and_bounty_hunter_filter(self) -> None:
        import json
        import lu4db_sync as ls

        fake_db = {
            "catalogItems": [],
            "marketData": [],
            "mobs": [
                {"id": 20793, "mob": "Nos", "lvl": 40, "questTitles": ["Shadow Fox - 1", "Квест Песня Охотника 30+"]},
            ],
            "quests": [
                {
                    "id": 351,
                    "name": "Black Swan",
                    "type": "Повторюваний",
                    "startNpc": "Gosta",
                    "reward": "Adena",
                    "steps": ["1 Винищуйте Tasaba Lizardman Shaman у Field of Silence"],
                },
                {
                    "id": 338,
                    "name": "Alligator Hunter",
                    "type": "Повторюваний",
                    "startNpc": "Enverun",
                    "reward": "Adena",
                    "steps": ["1 Полюйте на Alligator біля Пляжу Алігаторів"],
                },
                {
                    "id": 343,
                    "name": "Under the Shadow of the Ivory Tower",
                    "type": "Повторюваний",
                    "startNpc": "Cema Magic Trader",
                    "reward": "Nebulite",
                    "steps": ["1 Тільки для Магів і Шаманів"],
                },
            ],
            "locations": [],
        }
        payloads = {
            "prices": {"prices": {}},
            "craft": {"itemRecipes": [], "materialRecipes": {}},
            "wiki": {"itemWiki": {}},
            "questsIndex": {},
            "soulCrystals": {},
            "monsters": {"monsters": []},
            "quests": {
                "published": [
                    {
                        "id": 351,
                        "title": "Some Unrelated Mage Article",
                        "levelFrom": 40,
                        "levelTo": 47,
                        "content": "<p>Только для Магов и Шаманов NPC Cema</p>",
                        "category": "Повторяемый",
                    },
                    {
                        "id": 338,
                        "title": "Shadow Fox - 5",
                        "levelFrom": 37,
                        "levelTo": 45,
                        "content": "<p>Тип Одноразовый / Пятый квест в цепочке</p>",
                        "category": "Одноразовый",
                    },
                ]
            },
            "locations": {},
        }
        ls.merge_lu4db_into_db(fake_db, payloads)

        bs = next(q for q in fake_db["quests"] if q["name"] == "Black Swan")
        ah = next(q for q in fake_db["quests"] if q["name"] == "Alligator Hunter")
        ivory = next(q for q in fake_db["quests"] if q["name"] == "Under the Shadow of the Ivory Tower")
        sf = next(q for q in fake_db["quests"] if q["name"] == "Shadow Fox - 5")

        self.assertIsNone(bs.get("lu4dbSteps"))
        self.assertIsNone(ah.get("lu4dbSteps"))
        self.assertTrue(bs["isRepeatable"])
        self.assertTrue(bs["bountyHunterAllowed"])
        self.assertTrue(ah["isRepeatable"])
        self.assertTrue(ah["bountyHunterAllowed"])
        self.assertFalse(ivory["bountyHunterAllowed"])
        self.assertFalse(sf["isRepeatable"])
        # Shadow Fox stripped from mob questTitles while repeatable title kept
        self.assertEqual(fake_db["mobs"][0]["questTitles"], ["Квест Песня Охотника 30+"])

        # Verify repaired live lu4_db.json
        live_db = json.load(open(os.path.join(APP_DIR, "lu4_db.json"), encoding="utf-8"))
        live_bs = next(q for q in live_db["quests"] if q.get("name") == "Black Swan")
        live_ah = next(q for q in live_db["quests"] if q.get("name") == "Alligator Hunter")
        live_ivory = next(q for q in live_db["quests"] if q.get("name") == "Under the Shadow of the Ivory Tower")
        self.assertTrue(live_bs.get("bountyHunterAllowed"))
        self.assertIsNone(live_bs.get("lu4dbSteps"))
        self.assertTrue(live_ah.get("isRepeatable"))
        self.assertIsNone(live_ah.get("lu4dbSteps"))
        self.assertFalse(live_ivory.get("bountyHunterAllowed"))


if __name__ == "__main__":
    unittest.main()
