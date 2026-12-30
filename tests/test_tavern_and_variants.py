"""Unit tests for Tavern Evaluator, 3-Price Confidence Cluster, Variant Isolation, and Telegram Tavern Alerts."""

import os
import sys
import time
import unittest

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import app_settings
import enrich_images_and_uk as enrich_mod
import lu4_hud_overlay as hud
import tavern_engine
import tavern_engine as te
from telegram_notifier import TelegramAlertEngine


class TestTavernAndVariants(unittest.TestCase):
    def test_parse_item_variant_extracts_enchant_sa_and_augment(self) -> None:
        v1 = tavern_engine.parse_item_variant("+6 Crimson Sword*Elven Long Sword")
        self.assertEqual(v1["baseItem"], "Crimson Sword*Elven Long Sword")
        self.assertEqual(v1["enchant"], 6)
        self.assertEqual(v1["sa"], "")
        self.assertEqual(v1["variantKey"], "+6")

        v2 = tavern_engine.parse_item_variant("Staff of Life Conversion")
        self.assertEqual(v2["baseItem"], "Staff of Life")
        self.assertEqual(v2["enchant"], 0)
        self.assertEqual(v2["sa"], "Conversion")
        self.assertEqual(v2["variantKey"], "SA: Conversion")

        v3 = tavern_engine.parse_item_variant("Homunkulus's Sword", enchant=7, sa="Acumen", augment="Passive: Empower")
        self.assertEqual(v3["baseItem"], "Homunkulus's Sword")
        self.assertEqual(v3["enchant"], 7)
        self.assertEqual(v3["sa"], "Acumen")
        self.assertEqual(v3["variantKey"], "+7 · SA: Acumen · Аугм.")

        # Armor with 'Light' in its name must NOT be stripped as SA!
        v4 = tavern_engine.parse_item_variant("Mithril Light Armor")
        self.assertEqual(v4["baseItem"], "Mithril Light Armor")
        self.assertEqual(v4["sa"], "")
        self.assertEqual(v4["variantKey"], "base")

        # lu4.org `.l2-add` tags for Armor set type ('Robe' / 'Light Armor'), Tier ('Tier B'), and level ranges ('40-51')
        v5 = tavern_engine.parse_item_variant("Blue Wolf Gloves", sa="Robe", tab="armor")
        self.assertEqual(v5["baseItem"], "Blue Wolf Gloves")
        self.assertEqual(v5["sa"], "")
        self.assertEqual(v5["variantKey"], "base")

        v6 = tavern_engine.parse_item_variant("Ash of Reckoning", sa="Tier B", tab="other")
        self.assertEqual(v6["baseItem"], "Ash of Reckoning Tier B")
        self.assertEqual(v6["sa"], "")

        v7 = tavern_engine.parse_item_variant("Elixir of CP (C-Grade) 40-51", sa="40-51", tab="other")
        self.assertEqual(v7["baseItem"], "Elixir of CP (C-Grade)")
        self.assertEqual(v7["sa"], "")

    def test_unpriced_items_never_inflate_tavern_totals_with_phantom_ref_millions(self) -> None:
        db = {
            "catalogItems": [
                {"id": 2391, "name": "Blue Wolf Leather Armor", "cat": "Armor", "grade": "B", "npcPrice": 0},
                {"id": 8639, "name": "Elixir of CP (C-Grade)", "cat": "Supplies", "grade": "C", "npcPrice": 0},
            ],
            "marketData": [],
            "tavernLots": [
                {
                    "shopId": 849073,
                    "status": "active",
                    "title": "Людина — Чаклун (Lv. 66)",
                    "lvl": 66,
                    "mcPrice": 1900,
                    "inventoryItems": [
                        {"name": "Adena", "qty": 500000, "tab": "coins"},
                        {"name": "Blue Wolf Leather Armor", "enchant": 0, "grade": "B", "qty": 1, "tab": "armor"},
                        {"name": "Blue Wolf Gloves", "sa": "Light Armor", "enchant": 3, "grade": "B", "qty": 1, "tab": "armor"},
                        {"name": "Elixir of CP (C-Grade) 40-51", "enchant": 0, "grade": "C", "qty": 9, "tab": "other"},
                    ],
                }
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(db["tavernLots"][0], db)
        # Only confirmed Adena (500k) is counted; consumables (Elixir of CP) are excluded from valuation
        self.assertEqual(ev["confirmedAdena"], 500000)
        self.assertEqual(ev["estimatedAdena"], 0)
        self.assertEqual(ev["unpricedCount"], 2)
        self.assertGreater(ev["netBodyMcEst"], 1800)

        # Equipment ('Blue Wolf Leather Armor') MUST be prioritized above minor supplies ('Elixir of CP') in HUD tasks!
        tasks = tavern_engine.compute_research_tasks(db)
        self.assertEqual(tasks[0]["item"], "Blue Wolf Leather Armor")

    def test_compute_research_tasks_is_fast_at_scale_without_ui_freeze(self) -> None:
        # Regression test: 50 Tavern lots x 25 items + 2,500 catalog items MUST run well under 0.5s (was 56s before!)
        catalog = [{"id": i, "name": f"Catalog Item {i}", "cat": "Armor", "grade": "B"} for i in range(2500)]
        lots = [
            {
                "shopId": 849000 + i,
                "status": "active",
                "title": "Темний Ельф — Старійшина Шилен (Lv. 56)",
                "lvl": 56,
                "mcPrice": 900,
                "inventoryItems": [
                    {"name": f"Unknown Tavern Gear {j}", "enchant": 0, "grade": "C", "qty": 1, "tab": "armor"}
                    for j in range(25)
                ],
            }
            for i in range(50)
        ]
        db = {"catalogItems": catalog, "marketData": [], "tavernLots": lots}
        t0 = time.perf_counter()
        tasks = tavern_engine.compute_research_tasks(db)
        dt = time.perf_counter() - t0
        self.assertGreater(len(tasks), 0)
        self.assertLess(dt, 0.5, f"compute_research_tasks regressed to {dt:.3f}s (must be <0.5s to never freeze HUD!)")

    def test_npc_shop_price_auto_completes_task_and_defer_moves_absent_item_to_bottom(self) -> None:
        db = {
            "catalogItems": [
                {"id": 913, "name": "Mithril Ring", "cat": "Accessory", "grade": "D", "npcPrice": 74640, "npcPriceVerified": True},
                {"id": 920, "name": "Ring of Seal", "cat": "Accessory", "grade": "C", "npcPrice": 0},
                {"id": 895, "name": "Ring of Black Ore", "cat": "Accessory", "grade": "B", "npcPrice": 0},
            ],
            "npcShopPrices": {
                "Mithril Ring": {"item": "Mithril Ring", "price": 74640, "grade": "D", "crystals": 0},
            },
            "marketData": [],
            "tavernDeferredItems": ["Ring of Seal"],
            "tavernLots": [
                {
                    "shopId": 849123,
                    "status": "active",
                    "title": "Темний Ельф — Старійшина Шилен (Lv. 56)",
                    "lvl": 56,
                    "mcPrice": 900,
                    "inventoryItems": [
                        {"name": "Mithril Ring", "enchant": 0, "grade": "D", "qty": 1, "tab": "accessory"},
                        {"name": "Ring of Seal", "enchant": 0, "grade": "C", "qty": 1, "tab": "accessory"},
                        {"name": "Ring of Black Ore", "enchant": 0, "grade": "B", "qty": 1, "tab": "accessory"},
                        {"name": "Shine Pixel Hat", "enchant": 0, "grade": "NG", "qty": 1, "tab": "accessory"},
                        {"name": "Soulshot: No Grade for Beginners", "enchant": 0, "grade": "NG", "qty": 500, "tab": "other"},
                    ],
                }
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(db["tavernLots"][0], db)
        by_name = {it["baseItem"]: it for it in ev["items"]}

        # Mithril Ring has verified Aden NPC price (74,640a) -> guaranteed 50% buyback floor (37,320a), CONFIRMED, NO task!
        self.assertTrue(by_name["Mithril Ring"]["confirmed"])
        self.assertEqual(by_name["Mithril Ring"]["confirmedAdena"], 37320)
        self.assertFalse(by_name["Mithril Ring"]["needsTask"])

        # Shine Pixel Hat & Beginner Soulshots -> filtered out as non-tradeable!
        self.assertFalse(by_name["Shine Pixel Hat"]["isTradeable"])
        self.assertFalse(by_name["Soulshot: No Grade for Beginners"]["isTradeable"])

        # Tasks: Ring of Black Ore (active) MUST appear FIRST, Ring of Seal (deferred '⏳ Нема') MUST stay at BOTTOM!
        tasks = tavern_engine.compute_research_tasks(db)
        self.assertEqual([t["item"] for t in tasks], ["Ring of Black Ore", "Ring of Seal"])
        self.assertFalse(tasks[0]["deferred"])
        self.assertTrue(tasks[1]["deferred"])

        # Once a live seller appears for Ring of Seal (1/3), it auto-undefers and floats back up!
        now_ts = int(time.time())
        db["marketData"].append(
            {"id": 77777, "ts": now_ts, "item": "Ring of Seal", "baseItem": "Ring of Seal", "variantKey": "base", "type": "Sell", "price": 500000, "qty": 1, "seller": "JewelShop"}
        )
        tasks_after = tavern_engine.compute_research_tasks(db)
        self.assertEqual(tasks_after[0]["item"], "Ring of Seal")
        self.assertFalse(tasks_after[0]["deferred"])

    def test_mc_shop_catalog_handles_untradeable_and_tradeable_mc_items(self) -> None:
        db = {
            "catalogItems": [],
            "npcShopPrices": {},
            "marketData": [],
            "tavernLots": [
                {
                    "shopId": 849999,
                    "status": "active",
                    "title": "Темний Ельф — Старійшина Шилен (Lv. 58)",
                    "lvl": 58,
                    "mcPrice": 900,
                    "inventoryItems": [
                        {"name": "Box with Ranged Autoloot for 1500 range 100 days", "qty": 1, "tab": "other"},
                        {"name": "Silent Warrior Hat", "qty": 1, "tab": "accessory"},
                        {"name": "Expand Inventory", "qty": 1, "tab": "other"},
                        {"name": "Box with Rune of EXP & SP +15% for 60 minutes", "qty": 2, "tab": "other"},
                    ],
                }
            ],
        }
        ev = tavern_engine.evaluate_tavern_lot(db["tavernLots"][0], db)
        by_name = {it["baseItem"]: it for it in ev["items"]}

        # Untradeable MC-store items -> 0a liquidation, no HUD task, shows MC store reference cleanly
        self.assertFalse(by_name["Box with Ranged Autoloot for 1500 range 100 days"]["isTradeable"])
        self.assertEqual(by_name["Box with Ranged Autoloot for 1500 range 100 days"]["confirmedAdena"], 0)
        self.assertIn("250 MC", by_name["Box with Ranged Autoloot for 1500 range 100 days"]["priceSource"])
        self.assertFalse(by_name["Silent Warrior Hat"]["isTradeable"])
        self.assertIn("200 MC", by_name["Silent Warrior Hat"]["priceSource"])
        self.assertFalse(by_name["Expand Inventory"]["isTradeable"])

        # Tradeable EXP Rune box (3 MC x 2) -> estimated transparently from MC store ceiling, zero HUD clutter
        rune_ev = by_name["Box with Rune of EXP & SP +15% for 60 minutes"]
        self.assertTrue(rune_ev["isTradeable"])
        self.assertGreater(rune_ev["estimatedAdena"], 50_000)
        self.assertFalse(rune_ev["needsTask"])
        self.assertEqual(tavern_engine.compute_research_tasks(db), [])

    def test_three_price_consistency_rejects_extreme_outliers(self) -> None:
        now_ts = int(time.time())
        # Two extreme troll prices (1a, 99B) + only 2 normal prices -> MUST NOT be confirmed!
        noisy_market = [
            {"id": 1001, "ts": now_ts, "item": "Avadon Shield", "baseItem": "Avadon Shield", "variantKey": "base", "type": "Sell", "price": 1, "seller": "TrollLow"},
            {"id": 1002, "ts": now_ts, "item": "Avadon Shield", "baseItem": "Avadon Shield", "variantKey": "base", "type": "Sell", "price": 1_900_000, "seller": "RealA"},
            {"id": 1003, "ts": now_ts, "item": "Avadon Shield", "baseItem": "Avadon Shield", "variantKey": "base", "type": "Sell", "price": 2_100_000, "seller": "RealB"},
            {"id": 1004, "ts": now_ts, "item": "Avadon Shield", "baseItem": "Avadon Shield", "variantKey": "base", "type": "Sell", "price": 99_000_000_000, "seller": "TrollHigh"},
        ]
        conf2 = tavern_engine.evaluate_item_price_confidence("Avadon Shield", noisy_market)
        self.assertFalse(conf2["confirmed"])
        self.assertEqual(conf2["consistentCount"], 2)
        self.assertEqual(conf2["neededScans"], 1)

        # Add 3rd consistent seller -> CONFIRMED with median ~2.1M (ignoring 1a and 99B!)
        noisy_market.append(
            {"id": 1005, "ts": now_ts, "item": "Avadon Shield", "baseItem": "Avadon Shield", "variantKey": "base", "type": "Sell", "price": 2_250_000, "seller": "RealC"}
        )
        conf3 = tavern_engine.evaluate_item_price_confidence("Avadon Shield", noisy_market)
        self.assertTrue(conf3["confirmed"])
        self.assertEqual(conf3["consistentCount"], 3)
        self.assertEqual(conf3["price"], 2_100_000)

    def test_consumables_capped_and_personal_and_enchanted_excluded_from_tasks(self) -> None:
        catalog = [
            {"id": 1832, "name": "Greater Antidote", "cat": "Supplies", "grade": "NG", "npcPrice": 300},
            {"id": 736, "name": "Scroll of Escape", "cat": "Supplies", "grade": "NG", "npcPrice": 400},
            {"id": 673, "name": "Avadon Shield", "cat": "Armor", "grade": "B", "npcPrice": 286000},
            {"id": 2582, "name": "Crimson Sword*Elven Long Sword", "cat": "Weapon", "grade": "C", "npcPrice": 1500000},
        ]
        db = {
            "catalogItems": catalog,
            "marketData": [],
            "npcShopPrices": {"Greater Antidote": {"price": 300}},
            "tavernLots": [
                {
                    "shopId": 848529,
                    "status": "active",
                    "title": "Темний Ельф — Старійшина Шилен (Lv. 56)",
                    "lvl": 56,
                    "mcPrice": 950,
                    "inventoryItems": [
                        {"name": "Adena", "qty": 488430, "tab": "coins"},
                        {"name": "Greater Antidote", "qty": 37, "tab": "other"},
                        {"name": "Scroll of Escape", "qty": 12, "tab": "other"},
                        {"name": "Personal Greater Healing Potion", "qty": 100, "tab": "other", "isPersonal": True},
                        {"name": "Scepter of a Thousand Curses", "sa": "Lifebane", "qty": 1, "tab": "weapon"},
                        {"name": "Crimson Sword*Elven Long Sword", "enchant": 6, "grade": "C", "qty": 1, "tab": "weapon"},
                        {"name": "Avadon Shield", "enchant": 0, "grade": "B", "qty": 1, "tab": "armor"},
                    ],
                }
            ],
        }

        ev = tavern_engine.evaluate_tavern_lot(db["tavernLots"][0], db)
        by_name = {it["baseItem"]: it for it in ev["items"]}

        # Greater Antidote x37 MUST NEVER inflate to millions from ref_price_bands!
        self.assertLessEqual(by_name["Greater Antidote"]["confirmedAdena"], 37 * 600)
        self.assertLessEqual(by_name["Scroll of Escape"]["confirmedAdena"], 12 * 800)

        # Personal & Scepter of a Thousand Curses -> 0a, non-tradeable, no HUD task
        self.assertFalse(by_name["Personal Greater Healing Potion"]["isTradeable"])
        self.assertEqual(by_name["Personal Greater Healing Potion"]["confirmedAdena"], 0)
        self.assertFalse(by_name["Scepter of a Thousand Curses"]["isTradeable"])
        self.assertFalse(by_name["Scepter of a Thousand Curses"]["needsTask"])

        # +6 Duals -> NOT added to HUD tasks!
        self.assertFalse(by_name["Crimson Sword*Elven Long Sword"]["needsTask"])
        # +0 Avadon Shield (0/3 prices) -> MUST be added to HUD tasks!
        self.assertTrue(by_name["Avadon Shield"]["needsTask"])

        tasks = tavern_engine.compute_research_tasks(db)
        self.assertEqual([t["item"] for t in tasks], ["Avadon Shield"])
        # Must NOT declare false-positive jackpot when prices are unconfirmed!
        self.assertNotEqual(ev["verdictCode"], "jackpot")
        # 15% commission reflected: bodyResaleNetMc == round(fairBodyMc * 0.85, 1)
        self.assertAlmostEqual(ev["bodyResaleNetMc"], round(ev["fairBodyMc"] * 0.85, 1), places=1)

    def test_variant_lots_never_trigger_fake_arbitrage_against_base(self) -> None:
        now_ts = int(time.time())
        db = {
            "catalogItems": [
                {"id": 189, "name": "Staff of Life", "cat": "Weapon", "grade": "D", "npcPrice": 800000},
            ],
            "marketData": [
                # Someone sells +0 base Staff of Life for 1.6M
                {"id": 9001, "ts": now_ts, "item": "Staff of Life", "baseItem": "Staff of Life", "enchant": 0, "sa": "", "variantKey": "base", "type": "Sell", "price": 1_600_000, "qty": 1, "seller": "BaseSeller"},
                # Someone buys +6 Staff of Life for 5.0M -> DIFFERENT variant! MUST NOT create fake flip signal!
                {"id": 9002, "ts": now_ts, "item": "+6 Staff of Life", "baseItem": "Staff of Life", "enchant": 6, "sa": "", "variantKey": "+6", "type": "Buy", "price": 5_000_000, "qty": 1, "seller": "EnchBuyer"},
            ],
            "settings": app_settings.normalize_settings({"min_signal_profit": 500, "min_signal_pct": 5}),
        }
        signals = enrich_mod.compute_trade_signals(db)
        flip_signals = [s for s in signals if s.get("kind") == "flip"]
        self.assertEqual(flip_signals, [])

    def test_telegram_tavern_deal_alert_and_cooldown(self) -> None:
        sent_messages = []

        def fake_sender(token: str, chat_id: str, text: str):
            sent_messages.append((token, chat_id, text))
            return True, "OK"

        engine = TelegramAlertEngine(sender=fake_sender)
        db = {
            "settings": app_settings.normalize_settings(
                {
                    "tg_enabled": True,
                    "tg_bot_token": "999:TOKEN",
                    "tg_chat_id": "123456",
                    "tg_notify_arbitrage": True,
                    "tg_cooldown_sec": 300,
                }
            )
        }
        lot = {
            "shopId": 849111,
            "title": "Темний Ельф — Старійшина Шилен (Lv. 62)",
            "lvl": 62,
            "mcPrice": 600,
            "purchaseUrl": "https://lu4.org/panel/market/purchase-character/849111",
        }
        hot_ev = {
            "verdictCode": "jackpot",
            "verdict": "🔥 ДЖЕКПОТ (Підтв. профіт!)",
            "confirmedAdena": 16_000_000,
            "estimatedAdena": 2_000_000,
            "confirmedRecoveryPct": 94.0,
            "totalRecoveryPct": 105.0,
            "netBodyMcEst": 0,
            "fairBodyMc": 1125,
            "needsScanCount": 0,
        }
        fired1 = engine.notify_tavern_deal(db, lot, hot_ev, now_ts=1000.0, sync_deliver=True)
        self.assertTrue(fired1)
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("849111", sent_messages[0][2])

        # Second call within cooldown must be deduplicated
        fired2 = engine.notify_tavern_deal(db, lot, hot_ev, now_ts=1020.0, sync_deliver=True)
        self.assertFalse(fired2)
        self.assertEqual(len(sent_messages), 1)


class AdenShotsAndSamePriceSellersTest(unittest.TestCase):
    def setUp(self):
        self.catalog = [
            {"id": 3950, "name": "Blessed Spiritshot (B-Grade)", "cat": "Supplies", "grade": "B", "npcPrice": 0},
            {"id": 2512, "name": "Spiritshot (B-Grade)", "cat": "Supplies", "grade": "B", "npcPrice": 0},
            {"id": 1465, "name": "Soulshot (B-Grade)", "cat": "Supplies", "grade": "B", "npcPrice": 0},
            {"id": 1463, "name": "Soulshot: D-grade", "cat": "Supplies", "grade": "D", "npcPrice": 0},
            {"id": 633, "name": "Zubei's Shield", "cat": "Armor", "grade": "B", "npcPrice": 0},
            {"id": 2463, "name": "Divine Gloves", "cat": "Armor", "grade": "C", "npcPrice": 0},
            {"id": 955, "name": "Scroll: Enchant Weapon (D)", "cat": "Enchant", "grade": "D", "npcPrice": 0},
            {"id": 1055, "name": "Assist Manager", "cat": "Supplies", "grade": "NG", "npcPrice": 600},
            {"id": 234, "name": "Demon's Dagger", "cat": "Weapon", "grade": "B", "npcPrice": 0},
        ]

    def test_split_and_faint_dash_store_headers_parse_reliably(self):
        # WinRT OCR frequently splits 'Private Store:' and 'Adena (Sell) - Nick' across lines
        hdr1, r1 = hud.extract_store_header_verified(["Private Store:", "noise", "Adena (Sell) - Heroic", "Purchase List"])
        self.assertEqual(hdr1, ("Sell", "Heroic"))
        self.assertEqual(r1, "header_split_verified")

        # Reversed order (captured live in Aden on MojemHuje!)
        hdr2, r2 = hud.extract_store_header_verified(["Adena (Sell) - MojemHuje", "Private Store:", "Purchase List"])
        self.assertEqual(hdr2, ("Sell", "MojemHuje"))
        self.assertEqual(r2, "header_split_verified")

        # Faint or dropped dash between (Sell) and Nick
        hdr3, r3 = hud.extract_store_header_verified(["Private Store: Adena (Sell) Petra", "Purchase List"])
        self.assertEqual(hdr3, ("Sell", "Petra"))
        self.assertEqual(r3, "header_verified")

        hdr4, r4 = hud.extract_store_header_verified(["Private Store:", "Adena (Buy) . Salmosa", "For Sale"])
        self.assertEqual(hdr4, ("Buy", "Salmosa"))
        self.assertEqual(r4, "header_split_verified")

        # Conflict guard must remain active even on split headers!
        hdr_bad, r_bad = hud.extract_store_header_verified(["Private Store:", "Adena (Sell) - Petra", "For Sale"])
        self.assertIsNone(hdr_bad)
        self.assertEqual(r_bad, "conflict")

        # Overhead shop signs with angle brackets must NEVER match
        hdr_sign, _ = hud.extract_store_header_verified(["<Private Store - Sell>", "Adena (Sell) - Ghost"])
        self.assertIsNone(hdr_sign)

    def test_shot_and_armor_tooltips_parse_even_without_id_or_far_id(self):
        # 1. Blessed Spiritshot (B-Grade) with NO ID line at all (previously dropped by 'spiritshot' in skip_words!)
        lines_no_id = [
            "Private Store:",
            "Adena (Sell) - Petra",
            "Purchase List",
            "Blessed Spiritshot (B-Grade) (5,000)",
            "Unit Price : 495 Adena",
            "Total Price : 2,475,000 Adena",
            "Quantity : 5,000",
        ]
        off1 = hud.extract_tooltip_offer(lines_no_id, None, self.catalog)
        self.assertIsNotNone(off1)
        self.assertEqual(off1["item"], "Blessed Spiritshot (B-Grade)")
        self.assertEqual(off1["seller"], "Petra")
        self.assertEqual(off1["price"], 495)
        self.assertEqual(off1["qty"], 5000)

        # 2. Soulshot: D-grade with ID line 35 lines below Unit Price (interleaved Broker + Chat lines!)
        lines_far_id = [
            "Private Store: Adena (Sell) Petra",
            "Purchase List",
            "Soulshot: D-grade (10,000)",
            "Unit Price : 8 Adena",
            "Quantity : 10,000",
        ] + [f"Chat line {i}" for i in range(32)] + ["1D: 1,463"]
        off2 = hud.extract_tooltip_offer(lines_far_id, None, self.catalog)
        self.assertIsNotNone(off2)
        self.assertEqual(off2["item"], "Soulshot: D-grade")
        self.assertEqual(off2["price"], 8)

        # 3. Shield & Gloves tooltips without ID line must NOT be dropped by slot skip words
        lines_shield = [
            "Private Store: Adena (Sell) - Salmosa",
            "Purchase List",
            "Zubei's Shield",
            "Shield",
            "Price : 1,250,000 Adena",
        ]
        off3 = hud.extract_tooltip_offer(lines_shield, None, self.catalog)
        self.assertIsNotNone(off3)
        self.assertEqual(off3["item"], "Zubei's Shield")
        self.assertEqual(off3["price"], 1250000)

        # 4. Weapon stat lines ('Soulshot: 2', 'Spiritshot: 1') must STILL be skipped cleanly
        lines_weapon = [
            "Private Store: Adena (Sell) - Luck",
            "Purchase List",
            "Assist Manager",
            "Demon's Dagger",
            "Soulshot: 2",
            "Spiritshot: 1",
            "Price : 8,500,000 Adena",
        ]
        off4 = hud.extract_tooltip_offer(lines_weapon, None, self.catalog)
        self.assertIsNotNone(off4)
        self.assertEqual(off4["item"], "Demon's Dagger")
        self.assertEqual(off4["price"], 8500000)

    def test_multiple_distinct_sellers_same_price_all_saved_sorted_by_qty_and_confirm_task(self):
        import time as _time
        from market_filters import filter_statistical_outliers

        now_ts = int(_time.time())
        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.db = {
            "catalogItems": list(self.catalog),
            "marketData": [],
            "tavernLots": [
                {
                    "shopId": 99001,
                    "title": "Shillien Elder (Lv. 58)",
                    "lvl": 58,
                    "mcPrice": 900,
                    "inventoryItems": [
                        {"name": "Blessed Spiritshot (B-Grade)", "qty": 2000, "enchant": 0, "sa": ""},
                    ],
                }
            ],
            "npcShopPrices": {},
            "tavernIgnoredItems": [],
            "tavernDeferredItems": [],
        }
        fake_hud._seller_visit_ts = {}
        fake_hud._last_upsert_reject_reason = ""
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}

        # Before scanning: shots are excluded from Tavern evaluation and HUD research tasks
        tasks0 = te.compute_research_tasks(fake_hud.db)
        self.assertFalse(any(t["item"] == "Blessed Spiritshot (B-Grade)" for t in tasks0))

        # 5 distinct Aden sellers all selling Blessed Spiritshot (B-Grade) at the EXACT SAME price 495a
        sellers_in = [
            ("SOSKODEL", 3023),
            ("Petra", 13230),
            ("Salmosa", 10000),
            ("Luck", 17750),
            ("Motya", 9561),
        ]
        for nick, qty in sellers_in:
            saved = fake_hud._upsert_market_offer(
                {
                    "item": "Blessed Spiritshot (B-Grade)",
                    "baseItem": "Blessed Spiritshot (B-Grade)",
                    "cat": "Supplies",
                    "type": "Sell",
                    "price": 495,
                    "qty": qty,
                    "seller": nick,
                    "city": "Аден",
                },
                "Аден · Тултіп Private Store (F8/Auto)",
            )
            self.assertTrue(saved, f"Seller {nick} at same price 495a must be saved!")

        self.assertEqual(len(fake_hud.db["marketData"]), 5)
        stored_sellers = {m["seller"] for m in fake_hud.db["marketData"]}
        self.assertEqual(stored_sellers, {"SOSKODEL", "Petra", "Salmosa", "Luck", "Motya"})

        # Equal-price Sell sorting puts LARGEST stock first (Luck 17,750 -> Petra 13,230 -> Salmosa 10,000 ...)
        _buys, sorted_sells = filter_statistical_outliers([], fake_hud.db["marketData"])
        self.assertEqual([s["seller"] for s in sorted_sells], ["Luck", "Petra", "Salmosa", "Motya", "SOSKODEL"])

        # Confidence check reaches 5/3 confirmed and auto-clears the HUD research task!
        conf = te.evaluate_item_price_confidence("Blessed Spiritshot (B-Grade)", fake_hud.db["marketData"])
        self.assertTrue(conf["confirmed"])
        self.assertEqual(conf["consistentCount"], 5)
        self.assertEqual(conf["price"], 495)

        tasks_after = te.compute_research_tasks(fake_hud.db)
        self.assertFalse(any(t["item"] == "Blessed Spiritshot (B-Grade)" for t in tasks_after))

        # Compact HUD item name preserves grades (B/C/D/A) on 290px width
        self.assertEqual(hud.LU4HudOverlay._compact_hud_item_name("Blessed Spiritshot (B-Grade)"), "B.Spiritshot (B)")
        self.assertEqual(hud.LU4HudOverlay._compact_hud_item_name("Blessed Spiritshot (D-Grade)"), "B.Spiritshot (D)")
        self.assertEqual(hud.LU4HudOverlay._compact_hud_item_name("Soulshot (A-Grade)"), "Soulshot (A)")

        # HUD top-banner deal button cycles through all tied same-price sellers on repeated clicks
        copied = []
        fake_hud._deal_sell_nicks = ["Luck", "Petra", "Salmosa"]
        fake_hud._deal_sell_idx = 0
        fake_hud._deal_sell_nick = "Luck"
        fake_hud._copy_to_clipboard = lambda txt: copied.append(txt)
        fake_hud._copy_deal_target("sell")
        fake_hud._copy_deal_target("sell")
        fake_hud._copy_deal_target("sell")
        fake_hud._copy_deal_target("sell")
        self.assertEqual(copied, ["/target Luck", "/target Petra", "/target Salmosa", "/target Luck"])

    def test_crystal_arbitrage_requires_live_buy_order_never_fallback_or_sell_only(self):
        import time as _time
        from market_filters import compute_instant_crystal_exit

        now_ts = int(_time.time())
        armor_lot = {
            "id": now_ts * 1000,
            "ts": now_ts,
            "item": "Mithril Banded Mail",
            "baseItem": "Mithril Banded Mail",
            "variantKey": "base",
            "cat": "Armor",
            "type": "Sell",
            "price": 95000,
            "qty": 1,
            "seller": "Boor",
            "crystals": 216,
            "crystalGrade": "D",
        }
        cry_sell_only = {
            "id": now_ts * 1000 + 1,
            "ts": now_ts,
            "item": "Crystal (D-Grade)",
            "baseItem": "Crystal (D-Grade)",
            "variantKey": "base",
            "cat": "Crafting",
            "type": "Sell",
            "price": 600,
            "qty": 5000,
            "seller": "SlowSeller",
        }
        cry_tiny_buy = {
            "id": now_ts * 1000 + 2,
            "ts": now_ts,
            "item": "Crystal (D-Grade)",
            "baseItem": "Crystal (D-Grade)",
            "variantKey": "base",
            "cat": "Crafting",
            "type": "Buy",
            "price": 500,
            "qty": 10,  # Only buys 10 crystals -> 5,000a << 95,000a!
            "seller": "TinyBuyer",
        }
        cry_real_buy = {
            "id": now_ts * 1000 + 3,
            "ts": now_ts,
            "item": "Crystal (D-Grade)",
            "baseItem": "Crystal (D-Grade)",
            "variantKey": "base",
            "cat": "Crafting",
            "type": "Buy",
            "price": 500,
            "qty": 500,  # Buys 500 crystals @ 500a -> 216*500 = 108,000a > 95,000a (+13,000a instant!)
            "seller": "InstantBuyer",
        }
        base_cat = [
            {"id": 1458, "name": "Crystal (D-Grade)", "cat": "Crafting", "grade": "D", "npcPrice": 0},
            {"id": 395, "name": "Mithril Banded Mail", "cat": "Armor", "grade": "D", "npcPrice": 0},
        ]

        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}
        fake_hud._get_max_age_hours = lambda: 12.0

        tg_engine = TelegramAlertEngine(sender=lambda *a, **k: (True, "ok"))
        tg_settings = app_settings.normalize_settings({"tg_enabled": True, "tg_notify_arbitrage": True})

        # Case 1: ZERO crystal lots (user's exact screenshot scenario!) -> NO signal anywhere!
        db_empty = {"catalogItems": base_cat, "marketData": [armor_lot], "settings": tg_settings}
        fake_hud.db = db_empty
        self.assertIsNone(fake_hud._eval_crystal_deal(armor_lot))
        self.assertIsNone(tg_engine._eval_crystal_deal(db_empty, armor_lot, tg_settings, float(now_ts)))
        sigs_empty = enrich_mod.compute_trade_signals(db_empty)
        self.assertFalse(any(s.get("signalType") == "CRYSTAL_FLIP" for s in sigs_empty))

        # Case 2: Crystal SELL-only listing (no Buy order!) -> STILL NO signal!
        db_sell_only = {"catalogItems": base_cat, "marketData": [armor_lot, cry_sell_only], "settings": tg_settings}
        fake_hud.db = db_sell_only
        self.assertIsNone(fake_hud._eval_crystal_deal(armor_lot))
        self.assertIsNone(tg_engine._eval_crystal_deal(db_sell_only, armor_lot, tg_settings, float(now_ts)))
        sigs_sell_only = enrich_mod.compute_trade_signals(db_sell_only)
        self.assertFalse(any(s.get("signalType") == "CRYSTAL_FLIP" for s in sigs_sell_only))

        # Case 3: Tiny bait Buy order (qty=10 @ 500a = 5,000a vs 95,000a) -> profit is negative, NOT a positive signal!
        db_tiny = {"catalogItems": base_cat, "marketData": [armor_lot, cry_tiny_buy], "settings": tg_settings}
        fake_hud.db = db_tiny
        cd_tiny = fake_hud._eval_crystal_deal(armor_lot)
        self.assertIsNotNone(cd_tiny)
        self.assertLess(cd_tiny["profit"], 0)
        self.assertEqual(cd_tiny["revenue"], 5000)
        sigs_tiny = enrich_mod.compute_trade_signals(db_tiny)
        self.assertFalse(any(s.get("signalType") == "CRYSTAL_FLIP" for s in sigs_tiny))

        # Case 4: Real live Buy order covering all 216 crystals @ 500a -> +13,000a instant profit!
        db_real = {"catalogItems": base_cat, "marketData": [armor_lot, cry_real_buy], "settings": tg_settings}
        fake_hud.db = db_real
        cd_real = fake_hud._eval_crystal_deal(armor_lot)
        self.assertIsNotNone(cd_real)
        self.assertEqual(cd_real["revenue"], 108000)
        self.assertEqual(cd_real["profit"], 13000)
        self.assertEqual(cd_real["cry_buyer"]["seller"], "InstantBuyer")
        cd_tg = tg_engine._eval_crystal_deal(db_real, armor_lot, tg_settings, float(now_ts))
        self.assertIsNotNone(cd_tg)
        self.assertEqual(cd_tg["profit"], 13000)
        sigs_real = enrich_mod.compute_trade_signals(db_real)
        self.assertTrue(any(s.get("signalType") == "CRYSTAL_FLIP" and s.get("flipProfit") == 13000 for s in sigs_real))

        # Verify shared helper directly
        self.assertIsNone(compute_instant_crystal_exit(216, []))
        ex = compute_instant_crystal_exit(216, [cry_real_buy])
        self.assertTrue(ex["fully_covered"])
        self.assertEqual(ex["revenue"], 108000)

    def test_crystal_d_buy_190a_saves_cleanly_and_opening_store_never_wipes_seller_lots(self):
        import time as _time

        now_ts = int(_time.time())
        cat = [
            {"id": 1458, "name": "Crystal (D-Grade)", "cat": "Crafting", "grade": "D", "npcPrice": 650},
            {"id": 1459, "name": "Crystal (C-Grade)", "cat": "Crafting", "grade": "C", "npcPrice": 3000},
        ]
        # Exact OCR lines from live screenshot: IZvezdaBaletal buying Crystal (D-Grade) @ 190a x 11,236
        lines_cry_190 = [
            "Private Store: Adena (Buy) - IZvezdaBaletal",
            "For Sale",
            "Items on Sale",
            "Crystal (D-Grade) (11,236) D",
            "Unit Price : 190 Adena",
            "Total Price : 2,134,840 Adena",
            "Quantity : 11,236",
            "ID: 1,458",
            "Price (adena): 650",
        ]
        off = hud.extract_tooltip_offer(lines_cry_190, None, cat)
        self.assertIsNotNone(off)
        self.assertEqual(off["item"], "Crystal (D-Grade)")
        self.assertEqual(off["type"], "Buy")
        self.assertEqual(off["price"], 190)
        self.assertEqual(off["qty"], 11236)
        self.assertEqual(off["seller"], "IZvezdaBaletal")

        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.db = {"catalogItems": cat, "marketData": [], "npcShopPrices": {}, "tavernLots": []}
        fake_hud._seller_visit_ts = {}
        fake_hud._last_upsert_reject_reason = ""
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}
        fake_hud._get_max_age_hours = lambda: 12.0

        saved = fake_hud._upsert_market_offer(off, "Глудіо · Тултіп Private Store (F8/Auto)")
        self.assertTrue(saved)
        self.assertEqual(len(fake_hud.db["marketData"]), 1)
        self.assertEqual(fake_hud.db["marketData"][0]["price"], 190)

        # Freshly scanned lot (<10 min old) must NOT be wiped by _clear_seller_stale_lots
        purged_fresh = fake_hud._clear_seller_stale_lots("IZvezdaBaletal", "Buy", keep_item_low="crystal (c-grade)")
        self.assertEqual(purged_fresh, 0)
        self.assertEqual(len(fake_hud.db["marketData"]), 1)

        # Left-clipped Broker nick ('ezdaBaletal') must match full scanned nick ('IZvezdaBaletal')
        fake_hud._broker_session = {
            "item": "Crystal (D-Grade)",
            "mode": "Buy",
            "total_count": 1,
            "seen": {"ezdabaletal": {"seller": "ezdaBaletal", "qty": 11236}},
            "skipped": set(),
        }
        diff = fake_hud._compute_broker_diff()
        self.assertEqual(len(diff["missing"]), 0)
        self.assertEqual(len(diff["fresh"]), 1)

    def test_enchanted_guardian_sword_life_stone_and_unknown_items_save_directly_no_drops(self):
        import time as _time
        from market_filters import filter_statistical_outliers

        now_ts = int(_time.time())
        cat = [
            {"id": 7883, "name": "Guardian Sword", "cat": "Weapon", "grade": "B", "npcPrice": 10091400, "icon": "gs.webp"},
            {"id": 284, "name": "Dark Elven Bow", "cat": "Weapon", "grade": "C", "npcPrice": 0},
            {"id": 36185, "name": "Superior-Grade Life Stone", "cat": "Supplies", "grade": "NG", "npcPrice": 0},
        ]

        # Scenario 1: Exact '+4 Guardian Sword [B]' @ 69,999,555a with interleaved Item Broker line ('Dark Elven Bow')
        lines_gs_interleaved = [
            "Private Store: Adena (Sell) - Pohs0",
            "Purchase List",
            "+4 Guardian Sword [B]",
            "Dark Elven Bow",
            "Sword / Two-handed",
            "Price : 69,999,555 Adena",
            "P. Atk.: 256 (236 +20)",
            "ID: 7,883",
            "Crystals: 1,346",
        ]
        off_gs = hud.extract_tooltip_offer(lines_gs_interleaved, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_gs)
        self.assertEqual(off_gs["item"], "+4 Guardian Sword")
        self.assertEqual(off_gs["baseItem"], "Guardian Sword")
        self.assertEqual(off_gs["enchant"], 4)
        self.assertEqual(off_gs["price"], 69_999_555)
        self.assertEqual(off_gs["seller"], "Pohs0")

        # Scenario 2: WinRT OCR splits blue '+4' onto its own adjacent line before 'Guardian Sword [B]'
        lines_gs_split = [
            "Private Store: Adena (Sell) - Pohs0",
            "Purchase List",
            "+4",
            "Guardian Sword [B]",
            "Sword / Two-handed",
            "Price : 69,999,555 Adena",
            "ID: 7,883",
        ]
        off_gs2 = hud.extract_tooltip_offer(lines_gs_split, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_gs2)
        self.assertEqual(off_gs2["item"], "+4 Guardian Sword")
        self.assertEqual(off_gs2["enchant"], 4)

        # Scenario 3: Superior-Grade Life Stone @ 14,000,000a (Buy, DEMPINGRINKA)
        lines_ls = [
            "Private Store: Adena (Buy) - DEMPINGRINKA",
            "For Sale",
            "Superior-Grade Life Stone (2)",
            "Unit Price : 14,000,000 Adena",
            "Quantity : 2",
            "ID: 36,185",
        ]
        off_ls = hud.extract_tooltip_offer(lines_ls, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_ls)
        self.assertEqual(off_ls["item"], "Superior-Grade Life Stone")
        self.assertEqual(off_ls["price"], 14_000_000)

        # Scenario 4: Brand-new item NOT in catalogItems yet -> still saved & auto-added to catalog!
        lines_new = [
            "Private Store: Adena (Sell) - CustomTrader",
            "Purchase List",
            "Relic of Aden Custom (1)",
            "Unit Price : 77,777,777 Adena",
            "Quantity : 1",
            "ID: 99,123",
        ]
        off_new = hud.extract_tooltip_offer(lines_new, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_new)
        self.assertEqual(off_new["item"], "Relic of Aden Custom")
        self.assertEqual(off_new["price"], 77_777_777)

        # Save ALL directly into main DB (NO quarantine, NO drops!)
        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.db = {"catalogItems": list(cat), "marketData": [], "npcShopPrices": {}, "tavernLots": []}
        fake_hud._seller_visit_ts = {}
        fake_hud._last_upsert_reject_reason = ""
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}
        fake_hud._get_max_age_hours = lambda: 12.0

        self.assertTrue(fake_hud._upsert_market_offer(off_gs, "Гіран · Тултіп Private Store (F8/Auto)"))
        self.assertTrue(fake_hud._upsert_market_offer(off_ls, "Гіран · Тултіп Private Store (F8/Auto)"))
        self.assertTrue(fake_hud._upsert_market_offer(off_new, "Гіран · Тултіп Private Store (F8/Auto)"))
        self.assertEqual(len(fake_hud.db["marketData"]), 3)
        self.assertNotIn("quarantineMarketData", fake_hud.db)

        # Standalone '+4 Guardian Sword' & 'Relic of Aden Custom' auto-registered in catalogItems!
        cat_names = {c["name"] for c in fake_hud.db["catalogItems"]}
        self.assertIn("+4 Guardian Sword", cat_names)
        self.assertIn("Relic of Aden Custom", cat_names)

        # '+4 Guardian Sword' is completely isolated from '+0 Guardian Sword' and has ZERO outlier filtering
        off_gs_high = dict(off_gs, seller="WhaleSeller", price=250_000_000)
        self.assertTrue(fake_hud._upsert_market_offer(off_gs_high, "Гіран · Тултіп Private Store (F8/Auto)"))
        _b_gs4, s_gs4 = fake_hud._clean_item_buys_sells("+4 Guardian Sword")
        self.assertEqual(len(s_gs4), 2)
        self.assertEqual([x["price"] for x in s_gs4], [69_999_555, 250_000_000])
        _b_gs0, s_gs0 = fake_hud._clean_item_buys_sells("Guardian Sword")
        self.assertEqual(len(s_gs0), 0)

        # Superior-Grade Life Stone @ 14M is visible immediately (sole lot never hidden!)
        b_ls, _s_ls = fake_hud._clean_item_buys_sells("Superior-Grade Life Stone")
        self.assertEqual(len(b_ls), 1)
        self.assertEqual(b_ls[0]["price"], 14_000_000)

        # Statistical outlier check ONLY removes extreme 99,999,999 troll when comparing >= 2 real lots!
        s_clean_single = filter_statistical_outliers([], [{"price": 99_999_999, "qty": 1, "seller": "OnlyOne"}])[1]
        self.assertEqual(len(s_clean_single), 1)
        s_clean_multi = filter_statistical_outliers(
            [],
            [
                {"price": 100_000, "qty": 10, "seller": "Real1"},
                {"price": 110_000, "qty": 10, "seller": "Real2"},
                {"price": 99_999_999, "qty": 1, "seller": "Troll"},
            ],
        )[1]
        self.assertEqual([x["seller"] for x in s_clean_multi], ["Real1", "Real2"])

    def test_adena_exchange_store_trading_license_ocr_and_catalog(self):
        # Exact OCR lines from user's Offline Trade Manager / Trading License Seller screenshot
        lines_tl = [
            "Store",
            "All",
            "Exchange",
            "Item Information",
            "Trading License 100 days",
            "Personal temporary bonuses:",
            "Offline Trade duration: +12 hours (24 hours in total).",
            "Size of Private Store: +5 slots.",
            "The remaining period decreases even during log-off state.",
            "Required Items",
            "Adena",
            "x 500,000(710,402)",
            "ID: 39,933",
            "Price (adena): 0",
            "Unusable Exchange/Drop/Destroy/Private Store",
        ]
        res = hud.extract_npc_shop_tooltip(lines_tl, [])
        self.assertIsNotNone(res)
        self.assertEqual(res["item"], "Trading License 100 days")
        self.assertEqual(res["id"], 39933)
        self.assertEqual(res["price"], 500_000)
        self.assertEqual(res["currency"], "Adena")
        self.assertTrue(res["untradeable"])

        # All 6 Trading License durations verified in mc_shop_catalog.json
        mc_cat = te.load_mc_shop_catalog()
        expected = {
            "trading license 1 day": 20_000,
            "trading license 3 days": 50_000,
            "trading license 7 days": 100_000,
            "trading license 14 days": 150_000,
            "trading license 30 days": 250_000,
            "trading license 100 days": 500_000,
        }
        for k, exp_p in expected.items():
            self.assertIn(k, mc_cat)
            self.assertEqual(mc_cat[k]["adenaPrice"], exp_p)
            self.assertFalse(mc_cat[k]["tradeable"])

        ev = te.estimate_item_value(
            {"name": "Trading License 100 days", "qty": 1},
            market_data=[],
            catalog_items=[],
            catalog_map={},
            npc_shop_prices={},
        )
        self.assertFalse(ev["isTradeable"])
        self.assertFalse(ev["needsTask"])
        self.assertIn("500,000a", ev["priceSource"])

    def test_word_adena_for_each_price_and_battle_axe_plus4_recovery(self):
        # 1. Word-price parser directly
        self.assertEqual(hud.parse_word_adena_line("(For Each 23 Million Adena)"), (23_000_000, True))
        self.assertEqual(hud.parse_word_adena_line("(For Each 5 Million 555 Thousand 555 Adena)"), (5_555_555, True))
        self.assertEqual(hud.parse_word_adena_line("(For Each 69 Million 999 Thousand 555 Adena)"), (69_999_555, True))
        self.assertEqual(hud.parse_word_adena_line("(For Each 1 Billion 250 Million Adena)"), (1_250_000_000, True))
        self.assertEqual(hud.parse_word_adena_line("(2 Million 134 Thousand 840 Adena)"), (2_134_840, False))

        cat = [
            {"id": 34900, "name": "Battle Axe*Battle Axe", "cat": "Weapon", "grade": "C", "npcPrice": 3677700},
            {"id": 5727, "name": "Zubei's Boots", "cat": "Armor", "grade": "B", "npcPrice": 399100},
        ]

        # 2. Exact live OCR capture from x13's shop where orange digits on 'Price : Adena' were dropped!
        lines_zubei_live = [
            "Private Store: Adena (Sell) - x13",
            "Purchase List",
            "Zubei's Boots Light Armor @",
            "Boots",
            "Price : Adena",
            "(For Each 5 Million 555 Thousand 555 Adena)",
            "P. Def: 41",
            "Weight: 1,180",
            "ID: 5,727",
            "Price (adena): 399,100",
            "Crystals: 53",
        ]
        off_zb = hud.extract_tooltip_offer(lines_zubei_live, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_zb)
        self.assertEqual(off_zb["item"], "Zubei's Boots")
        self.assertEqual(off_zb["price"], 5_555_555)
        self.assertEqual(off_zb["seller"], "x13")
        self.assertEqual(off_zb["crystals"], 53)

        # 3. Exact '+4 Battle Axe*Battle Axe' where BOTH orange '23,000,000' AND purple '+4' were dropped by OCR,
        # and '*' was misread as '"' — recovered 100% via '(For Each 23 Million Adena)' + 'Soulshot/Spiritshot Damage: +2.80%'!
        lines_axe = [
            "Private Store: Adena (Sell) - x13",
            "Purchase List",
            'Battle Axe"Battle Axe [C]',
            "Blunt / Two-handed",
            "Price : Adena",
            "(For Each 23 Million Adena)",
            "P. Atk.: 217 (192 +20)",
            "M. Atk.: 93 (78 +15)",
            "Spiritshot Used: x3",
            "Soulshot Used: x3",
            "Soulshot/Spiritshot Damage: +2.80%",
            "Weight: 3,000",
            "ID: 34,900",
            "Price (adena): 3,677,700",
            "Crystals: 1,471",
        ]
        off_axe = hud.extract_tooltip_offer(lines_axe, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_axe)
        self.assertEqual(off_axe["item"], "+4 Battle Axe*Battle Axe")
        self.assertEqual(off_axe["baseItem"], "Battle Axe*Battle Axe")
        self.assertEqual(off_axe["enchant"], 4)
        self.assertEqual(off_axe["price"], 23_000_000)
        self.assertEqual(off_axe["seller"], "x13")
        self.assertEqual(off_axe["crystals"], 1471)

        # Verify direct save into main DB + standalone catalog entry!
        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.db = {"catalogItems": list(cat), "marketData": [], "npcShopPrices": {}, "tavernLots": []}
        fake_hud._seller_visit_ts = {}
        fake_hud._last_upsert_reject_reason = ""
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}
        self.assertTrue(fake_hud._upsert_market_offer(off_axe, "Глудіо · Тултіп Private Store (F8/Auto)"))
        self.assertEqual(fake_hud.db["marketData"][0]["item"], "+4 Battle Axe*Battle Axe")
        self.assertEqual(fake_hud.db["marketData"][0]["price"], 23_000_000)
        self.assertIn("+4 Battle Axe*Battle Axe", {c["name"] for c in fake_hud.db["catalogItems"]})

    def test_rare_and_epic_jewelry_and_gear_separate_items_from_normal(self):
        import lu4_hud_overlay as hud
        import tavern_engine as te

        cat = [
            {"id": 864, "name": "Earring of Black Ore", "cat": "Accessory", "grade": "B", "npcPrice": 711000, "aliases": []},
            {"id": 926, "name": "Necklace of Black Ore", "cat": "Accessory", "grade": "B", "npcPrice": 948000, "aliases": []},
            {"id": 0, "name": "Necklace", "cat": "Accessory", "grade": "NG", "npcPrice": 21320, "aliases": []},
            {"id": 2493, "name": "Brigandine Shield", "cat": "Armor", "grade": "D", "npcPrice": 72360, "aliases": []},
        ]

        # 1. Exact live WinRT OCR output of Rare 'Earring of Black Ore' (with '@' grade noise, '10: 11,578',
        # 'Rare Effect', AND unrelated 'Brigandine Shield' 20 lines earlier in background chat/HUD!)
        rare_lines = (
            ["Brigandine Shield"]
            + ["noise line"] * 18
            + [
                "• Adena (Sell) - JustTraderka",
                "Private Store.",
                "All",
                "Equip",
                "Items on Sale",
                "Purchase List",
                "Earring of Black Ore @",
                "Earrirg",
                "Price : Adena",
                "(For Each 30 Million Adena)",
                "M. Deft. 54",
                "Weight: 150",
                "Rare Effect",
                "Shock/Mental Resistance +4%.",
                "10: 11,578",
                "Price (adena): 711,000",
                "Crystals: 95",
            ]
        )
        off_rare = hud.extract_tooltip_offer(rare_lines, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_rare)
        self.assertEqual(off_rare["item"], "Earring of Black Ore [Rare]")
        self.assertEqual(off_rare["baseItem"], "Earring of Black Ore")
        self.assertEqual(off_rare["rarity"], "Rare")
        self.assertEqual(off_rare["variantKey"], "Rare")
        self.assertEqual(off_rare["price"], 30_000_000)
        self.assertEqual(off_rare["itemId"], 11578)
        self.assertIn("Resistance +4%", off_rare["rareEffect"])

        # 2. Exact live WinRT OCR output of Normal 'Earring of Black Ore' from the SAME seller (7M)
        norm_lines = [
            "• Adena (Sell) - JustTraderka",
            "Private Store.",
            "Items on Sale",
            "Purchase List",
            "Earring of Black Ore @",
            "Earrirg",
            "Price : Adena",
            "(For Each 7 Million Adena)",
            "M. Deft. 54",
            "Weight: 150",
            "ID: 864",
            "Price (adena): 711,000",
            "Crystals: 95",
        ]
        off_norm = hud.extract_tooltip_offer(norm_lines, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_norm)
        self.assertEqual(off_norm["item"], "Earring of Black Ore")
        self.assertEqual(off_norm["rarity"], "")
        self.assertEqual(off_norm["variantKey"], "base")
        self.assertEqual(off_norm["price"], 7_000_000)
        self.assertEqual(off_norm["itemId"], 864)

        # 3. Epic Necklace with 'Necklace' subtitle right above Price must NEVER match generic 'Necklace'
        epic_lines = [
            "Private Store: Adena (Sell) - TopSeller",
            "Purchase List",
            "Necklace of Black Ore @",
            "Necklace",
            "Price : 95,000,000 Adena",
            "M. Def: 80",
            "Epic Effect",
            "MP Recovery +10%.",
            "ID: 19,999",
            "Crystals: 126",
        ]
        off_epic = hud.extract_tooltip_offer(epic_lines, None, cat, check_sanity=False, allow_unknown=True)
        self.assertIsNotNone(off_epic)
        self.assertEqual(off_epic["item"], "Necklace of Black Ore [Epic]")
        self.assertEqual(off_epic["baseItem"], "Necklace of Black Ore")
        self.assertEqual(off_epic["rarity"], "Epic")
        self.assertEqual(off_epic["variantKey"], "Epic")
        self.assertEqual(off_epic["rareEffect"], "MP Recovery +10%.")

        # 4. Same seller JustTraderka holds BOTH Normal (7M) & Rare (30M) without overwriting each other!
        fake_hud = object.__new__(hud.LU4HudOverlay)
        fake_hud.db = {"catalogItems": list(cat), "marketData": [], "npcShopPrices": {}, "tavernLots": []}
        fake_hud._seller_visit_ts = {}
        fake_hud._last_upsert_reject_reason = ""
        fake_hud.settings = {}
        fake_hud._get_effective_corridors = lambda: {}
        self.assertTrue(fake_hud._upsert_market_offer(off_rare, "Глудіо · Тултіп Private Store (F8/Auto)"))
        self.assertTrue(fake_hud._upsert_market_offer(off_norm, "Глудіо · Тултіп Private Store (F8/Auto)"))
        self.assertEqual(len(fake_hud.db["marketData"]), 2)
        by_vkey = {m["variantKey"]: m for m in fake_hud.db["marketData"]}
        self.assertEqual(by_vkey["Rare"]["price"], 30_000_000)
        self.assertEqual(by_vkey["base"]["price"], 7_000_000)
        rare_cat = next(c for c in fake_hud.db["catalogItems"] if c["name"] == "Earring of Black Ore [Rare]")
        self.assertEqual(rare_cat["id"], 11578)
        self.assertEqual(rare_cat["rarity"], "Rare")

        # 5. parse_item_variant preserves non-gear '(Rare)' alchemy/scroll catalog names as base
        self.assertEqual(te.parse_item_variant("Scroll of Experience (1-40) (Rare) Tier C")["variantKey"], "base")
        self.assertEqual(te.parse_item_variant("Masterwork Crystal (A-Grade)")["variantKey"], "base")
        v_plus4_rare = te.parse_item_variant("+4 Earring of Black Ore [Rare]")
        self.assertEqual(v_plus4_rare["baseItem"], "Earring of Black Ore")
        self.assertEqual(v_plus4_rare["enchant"], 4)
        self.assertEqual(v_plus4_rare["rarity"], "Rare")
        self.assertEqual(v_plus4_rare["variantKey"], "Rare · +4")

    def test_package_sale_and_3a_placeholder_gear_rejected_from_crystal_signals(self):
        from enrich_images_and_uk import compute_trade_signals
        import lu4_hud_overlay as hud
        from market_filters import filter_statistical_outliers, is_broken_equipment_or_package_lot

        cat = [
            {"id": 2431, "name": "Gloves of Seal", "cat": "Armor", "grade": "C", "npcPrice": 123900, "crystals": 50, "aliases": []},
            {"id": 5774, "name": "Majestic Circlet", "cat": "Armor", "grade": "A", "npcPrice": 2032000, "crystals": 163, "aliases": []},
            {"id": 1463, "name": "Soulshot: D-grade", "cat": "Supplies", "grade": "D", "npcPrice": 10, "crystals": 0, "aliases": []},
            {"id": 1868, "name": "Thread", "cat": "Crafting", "grade": "NG", "npcPrice": 100, "crystals": 0, "aliases": []},
        ]

        # 1. Package Sale window header is rejected immediately
        pkg_lines = [
            "Private Store: Package Sale - iamiri",
            "Purchase List",
            "Gloves of Seal [C]",
            "Price : 3 Adena",
            "ID: 2,431",
            "Price (adena): 123,900",
            "Crystals: 50",
        ]
        self.assertIsNone(hud.extract_tooltip_offer(pkg_lines, None, cat, check_sanity=False, allow_unknown=True))

        # 2. Even in a normal store window, a 3a price on 50-crystal C-grade gear (or 1a on 163-crystal A-grade) is rejected
        dummy_lines = [
            "Private Store: Adena (Sell) - iamiri",
            "Purchase List",
            "Gloves of Seal [C]",
            "Price : 3 Adena",
            "ID: 2,431",
            "Price (adena): 123,900",
            "Crystals: 50",
        ]
        self.assertIsNone(hud.extract_tooltip_offer(dummy_lines, None, cat, check_sanity=False, allow_unknown=True))

        # 3. Bare truncated names ('Spellbook:', 'Necklace') and stacked crystallizable gear (qty=3334) are flagged as broken
        self.assertTrue(is_broken_equipment_or_package_lot({"item": "Gloves of Seal", "price": 3, "qty": 1, "crystals": 50, "npcPrice": 123900}))
        self.assertTrue(is_broken_equipment_or_package_lot({"item": "+3 Majestic Circlet", "price": 1, "qty": 1, "crystals": 163, "npcPrice": 2032000}))
        self.assertTrue(is_broken_equipment_or_package_lot({"item": "Mithril Scale Gaiters", "price": 699, "qty": 3334, "crystals": 265, "npcPrice": 50}))
        self.assertTrue(is_broken_equipment_or_package_lot({"item": "Spellbook:", "price": 350000000, "qty": 1}))
        self.assertTrue(is_broken_equipment_or_package_lot({"item": "Necklace", "price": 5000000, "qty": 1}))

        # 4. Valid cheap shots and resources (crystals=0) are NEVER flagged as broken
        self.assertFalse(is_broken_equipment_or_package_lot({"item": "Soulshot: D-grade", "price": 8, "qty": 50000, "crystals": 0, "npcPrice": 10}))
        self.assertFalse(is_broken_equipment_or_package_lot({"item": "Thread", "price": 35, "qty": 1103, "crystals": 0, "npcPrice": 100}))

        # 5. filter_statistical_outliers and compute_trade_signals exclude 3a dummy gear even when it is the ONLY lot!
        now_ts = int(time.time())
        bad_glove = {
            "id": now_ts * 1000 + 1,
            "ts": now_ts,
            "item": "Gloves of Seal",
            "type": "Sell",
            "price": 3,
            "qty": 1,
            "seller": "iamiri",
            "crystals": 50,
            "crystalGrade": "C",
            "npcPrice": 123900,
        }
        cry_c_buy = {
            "id": now_ts * 1000 + 2,
            "ts": now_ts,
            "item": "Crystal (C-Grade)",
            "type": "Buy",
            "price": 2800,
            "qty": 1000,
            "seller": "Giwwi",
        }
        _b, clean_s = filter_statistical_outliers([], [bad_glove])
        self.assertEqual(clean_s, [])
        sigs = compute_trade_signals({"catalogItems": cat, "marketData": [bad_glove, cry_c_buy]})
        self.assertFalse(any(s["item"] == "Gloves of Seal" for s in sigs))

    def test_new_tavern_and_purchase_html_parsers_and_local_import(self):
        import tavern_engine as te

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        list_path = os.path.join(root_dir, "Таверна.html")
        purch_path = os.path.join(root_dir, "Покупка персонажа.html")

        self.assertTrue(os.path.exists(list_path), "Таверна.html must exist in workspace root")
        self.assertTrue(os.path.exists(purch_path), "Покупка персонажа.html must exist in workspace root")

        with open(list_path, "r", encoding="utf-8", errors="ignore") as fh:
            list_rows = te.parse_tavern_list_html(fh.read())

        self.assertEqual(len(list_rows), 50)
        by_id = {r["shopId"]: r for r in list_rows}
        self.assertIn(849460, by_id)
        self.assertIn(849436, by_id)
        self.assertEqual(by_id[849460]["mcPrice"], 1700.0)
        self.assertEqual(by_id[849460]["race"], "Людина")
        self.assertEqual(by_id[849460]["mainClass"], "Пророк")
        self.assertEqual(by_id[849460]["lvl"], 59)
        self.assertEqual(len(by_id[849460]["subclasses"]), 0)
        self.assertEqual(by_id[849436]["mcPrice"], 1700.0)
        self.assertEqual(by_id[849436]["mainClass"], "Харциз")
        self.assertEqual(by_id[849436]["lvl"], 67)
        self.assertEqual(
            by_id[849436]["subclasses"],
            [{"cls": "Гладіатор", "lvl": 52}, {"cls": "Стрілець", "lvl": 50}],
        )

        with open(purch_path, "r", encoding="utf-8", errors="ignore") as fh:
            purch = te.parse_tavern_purchase_html(fh.read())

        self.assertEqual(purch["shopId"], 849436)
        self.assertEqual(purch["race"], "Людина")
        self.assertEqual(purch["mainClass"], "Харциз")
        self.assertEqual(purch["lvl"], 67)
        self.assertEqual(purch["mcPrice"], 1700.0)
        self.assertEqual(
            purch["subclasses"],
            [{"cls": "Гладіатор", "lvl": 52}, {"cls": "Стрілець", "lvl": 50}],
        )
        inv = purch["inventoryItems"]
        # Must parse leaf panes character-inventory-1..10 without double-counting outer #character-inventory wrapper!
        self.assertEqual(len(inv), 126)
        by_name = {it["name"]: it for it in inv}
        self.assertIn("Adena", by_name)
        self.assertEqual(by_name["Adena"]["qty"], 194061)
        self.assertEqual(by_name["Adena"]["tab"], "coins")

        # Duration .l2-add ('100 days') folds into baseItem ('Expand Inventory 100 days') with sa=''
        self.assertIn("Expand Inventory", by_name)
        exp_var = te.parse_item_variant(
            by_name["Expand Inventory"]["name"],
            sa=by_name["Expand Inventory"]["sa"],
            tab=by_name["Expand Inventory"]["tab"],
        )
        self.assertEqual(exp_var["baseItem"], "Expand Inventory 100 days")
        self.assertEqual(exp_var["sa"], "")

        # Verify Rare gear badge in new character-inventory-2..4 markup sets rarity='Rare'
        sample_rare_html = """
        <div id="character-summary-title">Лицар Шилен</div>
        <div id="purchase-form" action="https://lu4.org/panel/market/purchase-character-action?shop_id=849999">
          <p class="item-price">2100 <span>MC</span></p>
        </div>
        <div class="tab-pane" id="character-inventory-4">
          <table><tbody><tr>
            <td>
              <p class="l2-item">
                <span class="l2-name">Earring of Black Ore</span>
                <span class="badge bg-black">B</span>
                <span class="badge bg-success">+4</span>
                <span class="badge bg-warning">Рідкий</span>
              </p>
            </td>
            <td class="text-end">1</td>
          </tr></tbody></table>
        </div>
        """
        parsed_rare = te.parse_tavern_purchase_html(sample_rare_html)
        self.assertEqual(parsed_rare["shopId"], 849999)
        self.assertEqual(parsed_rare["mcPrice"], 2100.0)
        self.assertEqual(len(parsed_rare["inventoryItems"]), 1)
        r_it = parsed_rare["inventoryItems"][0]
        self.assertEqual(r_it["name"], "Earring of Black Ore")
        self.assertEqual(r_it["enchant"], 4)
        self.assertEqual(r_it["rarity"], "Rare")


if __name__ == "__main__":
    unittest.main()
