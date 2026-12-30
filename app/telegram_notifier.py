"""
Non-blocking Telegram Bot Notification Engine for LU4 Black Market Companion.

Sends instant phone alerts when:
  1. A user Watchlist price threshold is hit (Sell <= target or Buy >= target).
  2. A profitable Arbitrage (Buy > Sell) or Crystallization signal appears.
  3. A hot Trade-Chat offer beats the current market reference.

All HTTP sends run asynchronously on a single background worker queue with
per-signature cooldown deduplication so Flask and the HUD never block or spam.
"""

import html
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from app_settings import get_effective_corridors, normalize_settings
from market_filters import (
    compute_instant_crystal_exit,
    filter_statistical_outliers,
    is_direct_store_scan,
    is_sane_market_price,
    is_valid_market_seller,
)


TG_API_BASE = "https://api.telegram.org"

CRYSTAL_ITEM_BY_GRADE: Dict[str, str] = {
    "D": "Crystal (D-Grade)",
    "C": "Crystal (C-Grade)",
    "B": "Crystal (B-Grade)",
    "A": "Crystal (A-Grade)",
    "S": "Crystal (S-Grade)",
}


def _lot_ts_sec(lot: Dict[str, Any]) -> float:
    ts_val = lot.get("ts")
    if ts_val:
        try:
            f = float(ts_val)
            if f > 1_000_000_000:
                return f
        except (TypeError, ValueError):
            pass
    try:
        eid = int(lot.get("id") or 0)
        if eid > 1_000_000_000_000:
            return eid / 1000.0
        if eid > 1_000_000_000:
            return float(eid)
    except (TypeError, ValueError):
        pass
    return 0.0


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    timeout: float = 8.0,
    http_post: Optional[Callable[..., Any]] = None,
) -> Tuple[bool, str]:
    """Send an HTML-formatted message via Telegram Bot API."""
    token = str(bot_token or "").strip()
    cid = str(chat_id or "").strip()
    if not token:
        return (False, "Не вказано Bot Token (отримайте у @BotFather)")
    if not cid:
        return (False, "Не вказано Chat ID (напишіть /start боту і натисніть «Авто-визначити»)")

    url = f"{TG_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": cid,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    post_fn = http_post or requests.post
    try:
        resp = post_fn(url, json=payload, timeout=timeout)
        data = {}
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code == 200 and data.get("ok"):
            return (True, "Надіслано")
        desc = data.get("description") or f"HTTP {resp.status_code}"
        return (False, f"Помилка Telegram API: {desc}")
    except Exception as exc:
        return (False, f"Помилка з'єднання з Telegram: {exc}")


def detect_telegram_chat_id(
    bot_token: str,
    timeout: float = 8.0,
    http_get: Optional[Callable[..., Any]] = None,
) -> Tuple[bool, str, str]:
    """
    Query Telegram `getUpdates` to automatically discover the user's numeric chat_id
    after they send `/start` or any message to their bot.
    Returns `(ok, chat_id, label_or_error)`.
    """
    token = str(bot_token or "").strip()
    if not token:
        return (False, "", "Спочатку вставте Bot Token від @BotFather.")

    url = f"{TG_API_BASE}/bot{token}/getUpdates"
    get_fn = http_get or requests.get
    try:
        resp = get_fn(url, params={"limit": 20}, timeout=timeout)
        data = {}
        try:
            data = resp.json()
        except Exception:
            data = {}
        if resp.status_code != 200 or not data.get("ok"):
            desc = data.get("description") or f"HTTP {resp.status_code}"
            return (False, "", f"Telegram API відхилив токен: {desc}")
        updates = data.get("result") or []
        for upd in reversed(updates):
            if not isinstance(upd, dict):
                continue
            chat = None
            for key in ("message", "edited_message", "channel_post", "my_chat_member"):
                obj = upd.get(key)
                if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                    chat = obj["chat"]
                    break
            if chat and chat.get("id") is not None:
                cid = str(chat["id"])
                uname = chat.get("username")
                fname = " ".join(
                    p for p in (chat.get("first_name"), chat.get("last_name")) if p
                ).strip()
                title = chat.get("title") or ""
                label = f"@{uname}" if uname else (fname or title or cid)
                return (True, cid, label)
        return (
            False,
            "",
            "Повідомлень боту ще не знайдено. Відкрийте свого бота в Telegram, натисніть Start (/start) і повторіть спробу.",
        )
    except Exception as exc:
        return (False, "", f"Не вдалося підключитися до Telegram: {exc}")


class TelegramAlertEngine:
    """Stateful alert evaluator with cooldown deduplication and async delivery queue."""

    def __init__(
        self,
        sender: Optional[Callable[[str, str, str], Tuple[bool, str]]] = None,
        start_worker: bool = True,
    ) -> None:
        self._sender = sender or (lambda tok, cid, txt: send_telegram_message(tok, cid, txt))
        self._lock = threading.Lock()
        self._sent_ts: Dict[str, float] = {}
        self._known_lot_sigs: Dict[str, Tuple[int, int]] = {}
        self._seeded: bool = False
        self._history: List[Dict[str, Any]] = []
        self._total_sent: int = 0
        self._last_error: str = ""
        self._last_sent_ts: float = 0.0
        self._queue: queue.Queue = queue.Queue(maxsize=64)
        self._stop_evt = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        if start_worker:
            self._worker_thread = threading.Thread(
                target=self._worker_loop, name="TelegramWorker", daemon=True
            )
            self._worker_thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def _worker_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                job = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if job is None:
                break
            token, chat_id, text, summary = job
            ok, detail = self._sender(token, chat_id, text)
            now_s = time.time()
            with self._lock:
                if ok:
                    self._total_sent += 1
                    self._last_sent_ts = now_s
                    self._last_error = ""
                else:
                    self._last_error = detail
                self._history.insert(
                    0,
                    {
                        "ts": int(now_s),
                        "ok": ok,
                        "summary": summary[:140],
                        "detail": detail[:140],
                    },
                )
                if len(self._history) > 15:
                    self._history = self._history[:15]

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "totalSent": self._total_sent,
                "lastSentTs": int(self._last_sent_ts),
                "lastError": self._last_error,
                "recent": list(self._history),
            }

    def _enqueue_if_allowed(
        self,
        sig_key: str,
        token: str,
        chat_id: str,
        text: str,
        summary: str,
        cooldown_sec: int,
        now_ts: float,
        sync_deliver: bool = False,
    ) -> bool:
        with self._lock:
            prev = self._sent_ts.get(sig_key, 0.0)
            if prev > 0 and (now_ts - prev) < max(15, cooldown_sec):
                return False
            self._sent_ts[sig_key] = now_ts
            # Prune very old signatures to keep memory bounded
            if len(self._sent_ts) > 500:
                cutoff = now_ts - max(3600, cooldown_sec * 4)
                self._sent_ts = {k: v for k, v in self._sent_ts.items() if v >= cutoff}

        if sync_deliver or self._worker_thread is None:
            ok, detail = self._sender(token, chat_id, text)
            with self._lock:
                if ok:
                    self._total_sent += 1
                    self._last_sent_ts = now_ts
                    self._last_error = ""
                else:
                    self._last_error = detail
                self._history.insert(
                    0,
                    {
                        "ts": int(now_ts),
                        "ok": ok,
                        "summary": summary[:140],
                        "detail": detail[:140],
                    },
                )
                if len(self._history) > 15:
                    self._history = self._history[:15]
            return ok

        try:
            self._queue.put_nowait((token, chat_id, text, summary))
            return True
        except queue.Full:
            return False

    @staticmethod
    def _lot_sig_key(lot: Dict[str, Any]) -> str:
        it = str(lot.get("item") or "").strip().lower()
        sl = str(lot.get("seller") or "").strip().lower()
        tp = "buy" if "buy" in str(lot.get("type") or "").lower() else "sell"
        return f"{it}|{sl}|{tp}"

    def seed_from_db(self, db: Dict[str, Any]) -> None:
        """Record existing lots at server startup so old lots do not trigger spam."""
        with self._lock:
            self._known_lot_sigs.clear()
            for lot in db.get("marketData") or []:
                if not isinstance(lot, dict):
                    continue
                k = self._lot_sig_key(lot)
                pr = int(float(lot.get("price") or 0))
                ts = int(_lot_ts_sec(lot))
                self._known_lot_sigs[k] = (pr, ts)
            self._seeded = True

    def _clean_item_lots(
        self,
        db: Dict[str, Any],
        item_name: str,
        settings: Dict[str, Any],
        now_ts: float,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        it_low = str(item_name or "").strip().lower()
        corridors = get_effective_corridors(settings)
        max_h = float(settings.get("market_max_age_hours", 12))
        cat_map = {
            str(c.get("name", "")).strip().lower(): c
            for c in (db.get("catalogItems") or [])
            if isinstance(c, dict) and c.get("name")
        }
        cat_meta = cat_map.get(it_low, {})
        all_for = [
            x
            for x in (db.get("marketData") or [])
            if isinstance(x, dict) and str(x.get("item", "")).strip().lower() == it_low
        ]
        has_real = any(int(x.get("id") or 0) > 1000 for x in all_for)
        clean: List[Dict[str, Any]] = []
        for x in all_for:
            eid = int(x.get("id") or 0)
            pr = int(float(x.get("price") or 0))
            qty = int(float(x.get("qty") or 1))
            seller = str(x.get("seller") or "").strip()
            ets = _lot_ts_sec(x)
            if not is_valid_market_seller(seller):
                continue
            if max_h > 0 and (eid <= 40 or ets <= 0 or (now_ts - ets) > max_h * 3600.0):
                continue
            if has_real and eid <= 40:
                continue
            sane, _ = is_sane_market_price(
                item_name,
                pr,
                qty=qty,
                cat=str(x.get("cat") or cat_meta.get("cat") or ""),
                grade=str(cat_meta.get("grade") or ""),
                npc_price=x.get("npcPrice") or cat_meta.get("npcPrice") or 0,
                custom_corridors=corridors,
                is_direct_scan=is_direct_store_scan(x),
            )
            if sane:
                clean.append(x)
        raw_buys = [x for x in clean if "buy" in str(x.get("type", "")).lower()]
        raw_sells = [x for x in clean if "sell" in str(x.get("type", "")).lower()]
        return filter_statistical_outliers(raw_buys, raw_sells)

    def _eval_crystal_deal(
        self,
        db: Dict[str, Any],
        lot: Dict[str, Any],
        settings: Dict[str, Any],
        now_ts: float,
    ) -> Optional[Dict[str, Any]]:
        if "sell" not in str(lot.get("type") or "Sell").lower():
            return None
        cry_cnt = int(float(lot.get("crystals") or 0))
        grade = str(lot.get("crystalGrade") or "").strip().upper()
        price = int(float(lot.get("price") or 0))
        if cry_cnt <= 0 or price <= 0 or grade not in CRYSTAL_ITEM_BY_GRADE:
            return None
        buys, _sells = self._clean_item_lots(db, CRYSTAL_ITEM_BY_GRADE[grade], settings, now_ts)
        # Strict HERE-AND-NOW rule: ONLY live Crystal Buy orders count (no fallback, no Sell-only!)
        exit_info = compute_instant_crystal_exit(cry_cnt, buys)
        if not exit_info:
            return None
        revenue = int(exit_info["revenue"])
        profit = revenue - price
        pct = round((profit / price) * 100.0, 1)
        top_buyer = exit_info["top_buyer"]
        buy_nick = str(top_buyer.get("seller", "")).strip() if isinstance(top_buyer, dict) else ""
        cry_src = (
            f"Скупка Cry {grade} · {buy_nick}"
            if exit_info["fully_covered"]
            else f"Скупка Cry {grade} ({exit_info['dump_qty']}/{cry_cnt} шт.)"
        )
        return {
            "crystals": cry_cnt,
            "grade": grade,
            "cost_per_cry": int(round(price / cry_cnt)),
            "revenue": revenue,
            "profit": profit,
            "pct": pct,
            "cry_src": cry_src,
            "cry_buyer": top_buyer,
        }

    def evaluate_lots(
        self,
        db: Dict[str, Any],
        changed_lots: List[Dict[str, Any]],
        now_ts: Optional[float] = None,
        sync_deliver: bool = False,
    ) -> List[str]:
        """Evaluate newly arrived/updated lots against Watchlist, Arbitrage, and Chat rules."""
        settings = normalize_settings(db.get("settings") if isinstance(db, dict) else None)
        if not settings["tg_enabled"]:
            return []
        token = settings["tg_bot_token"]
        chat_id = settings["tg_chat_id"]
        if not token or not chat_id:
            return []

        now = now_ts if now_ts is not None else time.time()
        cooldown = int(settings["tg_cooldown_sec"])
        min_profit = int(settings["min_signal_profit"])
        min_pct = float(settings["min_signal_pct"])
        watchlist = settings["tg_watchlist"] or []

        sent_summaries: List[str] = []
        checked_items = set()

        for lot in changed_lots:
            if not isinstance(lot, dict):
                continue
            item = str(lot.get("item") or "").strip()
            seller = str(lot.get("seller") or "").strip()
            price = int(float(lot.get("price") or 0))
            qty = max(1, int(float(lot.get("qty") or 1)))
            ltype = "Buy" if "buy" in str(lot.get("type") or "").lower() else "Sell"
            if not item or price <= 0 or not is_valid_market_seller(seller):
                continue
            it_low = item.lower()

            # 1. Watchlist Target Price Alert
            if settings["tg_notify_watchlist"] and watchlist:
                for w in watchlist:
                    if str(w.get("item", "")).strip().lower() != it_low:
                        continue
                    w_mode = str(w.get("mode", "Sell"))
                    w_target = int(w.get("targetPrice") or 0)
                    if w_target <= 0:
                        continue
                    hit = (w_mode == "Sell" and ltype == "Sell" and price <= w_target) or (
                        w_mode == "Buy" and ltype == "Buy" and price >= w_target
                    )
                    if hit:
                        action_lbl = "КУПИТИ" if ltype == "Sell" else "ЗДАТИ"
                        note = str(lot.get("note") or lot.get("city") or "Ринок")
                        msg = (
                            f"🎯 <b>ЦІЛЬОВА ЦІНА ({action_lbl})!</b>\n"
                            f"📦 <b>{html.escape(item)}</b>\n"
                            f"💰 Ціна: <b>{price:,}a</b> × {qty:,} (поріг: {w_target:,}a)\n"
                            f"👤 Торговець: <b>{html.escape(seller)}</b> ({html.escape(note)})\n"
                            f"<code>/target {html.escape(seller)}</code>"
                        )
                        sig = f"wl|{it_low}|{ltype}|{seller.lower()}|{price}"
                        summary = f"🎯 {item} {price:,}a ({seller})"
                        if self._enqueue_if_allowed(
                            sig, token, chat_id, msg, summary, cooldown, now, sync_deliver=sync_deliver
                        ):
                            sent_summaries.append(summary)

            buys, sells = self._clean_item_lots(db, item, settings, now)

            # 2. Arbitrage / Crystallization Alert (dedup per item)
            if settings["tg_notify_arbitrage"] and it_low not in checked_items:
                checked_items.add(it_low)
                if buys and sells:
                    max_b = buys[0]
                    min_s = sells[0]
                    bp = int(float(max_b.get("price") or 0))
                    sp = int(float(min_s.get("price") or 0))
                    spread = bp - sp
                    pct = (spread / sp * 100.0) if sp > 0 else 0.0
                    if spread > 0 and spread >= min_profit and pct >= min_pct:
                        s_nick = str(min_s.get("seller") or "?")
                        b_nick = str(max_b.get("seller") or "?")
                        msg = (
                            f"🚨 <b>НАВАР +{spread:,}a/шт. (+{pct:.1f}%)!</b>\n"
                            f"📦 <b>{html.escape(item)}</b>\n"
                            f"🔵 Купити: <b>{sp:,}a</b> у <b>{html.escape(s_nick)}</b>\n"
                            f"🟢 Здати: <b>{bp:,}a</b> → <b>{html.escape(b_nick)}</b>\n"
                            f"<code>/target {html.escape(s_nick)}</code>\n"
                            f"<code>/target {html.escape(b_nick)}</code>"
                        )
                        sig = f"arb|{it_low}|{s_nick.lower()}|{sp}|{b_nick.lower()}|{bp}"
                        summary = f"🚨 {item} +{spread:,}a ({s_nick}→{b_nick})"
                        if self._enqueue_if_allowed(
                            sig, token, chat_id, msg, summary, cooldown, now, sync_deliver=sync_deliver
                        ):
                            sent_summaries.append(summary)

                for s_lot in sells[:2]:
                    cd = self._eval_crystal_deal(db, s_lot, settings, now)
                    if cd and cd["profit"] >= min_profit and cd["pct"] >= min_pct:
                        c_nick = str(s_lot.get("seller") or "?")
                        c_price = int(float(s_lot.get("price") or 0))
                        msg = (
                            f"💎 <b>КРИСТАЛІЗАЦІЯ +{cd['profit']:,}a (+{cd['pct']}%)!</b>\n"
                            f"📦 <b>{html.escape(item)}</b> [{cd['grade']}]\n"
                            f"🔵 Купити: <b>{c_price:,}a</b> у <b>{html.escape(c_nick)}</b>\n"
                            f"💎 Вихід: <b>{cd['crystals']} Cry {cd['grade']}</b> ({cd['cost_per_cry']:,}a/шт. → {cd['revenue']:,}a)\n"
                            f"<code>/target {html.escape(c_nick)}</code>"
                        )
                        sig = f"cry|{it_low}|{c_nick.lower()}|{c_price}"
                        summary = f"💎 {item} +{cd['profit']:,}a ({c_nick})"
                        if self._enqueue_if_allowed(
                            sig, token, chat_id, msg, summary, cooldown, now, sync_deliver=sync_deliver
                        ):
                            sent_summaries.append(summary)

            # 3. Hot Trade-Chat Deal Alert
            is_chat = (
                str(lot.get("source") or "").lower() == "chat"
                or "чат" in str(lot.get("note") or "").lower()
            )
            if settings["tg_notify_chat_deals"] and is_chat:
                other_sells = [
                    s for s in sells if str(s.get("seller") or "").strip().lower() != seller.lower()
                ]
                other_buys = [
                    b for b in buys if str(b.get("seller") or "").strip().lower() != seller.lower()
                ]
                top_buy_p = int(float(other_buys[0].get("price") or 0)) if other_buys else 0
                min_sell_p = int(float(other_sells[0].get("price") or 0)) if other_sells else 0
                chat_hit_reason = ""
                if ltype == "Sell":
                    if top_buy_p > 0 and (top_buy_p - price) >= max(1, min_profit):
                        chat_hit_reason = f"нижче скупки ({top_buy_p:,}a)"
                    elif min_sell_p > 0 and price <= int(min_sell_p * 0.88) and (min_sell_p - price) >= max(1, min_profit):
                        chat_hit_reason = f"дешевше ринку на {min_sell_p - price:,}a"
                elif ltype == "Buy":
                    if top_buy_p > 0 and price >= int(top_buy_p * 1.12) and (price - top_buy_p) >= max(1, min_profit):
                        chat_hit_reason = f"вище ринкової скупки ({top_buy_p:,}a)"
                if chat_hit_reason:
                    tag = "WTS (Продає)" if ltype == "Sell" else "WTB (Купує)"
                    msg = (
                        f"💬 <b>ТОРГ-ЧАТ · ВИГІДНИЙ ЛОТ!</b>\n"
                        f"📦 <b>{html.escape(item)}</b> ({tag})\n"
                        f"💰 <b>{price:,}a</b> × {qty:,} — {html.escape(chat_hit_reason)}\n"
                        f"👤 <b>{html.escape(seller)}</b>\n"
                        f"<code>/target {html.escape(seller)}</code>"
                    )
                    sig = f"chat|{it_low}|{ltype}|{seller.lower()}|{price}"
                    summary = f"💬 {item} {price:,}a ({seller})"
                    if self._enqueue_if_allowed(
                        sig, token, chat_id, msg, summary, cooldown, now, sync_deliver=sync_deliver
                    ):
                        sent_summaries.append(summary)

        return sent_summaries

    def process_new_lot(
        self,
        db: Dict[str, Any],
        lot: Dict[str, Any],
        now_ts: Optional[float] = None,
        sync_deliver: bool = False,
    ) -> List[str]:
        """Update known-lot cache and evaluate a single newly inserted/updated lot."""
        if not isinstance(lot, dict):
            return []
        with self._lock:
            k = self._lot_sig_key(lot)
            self._known_lot_sigs[k] = (int(float(lot.get("price") or 0)), int(_lot_ts_sec(lot)))
            self._seeded = True
        return self.evaluate_lots(db, [lot], now_ts=now_ts, sync_deliver=sync_deliver)

    def process_db_update(
        self,
        db: Dict[str, Any],
        now_ts: Optional[float] = None,
        sync_deliver: bool = False,
    ) -> List[str]:
        """Diff current DB marketData against last seen snapshot and alert on new/changed lots."""
        if not isinstance(db, dict):
            return []
        if not self._seeded:
            self.seed_from_db(db)
            return []

        now = now_ts if now_ts is not None else time.time()
        changed: List[Dict[str, Any]] = []
        with self._lock:
            new_map: Dict[str, Tuple[int, int]] = {}
            for lot in db.get("marketData") or []:
                if not isinstance(lot, dict):
                    continue
                k = self._lot_sig_key(lot)
                pr = int(float(lot.get("price") or 0))
                ts = int(_lot_ts_sec(lot))
                new_map[k] = (pr, ts)
                prev = self._known_lot_sigs.get(k)
                if prev is None or prev[0] != pr or (ts > prev[1] and (now - ts) <= 300):
                    # Ignore very old historical lots (>10 min old) when diffing
                    if ts > 0 and (now - ts) <= 600:
                        changed.append(lot)
            self._known_lot_sigs = new_map

        if not changed:
            return []
        return self.evaluate_lots(db, changed, now_ts=now, sync_deliver=sync_deliver)

    def notify_tavern_deal(
        self,
        db: Dict[str, Any],
        lot: Dict[str, Any],
        ev: Dict[str, Any],
        now_ts: Optional[float] = None,
        sync_deliver: bool = False,
    ) -> bool:
        """Push an instant Telegram alert when a NEW profitable Tavern character appears."""
        settings = normalize_settings(db.get("settings") if isinstance(db, dict) else None)
        if not settings["tg_enabled"]:
            return False
        token = settings["tg_bot_token"]
        chat_id = settings["tg_chat_id"]
        if not token or not chat_id:
            return False
        vcode = str(ev.get("verdictCode") or "")
        if vcode not in ("jackpot", "profit", "cheap_body"):
            return False
        shop_id = lot.get("shopId") or lot.get("id")
        now = now_ts if now_ts is not None else time.time()
        sig = f"tavern|{shop_id}|{vcode}"
        title = html.escape(str(lot.get("title") or "Персонаж Таверни"))
        mc_p = int(round(float(ev.get("mcPrice") or 0)))
        conf_a = int(ev.get("confirmedAdena") or 0)
        est_a = int(ev.get("estimatedAdena") or 0)
        url = str(lot.get("purchaseUrl") or f"https://lu4.org/panel/market/purchase-character/{shop_id}")
        verdict = html.escape(str(ev.get("verdict") or "ВИГІДНО"))
        top_items = [
            it for it in (ev.get("items") or [])
            if it.get("isTradeable") and (it.get("confirmedAdena", 0) + it.get("estimatedAdena", 0)) > 0
        ]
        top_items.sort(key=lambda x: -(x.get("confirmedAdena", 0) + x.get("estimatedAdena", 0)))
        inv_lines = [
            f"• {html.escape(it['baseItem'])}{(' ' + html.escape(it['variantKey'])) if it.get('variantKey') not in ('', 'base') else ''} ×{it['qty']} ≈ {int(it.get('confirmedAdena') or it.get('estimatedAdena') or 0):,}a"
            for it in top_items[:5]
        ]
        text = (
            f"🍺 <b>ТАВЕРНА — {verdict}</b>\n"
            f"👤 <b>{title}</b>\n"
            f"🪙 Ціна: <b>{mc_p:,} MC</b> (≈ {int(ev.get('adenaEquiv') or 0):,} a)\n"
            f"📦 Підтверджено (3+ цін): <b>{conf_a:,} a</b> ({ev.get('confirmedRecoveryPct', 0)}%)\n"
            + (f"✨ +Оцінка (заточка/SA/&lt;3 цін): <b>{est_a:,} a</b> (всього {ev.get('totalRecoveryPct', 0)}%)\n" if est_a > 0 else "")
            + f"👤 Чиста тушка: ~<b>{ev.get('netBodyMcEst', 0)} MC</b>\n"
            + ("\n".join(inv_lines) + "\n" if inv_lines else "")
            + f"🔗 {url}"
        )
        summary = f"Таверна #{shop_id}: {verdict} ({mc_p} MC)"
        return self._enqueue_if_allowed(
            sig, token, chat_id, text, summary, max(600, int(settings["tg_cooldown_sec"])), now, sync_deliver=sync_deliver
        )
