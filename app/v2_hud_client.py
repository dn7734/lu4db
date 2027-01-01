# -*- coding: utf-8 -*-
"""Crash-safe SQLite WAL outbox and HTTP batch sync client for LU4 v2 backend."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

try:
    import httpx  # type: ignore

    _HAS_HTTPX = True
except Exception:
    httpx = None  # type: ignore
    _HAS_HTTPX = False

_LOG = logging.getLogger("lu4_hud")


def sanitize_v2_api_url(url: Any) -> str:
    """Validate v2 API base URL (only http:// and https:// allowed)."""
    raw = str(url or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except Exception:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return raw


def _clip(val: Any, max_len: int, default: str = "") -> str:
    txt = str(val if val is not None else default).strip()
    return txt[:max_len]


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except Exception:
        return default


def build_market_event_payload(
    entry: Dict[str, Any],
    default_city: str = "Глудіо",
) -> Optional[Dict[str, Any]]:
    """Map a HUD scan inbox / lot dict into strict MarketLotIngestEvent shape."""
    if not isinstance(entry, dict):
        return None
    item = _clip(entry.get("item") or entry.get("name"), 220)
    price = _safe_int(entry.get("price"), 0)
    qty = _safe_int(entry.get("qty"), 1)
    seller = _clip(entry.get("seller"), 80) or "Unknown"
    if not item or price <= 0 or price >= 10_000_000_000:
        return None
    if qty <= 0 or qty > 100_000_000:
        qty = 1

    raw_type = str(entry.get("type") or "Sell").strip().lower()
    lot_type = "Buy" if raw_type == "buy" else "Sell"
    city = _clip(entry.get("city"), 64, default_city) or default_city
    now_sec = int(time.time())
    obs_ts = _safe_int(entry.get("observed_ts") or entry.get("ts"), now_sec)
    if obs_ts <= 0:
        obs_ts = now_sec
    enchant = max(0, min(25, _safe_int(entry.get("enchant"), 0)))
    sa = _clip(entry.get("sa"), 64)
    augment = _clip(entry.get("augment"), 120)
    rarity = _clip(entry.get("rarity"), 24)
    rare_effect = _clip(entry.get("rare_effect"), 255)
    base_item = _clip(entry.get("base_item"), 220) or None
    note = _clip(entry.get("note"), 300)
    source = _clip(entry.get("source"), 32, "tooltip") or "tooltip"
    cat = _clip(entry.get("cat"), 48)
    grade = _clip(entry.get("grade"), 8)
    crystals = max(0, min(1_000_000, _safe_int(entry.get("crystals"), 0)))
    crystal_grade = _clip(entry.get("crystal_grade"), 8)
    npc_price = max(0, _safe_int(entry.get("npc_price"), 0))
    if npc_price >= 10_000_000_000:
        npc_price = 0
    item_id = max(0, _safe_int(entry.get("item_id"), 0))

    raw_eid = _clip(entry.get("event_id"), 128)
    if len(raw_eid) < 4:
        # 5-second bucket deduplicates immediate re-OCR of the exact same stall tooltip
        bucket = obs_ts // 5
        sig = (
            f"{item.lower()}|{lot_type}|{price}|{qty}|{seller.lower()}|"
            f"{city.lower()}|{enchant}|{sa.lower()}|{rarity.lower()}|{source}|{bucket}"
        )
        raw_eid = "hud_" + hashlib.sha256(sig.encode("utf-8", errors="ignore")).hexdigest()[:24]

    payload: Dict[str, Any] = {
        "event_id": raw_eid,
        "item": item,
        "base_item": base_item,
        "type": lot_type,
        "price": price,
        "qty": qty,
        "seller": seller,
        "city": city,
        "note": note,
        "source": source,
        "enchant": enchant,
        "sa": sa,
        "augment": augment,
        "rarity": rarity,
        "rare_effect": rare_effect,
        "cat": cat,
        "grade": grade,
        "crystals": crystals,
        "crystal_grade": crystal_grade,
        "npc_price": npc_price,
        "item_id": item_id,
        "observed_ts": obs_ts,
    }
    return payload


class HudV2Outbox:
    """Crash-safe SQLite WAL outbox for market telemetry events."""

    MAX_STORED_EVENTS = 50000

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outbox_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL,
                payload_json TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                next_retry_at REAL NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT DEFAULT ''
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbox_events (next_retry_at, id)"
        )
        self._conn.commit()

    def enqueue_many(self, payloads: Iterable[Dict[str, Any]]) -> int:
        rows: List[Tuple[str, str, int]] = []
        now_i = int(time.time())
        for p in payloads:
            if not isinstance(p, dict):
                continue
            eid = str(p.get("event_id") or "").strip()
            if len(eid) < 4:
                continue
            rows.append((eid, json.dumps(p, ensure_ascii=False, separators=(",", ":")), now_i))
        if not rows:
            return 0
        with self._lock:
            cur = self._conn.executemany(
                """
                INSERT OR IGNORE INTO outbox_events (event_id, payload_json, created_at)
                VALUES (?, ?, ?)
                """,
                rows,
            )
            inserted = int(cur.rowcount or 0)
            # Keep bounded disk size even if offline for weeks
            count_row = self._conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()
            total = int(count_row[0]) if count_row else 0
            if total > self.MAX_STORED_EVENTS:
                excess = total - self.MAX_STORED_EVENTS
                self._conn.execute(
                    """
                    DELETE FROM outbox_events
                    WHERE id IN (
                        SELECT id FROM outbox_events ORDER BY id ASC LIMIT ?
                    )
                    """,
                    (excess,),
                )
            self._conn.commit()
            return inserted

    def enqueue(self, payload: Dict[str, Any]) -> int:
        return self.enqueue_many([payload])

    def fetch_due_batch(
        self,
        limit: int = 50,
        now: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        now_ts = time.time() if now is None else float(now)
        lim = max(1, min(200, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT event_id, payload_json, attempts
                FROM outbox_events
                WHERE next_retry_at <= ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (now_ts, lim),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for eid, pjson, attempts in rows:
            try:
                payload = json.loads(pjson)
            except Exception:
                continue
            out.append({
                "event_id": eid,
                "payload": payload,
                "attempts": int(attempts or 0),
            })
        return out

    def ack(self, event_ids: Iterable[str]) -> int:
        eids = [str(x) for x in event_ids if x]
        if not eids:
            return 0
        placeholders = ",".join("?" for _ in eids)
        with self._lock:
            cur = self._conn.execute(
                f"DELETE FROM outbox_events WHERE event_id IN ({placeholders})",
                eids,
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def mark_retry(
        self,
        event_ids: Iterable[str],
        error_msg: str,
        now: Optional[float] = None,
        base_backoff: float = 1.0,
        max_backoff: float = 60.0,
    ) -> int:
        eids = [str(x) for x in event_ids if x]
        if not eids:
            return 0
        now_ts = time.time() if now is None else float(now)
        err = str(error_msg or "")[:300]
        updated = 0
        with self._lock:
            for eid in eids:
                row = self._conn.execute(
                    "SELECT attempts FROM outbox_events WHERE event_id = ?",
                    (eid,),
                ).fetchone()
                if not row:
                    continue
                attempts = int(row[0] or 0) + 1
                delay = min(float(max_backoff), float(base_backoff) * (2 ** min(attempts - 1, 8)))
                self._conn.execute(
                    """
                    UPDATE outbox_events
                    SET attempts = ?, next_retry_at = ?, last_error = ?
                    WHERE event_id = ?
                    """,
                    (attempts, now_ts + delay, err, eid),
                )
                updated += 1
            self._conn.commit()
        return updated

    def pending_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM outbox_events").fetchone()
            return int(row[0]) if row else 0

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


class HudV2SyncClient:
    """Background daemon flushing queued HUD market events to FastAPI v2."""

    def __init__(
        self,
        outbox_path: str,
        enabled: bool = False,
        api_url: str = "http://127.0.0.1:8000",
        api_key: str = "",
        device_id: Optional[str] = None,
        server_name: str = "Lu4 - Grey",
        http_client: Any = None,
        on_rescan_required: Any = None,
    ) -> None:
        self.outbox = HudV2Outbox(outbox_path)
        self._cfg_lock = threading.Lock()
        self.enabled = bool(enabled)
        self.api_url = sanitize_v2_api_url(api_url)
        self.api_key = str(api_key or "").strip()
        raw_host = device_id or socket.gethostname() or "hud-pc"
        self.device_id = _clip(raw_host, 64, "hud-pc") or "hud-pc"
        self.server_name = _clip(server_name, 64, "Lu4 - Grey")
        self._external_http_client = http_client
        self._on_rescan_required = on_rescan_required
        self._http_client: Any = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._auto_start: bool = False

        self.sent_count = 0
        self.duplicate_count = 0
        self.failed_batches = 0
        self.last_error = ""
        self.last_sync_ts = 0.0

    def configure(
        self,
        enabled: Optional[bool] = None,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        server_name: Optional[str] = None,
    ) -> None:
        with self._cfg_lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if api_url is not None:
                self.api_url = sanitize_v2_api_url(api_url)
            if api_key is not None:
                self.api_key = str(api_key or "").strip()
            if server_name is not None:
                self.server_name = _clip(server_name, 64, self.server_name)
        if self.is_ready():
            if self._auto_start:
                self.start()
            self._wake.set()

    def is_ready(self) -> bool:
        with self._cfg_lock:
            return bool(self.enabled and self.api_url and self.api_key)

    def enqueue_entries(
        self,
        entries: Iterable[Dict[str, Any]],
        default_city: str = "Глудіо",
    ) -> int:
        payloads: List[Dict[str, Any]] = []
        for item in entries:
            built = build_market_event_payload(item, default_city=default_city)
            if built is not None:
                payloads.append(built)
        if not payloads:
            return 0
        added = self.outbox.enqueue_many(payloads)
        if self.is_ready():
            self._wake.set()
        return added

    def enqueue_entry(
        self,
        entry: Dict[str, Any],
        default_city: str = "Глудіо",
    ) -> int:
        return self.enqueue_entries([entry], default_city=default_city)

    def _get_http(self) -> Any:
        if self._external_http_client is not None:
            return self._external_http_client
        if self._http_client is None and _HAS_HTTPX and httpx is not None:
            self._http_client = httpx.Client(timeout=8.0)
        return self._http_client

    def _post_batch(
        self,
        api_url: str,
        api_key: str,
        body: Dict[str, Any],
    ) -> Tuple[int, Dict[str, Any], str]:
        client = self._get_http()
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        target_path = "/api/v2/ingest/market-batch"
        url = target_path if self._external_http_client is not None else f"{api_url}{target_path}"
        if client is not None:
            resp = client.post(url, json=body, headers=headers)
            status = int(getattr(resp, "status_code", 0) or 0)
            data: Dict[str, Any] = {}
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                data = {}
            text_err = "" if 200 <= status < 300 else str(getattr(resp, "text", f"HTTP {status}"))[:300]
            return status, data, text_err

        # Stdlib fallback when httpx is unavailable
        import urllib.error
        import urllib.request

        req = urllib.request.Request(
            f"{api_url}{target_path}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                status = int(resp.getcode() or 200)
                raw = resp.read().decode("utf-8", errors="replace")
                return status, json.loads(raw) if raw else {}, ""
        except urllib.error.HTTPError as exc:
            return int(exc.code), {}, str(exc)[:300]

    def flush_once(self, limit: int = 50, now: Optional[float] = None) -> Dict[str, Any]:
        with self._cfg_lock:
            enabled = self.enabled
            api_url = self.api_url
            api_key = self.api_key
            device_id = self.device_id
            server_name = self.server_name
        if not (enabled and api_url and api_key):
            return {"ok": False, "skipped": True, "accepted": 0, "duplicates": 0}

        batch = self.outbox.fetch_due_batch(limit=limit, now=now)
        if not batch:
            return {"ok": True, "empty": True, "accepted": 0, "duplicates": 0}

        event_ids = [row["event_id"] for row in batch]
        events = [row["payload"] for row in batch]
        body = {
            "device_id": device_id,
            "server_name": server_name,
            "events": events,
        }
        try:
            status, data, err = self._post_batch(api_url, api_key, body)
        except Exception as exc:
            self.failed_batches += 1
            self.last_error = str(exc)[:240]
            self.outbox.mark_retry(event_ids, self.last_error, now=now)
            return {"ok": False, "accepted": 0, "error": self.last_error}

        if 200 <= status < 300:
            self.outbox.ack(event_ids)
            acc = int(data.get("accepted", len(event_ids)) or 0)
            dups = int(data.get("duplicates", 0) or 0)
            rescan_list = data.get("rescanRequired") if isinstance(data.get("rescanRequired"), list) else []
            resp_code = int(data.get("code") or (1 if rescan_list else 0))
            if resp_code == 1 and rescan_list and callable(self._on_rescan_required):
                try:
                    self._on_rescan_required(rescan_list)
                except Exception:
                    pass
            self.sent_count += acc
            self.duplicate_count += dups
            self.last_error = ""
            self.last_sync_ts = time.time()
            return {
                "ok": True,
                "code": resp_code,
                "rescanRequired": rescan_list,
                "accepted": acc,
                "duplicates": dups,
                "pending": self.outbox.pending_count(),
            }

        # Permanent client schema rejection should not poison-pill the queue
        if status in (400, 422):
            self.outbox.ack(event_ids)
            self.failed_batches += 1
            self.last_error = f"HTTP {status}: {err}"
            return {"ok": False, "dropped": len(event_ids), "error": self.last_error}

        self.failed_batches += 1
        self.last_error = f"HTTP {status}: {err}"
        self.outbox.mark_retry(event_ids, self.last_error, now=now)
        return {"ok": False, "accepted": 0, "error": self.last_error}

    def start(self) -> None:
        self._auto_start = True
        if not self.is_ready():
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="HudV2SyncWorker",
            daemon=True,
        )
        self._thread.start()

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            if self.is_ready():
                while not self._stop.is_set():
                    res = self.flush_once(limit=50)
                    if not res.get("ok") or res.get("empty"):
                        break
            self._wake.wait(timeout=1.0)
            self._wake.clear()

    def stop(self, flush_timeout: float = 1.5) -> None:
        deadline = time.monotonic() + max(0.0, float(flush_timeout))
        if self.is_ready():
            while time.monotonic() < deadline:
                res = self.flush_once(limit=100)
                if not res.get("ok") or res.get("empty"):
                    break
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        if self._http_client is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
            self._http_client = None
        self.outbox.close()

    def stats(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "ready": self.is_ready(),
            "pending": self.outbox.pending_count(),
            "sent": self.sent_count,
            "duplicates": self.duplicate_count,
            "failedBatches": self.failed_batches,
            "lastError": self.last_error,
        }
