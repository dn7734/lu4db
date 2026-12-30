"""
Shared Settings Schema, Normalization & Defaults for LU4 Black (Website + HUD + Telegram).

Stored under `lu4_db.json["settings"]` so both the web companion (`server.py` / `index.html`)
and the lightweight desktop HUD overlay (`lu4_hud_overlay.py`) stay synchronized in real time.
"""

import copy
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from market_filters import ITEM_PRICE_CORRIDORS


VALID_CITIES: Tuple[str, ...] = ("Глудіо", "Гіран", "Діон", "Аден", "Орен", "Стартова")
VALID_MAX_AGE_HOURS: Tuple[int, ...] = (0, 3, 6, 12, 24, 72)
BROKER_FRESH_HOURS_PRESETS: Tuple[int, ...] = (3, 6, 12, 24, 48, 72)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


DEFAULT_SETTINGS: Dict[str, Any] = {
    # Market & Broker Radar
    "market_city": "Глудіо",
    "market_only_city": False,
    "market_max_age_hours": 12,
    "new_seller_enabled": True,
    "new_seller_hours": 3,
    "new_seller_days": 1,
    "broker_hide_fresh": True,
    "min_signal_profit": 500,
    "min_signal_pct": 5,
    "craft_hints_enabled": True,
    # Custom overrides for item price corridors: {"Item Name": [min_price, max_price]}
    "price_corridors": {},
    # Lightweight HUD Overlay
    "hud_width": 320,
    "hud_height": 540,
    "hud_alpha": 0.88,
    "auto_scan_enabled": True,
    "auto_scan_interval_sec": 1.2,
    "broker_scan_enabled": True,
    "chat_scan_enabled": True,
    "capture_flash_enabled": True,
    "capture_sound_enabled": True,
    "deal_sound_enabled": True,
    "deal_sound_repeat": True,
    "tavern_sound_enabled": True,
    "hud_only_when_lu4_running": True,
    "hud_tavern_tasks_enabled": False,
    "hud_low_load_mode": False,
    "ocr_restart_nonce": 0,
    "exp_monitor_enabled": True,
    "exp_on_color": "#3ddc84",
    "exp_off_color": "#ff4d5e",
    "spoil_enabled": False,
    "show_log_panel": True,
    "log_retention_minutes": 30,
    "show_mission_banner": False,
    # Telegram Push Notifications
    "tg_enabled": False,
    "tg_bot_token": "",
    "tg_chat_id": "",
    "tg_notify_arbitrage": True,
    "tg_notify_chat_deals": True,
    "tg_notify_watchlist": True,
    "tg_cooldown_sec": 180,
    # Watchlist entries: [{"item": "Proof of Loyalty", "mode": "Sell", "targetPrice": 150000}]
    "tg_watchlist": [],
    # LU4 Black v2 Real-Time Server Sync (optional dual-write from HUD)
    "v2_sync_enabled": False,
    "v2_api_url": "http://127.0.0.1:8000",
    "v2_api_key": "",
}


def _to_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return default


def _to_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(round(float(val)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _to_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return round(max(lo, min(hi, f)), 2)


def _to_hex_color(val: Any, default: str) -> str:
    s = str(val or "").strip()
    return s if _HEX_COLOR_RE.match(s) else default


def _to_http_url(val: Any, default: str) -> str:
    s = str(val or "").strip().rstrip("/")
    if not s:
        return default
    try:
        parsed = urlparse(s)
    except Exception:
        return default
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return default
    return s[:256]


def _normalize_corridors(raw: Any) -> Dict[str, List[int]]:
    out: Dict[str, List[int]] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        name = str(k or "").strip()
        if not name or len(name) > 80:
            continue
        if isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                lo = max(1, int(float(v[0])))
                hi = max(lo, int(float(v[1])))
                if hi <= 2_000_000_000:
                    out[name] = [lo, hi]
            except (TypeError, ValueError):
                continue
    return out


def _normalize_watchlist(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    seen = set()
    for row in raw[:60]:
        if not isinstance(row, dict):
            continue
        item = str(row.get("item") or "").strip()
        if not item or len(item) > 80:
            continue
        mode_raw = str(row.get("mode") or "Sell").strip().lower()
        mode = "Buy" if mode_raw == "buy" else "Sell"
        try:
            target_price = int(float(row.get("targetPrice") or 0))
        except (TypeError, ValueError):
            continue
        if target_price <= 0:
            continue
        sig = (item.lower(), mode)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({"item": item, "mode": mode, "targetPrice": target_price})
    return out


def normalize_settings(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a fully validated, clamped settings dict merged with DEFAULT_SETTINGS."""
    base = copy.deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return base

    city = str(raw.get("market_city") or base["market_city"]).strip()
    base["market_city"] = city if city in VALID_CITIES else base["market_city"]
    base["market_only_city"] = _to_bool(raw.get("market_only_city"), base["market_only_city"])

    max_age = _to_int(raw.get("market_max_age_hours"), base["market_max_age_hours"], 0, 720)
    base["market_max_age_hours"] = max_age

    base["new_seller_enabled"] = _to_bool(raw.get("new_seller_enabled"), base["new_seller_enabled"])
    if raw.get("new_seller_hours") is not None:
        base["new_seller_hours"] = _to_int(raw.get("new_seller_hours"), base["new_seller_hours"], 3, 72)
        base["new_seller_days"] = max(1, (base["new_seller_hours"] + 23) // 24)
    elif raw.get("new_seller_days") is not None:
        legacy_days = _to_int(raw.get("new_seller_days"), 1, 1, 3)
        base["new_seller_hours"] = _to_int(legacy_days * 24, base["new_seller_hours"], 3, 72)
        base["new_seller_days"] = max(1, (base["new_seller_hours"] + 23) // 24)
    base["broker_hide_fresh"] = _to_bool(raw.get("broker_hide_fresh"), base["broker_hide_fresh"])
    base["min_signal_profit"] = _to_int(raw.get("min_signal_profit"), base["min_signal_profit"], 0, 100_000_000)
    base["min_signal_pct"] = _to_int(raw.get("min_signal_pct"), base["min_signal_pct"], 0, 500)
    base["craft_hints_enabled"] = _to_bool(raw.get("craft_hints_enabled"), base["craft_hints_enabled"])
    base["price_corridors"] = _normalize_corridors(raw.get("price_corridors"))

    base["hud_width"] = _to_int(raw.get("hud_width"), base["hud_width"], 260, 480)
    base["hud_height"] = _to_int(raw.get("hud_height"), base["hud_height"], 320, 900)
    base["hud_alpha"] = _to_float(raw.get("hud_alpha"), base["hud_alpha"], 0.35, 1.0)
    base["auto_scan_enabled"] = _to_bool(raw.get("auto_scan_enabled"), base["auto_scan_enabled"])
    base["auto_scan_interval_sec"] = _to_float(raw.get("auto_scan_interval_sec"), base["auto_scan_interval_sec"], 0.8, 5.0)
    base["broker_scan_enabled"] = _to_bool(raw.get("broker_scan_enabled"), base["broker_scan_enabled"])
    base["chat_scan_enabled"] = _to_bool(raw.get("chat_scan_enabled"), base["chat_scan_enabled"])
    base["capture_flash_enabled"] = _to_bool(raw.get("capture_flash_enabled"), base["capture_flash_enabled"])
    base["capture_sound_enabled"] = _to_bool(raw.get("capture_sound_enabled"), base["capture_sound_enabled"])
    base["deal_sound_enabled"] = _to_bool(raw.get("deal_sound_enabled"), base["deal_sound_enabled"])
    base["deal_sound_repeat"] = _to_bool(raw.get("deal_sound_repeat"), base["deal_sound_repeat"])
    base["tavern_sound_enabled"] = _to_bool(raw.get("tavern_sound_enabled"), base["tavern_sound_enabled"])
    base["hud_only_when_lu4_running"] = _to_bool(raw.get("hud_only_when_lu4_running"), base["hud_only_when_lu4_running"])
    base["hud_tavern_tasks_enabled"] = _to_bool(raw.get("hud_tavern_tasks_enabled"), base["hud_tavern_tasks_enabled"])
    base["hud_low_load_mode"] = _to_bool(raw.get("hud_low_load_mode"), base["hud_low_load_mode"])
    base["ocr_restart_nonce"] = _to_int(raw.get("ocr_restart_nonce"), base["ocr_restart_nonce"], 0, 2_000_000_000)
    base["exp_monitor_enabled"] = _to_bool(raw.get("exp_monitor_enabled"), base["exp_monitor_enabled"])
    base["exp_on_color"] = _to_hex_color(raw.get("exp_on_color"), base["exp_on_color"])
    base["exp_off_color"] = _to_hex_color(raw.get("exp_off_color"), base["exp_off_color"])
    base["spoil_enabled"] = _to_bool(raw.get("spoil_enabled"), base["spoil_enabled"])
    base["show_log_panel"] = _to_bool(raw.get("show_log_panel"), base["show_log_panel"])
    base["log_retention_minutes"] = _to_int(raw.get("log_retention_minutes"), base["log_retention_minutes"], 1, 1440)
    base["show_mission_banner"] = _to_bool(raw.get("show_mission_banner"), base["show_mission_banner"])

    base["tg_enabled"] = _to_bool(raw.get("tg_enabled"), base["tg_enabled"])
    base["tg_bot_token"] = str(raw.get("tg_bot_token") or "").strip()[:128]
    base["tg_chat_id"] = str(raw.get("tg_chat_id") or "").strip()[:64]
    base["tg_notify_arbitrage"] = _to_bool(raw.get("tg_notify_arbitrage"), base["tg_notify_arbitrage"])
    base["tg_notify_chat_deals"] = _to_bool(raw.get("tg_notify_chat_deals"), base["tg_notify_chat_deals"])
    base["tg_notify_watchlist"] = _to_bool(raw.get("tg_notify_watchlist"), base["tg_notify_watchlist"])
    base["tg_cooldown_sec"] = _to_int(raw.get("tg_cooldown_sec"), base["tg_cooldown_sec"], 15, 3600)
    base["tg_watchlist"] = _normalize_watchlist(raw.get("tg_watchlist"))
    base["v2_sync_enabled"] = _to_bool(raw.get("v2_sync_enabled"), base["v2_sync_enabled"])
    base["v2_api_url"] = _to_http_url(raw.get("v2_api_url"), base["v2_api_url"])
    base["v2_api_key"] = str(raw.get("v2_api_key") or "").strip()[:160]
    return base


def ensure_settings_in_db(db: Dict[str, Any]) -> Dict[str, Any]:
    """Attach normalized `settings` key to a DB dictionary in-place and return settings."""
    normalized = normalize_settings(db.get("settings") if isinstance(db, dict) else None)
    if isinstance(db, dict):
        db["settings"] = normalized
    return normalized


def get_effective_corridors(settings: Optional[Dict[str, Any]]) -> Dict[str, Tuple[int, int]]:
    """Merge default ITEM_PRICE_CORRIDORS with user overrides (lowercased keys)."""
    merged: Dict[str, Tuple[int, int]] = dict(ITEM_PRICE_CORRIDORS)
    if isinstance(settings, dict):
        custom = settings.get("price_corridors") or {}
        if isinstance(custom, dict):
            for k, v in custom.items():
                kl = str(k or "").strip().lower()
                if kl and isinstance(v, (list, tuple)) and len(v) == 2:
                    try:
                        lo = max(1, int(float(v[0])))
                        hi = max(lo, int(float(v[1])))
                        merged[kl] = (lo, hi)
                    except (TypeError, ValueError):
                        pass
    return merged


def get_default_corridors_display() -> Dict[str, List[int]]:
    """Return built-in price corridors as JSON-friendly {Title Name: [lo, hi]}."""
    return {k: [int(lo), int(hi)] for k, (lo, hi) in ITEM_PRICE_CORRIDORS.items()}
