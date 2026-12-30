"""Unit tests for the Telegram Bot alert engine (Watchlist, Arbitrage, Chat Deals, Cooldown)."""

import os
import sys
import time
import unittest

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import telegram_notifier as tg


class _FakeResp:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class TestTelegramTransport(unittest.TestCase):
    def test_send_validation_and_success(self) -> None:
        ok, err = tg.send_telegram_message("", "123", "hi")
        self.assertFalse(ok)
        self.assertIn("Bot Token", err)

        ok2, err2 = tg.send_telegram_message("123:TOK", "", "hi")
        self.assertFalse(ok2)
        self.assertIn("Chat ID", err2)

        captured = {}

        def fake_post(url, json=None, timeout=None):
            captured["url"] = url
            captured["json"] = json
            return _FakeResp(200, {"ok": True, "result": {"message_id": 42}})

        ok3, msg3 = tg.send_telegram_message("123:TOK", "987654", "<b>Hi</b>", http_post=fake_post)
        self.assertTrue(ok3)
        self.assertIn("/bot123:TOK/sendMessage", captured["url"])
        self.assertEqual(captured["json"]["chat_id"], "987654")
        self.assertEqual(captured["json"]["parse_mode"], "HTML")

    def test_detect_chat_id(self) -> None:
        def fake_get(_url, params=None, timeout=None):
            return _FakeResp(
                200,
                {
                    "ok": True,
                    "result": [
                        {"update_id": 1, "message": {"chat": {"id": 111, "first_name": "Old"}}},
                        {"update_id": 2, "message": {"chat": {"id": 555777, "username": "potatop_lu4"}}},
                    ],
                },
            )

        ok, cid, label = tg.detect_telegram_chat_id("123:TOK", http_get=fake_get)
        self.assertTrue(ok)
        self.assertEqual(cid, "555777")
        self.assertEqual(label, "@potatop_lu4")

        ok_empty, _, err_empty = tg.detect_telegram_chat_id(
            "123:TOK", http_get=lambda *a, **k: _FakeResp(200, {"ok": True, "result": []})
        )
        self.assertFalse(ok_empty)
        self.assertIn("/start", err_empty)


class TestTelegramAlertEngine(unittest.TestCase):
    def _base_db(self, now_ts: float) -> dict:
        return {
            "settings": {
                "tg_enabled": True,
                "tg_bot_token": "999:TEST",
                "tg_chat_id": "12345",
                "tg_notify_arbitrage": True,
                "tg_notify_chat_deals": True,
                "tg_notify_watchlist": True,
                "tg_cooldown_sec": 120,
                "min_signal_profit": 200,
                "min_signal_pct": 5,
                "tg_watchlist": [
                    {"item": "Proof of Loyalty", "mode": "Sell", "targetPrice": 160000},
                    {"item": "Animal Bone", "mode": "Buy", "targetPrice": 1800},
                ],
            },
            "catalogItems": [
                {"name": "Proof of Loyalty", "cat": "Misc", "grade": "NG"},
                {"name": "Animal Bone", "cat": "Crafting", "grade": "NG"},
                {"name": "Varnish", "cat": "Crafting", "grade": "NG"},
            ],
            "marketData": [
                {"id": 2001, "ts": int(now_ts), "item": "Varnish", "type": "Buy", "price": 1500, "qty": 100, "seller": "RichBuyer"},
                {"id": 2002, "ts": int(now_ts), "item": "Animal Bone", "type": "Sell", "price": 1400, "qty": 500, "seller": "CheapBone"},
            ],
        }

    def test_watchlist_arbitrage_chat_and_cooldown(self) -> None:
        sent_msgs = []

        def fake_sender(tok, cid, text):
            sent_msgs.append((tok, cid, text))
            return (True, "OK")

        now_ts = time.time()
        eng = tg.TelegramAlertEngine(sender=fake_sender, start_worker=False)
        db = self._base_db(now_ts)
        eng.seed_from_db(db)

        # 1. Watchlist hit on Proof of Loyalty Sell <= 160,000
        lot_wl = {
            "id": 3001,
            "ts": int(now_ts),
            "item": "Proof of Loyalty",
            "type": "Sell",
            "price": 145000,
            "qty": 5,
            "seller": "DeepO",
            "note": "Глудіо · Тултіп",
        }
        db["marketData"].insert(0, lot_wl)
        res = eng.process_new_lot(db, lot_wl, now_ts=now_ts, sync_deliver=True)
        self.assertEqual(len(res), 1)
        self.assertIn("/target DeepO", sent_msgs[-1][2])
        self.assertIn("145,000a", sent_msgs[-1][2])

        # Same lot again within cooldown -> suppressed!
        res_dup = eng.process_new_lot(db, lot_wl, now_ts=now_ts + 30, sync_deliver=True)
        self.assertEqual(len(res_dup), 0)

        # After cooldown expires -> fires again
        res_after = eng.process_new_lot(db, lot_wl, now_ts=now_ts + 130, sync_deliver=True)
        self.assertEqual(len(res_after), 1)

        # 2. Arbitrage + Trade-chat hot deal on Varnish (Buy=1500, new chat Sell=1000 -> +500a +50%)
        lot_chat = {
            "id": 3002,
            "ts": int(now_ts + 10),
            "item": "Varnish",
            "type": "Sell",
            "price": 1000,
            "qty": 200,
            "seller": "FastShout",
            "source": "chat",
            "note": "Глудіо · Торг-чат (Авто)",
        }
        db["marketData"].insert(0, lot_chat)
        res_chat = eng.process_new_lot(db, lot_chat, now_ts=now_ts + 10, sync_deliver=True)
        # Should trigger both Arbitrage and Chat deal alerts
        self.assertGreaterEqual(len(res_chat), 2)
        all_txt = "\n".join(m[2] for m in sent_msgs)
        self.assertIn("НАВАР +500a", all_txt)
        self.assertIn("ТОРГ-ЧАТ", all_txt)
        self.assertIn("/target FastShout", all_txt)

    def test_db_diff_ignores_seeded_and_alerts_on_new_hud_write(self) -> None:
        sent_msgs = []
        eng = tg.TelegramAlertEngine(sender=lambda t, c, m: (sent_msgs.append(m) or (True, "OK")), start_worker=False)
        now_ts = time.time()
        db = self._base_db(now_ts)

        # First call seeds without sending
        first = eng.process_db_update(db, now_ts=now_ts, sync_deliver=True)
        self.assertEqual(first, [])
        self.assertEqual(len(sent_msgs), 0)

        # Simulate HUD writing a new Buy lot on Animal Bone hitting Watchlist (>= 1800) AND Arbitrage (vs Sell 1400)
        db["marketData"].insert(
            0,
            {
                "id": 4001,
                "ts": int(now_ts + 5),
                "item": "Animal Bone",
                "type": "Buy",
                "price": 1900,
                "qty": 500,
                "seller": "TopBuyer",
            },
        )
        second = eng.process_db_update(db, now_ts=now_ts + 5, sync_deliver=True)
        self.assertGreaterEqual(len(second), 2)
        st = eng.get_status()
        self.assertGreaterEqual(st["totalSent"], 2)


if __name__ == "__main__":
    unittest.main()
