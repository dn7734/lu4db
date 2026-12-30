"""Tests for the decluttered HUD overlay, Website Settings sync, 3-day Broker Radar, Capture Flash & Activity Log."""

import json
import os
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app_settings
import lu4_hud_overlay as hud_mod


class TestSlimHudOverlay(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = hud_mod.LIVE_DB_PATH
        hud_mod.LIVE_DB_PATH = os.path.join(self._tmp.name, "test_hud_db.json")

        now_ts = time.time()
        seed_db = {
            "version": 4,
            "catalogItems": [
                {"name": "Varnish", "cat": "Crafting", "grade": "NG"},
                {"name": "Animal Bone", "cat": "Crafting", "grade": "NG"},
                {"name": "Proof of Loyalty", "cat": "Misc", "grade": "NG"},
            ],
            "marketData": [
                # Fresh seller (2 days old -> inside 3-day freshness cap!)
                {
                    "id": 2001,
                    "ts": int(now_ts - 2 * 86400 + 600),
                    "item": "Varnish",
                    "type": "Buy",
                    "price": 1200,
                    "qty": 500,
                    "seller": "FreshGuy",
                },
                # Stale seller (4 days old -> outside 3-day freshness cap!)
                {
                    "id": 2002,
                    "ts": int(now_ts - 4 * 86400),
                    "item": "Varnish",
                    "type": "Buy",
                    "price": 1100,
                    "qty": 300,
                    "seller": "OldGuy",
                },
            ],
            "mobs": [],
            "settings": app_settings.normalize_settings(
                {
                    "hud_width": 320,
                    "hud_alpha": 0.85,
                    "new_seller_days": 3,
                    "broker_hide_fresh": True,
                    "capture_sound_enabled": False,
                    "auto_scan_enabled": False,
                    "broker_scan_enabled": False,
                    "chat_scan_enabled": False,
                    "show_log_panel": True,
                    "show_mission_banner": False,
                }
            ),
        }
        with open(hud_mod.LIVE_DB_PATH, "w", encoding="utf-8") as fh:
            json.dump(seed_db, fh, ensure_ascii=False)

        self.root = tk.Tk()
        self.root.withdraw()
        self.hud = hud_mod.LU4HudOverlay(self.root)
        self.root.update_idletasks()

    def tearDown(self) -> None:
        try:
            self.hud._closing = True
            self.hud._flush_background_db_save(timeout=2.0)
            self.hud._stop_ocr_worker()
            self.root.destroy()
        except Exception:
            pass
        hud_mod.LIVE_DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_decluttered_ui_has_streamlined_tabs_and_essential_badges(self) -> None:
        self.assertEqual(len(self.hud.tabs.tabs()), 3)
        tab_texts = [self.hud.tabs.tab(t, "text") for t in self.hud.tabs.tabs()]
        self.assertIn("Радар", tab_texts[0])
        self.assertIn("Ціни", tab_texts[1])
        self.assertIn("Завд.", tab_texts[2])
        # Essential top-bar widgets exist
        self.assertTrue(hasattr(self.hud, "exp_badge_lbl"))
        self.assertTrue(hasattr(self.hud, "spoil_badge_btn"))
        self.assertTrue(hasattr(self.hud, "btn_web_settings"))
        self.assertTrue(hasattr(self.hud, "tasks_listbox"))
        # Removed bulky widgets do NOT exist
        self.assertFalse(hasattr(self.hud, "db_results_list"))
        self.assertFalse(hasattr(self.hud, "session_lbl"))
        self.assertFalse(hasattr(self.hud, "in_item"))

    def test_apply_settings_updates_hud_dynamically(self) -> None:
        self.hud.db["settings"] = app_settings.normalize_settings(
            {
                "hud_width": 350,
                "hud_height": 580,
                "hud_alpha": 0.75,
                "auto_scan_interval_sec": 2.4,
                "exp_on_color": "#00ff88",
                "exp_off_color": "#ff2244",
                "spoil_enabled": True,
                "show_log_panel": False,
                "show_mission_banner": True,
                "tg_enabled": True,
                "tg_bot_token": "123:ABC",
                "tg_chat_id": "999",
                "capture_sound_enabled": False,
            }
        )
        self.hud._apply_settings()
        self.root.update_idletasks()

        self.assertEqual(self.hud._hud_width, 350)
        self.assertEqual(self.hud._scan_interval_ms, 2400)
        self.assertTrue(self.hud.spoil_scan_var.get())
        self.assertEqual(self.hud._spoil_state, "IDLE")

        self.hud._set_exp_badge("ON")
        self.assertEqual(self.hud.exp_badge_lbl.cget("fg"), "#00ff88")
        self.hud._set_exp_badge("OFF")
        self.assertEqual(self.hud.exp_badge_lbl.cget("fg"), "#ff2244")

        self.assertEqual(self.hud.tg_badge_lbl.cget("text"), "✈ TG")

    def test_broker_radar_3_day_cap_and_hide_fresh_filter(self) -> None:
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Varnish",
                "total_count": 3,
                "sellers": [
                    {"seller": "FreshGuy", "qty": 500, "currency": "Adena"},
                    {"seller": "OldGuy", "qty": 300, "currency": "Adena"},
                    {"seller": "BrandNewGuy", "qty": 900, "currency": "Adena"},
                ],
            },
            detected_mode="Buy",
        )
        diff = self.hud._compute_broker_diff()
        self.assertEqual([r["seller"] for r in diff["missing"]], ["BrandNewGuy"])
        self.assertEqual([r["seller"] for r in diff["stale"]], ["OldGuy"])
        self.assertEqual([r["seller"] for r in diff["fresh"]], ["FreshGuy"])

        # With broker_hide_fresh=True, only BrandNewGuy & OldGuy appear in HUD list (FreshGuy hidden!)
        self.hud._refresh_broker_radar()
        self.assertEqual([r["seller"] for r in self.hud._broker_rows], ["BrandNewGuy", "OldGuy"])

        # Toggle show-all reveals FreshGuy too
        self.hud._toggle_broker_show_all()
        self.assertEqual([r["seller"] for r in self.hud._broker_rows], ["BrandNewGuy", "OldGuy", "FreshGuy"])

        # Changing new_seller_hours to 24 (1 day) promotes 2-day-old FreshGuy into stale!
        self.hud.db["settings"]["new_seller_hours"] = 24
        self.hud._apply_settings()
        diff2 = self.hud._compute_broker_diff()
        self.assertEqual(len(diff2["fresh"]), 0)
        self.assertIn("FreshGuy", [r["seller"] for r in diff2["stale"]])

    def test_broker_radar_hours_timer_3h_to_72h_and_inline_cycle(self) -> None:
        now_ts = time.time()
        self.hud.db["marketData"] = [
            {"id": 3001, "ts": int(now_ts - 1 * 3600), "item": "Animal Bone", "type": "Sell", "price": 1700, "qty": 100, "seller": "OneHourAgo"},
            {"id": 3002, "ts": int(now_ts - 4 * 3600), "item": "Animal Bone", "type": "Sell", "price": 1650, "qty": 200, "seller": "FourHoursAgo"},
            {"id": 3003, "ts": int(now_ts - 40 * 3600), "item": "Animal Bone", "type": "Sell", "price": 1600, "qty": 300, "seller": "FortyHoursAgo"},
            {"id": 3004, "ts": int(now_ts - 80 * 3600), "item": "Animal Bone", "type": "Sell", "price": 1550, "qty": 400, "seller": "EightyHoursAgo"},
        ]
        self.hud.db["settings"]["new_seller_hours"] = 3
        self.hud._apply_settings()
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Animal Bone",
                "total_count": 5,
                "sellers": [
                    {"seller": "NeverSeen", "qty": 500, "currency": "Adena"},
                    {"seller": "OneHourAgo", "qty": 100, "currency": "Adena"},
                    {"seller": "FourHoursAgo", "qty": 200, "currency": "Adena"},
                    {"seller": "FortyHoursAgo", "qty": 300, "currency": "Adena"},
                    {"seller": "EightyHoursAgo", "qty": 400, "currency": "Adena"},
                ],
            },
            detected_mode="Sell",
        )
        # At 3h: only OneHourAgo is fresh; FourHoursAgo / FortyHoursAgo / EightyHoursAgo are stale
        d3 = self.hud._compute_broker_diff()
        self.assertEqual(d3["fresh_hours"], 3)
        self.assertEqual(d3["fresh_label"], "3г")
        self.assertEqual([r["seller"] for r in d3["missing"]], ["NeverSeen"])
        self.assertEqual([r["seller"] for r in d3["fresh"]], ["OneHourAgo"])
        self.assertEqual({r["seller"] for r in d3["stale"]}, {"FourHoursAgo", "FortyHoursAgo", "EightyHoursAgo"})
        self.assertEqual(self.hud.btn_broker_window.cget("text"), "⏱ 3г")

        # Cycle 3г -> 6г -> 12г -> 1д -> 2д -> 3д -> 3г and verify classification & disk persistence
        expected_steps = [
            (6, "⏱ 6г", {"OneHourAgo", "FourHoursAgo"}),
            (12, "⏱ 12г", {"OneHourAgo", "FourHoursAgo"}),
            (24, "⏱ 1д", {"OneHourAgo", "FourHoursAgo"}),
            (48, "⏱ 2д", {"OneHourAgo", "FourHoursAgo", "FortyHoursAgo"}),
            (72, "⏱ 3д", {"OneHourAgo", "FourHoursAgo", "FortyHoursAgo"}),
            (3, "⏱ 3г", {"OneHourAgo"}),
        ]
        for exp_h, exp_btn, exp_fresh in expected_steps:
            self.hud._cycle_broker_fresh_window()
            self.assertEqual(self.hud.settings["new_seller_hours"], exp_h)
            self.assertEqual(self.hud.btn_broker_window.cget("text"), exp_btn)
            d = self.hud._compute_broker_diff()
            self.assertEqual({r["seller"] for r in d["fresh"]}, exp_fresh)
            # EightyHoursAgo (>72h) is ALWAYS stale across 3h..3d!
            self.assertIn("EightyHoursAgo", {r["seller"] for r in d["stale"]})

        # Verify persisted to disk
        with open(hud_mod.LIVE_DB_PATH, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["settings"]["new_seller_hours"], 3)

    def test_capture_flash_activity_log_and_concurrent_settings_preserve(self) -> None:
        # Simulate capture flash + activity log
        self.hud._show_capture_flash("Animal Bone", 1560, 100, "Nadzia", "Buy", is_new=True)
        self.assertIn("СПІЙМАНО", self.hud.capture_flash_btn.cget("text"))
        self.assertEqual(self.hud._capture_flash_seller, "Nadzia")

        self.hud._record_activity("✅[B] Animal Bone 1,560a · Nadzia", seller="Nadzia", color="#3ddc84")
        self.assertEqual(len(self.hud._activity_log), 1)
        self.hud.activity_listbox.selection_set(0)
        self.hud._copy_selected_activity_target()
        self.assertEqual(self.root.clipboard_get(), "/target Nadzia")

        # Simulate retention pruning removing old entries
        self.hud._activity_log.append(
            {"ts": time.time() - 7200, "hhmm": "12:00", "text": "Old entry", "seller": "", "color": "#fff"}
        )
        self.hud._prune_activity_log()
        self.assertEqual(len(self.hud._activity_log), 1)

        # Simulate Website writing new settings to disk concurrently BEFORE HUD calls _save_db()
        with open(hud_mod.LIVE_DB_PATH, "r", encoding="utf-8") as fh:
            disk = json.load(fh)
        disk["settings"]["tg_chat_id"] = "WEB_SAVED_999"
        disk["settings"]["hud_width"] = 380
        time.sleep(0.05)
        with open(hud_mod.LIVE_DB_PATH, "w", encoding="utf-8") as fh:
            json.dump(disk, fh, ensure_ascii=False)

        # HUD saves a market update — must NOT clobber website's newer settings!
        self.hud._save_db()
        with open(hud_mod.LIVE_DB_PATH, "r", encoding="utf-8") as fh:
            after = json.load(fh)
        self.assertEqual(after["settings"]["tg_chat_id"], "WEB_SAVED_999")
        self.assertEqual(after["settings"]["hud_width"], 380)

    def test_collapse_to_thin_strip_and_expand(self) -> None:
        self.assertFalse(self.hud.is_collapsed)
        self.hud._toggle_collapse()
        self.assertTrue(self.hud.is_collapsed)
        self.assertEqual(self.hud.btn_collapse.cget("text"), "+")
        self.hud._toggle_collapse()
        self.assertFalse(self.hud.is_collapsed)
        self.assertEqual(self.hud.btn_collapse.cget("text"), "—")

    def test_on_ocr_done_tooltip_chat_and_mob_save(self) -> None:
        # 1. Tooltip + Trade-chat + Broker scan cycle
        self.hud.chat_scan_var.set(True)
        tooltip_lines = [
            "Private Store: Adena (Sell) - DeepO",
            "Proof of Loyalty (25)",
            "Unit Price : 176,000 Adena",
            "Quantity : 25",
        ]
        chat_lines = [
            "FastSeller: WTS Varnish 1100a",
        ]
        self.hud._on_ocr_done(
            mode="market",
            lines=tooltip_lines,
            err="",
            code=0,
            target_desc="LU4",
            chat_lines=chat_lines,
            broker_lines=[],
            broker_boxes=[],
        )
        # Tooltip should have been saved and triggered capture flash + activity log
        self.assertIn("СПІЙМАНО", self.hud.capture_flash_btn.cget("text"))
        self.assertEqual(self.hud._capture_flash_seller, "DeepO")
        self.assertTrue(any("Proof of Loyalty" in str(m.get("item")) for m in self.hud.db["marketData"]))
        self.assertGreaterEqual(len(self.hud._activity_log), 1)

        # 2. Mob Info -> Spoil scan & save
        mob_lines = [
            "Skeleton Tracker Lv. 17",
            "Spoil",
            "Animal Bone 25.5%",
            "Varnish 12.0%",
        ]
        self.hud._on_ocr_done(
            mode="mob",
            lines=mob_lines,
            err="",
            code=0,
            target_desc="LU4",
        )
        self.assertEqual(self.hud.ocr_mob_name.get(), "Skeleton Tracker")
        self.assertGreaterEqual(len(self.hud.scanned_mob_spoil), 1)
        self.hud._save_ocr_mob()
        self.assertTrue(any(m.get("mob") == "Skeleton Tracker" for m in self.hud.db["mobs"]))

    def test_extract_ocr_offers_no_redos_on_long_cyrillic_lines(self) -> None:
        # Adversarial Cyrillic / mixed chat lines that previously triggered O(2^N) 103s+ regex freeze
        adversarial_lines = [
            "Набор в клан 3 лвл без налога, без вара, помощь с квестами",
            "развитие. Вход 1 prof. связь тс дискорд",
            "★ Поппу: Набор активных соло игроков, мини-груп и кп в клан",
            "Куплю ресурсы дорого в Глудио без посредников и задержек!!!!!!!!",
            "1234567890" * 8 + " !@#$%^&*()_+ " + "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
            "---===+++***___///\\\\\\___===--- Продам срочно в городе",
        ] * 25
        valid_lines = [
            "Enosuke: WTS Varnish 1200a",
            "56 AfricanLeather: WTB Stone of Purity 22k",
            "(40) DeepO: WTS Proof of Loyalty 170k",
            "e 44 Acerman: WTB EWC 850k",
            "★FastGuy: WTS MC 27.5k x10",
        ]
        # Test against full production catalog size (~1762 items) if present, else synthetic 1800 items
        big_catalog = [
            {"name": "Varnish", "cat": "Crafting", "grade": "NG"},
            {"name": "Stone of Purity", "cat": "Crafting", "grade": "NG"},
            {"name": "Proof of Loyalty", "cat": "Misc", "grade": "NG"},
            {"name": "MC (Master Coin)", "cat": "Currency", "grade": "NG"},
            {"name": "Scroll: Enchant Weapon (C)", "cat": "Enchant", "grade": "C"},
        ] + [{"name": f"Synthetic Item Name {i}", "cat": "Crafting", "grade": "NG"} for i in range(1800)]

        t0 = time.perf_counter()
        offers = hud_mod.extract_ocr_offers(adversarial_lines + valid_lines, big_catalog)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 100.0, f"extract_ocr_offers took {elapsed_ms:.1f}ms (possible backtracking regression!)")
        by_seller = {o["seller"]: o for o in offers}
        self.assertIn("Enosuke", by_seller)
        self.assertEqual(by_seller["Enosuke"]["price"], 1200)
        self.assertIn("AfricanLeather", by_seller)
        self.assertEqual(by_seller["AfricanLeather"]["type"], "Buy")
        self.assertEqual(by_seller["AfricanLeather"]["price"], 22000)
        self.assertIn("DeepO", by_seller)
        self.assertEqual(by_seller["DeepO"]["price"], 170000)
        self.assertIn("Acerman", by_seller)
        self.assertEqual(by_seller["Acerman"]["item"], "Scroll: Enchant Weapon (C)")
        self.assertIn("FastGuy", by_seller)
        self.assertEqual(by_seller["FastGuy"]["qty"], 10)

    def test_broker_buy_sell_auto_button_clicks_instant(self) -> None:
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Animal Bone",
                "total_count": 39,
                "sellers": [{"seller": f"Trader{i}", "qty": 100 * (i + 1), "currency": "Adena"} for i in range(39)],
            },
            detected_mode="Sell",
        )
        t0 = time.perf_counter()
        for _ in range(10):
            self.hud._set_broker_mode_override("Buy")
            self.hud._set_broker_mode_override("Sell")
            self.hud._set_broker_mode_override("Auto")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 200.0, f"30 Buy/Sell/Auto clicks took {elapsed_ms:.1f}ms")

    def test_local_tile_change_detects_small_tooltip_without_chat_change(self) -> None:
        w, h = 96, 54
        base = bytearray([20] * (w * h))
        with_tooltip = bytearray(base)
        # Small 12x9 tooltip (~2% of screen area) changing brightness by +35
        for y in range(20, 29):
            for x in range(40, 52):
                with_tooltip[y * w + x] = 55
        global_mad, max_tile_mad = hud_mod._compute_tile_change(bytes(base), bytes(with_tooltip), w, h, 6, 4)
        # Old global detector (< 1.0) would completely miss this tooltip!
        self.assertLess(global_mad, 0.85)
        # New local 6x4 tile detector catches it decisively!
        self.assertGreaterEqual(max_tile_mad, 5.0)

    def test_manual_f8_queues_when_busy_and_drains_immediately(self) -> None:
        launched = []
        self.hud._is_scanning = True
        self.hud._run_ocr_capture("market", hide_hud=False, is_auto=False)
        self.assertEqual(self.hud._pending_manual_scan, "market")

        orig_run = self.hud._run_ocr_capture
        self.hud._run_ocr_capture = lambda mode, hide_hud=True, is_auto=False: launched.append((mode, hide_hud, is_auto))
        try:
            self.hud._is_scanning = False
            self.hud._drain_pending_manual_scan()
        finally:
            self.hud._run_ocr_capture = orig_run

        self.assertIsNone(self.hud._pending_manual_scan)
        self.assertEqual(launched, [("market", False, False)])

    def test_npc_shop_import_mode_keeps_market_pure_and_saves_npc_prices(self) -> None:
        catalog = [
            {"id": 1785, "name": "Soul Ore", "cat": "Supplies", "grade": "NG", "npcPrice": 0},
            {"id": 2411, "name": "Brigandine Helmet", "cat": "Armor", "grade": "D", "npcPrice": 0},
        ]
        self.hud.db["catalogItems"] = [dict(c) for c in catalog]
        orig_market_len = len(self.hud.db["marketData"])

        npc_lines_1 = [
            "Trader Pano",
            "Items to Buy",
            "Soul Ore",
            "Price : 275 Adena",
            "Price (adena): 125",
            "ID: 1,785",
            "OK",
            "Cancel",
        ]
        # 1. With NPC import mode OFF (default), player market tooltip extractor ignores NPC shops!
        self.assertFalse(self.hud.npc_import_var.get())
        self.assertIsNone(hud_mod.extract_tooltip_offer(npc_lines_1, None, catalog))

        # 2. Dedicated extract_npc_shop_tooltip parses pure NPC Buy price (ignores 50% sell-back Price (adena):)
        off1 = hud_mod.extract_npc_shop_tooltip(npc_lines_1, catalog)
        self.assertIsNotNone(off1)
        self.assertEqual(off1["item"], "Soul Ore")
        self.assertEqual(off1["price"], 275)
        self.assertTrue(off1.get("is_npc_shop"))

        # 3. Inventory tooltip with ONLY Price (adena): sell-back value must NOT be captured
        inv_lines = [
            "Inventory",
            "Soul Ore (100)",
            "Price (adena): 125",
            "ID: 1,785",
        ]
        self.assertIsNone(hud_mod.extract_npc_shop_tooltip(inv_lines, catalog))

        # 4. Private Store window must NEVER be recorded as NPC shop price even when checkbox is ON
        pstore_lines = [
            "Private Store: Adena (Sell) - RealPlayer",
            "Soul Ore (100)",
            "Unit Price : 350 Adena",
            "ID: 1,785",
        ]
        self.assertIsNone(hud_mod.extract_npc_shop_tooltip(pstore_lines, catalog))

        # 5. End-to-end _on_ocr_done in NPC Import Mode saves ONLY to npcShopPrices & catalogItems, NEVER marketData
        self.hud.npc_import_var.set(True)
        self.hud._toggle_npc_import_mode()
        self.hud._on_ocr_done(mode="market", lines=npc_lines_1, err="", code=0, target_desc="LU4")
        npc_lines_2 = [
            "Blacksmith Wilbert",
            "Items to Buy",
            "Brigandine Helmet [D]",
            "Price : 85,400 Adena",
            "Crystals : 240",
            "ID: 2,411",
        ]
        self.hud._on_ocr_done(mode="market", lines=npc_lines_2, err="", code=0, target_desc="LU4")

        self.assertEqual(len(self.hud.db["marketData"]), orig_market_len)
        self.assertEqual(self.hud.db["npcShopPrices"]["Soul Ore"]["price"], 275)
        self.assertEqual(self.hud.db["npcShopPrices"]["Brigandine Helmet"]["price"], 85400)
        self.assertEqual(self.hud.db["npcShopPrices"]["Brigandine Helmet"]["crystals"], 240)
        cat_soul = next(c for c in self.hud.db["catalogItems"] if c["name"] == "Soul Ore")
        self.assertEqual(cat_soul["npcPrice"], 275)
        self.assertTrue(cat_soul["npcPriceVerified"])

    def test_strict_tier_grade_blessed_isolation_prevents_cross_match(self) -> None:
        import wiki_scraper as ws

        catalog = [
            {"id": 39455, "name": "Ashen Reagent Cache Tier D", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 39456, "name": "Argent Reagent Cache Tier C", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 39457, "name": "Lunar Reagent Cache Tier B", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 39458, "name": "Gilded Reagent Cache Tier A", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 39475, "name": "Potion of Magic Tier D", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 39497, "name": "Potion of Magic Tier C", "cat": "Alchemy", "grade": "NG", "aliases": []},
            {"id": 955, "name": "Scroll: Enchant Weapon (D)", "cat": "Enchant", "grade": "D", "aliases": ["Scroll: Enchant Weapon (D-Grade)"]},
            {"id": 951, "name": "Scroll: Enchant Weapon (C)", "cat": "Enchant", "grade": "C", "aliases": ["Scroll: Enchant Weapon (C-Grade)"]},
            {"id": 6575, "name": "Blessed Scroll: Enchant Weapon (D)", "cat": "Enchant", "grade": "D", "aliases": []},
        ]
        # Exact tier matches work
        self.assertEqual(ws.match_catalog_item("Ashen Reagent Cache Tier D (371)", catalog)["name"], "Ashen Reagent Cache Tier D")
        self.assertEqual(ws.match_catalog_item("Argent Reagent Cache Tier C", catalog)["name"], "Argent Reagent Cache Tier C")
        self.assertEqual(ws.match_catalog_item("Potion of Magic Tier D", catalog)["name"], "Potion of Magic Tier D")
        self.assertEqual(ws.match_catalog_item("Potion of Magic Tier C", catalog)["name"], "Potion of Magic Tier C")

        # Cross-tier / clipped-tier / cross-grade / blessed mismatches MUST return None!
        self.assertIsNone(ws.match_catalog_item("Argent Reagent Cache Tier D", catalog))
        self.assertIsNone(ws.match_catalog_item("Argent Reagent Cache Tier A", catalog))
        self.assertIsNone(ws.match_catalog_item("Argent Reagent Cache Tie", catalog))
        self.assertIsNone(ws.match_catalog_item("Potion of Magic Tier A", catalog))
        self.assertIsNone(ws.match_catalog_item("Potion of Magic Tier", catalog))
        self.assertIsNone(ws.match_catalog_item("Scroll: Enchant Weapon (A)", catalog))
        self.assertIsNone(ws.match_catalog_item("Blessed Scroll: Enchant Weapon (C)", catalog))
        self.assertEqual(ws.match_catalog_item("Scroll: Enchant Weapon (D)", catalog)["name"], "Scroll: Enchant Weapon (D)")

        # Tooltip parser must preserve 'Tier D' (never strip trailing 'D'!)
        tip_lines = [
            "Private Store: Adena (Sell) - Sellltem",
            "Ashen Reagent Cache Tier D (371)",
            "Unit Price : 250 Adena",
            "Quantity : 371",
        ]
        off = hud_mod.extract_tooltip_offer(tip_lines, None, catalog)
        self.assertIsNotNone(off)
        self.assertEqual(off["item"], "Ashen Reagent Cache Tier D")

        # Broker item name resolver rejects '<Private Store' UI noise
        self.assertEqual(hud_mod._resolve_broker_item_name("<Private Store", catalog), "")
        self.assertEqual(hud_mod._resolve_broker_item_name("Private Store - Sell", catalog), "")

    def test_broker_and_price_lists_preserve_scroll_and_selection_on_refresh(self) -> None:
        sellers = [{"seller": f"Trader{i:02d}", "qty": 100 + i, "currency": "Adena"} for i in range(35)]
        self.hud._update_broker_session(
            {"found": True, "broker_item": "Animal Bone", "total_count": 35, "sellers": sellers},
            detected_mode="Sell",
        )
        self.hud._refresh_broker_radar()
        self.root.update_idletasks()

        # User scrolls down halfway and selects Trader20
        self.hud.broker_missing_list.yview_moveto(0.45)
        self.hud.broker_missing_list.selection_clear(0, tk.END)
        idx_20 = next(i for i, r in enumerate(self.hud._broker_rows) if r["seller"] == "Trader20")
        self.hud.broker_missing_list.selection_set(idx_20)
        y_before = self.hud.broker_missing_list.yview()[0]
        self.assertGreater(y_before, 0.25)

        # 1. Identical refresh keeps scroll & selection untouched
        self.hud._refresh_broker_radar()
        self.assertAlmostEqual(self.hud.broker_missing_list.yview()[0], y_before, places=2)
        self.assertEqual(self.hud.broker_missing_list.curselection(), (idx_20,))

        # 2. Clipped OCR header + 2 new sellers must NOT wipe session and must preserve scroll & selected Trader20
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Animal Bon",
                "total_count": 37,
                "sellers": sellers[:5] + [
                    {"seller": "Trader35", "qty": 50, "currency": "Adena"},
                    {"seller": "Trader36", "qty": 40, "currency": "Adena"},
                ],
            },
            detected_mode="Sell",
        )
        self.assertEqual(self.hud._broker_session["item"], "Animal Bone")
        self.assertEqual(len(self.hud._broker_session["seen"]), 37)
        self.hud._refresh_broker_radar()
        self.assertGreater(self.hud.broker_missing_list.yview()[0], 0.25)
        sel_after = self.hud.broker_missing_list.curselection()
        self.assertTrue(sel_after)
        self.assertEqual(self.hud._broker_rows[sel_after[0]]["seller"], "Trader20")

        # 3. Switching to a genuinely different item resets scroll cleanly to top
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Varnish",
                "total_count": 12,
                "sellers": [{"seller": f"Other{i}", "qty": 200, "currency": "Adena"} for i in range(12)],
            },
            detected_mode="Buy",
        )
        self.hud._refresh_broker_radar()
        self.assertAlmostEqual(self.hud.broker_missing_list.yview()[0], 0.0, places=2)

        # 4. Price list (Tab 2) also preserves scroll across DB poll refreshes
        now_ts = int(time.time())
        self.hud.db["marketData"] = [
            {
                "id": 5000 + i,
                "ts": now_ts,
                "item": "Varnish",
                "type": "Sell",
                "price": 1000 + i * 10,
                "qty": 100,
                "seller": f"Seller{i:02d}",
            }
            for i in range(30)
        ]
        self.hud._refresh_price_list()
        self.root.update_idletasks()
        self.hud.listbox.yview_moveto(0.50)
        py_before = self.hud.listbox.yview()[0]
        self.assertGreater(py_before, 0.25)
        self.hud._refresh_price_list()
        self.assertAlmostEqual(self.hud.listbox.yview()[0], py_before, places=2)

    def test_detect_broker_filter_mode_supports_all_grades_and_auto_badge(self) -> None:
        self.assertEqual(hud_mod.detect_broker_filter_mode(["All", "Sell", "0+", "Refresh"]), "Sell")
        self.assertEqual(hud_mod.detect_broker_filter_mode(["D  Sell  0+  search  Refresh  Cancel"]), "Sell")
        self.assertEqual(hud_mod.detect_broker_filter_mode(["C", "Buy", "0+", "Cancel"]), "Buy")
        self.assertEqual(hud_mod.detect_broker_filter_mode(["NG", "Buy", "Refresh"]), "Buy")
        self.assertIsNone(hud_mod.detect_broker_filter_mode(["<Private Store - Sell>", "Private Store: Adena (Buy)"]))

        self.hud._update_broker_session(
            {"found": True, "broker_item": "Varnish", "total_count": 1, "sellers": [{"seller": "Alpha", "qty": 10, "currency": "Adena"}]},
            detected_mode="Sell",
        )
        self.assertEqual(self.hud.btn_broker_mode.cget("text"), "⚡ Sell")
        self.hud._update_broker_session(
            {"found": True, "broker_item": "Varnish", "total_count": 1, "sellers": [{"seller": "Beta", "qty": 10, "currency": "Adena"}]},
            detected_mode="Buy",
        )
        self.assertEqual(self.hud.btn_broker_mode.cget("text"), "⚡ Buy")

        # When bottom Broker filter dropdown is covered, mode is read directly from open Store window header next to nick!
        self.hud._reset_broker_session()
        self.assertEqual(self.hud.btn_broker_mode.cget("text"), "⚡ Авто")
        occluded_store_lines = [
            "Private Store: Adena (Sell) - DuraAndrey",
            "Items on Sale",
            "Purchase List",
            "Varnish (100)",
            "Unit Price : 1,500 Adena",
            "Quantity : 100",
        ]
        broker_lines = [
            "Item Broker (Results)",
            "Varnish",
            ": 1",
            "Name",
            "Currency",
            "Qty.",
            "DuraAndrey Adena 100",
            "Backward",
        ]
        self.hud._on_ocr_done(
            mode="market",
            lines=occluded_store_lines,
            err="",
            code=0,
            target_desc="LU4",
            broker_lines=broker_lines,
        )
        self.assertEqual(self.hud._get_effective_broker_mode(), "Sell")
        self.assertEqual(self.hud.btn_broker_mode.cget("text"), "⚡ Sell")

        # Opening a Buy store from Broker switches mode cleanly to Buy even with occluded dropdown!
        buy_store_lines = [
            "Private Store: Adena (Buy) - TopPec",
            "For Sale",
            "Varnish (200)",
            "Unit Price : 1,200 Adena",
            "Quantity : 200",
        ]
        buy_broker_lines = [
            "Item Broker (Results)",
            "Varnish",
            ": 1",
            "Name",
            "Currency",
            "Qty.",
            "TopPec Adena 200",
            "Backward",
        ]
        self.hud._on_ocr_done(
            mode="market",
            lines=buy_store_lines,
            err="",
            code=0,
            target_desc="LU4",
            broker_lines=buy_broker_lines,
        )
        self.assertEqual(self.hud._get_effective_broker_mode(), "Buy")
        self.assertEqual(self.hud.btn_broker_mode.cget("text"), "⚡ Buy")

    def test_clipped_broker_item_header_resolves_and_matches_seller(self) -> None:
        catalog = [
            {"id": 390, "name": "Reinforced Leather Shirt", "cat": "Armor", "grade": "D"},
            {"id": 391, "name": "Leather Shirt", "cat": "Armor", "grade": "NG"},
        ]
        resolved = hud_mod._resolve_broker_item_name("Reinforced Leat", catalog)
        self.assertEqual(resolved, "Reinforced Leather Shirt")

        # Even if broker_item remained clipped, _compute_broker_diff still matches DuraAndrey as fresh!
        self.hud.db["catalogItems"] = catalog
        self.hud.db["marketData"].insert(
            0,
            {
                "id": 9999,
                "ts": int(time.time()),
                "item": "Reinforced Leather Shirt",
                "type": "Sell",
                "price": 100000,
                "qty": 1,
                "seller": "DuraAndrey",
            },
        )
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Reinforced Leat",
                "total_count": 1,
                "sellers": [{"seller": "DuraAndrey", "qty": 1, "currency": "Adena"}],
            },
            detected_mode="Sell",
        )
        diff = self.hud._compute_broker_diff()
        self.assertEqual(len(diff["missing"]), 0)
        self.assertEqual([r["seller"] for r in diff["fresh"]], ["DuraAndrey"])

    def test_variant_tooltip_capture_separates_enchant_and_sa_from_base(self) -> None:
        catalog = [
            {"id": 2582, "name": "Crimson Sword*Elven Long Sword", "cat": "Weapon", "grade": "C"},
            {"id": 189, "name": "Staff of Life", "cat": "Weapon", "grade": "D"},
        ]
        self.hud.db["catalogItems"] = catalog

        # 1. Base (+0) lot from seller TraderX
        base_offer = hud_mod.extract_tooltip_offer(
            [
                "Crimson Sword*Elven Long Sword",
                "Price: 2,500,000 Adena",
                "Quantity: 1",
                "Private Store: Adena (Sell) - TraderX",
            ],
            catalog_items=catalog,
        )
        self.assertIsNotNone(base_offer)
        self.assertEqual(base_offer["baseItem"], "Crimson Sword*Elven Long Sword")
        self.assertEqual(base_offer["enchant"], 0)
        self.assertEqual(base_offer["variantKey"], "base")

        # 2. +6 enchanted variant from the SAME seller TraderX MUST NOT overwrite the +0 base lot!
        ench_offer = hud_mod.extract_tooltip_offer(
            [
                "+6 Crimson Sword*Elven Long Sword",
                "Price: 9,500,000 Adena",
                "Quantity: 1",
                "Private Store: Adena (Sell) - TraderX",
            ],
            catalog_items=catalog,
        )
        self.assertIsNotNone(ench_offer)
        self.assertEqual(ench_offer["baseItem"], "Crimson Sword*Elven Long Sword")
        self.assertEqual(ench_offer["enchant"], 6)
        self.assertEqual(ench_offer["variantKey"], "+6")

        # 3. SA variant 'Staff of Life Conversion'
        sa_offer = hud_mod.extract_tooltip_offer(
            [
                "Staff of Life Conversion",
                "Price: 2,200,000 Adena",
                "Quantity: 1",
                "Private Store: Adena (Sell) - MageShop",
            ],
            catalog_items=catalog,
        )
        self.assertIsNotNone(sa_offer)
        self.assertEqual(sa_offer["baseItem"], "Staff of Life")
        self.assertEqual(sa_offer["sa"], "Conversion")
        self.assertEqual(sa_offer["variantKey"], "SA: Conversion")

        self.hud._upsert_market_offer(base_offer, "Тултіп")
        self.hud._upsert_market_offer(ench_offer, "Тултіп")
        self.hud._upsert_market_offer(sa_offer, "Тултіп")

        duals = [m for m in self.hud.db["marketData"] if m.get("baseItem") == "Crimson Sword*Elven Long Sword"]
        self.assertEqual(len(duals), 2)
        vkeys = {m.get("variantKey") for m in duals}
        self.assertEqual(vkeys, {"base", "+6"})

    def test_hud_tasks_tab_populates_auto_completes_at_3_prices_and_ignores(self) -> None:
        self.hud.db["catalogItems"] = [
            {"id": 673, "name": "Avadon Shield", "cat": "Armor", "grade": "B", "npcPrice": 286000},
            {"id": 2582, "name": "Crimson Sword*Elven Long Sword", "cat": "Weapon", "grade": "C", "npcPrice": 1500000},
            {"id": 442, "name": "Divine Tunic", "cat": "Armor", "grade": "C", "npcPrice": 400000},
        ]
        self.hud.db["tavernLots"] = [
            {
                "id": 848529,
                "shopId": 848529,
                "status": "active",
                "title": "Темний Ельф — Старійшина Шилен (Lv. 56)",
                "lvl": 56,
                "mcPrice": 950,
                "inventoryItems": [
                    {"name": "Crimson Sword*Elven Long Sword", "enchant": 6, "grade": "C", "qty": 1, "tab": "weapon"},
                    {"name": "Avadon Shield", "enchant": 0, "grade": "B", "qty": 1, "tab": "armor"},
                    {"name": "Divine Tunic", "enchant": 0, "grade": "C", "qty": 1, "tab": "armor"},
                    {"name": "Personal Greater Healing Potion", "enchant": 0, "qty": 50, "tab": "other", "isPersonal": True},
                    {"name": "Scepter of a Thousand Curses", "sa": "Lifebane", "enchant": 0, "qty": 1, "tab": "weapon"},
                ],
            }
        ]
        self.hud._save_db()
        self.hud._refresh_tasks_tab()

        task_names = [t["item"] for t in self.hud._research_tasks]
        # Base unenchanted items MUST appear; +6 enchanted, Personal, and Scepter of a Thousand Curses MUST NOT!
        self.assertIn("Avadon Shield", task_names)
        self.assertIn("Divine Tunic", task_names)
        self.assertNotIn("Crimson Sword*Elven Long Sword", task_names)
        self.assertNotIn("Scepter of a Thousand Curses", task_names)
        self.assertIn("Завд.(2)", self.hud.tabs.tab(self.hud._tasks_tab_frame, "text"))

        # Scan 3 consistent prices for Avadon Shield -> task MUST auto-complete!
        now_ts = int(time.time())
        for idx, (seller, price) in enumerate([("ShopA", 1900000), ("ShopB", 2050000), ("ShopC", 2200000)]):
            self.hud.db["marketData"].append(
                {
                    "id": 50000 + idx,
                    "ts": now_ts,
                    "item": "Avadon Shield",
                    "baseItem": "Avadon Shield",
                    "enchant": 0,
                    "sa": "",
                    "variantKey": "base",
                    "type": "Sell",
                    "price": price,
                    "qty": 1,
                    "seller": seller,
                }
            )
        self.hud._save_db()
        self.hud._refresh_tasks_tab()
        remaining = [t["item"] for t in self.hud._research_tasks]
        self.assertNotIn("Avadon Shield", remaining)
        self.assertIn("Divine Tunic", remaining)

        # Ignore remaining task via HUD button action -> task list becomes empty
        self.hud.tasks_listbox.selection_clear(0, tk.END)
        self.hud.tasks_listbox.selection_set(0)
        self.hud._ignore_selected_task_item()
        self.assertEqual(len(self.hud._research_tasks), 0)
        self.assertIn("divine tunic", [x.lower() for x in self.hud.db.get("tavernIgnoredItems", [])])

    def test_mc_exchange_store_tooltip_scanner_reads_master_coin_and_untradeable(self) -> None:
        # Exact OCR lines from user's LU4 MC Exchange Store screenshot!
        lines = [
            "Store",
            "Item Information",
            "Box with Ranged Autoloot for 1500 range 100 days",
            "Required Items",
            "Master Coin",
            "x 250(0)",
            "Box with Ranged Autoloot for 1500 range 100 days (1)",
            "Weight: 250",
            "ID: 39,474",
            "Price (adena): 0",
            "Untradeable / Exchange / Drop / Destroy / Private Store",
        ]
        off = hud_mod.extract_npc_shop_tooltip(lines, catalog_items=[])
        self.assertIsNotNone(off)
        self.assertEqual(off["currency"], "MC")
        self.assertEqual(off["mcPrice"], 250)
        self.assertEqual(off["id"], 39474)
        self.assertTrue(off["untradeable"])
        self.assertIn("Box with Ranged Autoloot for 1500 range 100 days", off["item"])

        st, cnt = self.hud._upsert_npc_shop_price(off)
        self.assertEqual(st, "saved")
        self.assertEqual(cnt, 1)
        rec = self.hud.db["npcShopPrices"][off["item"]]
        self.assertEqual(rec["currency"], "MC")
        self.assertEqual(rec["mcPrice"], 250)
        self.assertTrue(rec["untradeable"])

    def test_broker_radar_switches_cleanly_between_item_and_item_design_without_false_missing(self) -> None:
        # Regression test: clicking 'Brigandine Helmet Design' then 'Brigandine Helmet' must NOT merge sessions!
        self.assertFalse(hud_mod.LU4HudOverlay._is_same_broker_item("Brigandine Helmet", "Brigandine Helmet Design"))
        self.assertFalse(hud_mod.LU4HudOverlay._is_same_broker_item("Homunkulus's Sword", "Homunkulus's Sword Blade"))
        self.assertFalse(hud_mod.LU4HudOverlay._is_same_broker_item("Brigandine Helmet", "Recipe: Brigandine Helmet"))
        # Mid-word OCR clipping must STILL count as the same item
        self.assertTrue(hud_mod.LU4HudOverlay._is_same_broker_item("Brigandine Helm", "Brigandine Helmet"))
        self.assertTrue(hud_mod.LU4HudOverlay._is_same_broker_item("Reinforced Leat", "Reinforced Leather Shirt"))

        now_ts = int(time.time())
        self.hud.db["marketData"].insert(
            0,
            {
                "id": now_ts * 1000,
                "ts": now_ts,
                "item": "Brigandine Helmet",
                "baseItem": "Brigandine Helmet",
                "variantKey": "base",
                "type": "Sell",
                "price": 180000,
                "qty": 1,
                "seller": "ColdWater",
                "source": "tooltip",
            },
        )
        # First visit Brigandine Helmet Design (sellers: than, 99t)
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Brigandine Helmet Design",
                "total_count": 2,
                "sellers": [{"seller": "than", "qty": 50}, {"seller": "99t", "qty": 47}],
            },
            detected_mode="Sell",
        )
        # Next switch to Brigandine Helmet (seller: ColdWater)
        self.hud._update_broker_session(
            {
                "found": True,
                "broker_item": "Brigandine Helmet",
                "total_count": 1,
                "sellers": [{"seller": "ColdWater", "qty": 4}],
            },
            detected_mode="Sell",
        )
        diff = self.hud._compute_broker_diff()
        self.assertEqual(diff["item"], "Brigandine Helmet")
        self.assertEqual([r["seller"] for r in diff["fresh"]], ["ColdWater"])
        self.assertEqual(diff["missing"], [])

    def test_instant_hud_save_skips_heavy_tasks_writes_inbox_and_dedups_sa_title(self) -> None:
        # 1. Duplicate SA guard: 'Soulfire Dirk Acumen' must NOT become 'Soulfire Dirk Acumen [Acumen]'
        catalog = [
            {"id": 7725, "name": "Soulfire Dirk Acumen", "cat": "Weapon", "grade": "C", "npcPrice": 0},
            {"id": 2411, "name": "Brigandine Helmet", "cat": "Armor", "grade": "D", "npcPrice": 86100},
        ]
        sa_lines = [
            "Private Store: Adena (Sell) - Torgarien",
            "Soulfire Dirk Acumen [C]",
            "Price : 3,500,000 Adena",
            "ID: 7,725",
            "Crystals: 1,148",
        ]
        off_sa = hud_mod.extract_tooltip_offer(sa_lines, None, catalog, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_sa)
        self.assertEqual(off_sa["item"], "Soulfire Dirk Acumen")
        self.assertEqual(off_sa["variantKey"], "base")

        # 2. Hot tooltip capture in _on_ocr_done MUST NOT block on compute_research_tasks,
        #    MUST immediately write crash-safe inbox + update RAM, and flush cleanly to disk
        self.hud.db["catalogItems"] = catalog
        helmet_lines = [
            "Private Store: Adena (Sell) - ColdWater",
            "Brigandine Helmet",
            "Price : 180,000 Adena",
            "(For Each 180 Thousand Adena)",
            "ID: 2,411",
            "Crystals: 159",
        ]
        with patch.object(hud_mod, "compute_research_tasks", side_effect=AssertionError("HUD hot scan must not run heavy tasks!")) as _m_tasks:
            self.hud._on_ocr_done(
                mode="market",
                lines=helmet_lines,
                err="",
                code=0,
                target_desc="LU4",
            )
        self.assertTrue(any(m.get("seller") == "ColdWater" and m.get("item") == "Brigandine Helmet" for m in self.hud.db["marketData"]))

        # Crash-safe JSONL inbox must contain the newly scanned lot immediately
        inbox_path = hud_mod._get_hud_inbox_path()
        self.assertTrue(os.path.exists(inbox_path))
        with open(inbox_path, "r", encoding="utf-8") as fh:
            inbox_rows = [json.loads(ln) for ln in fh if ln.strip()]
        self.assertTrue(any(r.get("seller") == "ColdWater" and r.get("item") == "Brigandine Helmet" for r in inbox_rows))

        # Background DB writer flushes cleanly to LIVE_DB_PATH
        self.assertTrue(self.hud._flush_background_db_save(timeout=3.0))
        with open(hud_mod.LIVE_DB_PATH, "r", encoding="utf-8") as fh:
            disk_after = json.load(fh)
        self.assertTrue(any(m.get("seller") == "ColdWater" and m.get("item") == "Brigandine Helmet" for m in disk_after["marketData"]))

    def test_save_ocr_bmp_safe_recovers_from_file_lock_permission_error(self) -> None:
        primary = os.path.join(self._tmp.name, "last_market_capture_3x.bmp")
        attempts = []

        class _FakeImg:
            def save(self, target_path: str) -> None:
                attempts.append(target_path)
                if len(attempts) <= 2:
                    raise PermissionError("locked by antivirus or WinRT")
                with open(target_path, "wb") as fh:
                    fh.write(b"BM")

        saved_path = hud_mod._save_ocr_bmp_safe(_FakeImg(), primary)
        self.assertTrue(saved_path.endswith("_alt1.bmp"))
        self.assertTrue(os.path.exists(saved_path))
        self.assertEqual(len(attempts), 3)

    def test_upsert_never_auto_deletes_older_seller_lots_and_broker_rejects_system_text(self) -> None:
        # 1. Scanning a new item from a seller must NEVER delete their older lots (> 2 hours old)
        old_ts = int(time.time()) - 7200
        self.hud.db["marketData"].insert(
            0,
            {
                "id": old_ts * 1000,
                "ts": old_ts,
                "item": "Animal Bone",
                "baseItem": "Animal Bone",
                "variantKey": "base",
                "type": "Sell",
                "price": 1650,
                "qty": 500,
                "seller": "GirlDubosh",
                "source": "tooltip",
            },
        )
        self.hud._seller_visit_ts["girldubosh|sell"] = time.time() - 3600
        changed = self.hud._upsert_market_offer(
            {
                "item": "Varnish",
                "baseItem": "Varnish",
                "cat": "Crafting",
                "type": "Sell",
                "price": 1200,
                "qty": 300,
                "seller": "GirlDubosh",
                "source": "tooltip",
            },
            "Глудіо · Тултіп Private Store (F8/Auto)",
        )
        self.assertTrue(changed)
        gd_items = {m.get("item") for m in self.hud.db["marketData"] if m.get("seller") == "GirlDubosh"}
        self.assertIn("Animal Bone", gd_items)
        self.assertIn("Varnish", gd_items)

        # 2. System messages like 'You are missing' must NEVER hijack Broker Radar item title
        catalog = [{"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG"}]
        self.assertEqual(hud_mod._resolve_broker_item_name("You are missing", catalog), "")
        self.assertEqual(hud_mod._resolve_broker_item_name("You have purchased 10000 Soulshot", catalog), "")
        self.assertEqual(hud_mod._resolve_broker_item_name("Varnish", catalog), "Varnish")

    def test_hud_all_nicknames_clickable_copy_target_even_on_reclick(self) -> None:
        copied = []
        self.hud._copy_to_clipboard = lambda txt: (copied.append(txt) or True)

        # 1. All 4 trader listboxes & top/bottom labels have hand2 cursor and click bindings
        for lb in (
            self.hud.broker_missing_list,
            self.hud.activity_listbox,
            self.hud.listbox,
            self.hud.ocr_list,
        ):
            self.assertEqual(lb.cget("cursor"), "hand2")
            self.assertTrue(bool(lb.bind("<ButtonRelease-1>")))
            self.assertTrue(bool(lb.bind("<<ListboxSelect>>")))
        for lbl in (self.hud.deal_alert_lbl, self.hud.mission_lbl, self.hud.status_lbl):
            self.assertEqual(lbl.cget("cursor"), "hand2")
            self.assertTrue(bool(lbl.bind("<Button-1>")))

        # 2. Repeated clicks on the same row in every HUD listbox always copy /target <nick>
        self.hud._broker_rows = [{"seller": "CotvusCurze", "qty": 606}]
        self.hud._copy_selected_broker_target(0)
        self.hud._copy_selected_broker_target(0)
        self.assertEqual(copied[-2:], ["/target CotvusCurze", "/target CotvusCurze"])

        self.hud._activity_log = [{"hhmm": "06:49", "text": "[S] Varnish 1,180a", "seller": "Glamakama"}]
        self.hud._copy_selected_activity_target(0)
        self.assertEqual(copied[-1], "/target Glamakama")

        self.hud.filtered_items = [{"item": "Varnish", "price": 1150, "seller": "LetTheRightOneIn", "type": "Buy"}]
        self.hud._copy_selected_target(0)
        self.assertEqual(copied[-1], "/target LetTheRightOneIn")

        self.hud.ocr_offers = [{"item": "Varnish", "price": 1180, "seller": "PSgludio", "type": "Sell"}]
        self.hud._copy_selected_ocr_target(0)
        self.assertEqual(copied[-1], "/target PSgludio")

        # 3. Clicking top deal banner copies /target <sell_nick>
        self.hud._deal_sell_nick = "AndyMarik"
        self.hud._deal_sell_nicks = ["AndyMarik"]
        self.hud._deal_buy_nick = "godhand"
        self.hud._copy_deal_alert_target()
        self.assertEqual(copied[-1], "/target AndyMarik")

        # 4. Clicking bottom status bar copies last seller or parses [SELL] ColdWater: from status text
        self.hud._last_status_seller = None
        self.hud.status_var.set("Скан вікна LU4: 1 лот | [SELL] ColdWater: Brigandine Helmet")
        self.hud._copy_status_seller_target()
        self.assertEqual(copied[-1], "/target ColdWater")

    def test_hud_arbitrage_scan_is_fast_linear_and_atomic_save_has_no_orphan_tmp(self) -> None:
        import glob

        now_ts = int(time.time())
        # Populate 400 unique items (~1200 lots) including Crystal D buyers and equipment with crystals
        lots = [
            {
                "id": now_ts * 1000 + 1,
                "ts": now_ts,
                "item": "Crystal (D-Grade)",
                "type": "Buy",
                "price": 650,
                "qty": 5000,
                "seller": "CryBuyer1",
                "source": "tooltip",
            },
            {
                "id": now_ts * 1000 + 2,
                "ts": now_ts,
                "item": "Brigandine Helmet",
                "type": "Sell",
                "price": 80000,
                "qty": 1,
                "seller": "CheapEquip",
                "crystals": 159,
                "crystalGrade": "D",
                "source": "tooltip",
            },
        ]
        for i in range(400):
            base_p = 1000 + i * 10
            lots.append({
                "id": now_ts * 1000 + 10 + i * 3,
                "ts": now_ts - 60,
                "item": f"ResourceItem_{i}",
                "type": "Sell",
                "price": base_p,
                "qty": 100,
                "seller": f"SellerA{i}",
                "source": "tooltip",
            })
            lots.append({
                "id": now_ts * 1000 + 11 + i * 3,
                "ts": now_ts - 60,
                "item": f"ResourceItem_{i}",
                "type": "Buy",
                "price": base_p - 50,
                "qty": 100,
                "seller": f"BuyerA{i}",
                "source": "tooltip",
            })
            lots.append({
                "id": now_ts * 1000 + 12 + i * 3,
                "ts": now_ts - 60,
                "item": f"ResourceItem_{i}",
                "type": "Sell",
                "price": base_p + 100,
                "qty": 50,
                "seller": f"SellerB{i}",
                "source": "tooltip",
            })
        self.hud.db["marketData"] = lots

        t0 = time.perf_counter()
        deals = self.hud._get_all_arbitrage_deals()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 250.0, f"_get_all_arbitrage_deals took {elapsed_ms:.1f}ms on 1200 lots (regression!)")
        self.assertTrue(any(d[1] == "Brigandine Helmet" for d in deals))

        # Verify atomic save leaves zero .tmp files
        self.hud._save_db(skip_tasks=True, async_write=False)
        self.assertEqual(glob.glob(hud_mod.LIVE_DB_PATH + "*.tmp"), [])


if __name__ == "__main__":
    unittest.main()
