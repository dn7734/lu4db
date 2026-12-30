"""Unit & integration tests for delta sync, Tavern slimming, fast research tasks, HUD hover ROI, and instant search."""

import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import lu4_hud_overlay as hud
import server
import tavern_engine as te


class TestPerformanceSyncAndSearch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = server.DB_PATH
        server.DB_PATH = os.path.join(self._tmp.name, "test_lu4_perf_db.json")
        server._invalidate_db_cache()
        server.write_db(server._default_db())
        self.client = server.app.test_client()

    def tearDown(self) -> None:
        server.DB_PATH = self._orig_db_path
        server._invalidate_db_cache()
        self._tmp.cleanup()

    def test_delta_section_sync_and_backward_compatibility(self) -> None:
        db = server.read_db()
        db["marketData"] = [
            {"id": 2001, "ts": 1700000000, "item": "Varnish", "type": "Sell", "price": 1150, "qty": 100, "seller": "AlphaShop"}
        ]
        db["mobs"] = [{"id": 20462, "mob": "Cave Blade Spider", "lvl": 17, "spoil": [], "drop": []}]
        db["tavernLots"] = [{"id": 849001, "shopId": 849001, "title": "Пророк (Lv. 59)", "lvl": 59, "mcPrice": 1200, "inventoryItems": []}]
        db["_hud_price_cache"] = {"temp": 123}
        server.write_db(db)

        # 1. Initial sections=1 fetch with empty `have` returns all non-internal sections + versions
        r1 = self.client.get("/api/db?sections=1&have=")
        self.assertEqual(r1.status_code, 200)
        b1 = r1.get_json()
        self.assertIn("versions", b1)
        self.assertIn("data", b1)
        self.assertIn("marketData", b1["data"])
        self.assertIn("mobs", b1["data"])
        self.assertIn("tavernLots", b1["data"])
        self.assertNotIn("_hud_price_cache", b1["data"])
        self.assertNotIn("_hud_price_cache", b1["versions"])

        # 2. Subsequent poll with all current versions returns empty `data` ({})
        have_str = ",".join(f"{k}:{v}" for k, v in b1["versions"].items())
        r2 = self.client.get(f"/api/db?sections=1&have={have_str}")
        self.assertEqual(r2.status_code, 200)
        b2 = r2.get_json()
        self.assertEqual(b2["data"], {})

        # 3. Updating ONLY `marketData` returns ONLY `marketData` in `data` (not 3MB `mobs` or `tavernLots`!)
        db2 = server.read_db()
        db2["marketData"].append(
            {"id": 2002, "ts": 1700000005, "item": "Coal", "type": "Buy", "price": 900, "qty": 500, "seller": "BetaBuyer"}
        )
        server.write_db(db2)

        r3 = self.client.get(f"/api/db?sections=1&have={have_str}")
        self.assertEqual(r3.status_code, 200)
        b3 = r3.get_json()
        self.assertEqual(list(b3["data"].keys()), ["marketData"])
        self.assertEqual(len(b3["data"]["marketData"]), 2)

        # 4. Legacy `GET /api/db` without `sections=1` continues to return full `data`
        r_full = self.client.get("/api/db")
        self.assertEqual(r_full.status_code, 200)
        b_full = r_full.get_json()
        self.assertIn("marketData", b_full["data"])
        self.assertIn("mobs", b_full["data"])
        self.assertIn("tavernLots", b_full["data"])

    def test_tavern_slimming_and_on_demand_lot_items_endpoint(self) -> None:
        payload = {
            "server": "Lu4 - Black",
            "source": "page_scan",
            "visibleIds": [849501],
            "isDefaultPage1": False,
            "lots": [
                {
                    "shopId": 849501,
                    "title": "Людина — Гладіатор (Lv. 58)",
                    "lvl": 58,
                    "mcPrice": 750,
                    "inventoryItems": [
                        {"name": "Adena", "qty": 250000, "tab": "coins"},
                        {"name": "Varnish", "qty": 120, "tab": "resource"},
                    ],
                }
            ],
        }
        r_sync = self.client.post("/api/tavern/sync", json=payload)
        self.assertEqual(r_sync.status_code, 200)
        self.assertTrue(r_sync.get_json()["ok"])

        saved_db = server.read_db()
        saved_lot = next(x for x in saved_db["tavernLots"] if int(x.get("shopId") or 0) == 849501)
        # Duplicated `evaluation.items` and string `inventory` must NOT bloat `lu4_db.json`!
        self.assertNotIn("items", saved_lot["evaluation"])
        self.assertEqual(saved_lot["evaluation"]["itemsCount"], 2)
        self.assertNotIn("inventory", saved_lot)

        # On-demand endpoint returns full evaluated items list
        r_lot = self.client.get("/api/tavern/lot/849501")
        self.assertEqual(r_lot.status_code, 200)
        lot_body = r_lot.get_json()
        self.assertTrue(lot_body["ok"])
        self.assertEqual(len(lot_body["items"]), 2)
        self.assertEqual({x["baseItem"] for x in lot_body["items"]}, {"Adena", "Varnish"})

        # Missing lot returns 404
        r_404 = self.client.get("/api/tavern/lot/9999999")
        self.assertEqual(r_404.status_code, 404)

    def test_selective_tavern_reevaluation_and_fast_deduplicated_tasks(self) -> None:
        # Seed 3 already-evaluated Tavern lots
        initial_lots = [
            {
                "shopId": 849100 + idx,
                "title": f"Ельф — Співець Меча (Lv. {55 + idx})",
                "lvl": 55 + idx,
                "mcPrice": 900,
                "inventoryItems": [
                    {"name": "Adena", "qty": 100000, "tab": "coins"},
                    {"name": "Avadon Gloves", "qty": 1, "grade": "B", "tab": "armor"},
                ],
            }
            for idx in range(3)
        ]
        self.client.post("/api/tavern/sync", json={"server": "Lu4 - Black", "lots": initial_lots})

        # Syncing 1 new lot must call server.evaluate_tavern_lot ONLY once (not re-evaluating cached 3!)
        with patch.object(server, "evaluate_tavern_lot", wraps=server.evaluate_tavern_lot) as mock_eval:
            r_one = self.client.post(
                "/api/tavern/sync",
                json={
                    "server": "Lu4 - Black",
                    "lots": [
                        {
                            "shopId": 849200,
                            "title": "Гном — Коваль (Lv. 60)",
                            "lvl": 60,
                            "mcPrice": 1100,
                            "inventoryItems": [
                                {"name": "Adena", "qty": 50000, "tab": "coins"},
                                {"name": "Zubei's Boots", "qty": 1, "grade": "B", "tab": "armor"},
                            ],
                        }
                    ],
                },
            )
            self.assertEqual(r_one.status_code, 200)
            self.assertEqual(mock_eval.call_count, 1)
            ev_map = r_one.get_json()["evaluations"]
            for sid in ("849100", "849101", "849102", "849200"):
                self.assertIn(sid, ev_map)

        # Benchmark deduplicated compute_research_tasks across 300 characters (< 80ms!)
        big_db = {
            "catalogItems": [
                {"id": 2464, "name": "Avadon Gloves", "cat": "Armor", "grade": "B", "npcPrice": 0},
                {"id": 2439, "name": "Zubei's Boots", "cat": "Armor", "grade": "B", "npcPrice": 0},
                {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200},
            ],
            "marketData": [],
            "npcShopPrices": {},
            "tavernLots": [
                {
                    "shopId": 850000 + i,
                    "title": "Спойлер (Lv. 60)",
                    "lvl": 60,
                    "mcPrice": 1000,
                    "status": "active",
                    "inventoryItems": [
                        {"name": "Adena", "qty": 150000, "tab": "coins"},
                        {"name": "Avadon Gloves", "qty": 1, "grade": "B", "tab": "armor"},
                        {"name": "Zubei's Boots", "qty": 1, "grade": "B", "tab": "armor"},
                        {"name": "Varnish", "qty": 250, "grade": "NG", "tab": "resource"},
                        {"name": "Crimson Sword", "enchant": 6, "qty": 1, "grade": "C", "tab": "weapon"},
                        {"name": "Personal Healing Potion", "qty": 50, "tab": "other", "isPersonal": True},
                    ] * 8,
                }
                for i in range(300)
            ],
        }
        t0 = time.perf_counter()
        tasks = te.compute_research_tasks(big_db)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 120.0, f"compute_research_tasks took {elapsed_ms:.1f}ms (expected <120ms)")
        task_names = [t["item"] for t in tasks]
        self.assertIn("Avadon Gloves", task_names)
        self.assertIn("Zubei's Boots", task_names)
        self.assertIn("Varnish", task_names)
        self.assertNotIn("Crimson Sword", task_names)
        self.assertNotIn("Personal Healing Potion", task_names)

    def test_analytics_should_run_event_driven_logic(self) -> None:
        # 1. Respect min_gap even if inbox has data
        self.assertFalse(server._analytics_should_run(101.0, 100.0, True, 50.0, 50.0, min_gap=2.0, max_idle=15.0))
        # 2. Inbox data triggers immediately once min_gap elapsed
        self.assertTrue(server._analytics_should_run(102.1, 100.0, True, 50.0, 50.0, min_gap=2.0, max_idle=15.0))
        # 3. Same mtime & no inbox before max_idle -> False
        self.assertFalse(server._analytics_should_run(105.0, 100.0, False, 50.0, 50.0, min_gap=2.0, max_idle=15.0))
        # 4. Changed db_mtime after min_gap -> True
        self.assertTrue(server._analytics_should_run(102.5, 100.0, False, 52.0, 50.0, min_gap=2.0, max_idle=15.0))
        # 5. Idle timeout reached -> True
        self.assertTrue(server._analytics_should_run(115.0, 100.0, False, 50.0, 50.0, min_gap=2.0, max_idle=15.0))

    def test_hud_bg_read_hover_roi_and_broker_tab_noise_immunity(self) -> None:
        # 1. _read_db_file handles valid & corrupted JSON safely off MainThread
        valid_p = os.path.join(self._tmp.name, "valid_hud.json")
        with open(valid_p, "w", encoding="utf-8") as fh:
            json.dump({"marketData": [{"item": "Coal", "price": 500}]}, fh)
        data, mt = hud._read_db_file(valid_p)
        self.assertIsInstance(data, dict)
        self.assertGreater(mt, 0.0)
        self.assertIn("settings", data)

        bad_p = os.path.join(self._tmp.name, "broken_hud.json")
        with open(bad_p, "w", encoding="utf-8") as fh:
            fh.write("{broken json...")
        bad_data, bad_mt = hud._read_db_file(bad_p)
        self.assertIsNone(bad_data)
        self.assertEqual(bad_mt, 0.0)

        # 2. _compute_hover_roi_box clamps cleanly inside window bounds
        box = hud._compute_hover_roi_box(1478, 852, 820, 480)
        self.assertGreaterEqual(box[0], 0)
        self.assertGreaterEqual(box[1], 0)
        self.assertLessEqual(box[2], 1478)
        self.assertLessEqual(box[3], 852)
        self.assertLess(box[2] - box[0], 1478)

        # 3. Broker header tab-bleed immunity: 'Equip Weav' + 'Cokes' MUST resolve to 'Cokes' (NOT 'Equip Weav Coke'!)
        cat = [{"id": 1879, "name": "Cokes", "cat": "Crafting", "grade": "NG"}]
        noisy_broker_lines = [
            "Item Broker (Results)",
            "All Equip Weav",
            "Cokes",
            ": 31",
            "Name",
            "Currency",
            "Qty.",
            "Arktos Adena 290",
            "Backward",
        ]
        res = hud.extract_broker_results(noisy_broker_lines, catalog_items=cat)
        self.assertTrue(res["found"])
        self.assertEqual(res["broker_item"], "Cokes")
        self.assertEqual(res["total_count"], 31)
        self.assertEqual(res["sellers"][0]["seller"], "Arktos")

    def test_index_html_instant_search_and_no_localstorage_bloat(self) -> None:
        idx_path = os.path.join(APP_DIR, "index.html")
        with open(idx_path, "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertNotIn('localStorage.setItem("lu4_market_v2"', html_txt)
        self.assertNotIn('localStorage.setItem("lu4_tavern_v1"', html_txt)
        self.assertIn("sections=1", html_txt)
        self.assertIn("dirtyTabs", html_txt)
        self.assertIn("loadTavernLotItems", html_txt)
        self.assertIn("getMarketIndexJs", html_txt)
        self.assertIn("market-search-suggest", html_txt)
        self.assertIn('id="catalog-search-bar"', html_txt)
        self.assertIn('id="market-search"', html_txt)

    def test_split_db_sidecars_reduce_hot_file_and_preserve_full_read(self) -> None:
        import db_split
        import json

        tmp_db = os.path.join(self._tmp.name, "test_split_lu4.json")
        orig_db_path = server.DB_PATH
        try:
            server.DB_PATH = tmp_db
            big_db = {
                "marketData": [
                    {"id": 10001, "item": "Varnish", "type": "Sell", "price": 1200, "seller": "Alpha", "ts": 1796000000},
                ],
                "mobs": [{"id": 20001, "mob": f"TestMob_{i}", "lvl": 40, "spoil": [{"item": "Varnish", "chance": 0.2, "avgQty": 1}]} for i in range(40)],
                "tavernLots": [
                    {"shopId": 900100 + i, "title": f"Sp {i}", "lvl": 45, "mcPrice": 500, "inventoryItems": [{"name": "Adena", "qty": 10000}]}
                    for i in range(15)
                ],
                "quests": [{"id": 338, "name": "Alligator Hunter"}],
                "locations": [{"name": "Alligator Island"}],
                "huntSpots": [{"key": "X", "displayUk": "X"}],
            }
            server.write_db(big_db)

            lore_p, tav_p = db_split.get_sidecar_paths(tmp_db)
            self.assertTrue(os.path.exists(tmp_db))
            self.assertTrue(os.path.exists(lore_p))
            self.assertTrue(os.path.exists(tav_p))

            with open(tmp_db, "r", encoding="utf-8") as fh:
                raw_hot = json.load(fh)
            self.assertIn("marketData", raw_hot)
            self.assertNotIn("mobs", raw_hot)
            self.assertNotIn("tavernLots", raw_hot)

            full = server.read_db()
            self.assertEqual(len(full["marketData"]), 1)
            self.assertEqual(len(full["mobs"]), 40)
            self.assertEqual(len(full["tavernLots"]), 15)
            self.assertEqual(len(full["quests"]), 1)
            self.assertEqual(len(full["huntSpots"]), 1)

            # Updating marketData MUST NOT rewrite unchanged lore/tavern sidecars
            lore_mtime_before = os.path.getmtime(lore_p)
            tav_mtime_before = os.path.getmtime(tav_p)
            full["marketData"].append({"id": 10002, "item": "Coal", "type": "Buy", "price": 500, "seller": "Beta", "ts": 1796000010})
            server.write_db(full)
            self.assertEqual(os.path.getmtime(lore_p), lore_mtime_before)
            self.assertEqual(os.path.getmtime(tav_p), tav_mtime_before)

            # Delta sections API still returns sidecar keys cleanly
            r_sec = self.client.get("/api/db?sections=1&have=")
            self.assertEqual(r_sec.status_code, 200)
            sec_data = r_sec.get_json()["data"]
            self.assertIn("mobs", sec_data)
            self.assertIn("tavernLots", sec_data)
            self.assertIn("marketData", sec_data)
            self.assertEqual(len(sec_data["marketData"]), 2)
        finally:
            server.DB_PATH = orig_db_path

    def test_hud_ocr_restart_endpoint_and_chat_toggle_settings(self) -> None:
        r1 = self.client.post(
            "/api/hud/restart-ocr",
            json={"chat_scan_enabled": False, "hud_low_load_mode": True},
        )
        self.assertEqual(r1.status_code, 200)
        b1 = r1.get_json()
        self.assertTrue(b1["ok"])
        self.assertFalse(b1["settings"]["chat_scan_enabled"])
        self.assertTrue(b1["settings"]["hud_low_load_mode"])
        nonce1 = int(b1["settings"]["ocr_restart_nonce"])
        self.assertGreaterEqual(nonce1, 1)

        r2 = self.client.post(
            "/api/hud/restart-ocr",
            json={"chat_scan_enabled": True, "hud_low_load_mode": False},
        )
        self.assertEqual(r2.status_code, 200)
        b2 = r2.get_json()
        self.assertTrue(b2["settings"]["chat_scan_enabled"])
        self.assertFalse(b2["settings"]["hud_low_load_mode"])
        self.assertEqual(int(b2["settings"]["ocr_restart_nonce"]), nonce1 + 1)

    def test_index_html_perf_optimizations_and_chat_restart_ui(self) -> None:
        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertNotIn("backdrop-filter: blur(", html_txt)
        for marker in (
            'id="set-hud-low-load-mode"',
            'id="btn-restart-hud-ocr"',
            "restartHudOcrFromSettings",
            "/api/hud/restart-ocr",
            'id="market-deferred-badge"',
            "scheduleLiveMarketRender",
            "visibilitychange",
            "let catalogPageLimit = 50;",
        ):
            self.assertIn(marker, html_txt, f"Missing expected perf/settings marker: {marker}")

        ps1_path = os.path.join(APP_DIR, "win_ocr.ps1")
        with open(ps1_path, "r", encoding="utf-8") as fh:
            ps1_txt = fh.read()
        self.assertNotIn("WaitForPendingFinalizers", ps1_txt)
        self.assertIn("[GCCollectionMode]::Optimized", ps1_txt)

    def test_phase0_freeze_relief_and_security_hardening(self) -> None:
        self.assertIsNone(server.app.static_folder)
        self.assertEqual(self.client.get("/static/lu4_db.json").status_code, 404)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/health").status_code, 200)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertNotIn("new MutationObserver", html_txt)
        for marker in (
            "debouncedRenderHunt",
            "ensureKnownItemsPopulated",
            "sortDecorated",
            'currentTab === "signals"',
            "URL.revokeObjectURL(url)",
        ):
            self.assertIn(marker, html_txt, f"Missing expected Phase 0 fix marker: {marker}")

        with open(os.path.join(APP_DIR, "lu4_hud_overlay.py"), "r", encoding="utf-8") as fh:
            hud_txt = fh.read()
        self.assertIn("def _schedule_price_list_refresh", hud_txt)
        flash_start = hud_txt.index("def _show_capture_flash(")
        flash_end = hud_txt.index("def _copy_capture_flash_target(", flash_start)
        flash_body = hud_txt[flash_start:flash_end]
        self.assertIn("self._play_tone_sequence([(1180, 50)])", flash_body)
        self.assertNotIn("winsound.Beep", flash_body)

    def test_seat_holder_placeholder_prices_tagged_outlier_even_under_3_lots(self) -> None:
        now_ts = int(time.time())
        db = server.read_db()
        db["catalogItems"] = [
            {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "lu4dbPrice": 1800},
            {"name": "Varnish", "cat": "Crafting", "grade": "NG"},
            {"id": 1870, "name": "Coal", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "lu4dbPrice": 1500},
        ]
        # 2 lots on Coal (< 3 lots!) + 3 lots on Varnish (including seat-holder 9,999,999a Sell and 50a Buy)
        db["marketData"] = [
            {"id": now_ts * 1000 + 1, "ts": now_ts, "item": "Varnish", "type": "Sell", "price": 9_999_999, "qty": 1, "seller": "SeatSell", "source": "tooltip"},
            {"id": now_ts * 1000 + 2, "ts": now_ts, "item": "Varnish", "type": "Buy", "price": 50, "qty": 1, "seller": "SeatBuy", "source": "tooltip"},
            {"id": now_ts * 1000 + 3, "ts": now_ts, "item": "Varnish", "type": "Sell", "price": 1250, "qty": 200, "seller": "RealVar", "source": "tooltip"},
            {"id": now_ts * 1000 + 4, "ts": now_ts, "item": "Coal", "type": "Sell", "price": 9_999_999, "qty": 1, "seller": "CoalSeat", "source": "tooltip"},
            {"id": now_ts * 1000 + 5, "ts": now_ts, "item": "Coal", "type": "Buy", "price": 20, "qty": 1, "seller": "CoalLow", "source": "tooltip"},
        ]
        server.write_db(db)
        server._ANALYTICS_STATE["last_sig"] = None

        res = server.run_backend_analytics_cycle(force=True)
        self.assertTrue(res["ok"])
        after = server.read_db()
        varnish_cats = [c for c in after["catalogItems"] if str(c.get("name") or "").lower() == "varnish"]
        self.assertEqual(len(varnish_cats), 1)
        by_seller = {m.get("seller"): m for m in after["marketData"]}
        self.assertEqual(len(by_seller), 5)  # NEVER deletes scanned lots!
        self.assertEqual(by_seller["SeatSell"]["backendPriceFlag"], "outlier")
        self.assertEqual(by_seller["SeatBuy"]["backendPriceFlag"], "outlier")
        self.assertEqual(by_seller["RealVar"]["backendPriceFlag"], "ok")
        self.assertEqual(by_seller["CoalSeat"]["backendPriceFlag"], "outlier")
        self.assertEqual(by_seller["CoalLow"]["backendPriceFlag"], "outlier")
        sigs = after.get("tradeSignals") or []
        self.assertFalse(any(s.get("item") == "Coal" for s in sigs))
        self.assertFalse(any(s.get("bestBuyer") in ("SeatBuy", "CoalLow") or s.get("bestSeller") in ("SeatSell", "CoalSeat") for s in sigs))
        self.assertFalse(any(s.get("signalType") in ("INSTANT_FLIP", "CRYSTAL_FLIP", "HIGH_DEMAND") for s in sigs))

    def test_db_save_worker_pins_target_path_against_global_mutation(self) -> None:
        import tkinter as tk

        orig_hud_path = hud.LIVE_DB_PATH
        path1 = os.path.join(self._tmp.name, "hud_pinned_1.json")
        path2 = os.path.join(self._tmp.name, "hud_pinned_2_must_stay_absent.json")
        with open(path1, "w", encoding="utf-8") as fh:
            json.dump({"version": 4, "catalogItems": [], "marketData": [], "mobs": [], "settings": {"auto_scan_enabled": False, "broker_scan_enabled": False, "chat_scan_enabled": False}}, fh)

        root = tk.Tk()
        root.withdraw()
        hud.LIVE_DB_PATH = path1
        overlay = hud.LU4HudOverlay(root)
        try:
            overlay.db["marketData"].append(
                {"id": 999001, "ts": int(time.time()), "item": "Varnish", "type": "Sell", "price": 1200, "qty": 10, "seller": "PinSeller"}
            )
            overlay._save_db(skip_tasks=True, async_write=True)
            # Mutate global LIVE_DB_PATH immediately before DbSaveWorker wakes up
            hud.LIVE_DB_PATH = path2
            self.assertTrue(overlay._flush_background_db_save(timeout=3.0))
            self.assertTrue(os.path.exists(path1))
            self.assertFalse(os.path.exists(path2))
            with open(path1, "r", encoding="utf-8") as fh:
                saved1 = json.load(fh)
            self.assertEqual(saved1["marketData"][0]["seller"], "PinSeller")
        finally:
            hud.LIVE_DB_PATH = orig_hud_path
            try:
                overlay._closing = True
                overlay._flush_background_db_save(timeout=2.0)
                overlay._stop_ocr_worker()
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
