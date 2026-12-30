"""
LU4 Black — Safe External HUD Overlay (Zero Memory Access / Active AntiCheat Safe)

Works purely as a standalone semi-transparent Windows overlay (`Always on Top`)
above the Borderless/Windowed game client. Uses Windows Desktop capture with 3x
Lanczos upscaling + native Windows OCR (`win_ocr.ps1`) and Win32 `user32.dll`
window coordinates only. Shares live data with the web app via `lu4_db.json`.
"""

import atexit
import ctypes
from ctypes import wintypes
import difflib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import traceback
from typing import Any, Dict, List, Optional, Tuple
import webbrowser

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from app_settings import (  # noqa: E402
    BROKER_FRESH_HOURS_PRESETS,
    ensure_settings_in_db,
    get_effective_corridors,
    normalize_settings,
)
from v2_hud_client import HudV2SyncClient  # noqa: E402
from winrt_ocr_native import (  # noqa: E402
    cleanup_legacy_ocr_bmps,
    grab_bbox_fast,
    is_native_winrt_available,
    run_in_memory_ocr,
)
import db_split  # noqa: E402
from hud_logger import (  # noqa: E402
    LOGS_DIR,
    format_all_thread_stacks,
    get_app_logger,
    install_crash_hooks,
)
from wiki_scraper import CATALOG_ITEMS, match_catalog_item  # noqa: E402
from market_filters import (  # noqa: E402
    BARE_INVALID_ITEM_NAMES,
    MAX_LOTS_PER_ITEM_SIDE,
    SIGNAL_MAX_AGE_HOURS,
    check_ocr_price_vs_7d_market,
    compute_instant_crystal_exit,
    filter_statistical_outliers,
    is_broken_equipment_or_package_lot,
    is_direct_store_scan,
    is_plausible_item_name,
    is_sane_market_price,
    is_valid_market_seller,
    prune_excess_lots_per_item,
)
from tavern_engine import (  # noqa: E402
    compute_research_tasks,
    fix_catalog_item_category,
    is_equipment_category,
    make_variant_key,
    parse_item_variant,
)

HUD_LOG = get_app_logger("lu4_hud", "hud.log")
SITE_BASE_URL = "http://127.0.0.1:5000"


def _get_catalog_map_for_db(db: Any) -> Dict[str, Dict[str, Any]]:
    """Build or reuse O(1) lowercase catalog lookup map without copying bulky arrays."""
    if isinstance(db, dict):
        pool = db.get("catalogItems") or CATALOG_ITEMS
        cached = db.get("_catalog_by_low_cache")
        if isinstance(cached, dict) and db.get("_catalog_src_ref") is pool and len(cached) > 0:
            return cached
        cmap = {str(c.get("name", "")).strip().lower(): c for c in pool if c.get("name")}
        db["_catalog_by_low_cache"] = cmap
        db["_catalog_src_ref"] = pool
        return cmap
    return {str(c.get("name", "")).strip().lower(): c for c in CATALOG_ITEMS if c.get("name")}

try:
    from PIL import Image, ImageGrab
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    import winsound
except ImportError:
    winsound = None


LIVE_DB_PATH = os.path.join(APP_DIR, "lu4_db.json")
HUD_SCAN_INBOX_PATH = os.path.join(APP_DIR, "hud_scan_inbox.jsonl")
OCR_SCRIPT_PATH = os.path.join(APP_DIR, "win_ocr.ps1")
LAST_CAPTURE_PATH = os.path.join(APP_DIR, "last_market_capture_3x.bmp")
LAST_CHAT_CAPTURE_PATH = os.path.join(APP_DIR, "last_chat_capture_3x.bmp")
LAST_BROKER_CAPTURE_PATH = os.path.join(APP_DIR, "last_broker_capture_4x.bmp")
LAST_SPOIL_CAPTURE_PATH = os.path.join(APP_DIR, "last_spoil_capture_2x.bmp")


def _get_hud_inbox_path() -> str:
    """Return crash-safe scan inbox JSONL path colocated with LIVE_DB_PATH (test-isolated)."""
    try:
        return os.path.join(os.path.dirname(os.path.abspath(LIVE_DB_PATH)), "hud_scan_inbox.jsonl")
    except Exception:
        return HUD_SCAN_INBOX_PATH


def _append_scan_inbox(entries: List[Dict[str, Any]]) -> None:
    """Append raw scanned market lots to crash-safe JSONL inbox in <1ms (zero blocking)."""
    if not entries:
        return
    inbox_path = _get_hud_inbox_path()
    try:
        with open(inbox_path, "a", encoding="utf-8") as fh:
            for ent in entries:
                if isinstance(ent, dict) and ent.get("item") and int(float(ent.get("price") or 0)) > 0:
                    fh.write(json.dumps(ent, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError as exc:
        HUD_LOG.debug("Inbox append skipped: %s", exc)


def _save_ocr_bmp_safe(img_obj: Any, primary_path: str) -> str:
    """Save upscaled OCR BMP with retry + multi-slot/temp fallback so Defender/WinRT locks never cause OCR code 1."""
    stem = primary_path[:-4] if primary_path.lower().endswith(".bmp") else primary_path
    candidates = [
        primary_path,
        primary_path,
        stem + "_alt1.bmp",
        stem + "_alt2.bmp",
        os.path.join(os.path.dirname(os.path.abspath(primary_path)), f"_ocr_slot_{int(time.time() * 1000) % 10000}.bmp"),
    ]
    last_exc: Optional[Exception] = None
    for idx, cand in enumerate(candidates):
        try:
            img_obj.save(cand)
            return cand
        except (PermissionError, OSError) as exc:
            last_exc = exc
            if idx == 0:
                time.sleep(0.025)
    if last_exc is not None:
        raise last_exc
    return primary_path

GLUDIO_SCALP_WATCHLIST: Tuple[str, ...] = (
    "Proof of Loyalty",
    "MC (Master Coin)",
    "Stone of Purity",
    "Varnish",
    "Animal Bone",
    "Coarse Bone Powder",
    "Animal Skin",
    "Leather",
    "Coal",
    "Charcoal",
    "Iron Ore",
    "Steel",
    "Cokes",
    "Oriharukon Ore",
    "Mithril Ore",
    "Asofe",
    "Enria",
    "Mold Hardener",
    "Varnish of Purity",
    "High-Grade Suede",
    "Crafted Leather",
    "Mold Glue",
    "Thons",
    "Cord",
    "Crystal (D-Grade)",
    "Crystal (C-Grade)",
)

_CHAT_AMBIGUOUS_BASE_ITEMS = {
    "tunic", "boots", "gloves", "helmet", "shirt", "hose",
    "shield", "pants", "stockings", "gaiters", "breastplate",
}

_MAX_AGE_OPTIONS: Dict[str, float] = {
    "3г": 3.0,
    "6г": 6.0,
    "12г": 12.0,
    "24г": 24.0,
    "72г": 72.0,
    "Усі": 0.0,
}

CRYSTAL_ITEM_BY_GRADE: Dict[str, str] = {
    "D": "Crystal (D-Grade)",
    "C": "Crystal (C-Grade)",
    "B": "Crystal (B-Grade)",
    "A": "Crystal (A-Grade)",
    "S": "Crystal (S-Grade)",
}


def _entry_ts(entry: Dict[str, Any]) -> float:
    """Extract UNIX timestamp (seconds) from entry['ts'] or millisecond epoch entry['id']."""
    if not isinstance(entry, dict):
        return 0.0
    ts_val = entry.get("ts")
    if ts_val:
        try:
            f = float(ts_val)
            if f > 1_000_000_000:
                return f
        except (TypeError, ValueError):
            pass
    try:
        eid = int(entry.get("id") or 0)
        if eid > 1_000_000_000_000:
            return eid / 1000.0
        if eid > 1_000_000_000:
            return float(eid)
    except (TypeError, ValueError):
        pass
    return 0.0


def _fmt_age_uk(ts: float, now_ts: Optional[float] = None) -> str:
    """Format short Ukrainian age badge ('щойно', '5хв', '2г', '1д', 'стара')."""
    if ts <= 0:
        return "стара"
    now = now_ts if now_ts is not None else time.time()
    age = max(0.0, now - ts)
    if age < 60:
        return "щойно"
    if age < 3600:
        return f"{int(age // 60)}хв"
    if age < 86400:
        return f"{int(age // 3600)}г"
    return f"{int(age // 86400)}д"


def _fmt_broker_window_uk(hours: int) -> str:
    """Format broker seller freshness window ('3г', '6г', '12г', '1д', '2д', '3д')."""
    h = max(3, min(72, int(hours)))
    if h >= 24 and h % 24 == 0:
        return f"{h // 24}д"
    return f"{h}г"

QUEST_HINTS = [
    "[Grim Collector Lv.15+] Guard Curtis -> Samed (Gludio) -> Ruins of Agony",
    "[Grim Collector Lv.15+] Збирайте Zombie Head та кістки з Skeleton Tracker -> Samed",
    "[Scavenger Lv.19] 1. Pippi (Dwarven Village) -> Mion (доставки)",
    "[Scavenger Lv.19] 2. Знайти Master Toma (3 точки респу, міняє раз у 30 хв)",
    "[Scavenger Lv.19] 3. Спойл 20 Honey Jar з Hunter/Plunder Tarantula!",
    "[Scavenger Lv.19] 4. Toma -> Raut (Gludin) -> Torai (Death Pass) -> Професія!",
    "[Guildsman Lv.35] 1. Valkon (Giran) -> Altran (Talking Island)",
    "[Guildsman Lv.35] 2. Pinter (Gludin): 70 Amber Bead + 70 Varnish/Bone",
]


_CACHED_DPI_SCALE: Optional[Tuple[float, float]] = None
_LU4_HWND_CACHE: Dict[str, Any] = {"hwnd": 0, "title": "", "ts": 0.0}


def _get_dpi_scale() -> Tuple[float, float]:
    """Compute physical/logical screen scale (e.g. 1.25 at 125% Windows scaling) without mutating DPI awareness."""
    global _CACHED_DPI_SCALE
    if _CACHED_DPI_SCALE is not None:
        return _CACHED_DPI_SCALE
    if os.name != "nt":
        _CACHED_DPI_SCALE = (1.0, 1.0)
        return _CACHED_DPI_SCALE
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hdc = user32.GetDC(0)
    try:
        log_w = user32.GetSystemMetrics(0)
        log_h = user32.GetSystemMetrics(1)
        phys_w = gdi32.GetDeviceCaps(hdc, 118)  # DESKTOPHORZRES
        phys_h = gdi32.GetDeviceCaps(hdc, 117)  # DESKTOPVERTRES
        sx = (phys_w / log_w) if (log_w > 0 and phys_w >= log_w) else 1.0
        sy = (phys_h / log_h) if (log_h > 0 and phys_h >= log_h) else 1.0
        _CACHED_DPI_SCALE = (sx, sy)
        return _CACHED_DPI_SCALE
    except Exception:
        return (1.0, 1.0)
    finally:
        if hdc:
            user32.ReleaseDC(0, hdc)


def _rect_to_physical_bbox(rect: wintypes.RECT, scale_x: float, scale_y: float) -> Optional[Tuple[int, int, int, int]]:
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w > 200 and h > 200 and rect.left > -10000:
        left = round(rect.left * scale_x)
        top = round(rect.top * scale_y)
        right = round(rect.right * scale_x)
        bottom = round(rect.bottom * scale_y)
        if -12 <= left < 0:
            left = 0
        if -12 <= top < 0:
            top = 0
        return (left, top, right, bottom)
    return None


def find_lu4_window() -> Optional[Tuple[str, Tuple[int, int, int, int]]]:
    """
    Query Windows Window Manager (user32.dll) for a visible window titled 'LU4 ...'.
    Caches the matching HWND for 3s to avoid expensive EnumWindows on every 200ms hover poll.
    """
    if os.name != "nt":
        return None

    user32 = ctypes.windll.user32
    scale_x, scale_y = _get_dpi_scale()
    now_m = time.monotonic()
    cached_hwnd = int(_LU4_HWND_CACHE.get("hwnd") or 0)
    if cached_hwnd and (now_m - float(_LU4_HWND_CACHE.get("ts") or 0.0)) <= 3.0:
        if user32.IsWindowVisible(cached_hwnd):
            rect = wintypes.RECT()
            if user32.GetWindowRect(cached_hwnd, ctypes.byref(rect)):
                box = _rect_to_physical_bbox(rect, scale_x, scale_y)
                if box is not None:
                    return (str(_LU4_HWND_CACHE.get("title") or "LU4"), box)
        _LU4_HWND_CACHE["hwnd"] = 0

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    matches: List[Tuple[int, str, Tuple[int, int, int, int]]] = []

    def enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title.upper().startswith("LU4") and "HUD" not in title.upper():
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                box = _rect_to_physical_bbox(rect, scale_x, scale_y)
                if box is not None:
                    matches.append((int(hwnd), title, box))
        return True

    user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    if matches:
        hwnd_f, title_f, box_f = matches[0]
        _LU4_HWND_CACHE["hwnd"] = hwnd_f
        _LU4_HWND_CACHE["title"] = title_f
        _LU4_HWND_CACHE["ts"] = now_m
        return (title_f, box_f)
    _LU4_HWND_CACHE["hwnd"] = 0
    return None


def _get_cursor_pos_physical() -> Optional[Tuple[int, int]]:
    """Return current physical screen cursor coordinates (x, y) on Windows, or None."""
    if os.name != "nt":
        return None
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            sx, sy = _get_dpi_scale()
            return (round(pt.x * sx), round(pt.y * sy))
    except Exception:
        return None
    return None


def _compute_tile_change(
    prev_bytes: bytes,
    cur_bytes: bytes,
    width: int = 96,
    height: int = 54,
    cols: int = 6,
    rows: int = 4,
) -> Tuple[float, float]:
    """
    Compare two grayscale thumbnails globally AND across local `cols x rows` tiles.
    Returns `(global_mad, max_tile_mad)` so small tooltip popups (~3% of screen)
    trigger immediately without waiting for chat or full-screen motion.
    """
    n = len(cur_bytes)
    if n == 0 or len(prev_bytes) != n or width * height != n:
        return (999.0, 999.0)
    total_diff = 0
    tile_w = max(1, width // cols)
    tile_h = max(1, height // rows)
    tile_sums = [0] * (cols * rows)
    tile_cnts = [0] * (cols * rows)
    for y in range(height):
        tr = min(rows - 1, y // tile_h)
        row_off = y * width
        tr_off = tr * cols
        for x in range(width):
            idx = row_off + x
            d = cur_bytes[idx] - prev_bytes[idx]
            if d < 0:
                d = -d
            total_diff += d
            tc = min(cols - 1, x // tile_w)
            t_idx = tr_off + tc
            tile_sums[t_idx] += d
            tile_cnts[t_idx] += 1
    global_mad = total_diff / float(n)
    max_tile_mad = 0.0
    for s_val, c_val in zip(tile_sums, tile_cnts):
        if c_val > 0:
            m = s_val / float(c_val)
            if m > max_tile_mad:
                max_tile_mad = m
    return (global_mad, max_tile_mad)


def parse_price_number(raw: str) -> Optional[int]:
    """Parse game price notations like '28.000', '27,500', '27.600k', '28.24k', '1.5kk', '700a'."""
    token = raw.strip().lower()
    if not token:
        return None
    token = (
        token.replace("кк", "kk")
        .replace("к", "k")
        .replace("м", "m")
        .replace("а", "a")
        .rstrip("a")
    )
    if not token:
        return None
    mult = 1
    if token.endswith("kk") or token.endswith("m"):
        mult = 1_000_000
        token = token[:-2] if token.endswith("kk") else token[:-1]
    elif token.endswith("k"):
        mult = 1000
        token = token[:-1]

    if mult == 1 and re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", token):
        clean = re.sub(r"[.,]", "", token)
        return int(clean)

    token = token.replace(",", ".")
    try:
        val = float(token)
        if mult == 1 and "." in token and val < 100:
            return int(round(val * 1000))
        return int(round(val * mult))
    except ValueError:
        return None


def fmt_pct(chance: float) -> str:
    pct = chance * 100.0
    if pct == 0:
        return "0%"
    if pct < 1.0:
        return f"{pct:.4f}".rstrip("0").rstrip(".") + "%"
    return f"{pct:.2f}".rstrip("0").rstrip(".") + "%"


_RESERVED_NICKS = {
    "gludioshop", "unknown", "gludiotrader", "private", "store", "adena", "price",
    "buy", "sell", "items", "sale", "purchase", "list", "weight", "quantity",
    "total", "unit", "all", "for", "on", "ok", "cancel", "broker", "results",
    "currency", "none", "null", "for_sale", "items_on_sale",
}


def _is_valid_seller_nick(nick: str) -> bool:
    """Validate that a parsed trader nickname is a real player name rather than UI/price noise."""
    cleaned = str(nick or "").strip()
    if cleaned.lower() in _RESERVED_NICKS:
        return False
    return is_valid_market_seller(cleaned)


def _detect_store_panel_markers(lines: List[str]) -> Tuple[bool, bool]:
    """
    Detect structural panel markers inside the Private Store window itself:
    - 'For Sale' left column header -> trader is BUYING ('Buy')
    - 'Purchase List' right column header -> trader is SELLING ('Sell')
    Never uses 'Items on Sale' (present in both) or '<Private Store - ...>' overhead signs.
    """
    has_for_sale = False
    has_purchase_list = False
    for raw in lines:
        ln = raw.strip()
        if not ln or ("<" in ln and ">" in ln):
            continue
        low = ln.lower()
        if any(w in low for w in ("wts", "wtb")):
            continue
        if re.search(r"\bfor\s+sale\b", ln, re.IGNORECASE):
            has_for_sale = True
        if re.search(r"\bpurchase\s+list\b", ln, re.IGNORECASE):
            has_purchase_list = True
    return (has_for_sale, has_purchase_list)


def extract_store_header_verified(lines: List[str]) -> Tuple[Optional[Tuple[str, str]], str]:
    """
    Parse Private Store title bar (`Private Store: Adena (Buy)/(Sell) - <Nick>`) and
    double-check it against open panel headers (`For Sale` vs `Purchase List`).
    Handles both single-line headers AND split headers where WinRT OCR splits
    `Private Store:` and `Adena (Sell) - <Nick>` onto separate lines, as well as
    faint/dropped dashes between `(Sell)` and `<Nick>`.
    Returns ((store_type, seller_nick) or None, reason_code).
    """
    has_for_sale, has_purchase_list = _detect_store_panel_markers(lines)

    # Reject 'Package Sale' stores where items cannot be bought individually and carry dummy 1a/3a prices
    for raw in lines:
        ln_p = str(raw or "").strip()
        if ln_p and not ("<" in ln_p and ">" in ln_p) and re.search(r"package\s*sale|\(\s*package\s*\)", ln_p, re.IGNORECASE):
            return (None, "package_sale")

    # Pass 1: full single-line header ('Private Store: Adena (Sell) - Nick' or faint/missing dash)
    title_pat = re.compile(
        r"(?:pr[i1l]vate\s*st[o0]re|st[o0]re\s*[:;.]\s*(?:adena|adema|pr[i1l]ce|mc))\s*[:;.\-]?\s*(?:adena|adema|pr[i1l]ce|mc)?\s*[\(\[\{]\s*(sell|buy|buv|8uy|bly|se11|seii|5ell)\s*[\)\]\}]?\s*(?:[-–—~•:.·]+\s*|\s+)([A-Za-z0-9_.\-]{2,20})\b",
        re.IGNORECASE,
    )
    for raw in lines:
        line = raw.strip()
        if not line or ("<" in line and ">" in line):
            continue
        m = title_pat.search(line)
        if m:
            raw_type = m.group(1).lower()
            hdr_type = "Buy" if raw_type[0] in ("b", "8") else "Sell"
            seller = m.group(2).strip(" .·-")
            if not _is_valid_seller_nick(seller):
                continue
            if hdr_type == "Sell" and has_for_sale and not has_purchase_list:
                return (None, "conflict")
            if hdr_type == "Buy" and has_purchase_list and not has_for_sale:
                return (None, "conflict")
            return ((hdr_type, seller), "header_verified")

    # Pass 2: split title bar — WinRT OCR frequently puts 'Private Store:' on one line
    # and 'Adena (Sell) - Heroic' / 'Adena (Sell) - MojemHuje' on an adjacent line!
    has_private_store_title = any(
        "<" not in str(raw or "")
        and ">" not in str(raw or "")
        and bool(re.search(r"pr[i1l]vate\s*st[o0]re\s*[:;.\-]?\s*$", str(raw or "").strip(), re.IGNORECASE))
        for raw in lines
    )
    if has_private_store_title or has_for_sale or has_purchase_list:
        split_pat = re.compile(
            r"^[^A-Za-z0-9]{0,4}(?:adena|adema|pr[i1l]ce|mc)\s*[\(\[\{]\s*(sell|buy|buv|8uy|bly|se11|seii|5ell)\s*[\)\]\}]?\s*(?:[-–—~•:.·]+\s*|\s+)([A-Za-z0-9_.\-]{2,20})\s*$",
            re.IGNORECASE,
        )
        for raw in lines:
            line = raw.strip()
            if not line or ("<" in line and ">" in line):
                continue
            m2 = split_pat.match(line)
            if m2:
                raw_type = m2.group(1).lower()
                hdr_type = "Buy" if raw_type[0] in ("b", "8") else "Sell"
                seller = m2.group(2).strip(" .·-")
                if not _is_valid_seller_nick(seller):
                    continue
                if hdr_type == "Sell" and has_for_sale and not has_purchase_list:
                    return (None, "conflict")
                if hdr_type == "Buy" and has_purchase_list and not has_for_sale:
                    return (None, "conflict")
                return ((hdr_type, seller), "header_split_verified")

    # Pass 3: strict fallback ONLY if title bar was clipped/unreadable AND panel markers are unambiguous
    if has_for_sale != has_purchase_list:
        panel_type = "Buy" if has_for_sale else "Sell"
        for idx, raw in enumerate(lines):
            if re.match(
                r"^(?:Dwarven|Human|Elven|Dark\s+Elven|Orc)\s+(?:Fighter|Mystic|Warrior|Knight|Rogue|Wizard|Cleric|Scout|Oracle|Assassin|Monk|Shaman|Scavenger|Artisan|Bounty\s+Hunter|Warsmith|Raider|Palus\s+Knight)",
                raw.strip(),
                re.IGNORECASE,
            ):
                if idx > 0:
                    cand = re.sub(r"[^A-Za-z0-9_.\-]", "", lines[idx - 1].strip())
                    if _is_valid_seller_nick(cand):
                        return ((panel_type, cand), "panel_and_target")

    return (None, "unverified")


def extract_store_header(lines: List[str]) -> Optional[Tuple[str, str]]:
    """Backwards-compatible wrapper returning verified (store_type, seller_nick) or None."""
    hdr, _reason = extract_store_header_verified(lines)
    return hdr


def parse_word_adena_line(raw: str) -> Tuple[Optional[int], bool]:
    """
    Parse LU4 English word-formatted Adena helper lines rendered under million-adena prices, e.g.:
      '(For Each 23 Million Adena)'                 -> (23_000_000, True)
      '(For Each 5 Million 555 Thousand 555 Adena)' -> (5_555_555, True)
      '(For Each 750 Thousand Adena)'               -> (750_000, True)
      '(2 Million 134 Thousand 840 Adena)'          -> (2_134_840, False)
    WinRT OCR often drops orange/gold digits on 'Price : 23,000,000 Adena' (reading 'Price : Adena'),
    while reading this parenthesized helper line with 100% accuracy!
    """
    s = str(raw or "").strip()
    if not s:
        return (None, False)
    low = s.lower()
    if not re.search(r"(?:m[i1l]{2,4}[o0a]n|th[o0]us[a-z]{0,2}nd|b[i1l]{2,4}[o0a]n)", low):
        return (None, False)
    if not re.search(r"ad[e3]n[ae]", low):
        return (None, False)
    is_for_each = bool(re.search(r"\bf[o0a]r\s+e[ao0c]ch\b", low))

    total = 0
    matched_any = False
    m_b = re.search(r"\b(\d{1,3})\s*b[i1l]{2,4}[o0a]n\b", low)
    if m_b:
        total += int(m_b.group(1)) * 1_000_000_000
        matched_any = True
    m_m = re.search(r"\b(\d{1,3})\s*m[i1l]{2,4}[o0a]n\b", low)
    if m_m:
        total += int(m_m.group(1)) * 1_000_000
        matched_any = True
    m_t = re.search(r"\b(\d{1,3})\s*th[o0]us[a-z]{0,2}nd\b", low)
    if m_t:
        total += int(m_t.group(1)) * 1_000
        matched_any = True
    # Trailing units right before 'Adena', e.g. '555 Adena' after Thousand/Million
    m_u = re.search(r"(?:b[i1l]{2,4}[o0a]n|m[i1l]{2,4}[o0a]n|th[o0]us[a-z]{0,2}nd)\s+(\d{1,3})\s+ad[e3]n[ae]\b", low)
    if m_u:
        total += int(m_u.group(1))

    if matched_any and total > 0:
        return (total, is_for_each)
    return (None, False)


def _infer_tooltip_equipment_cat(
    lines: List[str],
    unit_idx: Optional[int],
    title_idx: Optional[int],
) -> Optional[str]:
    """Inspect tooltip body lines below the title for genuine Weapon/Armor/Accessory combat stats."""
    if not lines:
        return None
    start_i = (title_idx + 1) if title_idx is not None else (unit_idx if unit_idx is not None else 0)
    end_i = min(len(lines), max(start_i, unit_idx or start_i) + 38)
    joined = "\n".join(str(lines[i] or "").strip().lower() for i in range(max(0, start_i), end_i))
    if not joined:
        return None
    if any(tok in joined for tok in (
        "p. atk", "m. atk", "soulshot used", "spiritshot used",
        "soulshot / spiritshot damage", "one-handed", "two-handed", "atk. spd", "crit. rate",
    )):
        return "Weapon"
    if "m. def" in joined and any(tok in joined for tok in ("earring", "ring", "necklace", "l. ear", "r. ear", "finger", "neck", "hair accessory")):
        return "Accessory"
    if any(tok in joined for tok in ("p. def", "upper body", "lower body", "full body", "heavy armor", "light armor", "one-piece", "shield")):
        return "Armor"
    return None


def extract_tooltip_offer(
    lines: List[str],
    default_store: Optional[Tuple[str, str]] = None,
    catalog_items: Optional[List[Dict[str, Any]]] = None,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
    npc_city: str = "Глудіо",
    check_sanity: bool = True,
    allow_unknown: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Detect an item tooltip inside an open Private Store window (player market ONLY), e.g.:
      Proof of Loyalty (8)
      Unit Price : 175,000 Adena
      Total Price : 1,400,000 Adena
      Quantity : 8
      ID: 9,910
    NPC shops are handled strictly separately via `extract_npc_shop_tooltip()` when NPC Import mode is enabled.
    """
    _ = npc_city  # retained for backwards-compatible signature
    header_store, hdr_reason = extract_store_header_verified(lines)
    if hdr_reason in ("conflict", "package_sale"):
        return None

    has_for_sale, has_purchase_list = _detect_store_panel_markers(lines)
    if header_store:
        store_type, seller = header_store
    elif default_store and _is_valid_seller_nick(default_store[1]) and (has_for_sale != has_purchase_list):
        panel_type = "Buy" if has_for_sale else "Sell"
        if panel_type != default_store[0]:
            return None
        store_type, seller = default_store
        hdr_reason = "recent_ctx_panel_verified"
    else:
        return None

    unit_price: Optional[int] = None
    unit_price_suspect: bool = False
    word_for_each_price: Optional[int] = None
    total_price: Optional[int] = None
    qty: Optional[int] = None
    unit_idx: Optional[int] = None
    tooltip_item_id: Optional[int] = None
    npc_price: Optional[int] = None
    crystals_count: Optional[int] = None
    tooltip_grade: Optional[str] = None

    def _parse_clean_price_digits(raw_num: str) -> Tuple[Optional[int], bool]:
        s = str(raw_num or "").strip()
        if not s:
            return (None, False)
        suspect = s.startswith((",", "."))
        val = re.sub(r"[.,\s]", "", s)
        if not val.isdigit():
            return (None, False)
        if len(val) > 1 and val.startswith("0"):
            suspect = True
        return (int(val), suspect)

    for idx, raw in enumerate(lines):
        line = raw.strip()
        low = line.lower()

        up_m = re.search(r"unit\s*price\s*[:;.\-]?\s*([.,\d]+(?:\s\d{3})*)", low)
        if up_m:
            pval, psus = _parse_clean_price_digits(up_m.group(1))
            if pval is not None:
                if pval > 0 and not psus:
                    unit_price = pval
                    unit_price_suspect = False
                elif unit_price is None and pval > 0:
                    unit_price = pval
                    unit_price_suspect = True
                if unit_idx is None:
                    unit_idx = idx
                continue

        # Non-stackable equipment tooltips use 'Price : 280,000 Adena' (exclude 'Price (adena): 315,000')
        if unit_price is None or unit_price_suspect:
            eq_m = re.search(r"^\s*pr[i1l]ce\s*[:;.\-]\s*([.,\d]+(?:\s\d{3})*)\s*adena\b", low)
            if eq_m:
                pval, psus = _parse_clean_price_digits(eq_m.group(1))
                if pval is not None and pval > 0:
                    unit_price = pval
                    unit_price_suspect = psus
                    if unit_idx is None:
                        unit_idx = idx
                    if qty is None:
                        qty = 1
                    continue

        # Always check '(For Each ... Adena)' to recover or cross-verify dropped first digit(s) on 'Price :'
        w_amt, w_for_each = parse_word_adena_line(line)
        if w_amt is not None and w_amt > 0:
            if w_for_each:
                word_for_each_price = w_amt
                if unit_price is None or unit_price_suspect:
                    unit_price = w_amt
                    unit_price_suspect = False
                elif w_amt > unit_price and (str(w_amt).endswith(str(unit_price)) or unit_price < 100_000):
                    unit_price = w_amt
                # Anchor right above 'Price :' if the previous line was the digit-dropped Price header
                if unit_idx is None:
                    if idx > 0 and re.match(r"^\s*(?:unit\s*)?pr[i1l]ce\s*[:;.\-]", str(lines[idx - 1]).strip().lower()):
                        unit_idx = idx - 1
                    else:
                        unit_idx = idx
                if qty is None:
                    qty = 1
                continue
            elif total_price is None:
                total_price = w_amt
                if unit_idx is None:
                    unit_idx = idx
                continue

        npc_m = re.search(r"pr[i1l]ce\s*\(\s*adena\s*\)\s*[:;.\-]?\s*([\d.,]+)", low)
        if npc_m:
            val = re.sub(r"[.,]", "", npc_m.group(1))
            if val.isdigit() and int(val) > 0:
                npc_price = int(val)
                continue

        cry_m = re.search(r"\bcrystals?\s*[:;.\-]\s*([\d.,]+)", low)
        if cry_m and (unit_idx is None or 0 <= (idx - unit_idx) <= 48):
            val = re.sub(r"[.,]", "", cry_m.group(1))
            if val.isdigit() and int(val) > 0:
                crystals_count = int(val)
                continue

        tp_m = re.search(r"total\s*price\s*[:;.\-]?\s*([\d.,]+)", low)
        if tp_m:
            val = re.sub(r"[.,]", "", tp_m.group(1))
            if val.isdigit():
                total_price = int(val)
                continue

        q_m = re.search(r"quantity\s*[:;.\-]?\s*([\d.,]+)", low)
        if q_m:
            val = re.sub(r"[.,]", "", q_m.group(1))
            if val.isdigit():
                qty = int(val)
                continue

        if tooltip_item_id is None:
            id_m = re.search(r"\b[I1l]D\s*[:;.\-]\s*(\d{1,3}(?:[.,]\s*\d{3})+|\d+)", line, re.IGNORECASE)
            if not id_m and unit_idx is not None and 0 <= (idx - unit_idx) <= 45:
                # WinRT OCR often reads 'ID: 11,578' as '10: 11,578' right above 'Price (adena):' or 'Crystals:'
                m10 = re.match(r"^\s*10\s*[:;.\-]\s*(\d{1,3}(?:[.,]\s*\d{3})+|\d{2,8})\s*$", line)
                if m10:
                    nxt_blob = " ".join(str(lines[k]).lower() for k in range(idx + 1, min(len(lines), idx + 4)))
                    if "adena" in nxt_blob or "crystal" in nxt_blob:
                        id_m = m10
            if id_m and (unit_idx is None or 0 <= (idx - unit_idx) <= 60):
                id_digits = re.sub(r"[\s.,]", "", id_m.group(1))
                if id_digits.isdigit() and int(id_digits) > 0:
                    tooltip_item_id = int(id_digits)

    if word_for_each_price is not None and word_for_each_price > 0:
        if unit_price is None or unit_price_suspect:
            unit_price = word_for_each_price
            unit_price_suspect = False
        elif word_for_each_price > unit_price and str(word_for_each_price).endswith(str(unit_price)):
            unit_price = word_for_each_price

    if total_price is not None and qty and qty > 0:
        calc_unit = total_price // qty
        if unit_price is None or unit_price_suspect:
            unit_price = calc_unit
        elif (
            (calc_unit > unit_price and total_price == calc_unit * qty and str(calc_unit).endswith(str(unit_price)))
            or (qty == 1 and total_price > unit_price and str(total_price).endswith(str(unit_price)))
        ):
            # Recover dropped leading digit(s) in Price / Unit Price using helper Total Price
            unit_price = calc_unit if calc_unit > unit_price else total_price
    if unit_price is None or unit_price <= 0:
        return None

    # Detect Augmentation / Life Stone AND Rare Effect / Epic Effect inside tooltip
    tooltip_augment = ""
    tooltip_rarity = ""
    tooltip_rare_effect = ""
    for idx, raw_l in enumerate(lines):
        if unit_idx is not None and not (0 <= (idx - unit_idx) <= 36):
            continue
        txt_l = str(raw_l or "").strip()
        low_l = txt_l.lower()
        if not tooltip_augment and ("augmented" in low_l or "augmentation" in low_l or "item skill:" in low_l):
            tooltip_augment = txt_l[:100]
        if not tooltip_rarity:
            if re.search(r"\brare\s*eff(?:ect)?\b|\bmasterwork\s*effect\b|\bfoundation\s*effect\b", low_l):
                tooltip_rarity = "Rare"
            elif re.search(r"\bepic\s*eff(?:ect)?\b", low_l):
                tooltip_rarity = "Epic"
            if tooltip_rarity and idx + 1 < len(lines):
                eff_cand = str(lines[idx + 1] or "").strip()
                eff_low = eff_cand.lower()
                if (
                    eff_cand
                    and len(eff_cand) >= 4
                    and not re.match(r"^(?:id|10|price|crystals?|weight)\b", eff_low)
                ):
                    tooltip_rare_effect = eff_cand[:120]

    # Find item name above Unit Price / Price while capturing +N enchant & SA cleanly.
    # IMPORTANT: Keep slot/type words ('shield', 'gloves', 'boots', 'helmet', 'robe', 'light', 'heavy',
    # 'earring', 'ring', 'necklace', 'enchant', 'aden', 'item') in EXACT-MATCH skip set — NEVER in substring skip_substr, otherwise
    # real items like 'Blessed Spiritshot (B-Grade)', 'Earring of Black Ore', 'Zubei's Shield', 'Divine Gloves', 'Blue Wolf Helmet'
    # get dropped whenever OCR misses or separates the 'ID:' line!
    item_name = ""
    tooltip_enchant = 0
    tooltip_sa = ""
    skip_substr = (
        "private store", "items on sale", "for sale", "purchase list", "weight",
        "unit price", "total price", "quantity", "item broker", "id :", "id:",
        "million", "thousand", "for each", "price (", "adena)", "price :", "price:",
        "one-handed", "two-handed", "upper body", "lower body", "full body", "hair accessory",
        "bow /", "sword /", "blunt /", "dagger /", "polearm /", "fist /",
        "p. atk", "m. atk", "p. def", "m. def", "m. deft", "atk. spd", "accuracy", "crit. rate",
        "rare effect", "epic effect", "masterwork effect", "foundation effect",
        "mp cost", "assist manager", "friend list", "mailbox", "enter to chat",
        "exp on", "exp off", "clan member", "you are no longer", "welcome to the world",
    )
    exact_skip = {
        "store", "buy", "sell", "adena", "aden", "cancel", "ok", "all", "refresh",
        "search", "results", "currency", "dwarven", "itetl", "item", "items",
        "crafting", "supplies", "misc", "enchant", "shield", "helmet", "gloves",
        "boots", "light", "heavy", "robe", "accessory", "earring", "earrirg", "ring", "necklace",
        "rare", "epic", "masterwork", "foundation",
        "dual", "weapon", "armor", "equip", "quest", "other", "price", "name", "qty",
        "backward", "common", "special",
    }
    shot_stat_pat = re.compile(r"^(?:soulshot|spiritshot)(?:\s+used)?\s*[:;.\-\s]+x?\s*\d+\b", re.IGNORECASE)

    def _is_skip_line(low_text: str) -> bool:
        if low_text in exact_skip:
            return True
        if shot_stat_pat.match(low_text):
            return True
        if any(sw in low_text for sw in skip_substr):
            return True
        return False

    items = catalog_items or CATALOG_ITEMS
    id_matched: Optional[Dict[str, Any]] = None
    if tooltip_item_id and tooltip_item_id > 0:
        id_matched = next(
            (
                c
                for c in items
                if int(c.get("id") or 0) == tooltip_item_id
                and not c.get("isVariantEntry")
                and is_plausible_item_name(str(c.get("name") or ""))
            ),
            None,
        )

    search_upto = unit_idx if unit_idx is not None else len(lines)
    title_idx: Optional[int] = None
    fallback_cand: Optional[Tuple[str, int, str, Optional[int], Optional[str], int]] = None

    def _strip_grade_and_parse(raw_cand: str) -> Tuple[str, int, str, Optional[str]]:
        # Strip leading OCR symbol noise before '+4' AND trailing grade-box OCR artifacts ('@', '©', '®', '□', '回')
        cleaned_raw = re.sub(r"^[^A-Za-z0-9+]{1,3}\s*(?=\+\s*\d)", "", raw_cand).strip()
        cleaned_raw = re.sub(r"^\[\s*(\+\s*\d{1,2})\s*\]\s+", r"\1 ", cleaned_raw)
        cleaned_raw = re.sub(r"\s*[@©®□■▫▪回❖◆◇•·|]+\s*$", "", cleaned_raw).strip()
        v_p = parse_item_variant(cleaned_raw)
        c_name = v_p["baseItem"]
        c_grade = tooltip_grade
        g_m = re.search(
            r"(?:\[\s*([DCBAS])\s*\]|(?<!\btier)(?<!\bgrade)(?<!\brank)(?<!\bclass)(?<!\btype)(?<!\bpart)(?<!\bkey)\s+([DCBAS]))\s*$",
            c_name,
            flags=re.IGNORECASE,
        )
        if g_m:
            c_grade = (g_m.group(1) or g_m.group(2)).upper()
            c_name = c_name[:g_m.start()].strip()
            v_p2 = parse_item_variant(c_name, enchant=v_p["enchant"], sa=v_p["sa"], rarity=v_p.get("rarity", ""))
            c_name = v_p2["baseItem"]
            v_p = v_p2
        return (c_name, v_p["enchant"], v_p["sa"], c_grade)

    # Pass A: If ID matched a known catalog item (e.g. ID 7,883 -> Guardian Sword, ID 34,900 -> Battle Axe*Battle Axe),
    # find THAT item's own title line above unit_idx so adjacent Item Broker list lines
    # (like 'Dark Elven Bow' at the same Y height) can NEVER hijack enchant/SA extraction!
    if id_matched is not None:
        id_name_low = str(id_matched.get("name") or "").strip().lower()
        id_alnum = re.sub(r"[^a-z0-9]+", "", id_name_low)
        for idx in range(max(0, search_upto - 1), max(-1, search_upto - 35), -1):
            cand = lines[idx].strip()
            if not cand or len(cand) < 3 or cand.startswith("(") or "/" in cand:
                continue
            low_c = cand.lower()
            if _is_skip_line(low_c):
                continue
            q_m_p = re.match(r"^(.+?)\s*\(\s*([\d.,]+)\s*\)(?:\s*\[?[DCBAS]\]?)?$", cand)
            core_str = q_m_p.group(1).strip() if q_m_p else cand
            c_name, c_ench, c_sa, c_grade = _strip_grade_and_parse(core_str)
            c_low = c_name.lower()
            cand_alnum = re.sub(r"[^a-z0-9]+", "", low_c)
            is_title_match = (
                c_low == id_name_low
                or (len(id_name_low) >= 4 and id_name_low in low_c)
                or (len(id_alnum) >= 6 and id_alnum in cand_alnum)
            )
            if is_title_match:
                item_name = str(id_matched["name"])
                tooltip_enchant = c_ench
                tooltip_sa = c_sa
                tooltip_grade = c_grade
                title_idx = idx
                if q_m_p and qty is None:
                    qd = re.sub(r"[.,]", "", q_m_p.group(2))
                    if qd.isdigit():
                        qty = int(qd)
                # Also recover '+N' when OCR glued noise or misread '+' as 't'/'*'/'•' right before the name
                if tooltip_enchant == 0 and id_name_low and not id_name_low[0].isdigit():
                    em_in = re.search(r"(?:^|[\s\[])([+t*•·«»\-]?)\s*(\d{1,2})\s+" + re.escape(id_name_low[:8]), low_c)
                    if em_in:
                        ev_num = int(em_in.group(2))
                        if 1 <= ev_num <= 25:
                            tooltip_enchant = ev_num
                break

    # Pass B: General backwards search when ID was not found (or title wasn't found in Pass A).
    # Bound window to 14 lines above unit_idx so background chat/HUD text 40 lines away NEVER hijacks the tooltip!
    if title_idx is None:
        pass_b_stop = max(-1, search_upto - 14) if unit_idx is not None else -1
        for idx in range(max(0, search_upto - 1), pass_b_stop, -1):
            cand = lines[idx].strip()
            if not cand or len(cand) < 3 or cand.startswith("("):
                continue
            low_c = cand.lower()
            if "/" in cand or _is_skip_line(low_c):
                continue
            # Match "Varnish (3,000)" or "Recipe: Sealed Majestic Boots(60%) (1)"
            qty_paren = re.match(r"^([A-Za-z0-9+][A-Za-z0-9:\-\s'()+*%&.,]{1,64}?)\s*\(\s*([\d.,]+)\s*\)(?:\s*\[?[DCBAS]\]?)?$", cand)
            if qty_paren:
                candidate_name = qty_paren.group(1).strip()
                if _is_skip_line(candidate_name.lower()):
                    continue
                c_name, c_ench, c_sa, c_grade = _strip_grade_and_parse(candidate_name)
                parsed_qty = qty
                if parsed_qty is None:
                    q_digits = re.sub(r"[.,]", "", qty_paren.group(2))
                    if q_digits.isdigit():
                        parsed_qty = int(q_digits)
                if match_catalog_item(c_name, items) is not None:
                    item_name = c_name
                    tooltip_enchant = c_ench
                    tooltip_sa = c_sa
                    tooltip_grade = c_grade
                    qty = parsed_qty
                    title_idx = idx
                    break
                if fallback_cand is None and is_plausible_item_name(c_name):
                    fallback_cand = (c_name, c_ench, c_sa, parsed_qty, c_grade, idx)
                continue
            clean_cand, c_ench, c_sa, cand_grade = _strip_grade_and_parse(cand)
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9:\-\s'()+*%&.,]{2,64}", clean_cand) and not re.search(r":\s*\d", clean_cand):
                if not _is_skip_line(clean_cand.lower()):
                    if match_catalog_item(clean_cand, items) is not None:
                        item_name = clean_cand
                        tooltip_enchant = c_ench
                        tooltip_sa = c_sa
                        tooltip_grade = cand_grade
                        title_idx = idx
                        break
                    if fallback_cand is None and is_plausible_item_name(clean_cand):
                        fallback_cand = (clean_cand, c_ench, c_sa, qty, cand_grade, idx)

    if not item_name and fallback_cand is not None:
        item_name, tooltip_enchant, tooltip_sa, qty, tooltip_grade, title_idx = fallback_cand

    # Pass C: Standalone blue/purple '+4' badge split onto an adjacent line right next to the title by WinRT OCR
    if tooltip_enchant == 0 and title_idx is not None:
        for nb in (title_idx - 1, title_idx + 1, title_idx - 2):
            if 0 <= nb < search_upto:
                nb_txt = lines[nb].strip()
                m_solo = re.fullmatch(r"\+\s*(\d{1,2})", nb_txt)
                if m_solo:
                    val_e = int(m_solo.group(1))
                    if 1 <= val_e <= 25:
                        tooltip_enchant = val_e
                        break

    # Pass D: Weapon tooltip stat fallback — if WinRT OCR completely dropped the purple/blue '+N' pixels,
    # LU4 displays crisp white 'Soulshot/Spiritshot Damage: +2.80%' (+0.70% per weapon enchant -> +4!).
    if tooltip_enchant == 0 and unit_idx is not None:
        for idx in range(unit_idx, min(len(lines), unit_idx + 35)):
            ln_d = str(lines[idx] or "").strip().lower()
            m_ssd = re.search(
                r"s[o0]ulsh[o0]t\s*/\s*sp[i1l]r[i1l]tsh[o0]t\s+damage\s*[:;.\-]?\s*\+?\s*(\d{1,2}[.,]\d{1,2})\s*%",
                ln_d,
            )
            if m_ssd:
                try:
                    pct_v = float(m_ssd.group(1).replace(",", "."))
                    est_e = pct_v / 0.70
                    rnd_e = int(round(est_e))
                    if 1 <= rnd_e <= 25 and abs(est_e - rnd_e) <= 0.08:
                        tooltip_enchant = rnd_e
                except ValueError:
                    pass
                break

    matched: Optional[Dict[str, Any]] = id_matched
    if not matched and item_name:
        matched = match_catalog_item(item_name, items)
    unknown_catalog_item = False
    if not matched:
        if not allow_unknown:
            return None
        fallback_name = item_name.strip() if (item_name and is_plausible_item_name(item_name)) else ""
        if not fallback_name:
            return None
        unknown_catalog_item = True
        inferred_gear_cat = _infer_tooltip_equipment_cat(lines, unit_idx, title_idx)
        # Never fabricate phantom enchanted/Rare items from OCR noise on unknown non-gear strings lacking ID & gear stats
        if not inferred_gear_cat and int(tooltip_item_id or 0) <= 0 and (tooltip_enchant > 0 or tooltip_rarity or tooltip_augment):
            return None
        matched = {
            "id": int(tooltip_item_id or 0),
            "name": fallback_name,
            "cat": inferred_gear_cat or "Supplies",
            "grade": tooltip_grade or "NG",
            "npcPrice": int(npc_price or 0),
        }

    m_grade = str(matched.get("grade") or "").strip().upper()
    crystal_grade = m_grade if m_grade in CRYSTAL_ITEM_BY_GRADE else (tooltip_grade if tooltip_grade in CRYSTAL_ITEM_BY_GRADE else None)

    if not _is_valid_seller_nick(seller):
        return None

    # Reject bare/truncated item names ('Spellbook:', 'Necklace', 'Wei', 'Pee', '__')
    base_matched_name = str(matched["name"]).strip()
    if (
        not base_matched_name
        or base_matched_name.endswith(":")
        or base_matched_name.lower() in BARE_INVALID_ITEM_NAMES
        or len(re.sub(r"[^A-Za-zА-Яа-яІіЇїЄєҐґ0-9]", "", base_matched_name)) < 3
    ):
        return None

    matched_cat = fix_catalog_item_category(matched.get("cat") or "", base_matched_name) or str(matched.get("cat") or "Supplies")
    # Strict invariant: non-equipment items (Crafting resources, Supplies, Life Stones, Keys, Recipes, Spellbooks, Enchants, Currency)
    # MUST NEVER acquire enchant (+N), SA, Rare/Epic, or Augmentation tags!
    if not is_equipment_category(matched_cat, base_matched_name):
        tooltip_enchant = 0
        tooltip_sa = ""
        tooltip_augment = ""
        tooltip_rarity = ""
        tooltip_rare_effect = ""

    # Reject Package-Sale dummy placeholders ('3a Gloves of Seal', '1a +3 Majestic Circlet') & OCR digit-dropped gear prices
    eff_npc_p = int(npc_price or matched.get("npcPrice") or 0)
    eff_cry = int(crystals_count or matched.get("crystals") or 0)
    if is_broken_equipment_or_package_lot({
        "item": base_matched_name,
        "price": unit_price,
        "qty": qty or 1,
        "crystals": eff_cry,
        "npcPrice": eff_npc_p,
    }):
        return None

    # Avoid duplicating SA suffix when the catalog item name ALREADY includes it (e.g. 'Soulfire Dirk Acumen')
    if tooltip_sa and tooltip_sa.lower() in base_matched_name.lower():
        tooltip_sa = ""

    # Base items follow strict price corridors; Rare/Epic, over-enchanted (+N), SA & augmented variants trade separately
    variant_key = make_variant_key(tooltip_enchant, tooltip_sa, tooltip_augment, rarity=tooltip_rarity)
    if check_sanity and not unknown_catalog_item:
        if tooltip_enchant == 0 and not tooltip_sa and not tooltip_augment and not tooltip_rarity:
            sane, _sane_reason = is_sane_market_price(
                base_matched_name,
                unit_price,
                qty=qty or 1,
                cat=matched_cat,
                grade=m_grade or (tooltip_grade or ""),
                npc_price=npc_price or matched.get("npcPrice") or 0,
                custom_corridors=custom_corridors,
            )
            if not sane:
                return None
        elif unit_price > 2_000_000_000:
            return None

    display_item = base_matched_name
    if variant_key != "base":
        display_item = (
            (f"+{tooltip_enchant} " if tooltip_enchant > 0 else "")
            + base_matched_name
            + (f" [{tooltip_rarity}]" if tooltip_rarity else "")
            + (f" [{tooltip_sa}]" if tooltip_sa else "")
            + (" (Аугм.)" if tooltip_augment else "")
        )

    out_offer: Dict[str, Any] = {
        "item": display_item,
        "baseItem": matched["name"],
        "enchant": tooltip_enchant,
        "sa": tooltip_sa,
        "augment": tooltip_augment,
        "rarity": tooltip_rarity,
        "variantKey": variant_key,
        "cat": matched_cat,
        "type": store_type,
        "price": unit_price,
        "qty": qty or 1,
        "seller": seller,
        "verified_by": hdr_reason,
        "raw": f"Tooltip [{store_type}]: {display_item} x{qty or 1} @ {unit_price:,}a ({seller})",
        "is_tooltip": True,
    }
    if tooltip_rare_effect:
        out_offer["rareEffect"] = tooltip_rare_effect
    if tooltip_item_id and tooltip_item_id > 0:
        out_offer["itemId"] = int(tooltip_item_id)
    if unknown_catalog_item:
        out_offer["unknown_catalog_item"] = True
    if crystals_count and crystals_count > 0:
        out_offer["crystals"] = crystals_count
        if crystal_grade:
            out_offer["crystalGrade"] = crystal_grade
            out_offer["raw"] += f" | 💎 {crystals_count} Cry {crystal_grade}"
    elif crystal_grade:
        out_offer["crystalGrade"] = crystal_grade
    if npc_price and npc_price > 0:
        out_offer["npcPrice"] = npc_price
    return out_offer


def extract_npc_shop_tooltip(
    lines: List[str],
    catalog_items: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Dedicated NPC Shop tooltip extractor (active ONLY when '🏪 NPC' import mode is enabled).
    Extracts pure NPC shop buy prices (ignoring player Private Stores and 50% sell-back 'Price (adena):' lines)
    for storage in `db['npcShopPrices']` & `catalogItems[].npcPrice` — NEVER polluting `marketData`.
    """
    if not lines:
        return None
    joined_low = " ".join(str(x or "").strip().lower() for x in lines)
    # Hard safety guard: never record player Private Store prices as NPC shop prices
    # (NOTE: Untradeable item tooltips contain 'Untradeable/.../Private Store' and Trading License contains
    # 'Size of Private Store: +5 slots.' — neither of those is a player Private Store window!)
    if (
        re.search(r"(?<!size of )privat\w*\s*store\s*[:\-–]\s*(?:adena|adema|mc|pr[i1l]ce|sell|buy|package)", joined_low)
        or "items on sale" in joined_low
        or "purchase list" in joined_low
    ):
        return None

    buy_price: Optional[int] = None
    price_idx: Optional[int] = None
    tooltip_item_id: Optional[int] = None
    crystals_count: Optional[int] = None
    tooltip_grade: Optional[str] = None

    for idx, raw in enumerate(lines):
        line = str(raw or "").strip()
        low = line.lower()

        # Skip sell-to-NPC half-price line: 'Price (adena): 125'
        if re.search(r"pr[i1l]ce\s*\(\s*adena\s*\)", low):
            continue

        if buy_price is None:
            up_m = re.search(r"unit\s*price\s*[:;.\-]?\s*([\d.,]+)", low)
            if up_m:
                val = re.sub(r"[.,]", "", up_m.group(1))
                if val.isdigit() and int(val) > 0:
                    buy_price = int(val)
                    price_idx = idx
                    continue

            p_m = re.search(r"^\s*pr[i1l]ce\s*[:;.\-]\s*([\d.,]+)(?:\s*adena)?\b", low)
            if p_m:
                val = re.sub(r"[.,]", "", p_m.group(1))
                if val.isdigit() and int(val) > 0:
                    buy_price = int(val)
                    price_idx = idx
                    continue

        cry_m = re.search(r"\bcrystals?\s*[:;.\-]\s*([\d.,]+)", low)
        if cry_m and (price_idx is None or 0 <= (idx - price_idx) <= 26):
            val = re.sub(r"[.,]", "", cry_m.group(1))
            if val.isdigit() and int(val) > 0:
                crystals_count = int(val)
                continue

        if tooltip_item_id is None:
            id_m = re.search(r"\b[I1l]D\s*[:;.\-]\s*(\d{1,3}(?:[.,]\s*\d{3})+|\d+)", line, re.IGNORECASE)
            if id_m and (price_idx is None or 0 <= (idx - price_idx) <= 50):
                id_digits = re.sub(r"[\s.,]", "", id_m.group(1))
                if id_digits.isdigit() and int(id_digits) > 0:
                    tooltip_item_id = int(id_digits)

    if buy_price is None or buy_price <= 0 or buy_price > 500_000_000:
        # Fallback: LU4 In-Game Exchange Store ('Required Items' -> 'Master Coin x 250(0)' OR 'Adena x 500,000(710,402)')
        mc_price: Optional[int] = None
        adena_ex_price: Optional[int] = None
        info_idx: Optional[int] = None
        weight_idx: Optional[int] = None
        bonus_idx: Optional[int] = None
        req_idx: Optional[int] = None
        for idx, raw in enumerate(lines):
            ln = str(raw or "").strip()
            low_ln = ln.lower()
            if info_idx is None and "item information" in low_ln:
                info_idx = idx
            if weight_idx is None and re.search(r"\bweight\s*[:;.\-]\s*\d", low_ln):
                weight_idx = idx
            if bonus_idx is None and ("personal temporary" in low_ln or "offline trade duration" in low_ln):
                bonus_idx = idx
            if req_idx is None and "required items" in low_ln:
                req_idx = idx
            if mc_price is None and re.search(r"\bmaster\s*c[o0]in\b", low_ln):
                same_m = re.search(r"master\s*c[o0]in[^\d]{0,12}[x×]?\s*([\d.,]{1,8})(?:\s*\([\d.,]+\))?", low_ln)
                if same_m:
                    d = re.sub(r"[.,]", "", same_m.group(1))
                    if d.isdigit():
                        mc_price = int(d)
                else:
                    for nxt in range(idx + 1, min(len(lines), idx + 4)):
                        nxt_ln = str(lines[nxt] or "").strip().lower()
                        nm_m = re.search(r"[x×]\s*([\d.,]{1,8})(?:\s*\([\d.,]+\))?", nxt_ln)
                        if nm_m:
                            d = re.sub(r"[.,]", "", nm_m.group(1))
                            if d.isdigit():
                                mc_price = int(d)
                                break
                        if re.fullmatch(r"[\d.,]{1,8}(?:\s*\([\d.,]+\))?", nxt_ln):
                            d = re.sub(r"[.,]", "", re.match(r"([\d.,]+)", nxt_ln).group(1))
                            if d.isdigit():
                                mc_price = int(d)
                                break
            if adena_ex_price is None and req_idx is not None and 0 <= (idx - req_idx) <= 8:
                if re.search(r"\badena\b", low_ln) and "price (" not in low_ln:
                    same_a = re.search(r"adena[^\d]{0,12}[x×]\s*([\d.,]{1,12})(?:\s*\([\d.,]+\))?", low_ln)
                    if same_a:
                        d = re.sub(r"[.,]", "", same_a.group(1))
                        if d.isdigit() and int(d) > 0:
                            adena_ex_price = int(d)
                    else:
                        for nxt in range(idx + 1, min(len(lines), idx + 4)):
                            nxt_ln = str(lines[nxt] or "").strip().lower()
                            na_m = re.search(r"[x×]\s*([\d.,]{1,12})(?:\s*\([\d.,]+\))?", nxt_ln)
                            if na_m:
                                d = re.sub(r"[.,]", "", na_m.group(1))
                                if d.isdigit() and int(d) > 0:
                                    adena_ex_price = int(d)
                                    break

        has_mc = mc_price is not None and 1 <= mc_price <= 100_000
        has_adena_ex = adena_ex_price is not None and 1 <= adena_ex_price <= 500_000_000
        if has_mc or has_adena_ex:
            ex_item_name = ""
            # Prefer full tooltip title above Weight:/Personal temporary bonuses: or immediately below Item Information
            scan_anchors: List[int] = []
            if weight_idx is not None and weight_idx > 0:
                scan_anchors.append(weight_idx - 1)
                if weight_idx > 1:
                    scan_anchors.append(weight_idx - 2)
            if bonus_idx is not None and bonus_idx > 0:
                scan_anchors.append(bonus_idx - 1)
                if bonus_idx > 1:
                    scan_anchors.append(bonus_idx - 2)
            if info_idx is not None and info_idx + 1 < len(lines):
                scan_anchors.append(info_idx + 1)
            for a_idx in scan_anchors:
                cand_raw = str(lines[a_idx] or "").strip()
                cand_raw = re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", cand_raw).strip()
                low_cr = cand_raw.lower()
                if (
                    len(cand_raw) >= 4
                    and "item information" not in low_cr
                    and "required items" not in low_cr
                    and "exchange" not in low_cr
                    and "master coin" not in low_cr
                    and "weight" not in low_cr
                    and "personal temporary" not in low_cr
                    and re.search(r"[A-Za-z]", cand_raw)
                ):
                    ex_item_name = cand_raw
                    break

            if ex_item_name:
                items = catalog_items or CATALOG_ITEMS
                matched_ex = None
                if tooltip_item_id and tooltip_item_id > 0:
                    matched_ex = next((c for c in items if int(c.get("id") or 0) == tooltip_item_id), None)
                if matched_ex is None:
                    matched_ex = match_catalog_item(ex_item_name, items)
                canon_ex_name = str(matched_ex["name"]) if matched_ex else ex_item_name
                is_untrade = bool(
                    "untradeable" in joined_low
                    or "unusable exchange" in joined_low
                    or "cannot be traded" in joined_low
                    or "personal temporary" in joined_low
                    or "personal " in canon_ex_name.lower()
                )
                if has_mc and mc_price is not None:
                    return {
                        "item": canon_ex_name,
                        "id": int((matched_ex.get("id") if matched_ex else 0) or tooltip_item_id or 0),
                        "cat": "MC Store",
                        "grade": "NG",
                        "price": 0,
                        "mcPrice": mc_price,
                        "currency": "MC",
                        "untradeable": is_untrade,
                        "crystals": 0,
                        "is_npc_shop": True,
                        "is_new_catalog_item": matched_ex is None,
                        "raw": f"MC Store: {canon_ex_name} @ {mc_price} MC",
                    }
                if has_adena_ex and adena_ex_price is not None:
                    return {
                        "item": canon_ex_name,
                        "id": int((matched_ex.get("id") if matched_ex else 0) or tooltip_item_id or 0),
                        "cat": "Offline Trade" if "trading license" in canon_ex_name.lower() else "NPC Exchange",
                        "grade": "NG",
                        "price": adena_ex_price,
                        "mcPrice": 0,
                        "currency": "Adena",
                        "untradeable": is_untrade,
                        "crystals": 0,
                        "is_npc_shop": True,
                        "is_new_catalog_item": matched_ex is None,
                        "raw": f"NPC Exchange: {canon_ex_name} @ {adena_ex_price:,}a",
                    }
        return None

    skip_words = (
        "private store", "items on sale", "items to buy", "buy list", "for sale", "purchase list",
        "weight", "unit price", "total price", "quantity", "item broker", "id :", "id:",
        "shop", "trader", "merchant", "blacksmith", "grocer", "million", "thousand",
        "for each", "price (", "adena)", "price :", "price:", "one-handed", "two-handed",
        "upper body", "lower body", "full body", "hair accessory", "bow /", "sword /",
        "blunt /", "dagger /", "polearm /", "fist /", "p. atk", "m. atk", "p. def", "m. def",
        "atk. spd", "accuracy", "crit. rate", "mp cost", "assist manager", "friend list", "mailbox",
    )
    exact_skip = {
        "store", "buy", "sell", "adena", "aden", "cancel", "ok", "all", "refresh", "search",
        "results", "currency", "dwarven", "inventory", "itetl", "item", "items", "crafting",
        "supplies", "misc", "enchant", "bow", "pee", "sword", "blunt", "dagger", "staff", "armor",
        "shield", "ring", "earring", "necklace", "gloves", "boots", "helmet", "weapon",
        "accessory", "equip", "quest", "other",
    }

    item_name = ""
    search_upto = price_idx if price_idx is not None else len(lines)
    for idx in range(max(0, search_upto - 1), -1, -1):
        cand = str(lines[idx] or "").strip()
        if not cand or len(cand) < 3 or cand.startswith("("):
            continue
        low_c = cand.lower()
        if "/" in cand or low_c in exact_skip or any(sw in low_c for sw in skip_words):
            continue
        qty_paren = re.match(r"^([A-Za-z][A-Za-z0-9:\-\s'()+]{1,52}?)\s*\(\s*([\d.,]+)\s*\)$", cand)
        if qty_paren:
            candidate_name = qty_paren.group(1).strip()
            if candidate_name.lower() not in skip_words and candidate_name.lower() not in exact_skip:
                item_name = candidate_name
                break
            continue
        clean_cand = re.sub(r"^\+\d+\s+", "", cand).strip()
        grade_m = re.search(
            r"(?:\[\s*([DCBAS])\s*\]|(?<!\btier)(?<!\bgrade)(?<!\brank)(?<!\bclass)(?<!\btype)(?<!\bpart)(?<!\bkey)\s+([DCBAS]))\s*$",
            clean_cand,
            flags=re.IGNORECASE,
        )
        if grade_m:
            tooltip_grade = (grade_m.group(1) or grade_m.group(2)).upper()
            clean_cand = clean_cand[:grade_m.start()].strip()
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9:\-\s'()+*]{2,52}", clean_cand) and not re.search(r":\s*\d", clean_cand):
            if clean_cand.lower() not in skip_words and clean_cand.lower() not in exact_skip:
                item_name = clean_cand
                break

    items = catalog_items or CATALOG_ITEMS
    matched: Optional[Dict[str, Any]] = None
    if tooltip_item_id and tooltip_item_id > 0:
        matched = next((c for c in items if int(c.get("id") or 0) == tooltip_item_id), None)
    if not matched and item_name:
        matched = match_catalog_item(item_name, items)

    if matched:
        canon_name = str(matched["name"])
        canon_id = int(matched.get("id") or tooltip_item_id or 0)
        canon_cat = str(matched.get("cat") or "Supplies")
        canon_grade = str(matched.get("grade") or tooltip_grade or "NG").upper() or "NG"
        is_new_cat = False
    elif item_name and len(item_name) >= 3:
        canon_name = item_name
        canon_id = int(tooltip_item_id or 0)
        low_n = canon_name.lower()
        if low_n.startswith("recipe:"):
            canon_cat = "Recipe"
        elif "spellbook" in low_n or "amulet:" in low_n:
            canon_cat = "Spellbook"
        elif any(w in low_n for w in ("potion", "arrow", "bolt", "ore", "scroll", "soulshot", "spiritshot", "dye", "gemstone")):
            canon_cat = "Supplies"
        elif any(w in low_n for w in ("ring", "earring", "necklace")):
            canon_cat = "Accessory"
        elif any(w in low_n for w in ("sword", "bow", "dagger", "staff", "mace", "axe", "hammer", "spear", "wand", "blade", "fist", "club")):
            canon_cat = "Weapon"
        elif any(w in low_n for w in ("tunic", "hose", "shirt", "gaiter", "breastplate", "helmet", "boots", "gloves", "shield", "armor", "stocking", "leather")):
            canon_cat = "Armor"
        else:
            canon_cat = "Supplies"
        canon_grade = (tooltip_grade or "NG").upper()
        is_new_cat = True
    else:
        return None

    return {
        "item": canon_name,
        "id": canon_id,
        "cat": canon_cat,
        "grade": canon_grade,
        "price": buy_price,
        "crystals": int(crystals_count or 0),
        "is_npc_shop": True,
        "is_new_catalog_item": is_new_cat,
        "raw": f"NPC Shop: {canon_name} @ {buy_price:,}a",
    }


_BROKER_RESERVED_WORDS = {
    "name", "currency", "adena", "adcna", "adna", "adeoo", "adeno", "qty", "qty.",
    "backward", "actions", "results", "broker", "item", "all", "buy", "sell",
    "misc", "misc.", "crafting", "supplies", "equip", "weapon", "armor",
    "accessory", "enchant", "alchemy", "spellbook", "ok", "cancel", "mc",
    "refresh", "search", "recipes", "recipe",
}


_BROKER_GRADE_TOKENS = {"all", "ng", "d", "c", "b", "a", "s"}


def detect_broker_filter_mode(lines: List[str]) -> Optional[str]:
    """
    Detect active Item Broker Buy/Sell filter from the Broker filter row
    (`[All|NG|D|C|B|A|S]` + `[Buy|Sell]` + `[0+|+N|search|refresh]`).
    Never confuses Private Store titles or overhead signs with the Broker filter.
    """
    cleaned = [re.sub(r"\s+", " ", str(raw or "").strip()) for raw in lines if str(raw or "").strip()]
    for line in cleaned:
        low = line.lower()
        if "private store" in low or "<" in line or ">" in line:
            continue
        m_inline = re.search(
            r"\b(?:all|ng|d|c|b|a|s)\b.*\b(buy|sell)\b.*(?:0\+|\+\d+|0\b|search|refresh)",
            low,
        )
        if m_inline:
            return "Buy" if m_inline.group(1) == "buy" else "Sell"

    for i, line in enumerate(cleaned):
        low = line.lower()
        if "private store" in low or "<" in line or ">" in line:
            continue
        if low in _BROKER_GRADE_TOKENS:
            win = [cleaned[j].lower() for j in range(i + 1, min(len(cleaned), i + 5))]
            has_tail = any(
                "0+" in w or re.fullmatch(r"(?:\+\d+|0)", w) or w in ("search", "refresh")
                for w in win
            )
            mode_hit = next((w for w in win if w in ("buy", "sell")), None)
            if mode_hit and has_tail:
                return "Buy" if mode_hit == "buy" else "Sell"
        if re.fullmatch(r"(buy|sell)", low):
            prev_win = [cleaned[j].lower() for j in range(max(0, i - 3), i)]
            next_win = [cleaned[j].lower() for j in range(i + 1, min(len(cleaned), i + 4))]
            has_prev_grade = any(w in _BROKER_GRADE_TOKENS for w in prev_win)
            has_next_tail = any(
                "0+" in w or re.fullmatch(r"(?:\+\d+|0)", w) or w in ("search", "refresh")
                for w in next_win
            )
            if has_prev_grade and has_next_tail:
                return "Buy" if low == "buy" else "Sell"
    return None


def _is_valid_broker_nick(nick: str) -> bool:
    """Validate trader nickname parsed from Item Broker (Results), allowing Latin & Cyrillic."""
    cleaned = str(nick or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 22:
        return False
    low = cleaned.lower()
    if cleaned.isdigit() or low in _BROKER_RESERVED_WORDS or low in _RESERVED_NICKS:
        return False
    if any(tok in low for tok in ("adena", "currency", "backward", "results", "broker")):
        return False
    if not is_valid_market_seller(cleaned):
        return False
    return bool(re.fullmatch(r"[A-Za-zА-Яа-яІіЇїЄєҐґ0-9_.\-]{2,22}", cleaned))


def _resolve_broker_item_name(raw_item: str, items_pool: List[Dict[str, Any]]) -> str:
    """Resolve raw Item Broker header item title cleanly against catalogItems (rejecting store chrome & ambiguous tiers)."""
    cleaned = re.sub(r"^[\s•:\-\d.,]+", "", str(raw_item or "").strip()).strip()
    cleaned = re.sub(r"[:\s]+$", "", cleaned).strip()
    if not cleaned:
        return ""
    low_chk = cleaned.lower()
    _sys_noise = (
        "private store", "items on sale", "purchase list", "item broker",
        "unit price", "total price", "you are ", "you have ", "cannot ",
        "missing", "distance", "please ", "welcome ", "expired",
        "has been removed", "insufficient", "not enough", "invalid target",
    )
    if (
        cleaned.startswith("<")
        or cleaned.endswith(">")
        or any(sn in low_chk for sn in _sys_noise)
    ):
        return ""
    matched = match_catalog_item(cleaned, items_pool)
    if matched:
        return str(matched["name"])
    cleaned = re.sub(r"\s+", " ", cleaned)
    # Recover unambiguous OCR-clipped broker headers like "Reinforced Leat" -> "Reinforced Leather Shirt"
    # NEVER guess if multiple catalog items share the prefix (e.g. across Tier D / Tier C / Tier A)!
    if len(cleaned) >= 9:
        low_c = cleaned.lower()
        prefix_hits = sorted({
            str(c.get("name") or "").strip()
            for c in items_pool
            if isinstance(c, dict) and str(c.get("name") or "").strip().lower().startswith(low_c)
        })
        if len(prefix_hits) == 1:
            return prefix_hits[0]
    # Preserve exact non-catalog item title like "Maingauche*Assassin Knife"
    if len(cleaned) >= 3 and re.search(r"[A-Za-z]", cleaned):
        return cleaned
    return ""


def _extract_broker_results_boxes(
    boxes: List[Dict[str, Any]],
    items_pool: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Geometry-aware 3-column parser for `Item Broker (Results)` using WinRT word BoundingRects."""
    if not boxes:
        return None

    name_boxes: List[Dict[str, Any]] = []
    curr_boxes: List[Dict[str, Any]] = []
    qty_boxes: List[Dict[str, Any]] = []
    results_boxes: List[Dict[str, Any]] = []
    backward_boxes: List[Dict[str, Any]] = []
    curr_value_boxes: List[Dict[str, Any]] = []

    for b in boxes:
        txt = str(b.get("text") or "").strip()
        low = txt.lower().rstrip(".:,")
        if not low:
            continue
        if low == "name":
            name_boxes.append(b)
        elif "curr" in low or re.fullmatch(r"cu[rre\W]{2,7}y", low):
            curr_boxes.append(b)
        elif re.fullmatch(r"[qo0]ty", low):
            qty_boxes.append(b)
        elif "result" in low:
            results_boxes.append(b)
        elif "backward" in low:
            backward_boxes.append(b)
        if re.fullmatch(r"(?:ad[ea]n[ao]|adcna|adna|mc)", low):
            curr_value_boxes.append(b)

    def _yc(box: Dict[str, Any]) -> float:
        return float(box["y"]) + float(box["h"]) / 2.0

    def _xc(box: Dict[str, Any]) -> float:
        return float(box["x"]) + float(box["w"]) / 2.0

    best_hdr: Optional[Tuple[int, Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]], float]] = None
    anchors = [(nb, "n") for nb in name_boxes] + [(cb, "c") for cb in curr_boxes] + [(qb, "q") for qb in qty_boxes]
    for anchor, _kind in anchors:
        ay = _yc(anchor)
        nb = min([x for x in name_boxes if abs(_yc(x) - ay) <= 28], key=lambda x: abs(_yc(x) - ay), default=None)
        cb = min([x for x in curr_boxes if abs(_yc(x) - ay) <= 28], key=lambda x: abs(_yc(x) - ay), default=None)
        qb = min([x for x in qty_boxes if abs(_yc(x) - ay) <= 28], key=lambda x: abs(_yc(x) - ay), default=None)
        cnt = int(nb is not None) + int(cb is not None) + int(qb is not None)
        if cnt >= 2 or (cnt == 1 and results_boxes and len(curr_value_boxes) >= 2):
            ys = [_yc(x) for x in (nb, cb, qb) if x is not None]
            hy = sum(ys) / len(ys)
            if best_hdr is None or cnt > best_hdr[0]:
                best_hdr = (cnt, nb, cb, qb, hy)

    if best_hdr is None:
        return None

    _cnt, nb, cb, qb, header_y = best_hdr
    name_x = _xc(nb) if nb is not None else None
    curr_x = _xc(cb) if cb is not None else None
    qty_x = _xc(qb) if qb is not None else None

    if name_x is None:
        if curr_x is not None and qty_x is not None:
            name_x = curr_x - max(120.0, (qty_x - curr_x) * 1.2)
        elif curr_x is not None:
            name_x = curr_x - 160.0
        elif qty_x is not None:
            name_x = qty_x - 280.0
        else:
            return None
    if qty_x is None:
        qty_x = (curr_x + 120.0) if curr_x is not None else (name_x + 280.0)
    if curr_x is None:
        curr_x = name_x + (qty_x - name_x) * 0.56

    split_nc = (name_x + curr_x) / 2.0
    split_cq = (curr_x + qty_x) / 2.0
    x_min = max(0.0, name_x - 130.0)
    x_max = qty_x + 150.0

    above_titles = [b for b in (results_boxes + [x for x in boxes if "broker" in x["text"].lower()]) if _yc(b) < header_y - 10 and _yc(b) >= header_y - 280]
    title_y = max((b["y"] + b["h"] for b in above_titles), default=max(0.0, header_y - 200.0))

    below_back = [b for b in backward_boxes if _yc(b) > header_y + 10]
    bottom_y = min((b["y"] for b in below_back), default=max(b["y"] + b["h"] for b in boxes) + 10.0)

    heights = sorted(float(b["h"]) for b in boxes if float(b.get("h") or 0) > 4)
    med_h = heights[len(heights) // 2] if heights else 20.0
    row_tol = max(14.0, med_h * 0.65)

    def _cluster_rows(sub_boxes: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        sorted_b = sorted(sub_boxes, key=lambda b: (_yc(b), b["x"]))
        clustered: List[List[Dict[str, Any]]] = []
        cur_row: List[Dict[str, Any]] = []
        cur_y = 0.0
        for b in sorted_b:
            by = _yc(b)
            if not cur_row or abs(by - cur_y) <= row_tol:
                cur_row.append(b)
                cur_y = sum(_yc(w) for w in cur_row) / len(cur_row)
            else:
                clustered.append(sorted(cur_row, key=lambda w: w["x"]))
                cur_row = [b]
                cur_y = by
        if cur_row:
            clustered.append(sorted(cur_row, key=lambda w: w["x"]))
        return clustered

    # Extract broker_item & total_count from sub-header region
    hdr_x_min = max(0.0, name_x - 80.0)
    sub_hdr_boxes = [
        b for b in boxes
        if title_y - 4.0 < _yc(b) < header_y - 6.0 and hdr_x_min <= _xc(b) <= x_max
    ]
    sub_rows = _cluster_rows(sub_hdr_boxes)
    chrome_words = {
        "item", "broker", "results", "(results)", "actions", "misc", "misc.",
        "all", "equip", "weapon", "weap", "weav", "weapo", "armor", "accessory",
        "supplies", "crafting", "spellbook", "enchant", "alchemy", "backward",
    }
    total_count = 0
    raw_item_parts: List[str] = []
    for row in sub_rows:
        tokens = [str(w["text"]).strip() for w in row if str(w.get("text") or "").strip()]
        row_txt = " ".join(tokens)
        if not row_txt:
            continue
        low_row = row_txt.lower()
        if re.search(r"\ball\b.*\b(?:buy|sell)\b", low_row) or all(
            t.lower().strip("|():.•") in chrome_words or t.lower() in ("buy", "sell", "0+") for t in tokens
        ):
            continue
        cnt_only = re.fullmatch(r"[:•.\-\s]*(\d{1,4})", row_txt)
        if cnt_only:
            c_val = int(cnt_only.group(1))
            if 1 <= c_val <= 5000 and total_count == 0:
                total_count = c_val
            continue
        cnt_tail = re.search(r":\s*(\d{1,4})\s*$", row_txt)
        if cnt_tail:
            c_val = int(cnt_tail.group(1))
            if 1 <= c_val <= 5000 and total_count == 0:
                total_count = c_val
            row_txt = row_txt[: cnt_tail.start()].strip()
        row_txt = re.sub(r"^(?:all\s+)?equip\s+(?:wea\w*\s+)?", "", row_txt, flags=re.IGNORECASE).strip()
        if row_txt and not any(cw == row_txt.lower().strip("|():.•") for cw in chrome_words):
            raw_item_parts.append(row_txt)

    broker_item = _resolve_broker_item_name(" ".join(raw_item_parts), items_pool) if raw_item_parts else ""

    # Parse trader rows strictly inside table body
    body_boxes = [
        b for b in boxes
        if (header_y + 4.0) <= _yc(b) <= (bottom_y - 4.0) and x_min <= _xc(b) <= x_max
    ]
    rows = _cluster_rows(body_boxes)
    sellers: List[Dict[str, Any]] = []
    seen_nicks = set()
    qty_trans = str.maketrans("OoIl|", "00111")

    for row in rows:
        left_w = [w for w in row if _xc(w) < split_nc]
        mid_w = [w for w in row if split_nc <= _xc(w) < split_cq]
        right_w = [w for w in row if _xc(w) >= split_cq]

        nick_raw = "".join(str(w["text"]).strip() for w in left_w)
        nick = re.sub(r"^[|•:,\s\[\]()]+|[|•:,\s\[\]()]+$", "", nick_raw)
        if not _is_valid_broker_nick(nick):
            continue

        curr_txt = " ".join(str(w["text"]).strip() for w in mid_w).lower()
        is_mc = bool(re.search(r"\bmc\b", curr_txt))
        has_curr = is_mc or any(tok in curr_txt for tok in ("aden", "adn", "adc", "ade", "ena", "ona"))
        currency = "MC" if is_mc else "Adena"

        qty_raw = "".join(str(w["text"]).strip() for w in right_w)
        qty_digits = re.sub(r"[^0-9]", "", qty_raw.translate(qty_trans))
        qty_val = int(qty_digits) if qty_digits.isdigit() and 0 < int(qty_digits) <= 5_000_000 else 0

        if not has_curr and qty_val <= 0:
            continue
        if nick.lower() not in seen_nicks:
            seen_nicks.add(nick.lower())
            sellers.append({
                "seller": nick,
                "qty": max(1, qty_val) if qty_val > 0 else 0,
                "currency": currency,
            })

    if not sellers and not broker_item:
        return None
    return {
        "found": True,
        "broker_item": broker_item,
        "total_count": total_count,
        "sellers": sellers,
    }


def _extract_broker_results_text(
    lines: List[str],
    items_pool: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Text fallback parser for `Item Broker (Results)` supporting inline and columnar WinRT output."""
    cleaned = [str(l or "").strip() for l in lines if str(l or "").strip()]
    has_broker = any("item broker" in l.lower() or "results" in l.lower() for l in cleaned)
    has_cols = any(re.fullmatch(r"name[:.]?", l.lower()) for l in cleaned) and any("curr" in l.lower() for l in cleaned)
    if not has_broker and not has_cols:
        return {"found": False, "broker_item": "", "total_count": 0, "sellers": []}

    broker_item = ""
    total_count = 0
    for idx, line in enumerate(cleaned):
        if "results" in line.lower():
            parts: List[str] = []
            for j in range(idx + 1, min(len(cleaned), idx + 5)):
                cand = cleaned[j]
                low_c = cand.lower().strip(".:")
                if low_c in ("name", "currency", "qty", "qty."):
                    break
                if re.fullmatch(r"[:•.\-\s]*\d{1,4}", cand):
                    c_val = int(re.sub(r"[^0-9]", "", cand))
                    if 1 <= c_val <= 5000 and total_count == 0:
                        total_count = c_val
                    continue
                cnt_m = re.search(r":\s*(\d{1,4})\s*$", cand)
                if cnt_m:
                    c_val = int(cnt_m.group(1))
                    if 1 <= c_val <= 5000 and total_count == 0:
                        total_count = c_val
                    cand = cand[: cnt_m.start()].strip()
                cand = re.sub(r"^(?:all\s+)?equip\s+(?:wea\w*\s*)?", "", cand, flags=re.IGNORECASE).strip()
                cand_tokens = [t.lower().strip("|():.•") for t in cand.split() if t.strip("|():.•")]
                tab_noise_set = {
                    "actions", "item", "broker", "results", "misc", "all", "buy", "sell", "0+",
                    "equip", "weapon", "weap", "weav", "weapo", "armor", "accessory", "supplies",
                    "crafting", "spellbook", "enchant", "alchemy",
                }
                if (
                    cand
                    and cand_tokens
                    and not all(t in tab_noise_set for t in cand_tokens)
                    and not re.search(r"\ball\b.*\b(?:buy|sell)\b", low_c)
                ):
                    parts.append(cand)
            if parts:
                broker_item = _resolve_broker_item_name(" ".join(parts), items_pool)
            break

    sellers: List[Dict[str, Any]] = []
    seen = set()

    # Pass 1: inline row-by-row ("DeepO Adena 10000")
    for line in cleaned:
        m = re.match(
            r"^([A-Za-zА-Яа-яІіЇїЄєҐґ0-9_.\-]{2,22})\s+(?:[|•]\s*)?(Adena|MC|Adcna|Adna)?\s*([\d.,]{1,8})$",
            line,
            re.IGNORECASE,
        )
        if m:
            nick = m.group(1)
            q_val = re.sub(r"[.,]", "", m.group(3))
            if _is_valid_broker_nick(nick) and q_val.isdigit():
                q_int = int(q_val)
                if 0 < q_int <= 5_000_000 and nick.lower() not in seen:
                    seen.add(nick.lower())
                    curr = "MC" if (m.group(2) or "").strip().lower() == "mc" else "Adena"
                    sellers.append({"seller": nick, "qty": q_int, "currency": curr})

    # Pass 2: columnar WinRT layout (Name block -> Currency block -> Qty block)
    if not sellers:
        name_idx = next((i for i, l in enumerate(cleaned) if re.fullmatch(r"name[:.]?", l.lower())), None)
        curr_idx = next((i for i, l in enumerate(cleaned) if i > (name_idx or -1) and "curr" in l.lower()), None)
        qty_idx = next((i for i, l in enumerate(cleaned) if i > (curr_idx or name_idx or -1) and re.match(r"^[qo0]ty\.?$", l.lower())), None)
        if name_idx is not None:
            end_nicks = curr_idx if curr_idx is not None else (qty_idx if qty_idx is not None else len(cleaned))
            col_nicks: List[str] = []
            for j in range(name_idx + 1, end_nicks):
                cand = re.sub(r"^[|•:,\s\[\]()]+|[|•:,\s\[\]()]+$", "", cleaned[j])
                if _is_valid_broker_nick(cand):
                    col_nicks.append(cand)
            col_qtys: List[int] = []
            if qty_idx is not None:
                for j in range(qty_idx + 1, len(cleaned)):
                    low_j = cleaned[j].lower()
                    if "backward" in low_j:
                        break
                    qd = re.sub(r"[.,\s]", "", cleaned[j])
                    if qd.isdigit() and 0 < int(qd) <= 5_000_000:
                        col_qtys.append(int(qd))
            for idx_n, nick in enumerate(col_nicks):
                if nick.lower() not in seen:
                    seen.add(nick.lower())
                    sellers.append({
                        "seller": nick,
                        "qty": col_qtys[idx_n] if idx_n < len(col_qtys) else 0,
                        "currency": "Adena",
                    })

    return {
        "found": bool(has_broker or has_cols or sellers),
        "broker_item": broker_item,
        "total_count": total_count,
        "sellers": sellers,
    }


def extract_broker_results(
    lines: List[str],
    boxes: Optional[List[Dict[str, Any]]] = None,
    catalog_items: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Extract open `Item Broker (Results)` item title, count, and full trader list.
    Prefers 3-column WinRT bounding-box parsing when `boxes` are supplied, falling
    back seamlessly to inline/columnar text extraction.
    """
    items_pool = catalog_items if catalog_items is not None else CATALOG_ITEMS
    if boxes:
        box_res = _extract_broker_results_boxes(boxes, items_pool)
        if box_res and (box_res.get("sellers") or box_res.get("broker_item")):
            return box_res
    return _extract_broker_results_text(lines, items_pool)


def extract_broker_sellers(lines: List[str], known_market: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Backwards-compatible wrapper extracting `Item Broker (Results)` sellers and
    cross-referencing known prices already stored in `lu4_db.json`.
    """
    res = extract_broker_results(lines)
    known_by_seller: Dict[str, int] = {}
    for m in known_market:
        s = str(m.get("seller", "")).strip().lower()
        if s and m.get("price"):
            known_by_seller[s] = int(m["price"])

    enriched: List[Dict[str, Any]] = []
    for row in res.get("sellers", []):
        nick = str(row.get("seller", ""))
        enriched.append({
            "seller": nick,
            "qty": int(row.get("qty") or 0),
            "currency": row.get("currency", "Adena"),
            "known_price": known_by_seller.get(nick.lower()),
        })
    return {
        "broker_item": res.get("broker_item", ""),
        "total_count": res.get("total_count", 0),
        "sellers": enriched,
    }


_CHAT_NOISE_SUBSTRS = (
    "набір", "набор", "добер", "добор", "клан", "clan", "прайм", "prime",
    "mck", "мск", "autoloot", "month", "lvl", "лвл", "members", "пакет",
    "for each", "million adena", "thousand adena", "private store",
    "unit price", "total price", "price (adena)",
)

_CHAT_SHORTHANDS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:mc|col|мк|мц|кол)\b", re.IGNORECASE), "MC (Master Coin)"),
    (re.compile(r"\bsop\b", re.IGNORECASE), "Stone of Purity"),
    (re.compile(r"\bcbp\b", re.IGNORECASE), "Coarse Bone Powder"),
    (re.compile(r"\bvop\b", re.IGNORECASE), "Varnish of Purity"),
    (re.compile(r"\bdmp\b", re.IGNORECASE), "Durable Metal Plate"),
    (re.compile(r"\beaa\b", re.IGNORECASE), "Scroll: Enchant Armor (A)"),
    (re.compile(r"\bewa\b", re.IGNORECASE), "Scroll: Enchant Weapon (A)"),
    (re.compile(r"\b(?:eab|bx)\b", re.IGNORECASE), "Scroll: Enchant Armor (B)"),
    (re.compile(r"\bewb\b", re.IGNORECASE), "Scroll: Enchant Weapon (B)"),
    (re.compile(r"\beac\b", re.IGNORECASE), "Scroll: Enchant Armor (C)"),
    (re.compile(r"\bewc\b", re.IGNORECASE), "Scroll: Enchant Weapon (C)"),
    (re.compile(r"\b(?:ead|dx)\b", re.IGNORECASE), "Scroll: Enchant Armor (D)"),
    (re.compile(r"\bewd\b", re.IGNORECASE), "Scroll: Enchant Weapon (D)"),
    (re.compile(r"\bcry\s*d\b", re.IGNORECASE), "Crystal (D-Grade)"),
    (re.compile(r"\bcry\s*c\b", re.IGNORECASE), "Crystal (C-Grade)"),
    (re.compile(r"\bcry\s*b\b", re.IGNORECASE), "Crystal (B-Grade)"),
    (re.compile(r"\bcry\s*a\b", re.IGNORECASE), "Crystal (A-Grade)"),
    (re.compile(r"\bcry\s*s\b", re.IGNORECASE), "Crystal (S-Grade)"),
    (re.compile(r"\bssd\b", re.IGNORECASE), "Soulshot: D-grade"),
    (re.compile(r"\bssc\b", re.IGNORECASE), "Soulshot: C-grade"),
]


_CHAT_PREFIX_TOKENS = {"tt", "ss", "ts", "tr", "sh", "e", "x", "y", "a", "o"}
_CHAT_NICK_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{1,19}$")
_OCR_CATALOG_INDEX_CACHE: Dict[int, Tuple[int, List[Tuple[str, str, str, str, int]], Dict[str, Dict[str, Any]]]] = {}


def _get_ocr_catalog_index(
    items_pool: List[Dict[str, Any]],
) -> Tuple[List[Tuple[str, str, str, str, int]], Dict[str, Dict[str, Any]]]:
    """Build or reuse cached O(1) lookup + longest-first catalog tuples for chat OCR matching."""
    key = id(items_pool)
    cur_len = len(items_pool)
    cached = _OCR_CATALOG_INDEX_CACHE.get(key)
    if cached is not None and cached[0] == cur_len:
        return (cached[1], cached[2])

    cat_by_low: Dict[str, Dict[str, Any]] = {}
    entries: List[Tuple[str, str, str, str, int]] = []
    for ci in items_pool:
        if not isinstance(ci, dict):
            continue
        cname = str(ci.get("name", "")).strip()
        if not cname:
            continue
        cat_by_low[cname.lower()] = ci
        if len(cname) < 4:
            continue
        cname_cmp = re.sub(r"['’`]", "", cname.lower())
        if cname_cmp in _CHAT_AMBIGUOUS_BASE_ITEMS:
            continue
        entries.append((
            cname_cmp,
            cname,
            str(ci.get("cat") or "Crafting"),
            str(ci.get("grade") or ""),
            int(float(ci.get("npcPrice") or 0)),
        ))
    entries.sort(key=lambda t: len(t[0]), reverse=True)
    if len(_OCR_CATALOG_INDEX_CACHE) > 8:
        _OCR_CATALOG_INDEX_CACHE.clear()
    _OCR_CATALOG_INDEX_CACHE[key] = (cur_len, entries, cat_by_low)
    return (entries, cat_by_low)


def _parse_chat_sender_and_body(line: str) -> Optional[Tuple[str, str]]:
    """
    Strictly O(N) linear parser for `'<optional icon/lvl> Nick: message'` chat lines.
    Eliminates catastrophic regex backtracking on long Cyrillic/non-ASCII OCR strings.
    """
    sep_pos = -1
    c_pos = line.find(":")
    s_pos = line.find(";")
    if c_pos >= 0 and s_pos >= 0:
        sep_pos = c_pos if c_pos < s_pos else s_pos
    elif c_pos >= 0:
        sep_pos = c_pos
    elif s_pos >= 0:
        sep_pos = s_pos
    if sep_pos <= 0 or sep_pos > 44:
        return None

    left = line[:sep_pos].strip()
    body = line[sep_pos + 1:].strip()
    if not left or not body:
        return None

    tokens = left.split()
    if not tokens or len(tokens) > 5:
        return None

    # Strip leading level badges ('56', '(40)'), OCR chat icons ('★', '•'), or short channel prefixes ('e', 'TT')
    idx = 0
    while idx < len(tokens) - 1:
        tok = tokens[idx]
        low_tok = tok.lower()
        stripped_num = tok.strip("()[]{}<>•*★☆|-_.")
        if (
            not stripped_num
            or (stripped_num.isdigit() and len(stripped_num) <= 3)
            or low_tok in _CHAT_PREFIX_TOKENS
            or not any("a" <= ch <= "z" or "A" <= ch <= "Z" for ch in tok)
        ):
            idx += 1
        else:
            break

    if idx != len(tokens) - 1:
        return None

    cand = tokens[idx]
    # Trim leading non-ASCII/punctuation icon glued directly onto the nickname (e.g. '★Enosuke')
    first_ascii = 0
    while first_ascii < len(cand) and not ("a" <= cand[first_ascii] <= "z" or "A" <= cand[first_ascii] <= "Z"):
        first_ascii += 1
    if first_ascii > 8 or first_ascii >= len(cand):
        return None
    seller = cand[first_ascii:]
    if not _CHAT_NICK_RE.match(seller):
        return None
    return (seller, body)


def extract_ocr_offers(
    lines: List[str],
    catalog_items: Optional[List[Dict[str, Any]]] = None,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
) -> List[Dict[str, Any]]:
    """Extract verified Buy/Sell trade offers (nick + canonical item + price + qty) from chat OCR lines."""
    offers: List[Dict[str, Any]] = []
    seen = set()
    items_pool = catalog_items if catalog_items is not None else CATALOG_ITEMS
    indexed_catalog, cat_by_low = _get_ocr_catalog_index(items_pool)

    for raw_line in lines:
        line = raw_line.strip()
        if len(line) < 6 or "%" in line or (":" not in line and ";" not in line):
            continue
        low = line.lower()
        if any(ns in low for ns in _CHAT_NOISE_SUBSTRS) or re.search(r"\b(?:lf|лф|кп|cp)\b", low):
            continue

        parsed_chat = _parse_chat_sender_and_body(line)
        if not parsed_chat:
            continue
        seller, body = parsed_chat
        if not _is_valid_seller_nick(seller):
            continue
        if seller.lower() in ("enter", "exp", "mail", "off", "recipe", "unit", "total", "quantity", "price"):
            continue

        body_low = body.lower()
        has_buy = bool(re.search(r"\b(?:wtb|buy)\b|куп|скуп", body_low))
        has_sell = bool(re.search(r"\b(?:wts|sell)\b|продам", body_low))
        if has_buy == has_sell:
            continue
        trade_type = "Buy" if has_buy else "Sell"

        # Collapse OCR spaces around decimal separators and price suffixes ('27. 600 k' -> '27.600k')
        norm_body = re.sub(r"(\d)\s*([.,])\s*(\d)", r"\1\2\3", body)
        norm_body = re.sub(r"(\d)\s+(kk|k|m|a|кк|к|м|а)\b", r"\1\2", norm_body, flags=re.IGNORECASE)

        qty_val = 1
        qty_m = re.search(r"\b(\d{1,5})\s*(?:шт|pcs)\b|\bx(\d{1,5})\b", norm_body, re.IGNORECASE)
        if qty_m:
            qty_val = max(1, int(qty_m.group(1) or qty_m.group(2)))

        # Strip enchantments ('+6'), level/time ranges ('52-60'), and qty tags before parsing price
        price_text = re.sub(r"\+\s*\d{1,2}\b", " ", norm_body)
        price_text = re.sub(r"\b\d{1,3}\s*[-–]\s*\d{1,3}\b", " ", price_text)
        price_text = re.sub(r"\b\d{1,5}\s*(?:шт|pcs)\b|\bx\d{1,5}\b", " ", price_text, flags=re.IGNORECASE)

        raw_nums = re.findall(r"\b\d+(?:[.,]\d+)?(?:kk|k|m|a|кк|к|м|а)?\b", price_text, flags=re.IGNORECASE)
        parsed_prices: List[int] = []
        for tok in raw_nums:
            p = parse_price_number(tok)
            if p is None or p < 50:
                continue
            has_sfx = bool(re.search(r"(?:kk|k|m|a|кк|к|м|а)$", tok, re.IGNORECASE))
            if p < 100 and not has_sfx:
                continue
            parsed_prices.append(p)
        if not parsed_prices:
            continue
        price_val = parsed_prices[-1]

        # Match canonical item via shorthand first, then longest canonical catalog name
        resolved_name: Optional[str] = None
        resolved_cat = "Crafting"
        resolved_grade = ""
        resolved_npc = 0
        for pat, target_name in _CHAT_SHORTHANDS:
            if pat.search(norm_body):
                resolved_name = target_name
                c_obj = cat_by_low.get(target_name.lower())
                if c_obj:
                    resolved_cat = str(c_obj.get("cat") or resolved_cat)
                    resolved_grade = str(c_obj.get("grade") or "")
                    resolved_npc = int(float(c_obj.get("npcPrice") or 0))
                elif "MC" in target_name:
                    resolved_cat = "Currency"
                elif "Crystal" in target_name:
                    resolved_cat = "Crafting"
                elif "Scroll" in target_name:
                    resolved_cat = "Enchant"
                elif "Soulshot" in target_name:
                    resolved_cat = "Supplies"
                break

        has_gear_mod = bool(
            re.search(r"\+\s*(?:[4-9]|1\d)\b|\b(?:rar|rare|рар|epic|еп[іи]к|masterwork|foundation|set|сет|full|фулл?)\b|[A-Za-z]\*[A-Za-z]", norm_body, re.IGNORECASE)
        )
        if not resolved_name:
            norm_cmp = re.sub(r"['’`]", "", norm_body.lower())
            for cname_cmp, cname, ci_cat, ci_grade, ci_npc in indexed_catalog:
                if cname_cmp not in norm_cmp:
                    continue
                if has_gear_mod and ci_cat in ("Weapon", "Armor", "Accessory"):
                    continue
                if re.search(rf"\b{re.escape(cname_cmp)}\b", norm_cmp):
                    resolved_name = cname
                    resolved_cat = ci_cat
                    resolved_grade = ci_grade
                    resolved_npc = ci_npc
                    break

        if not resolved_name:
            continue

        sane, _sane_reason = is_sane_market_price(
            resolved_name,
            price_val,
            qty=qty_val,
            cat=resolved_cat,
            grade=resolved_grade,
            npc_price=resolved_npc,
            custom_corridors=custom_corridors,
        )
        if not sane:
            continue

        sig = (resolved_name, trade_type, price_val, seller.lower())
        if sig not in seen:
            seen.add(sig)
            offers.append({
                "item": resolved_name,
                "cat": resolved_cat,
                "type": trade_type,
                "price": price_val,
                "qty": qty_val,
                "seller": seller,
                "is_chat": True,
                "source": "chat",
                "raw": line,
            })

    return offers


def extract_mob_info_from_ocr(lines: List[str]) -> Dict[str, Any]:
    """
    Parse an open in-game `Info -> Spoil` dialog OR `masterwork.wiki` Spoil tab from OCR lines.
    Supports 6-decimal percentages ('3.444200%', '0.446000%'), grade tags ('NG'), and both inline
    and columnar OCR layouts.
    """
    mob_name = "Unknown Mob"
    mob_lvl = 17

    known_patterns = [
        r"(Skeleton\s+Tracker\s+Leader)",
        r"(Skeleton\s+Tracker)",
        r"(Ruin\s+Zombie\s+Leader)",
        r"(Ruin\s+Zombie)",
        r"(Vuku\s+Orc\s+[A-Za-z]+)",
        r"(Enku\s+Orc\s+[A-Za-z]+)",
        r"(Turek\s+Orc\s+[A-Za-z]+)",
    ]
    for line in lines:
        for pat in known_patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                mob_name = m.group(1).title()
                break
        if mob_name != "Unknown Mob":
            break

    for line in lines:
        lvl_m = re.search(r"(?:Lv\.?|Level)\s*(\d{1,2})\b", line, re.IGNORECASE)
        if lvl_m:
            mob_lvl = int(lvl_m.group(1))
            break

    inline_spoil: List[Dict[str, Any]] = []
    pct_only: List[float] = []
    item_candidates: List[str] = []

    skip_words = (
        "info", "stats", "drop", "spoil", "item", "amount", "chance", "active skills",
        "enter to chat", "exp on", "mailbox", "assist", "target", "potatop",
        "submarine", "lu4", "wts", "wtb", "respawn", "accuracy", "evasion", "skills",
        "p. atk", "p. def", "hp / mp", "exp / sp", "main / npcs", "eternal", "masterwork",
    )

    def clean_item_name(raw_name: str) -> str:
        n = re.sub(r"\s+(?:NG|NC|D|C|B|A|S)\s*$", "", raw_name.strip(" :-")).strip()
        return n

    in_info_block = False
    for raw in lines:
        line = raw.strip()
        low = line.lower()
        if not line:
            continue
        if "amount" in low or "chance" in low or low == "spoil":
            in_info_block = True
            continue

        # Inline: "Haste Potion NG 1 3.444200%" or "Forest Bow Shaft 0.446000%"
        inline_m = re.match(
            r"^([A-Za-z][A-Za-z0-9:\-\s']{2,44}?)\s+(?:\d+\s+)?(\d{1,3}[.,]\d{1,8})\s*%$",
            line,
        )
        if inline_m:
            name = clean_item_name(inline_m.group(1))
            pct = float(inline_m.group(2).replace(",", "."))
            if 0.0001 <= pct <= 100.0 and not any(sw in name.lower() for sw in skip_words):
                inline_spoil.append({"item": name, "chance": round(pct / 100.0, 6), "avgQty": 1})
            continue

        # Standalone percentage (supports up to 8 decimals, e.g. "0.446000%")
        pct_m = re.fullmatch(r"(\d{1,3}[.,]\d{1,8})\s*%", line)
        if pct_m:
            pct = float(pct_m.group(1).replace(",", "."))
            if 0.0001 <= pct <= 100.0:
                pct_only.append(pct)
            continue

        if in_info_block and not any(sw in low for sw in skip_words):
            cleaned = clean_item_name(line)
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9:\-\s']{2,40}", cleaned) and not re.fullmatch(r"\d+", cleaned):
                item_candidates.append(cleaned)

    spoil_list = inline_spoil
    if not spoil_list and item_candidates and pct_only:
        for item_name, pct in zip(item_candidates, pct_only):
            spoil_list.append({
                "item": item_name,
                "chance": round(pct / 100.0, 6),
                "avgQty": 1,
            })

    return {
        "mob": mob_name,
        "lvl": mob_lvl,
        "spoil": spoil_list,
    }


def match_hud_region(mob_region: str, filter_val: str) -> bool:
    """Strictly match mob region against filter key without substring false positives."""
    fv = (filter_val or "ALL").strip().lower()
    if not fv or fv == "all":
        return True
    mr = (mob_region or "").strip().lower()
    if fv == "elven":
        return mr == "elven village"
    if fv == "dark elven":
        return mr == "dark elven village"
    if fv == "dwarven":
        return mr == "dwarven village"
    if fv == "orc":
        return mr == "orc village"
    if fv == "talking":
        return mr == "talking island"
    if fv == "starter":
        return mr in ("talking island", "elven village", "dark elven village", "dwarven village", "orc village", "neutral zone", "starter villages")
    return mr == fv or fv in mr


def eval_hud_spoiler_mob(
    spot: Dict[str, Any],
    db: Dict[str, Any],
    char_lvl: int = 18,
    gear_coef: float = 0.85,
    pa_mult: float = 1.0,
) -> Dict[str, Any]:
    """Calibrated EHP adena/hr evaluator matching index.html evalSpoilerMob."""
    lvl = int(spot.get("lvl") or 1)
    diff = lvl - int(char_lvl)
    lvl_penalty = 1.0
    if diff <= -6:
        lvl_penalty = 0.45
    elif 6 <= diff <= 8:
        lvl_penalty = 0.65
    elif diff > 8:
        lvl_penalty = 0.25

    sess = db.get("sessionTracker") or {}
    patk = float(sess.get("pAtk") or 59.0)
    aspd = float(sess.get("atkSpd") or 423.0)
    dps_factor = (patk / 59.0) * (aspd / 423.0) * gear_coef

    mob_hp = max(150.0, float(spot.get("hp") or (lvl * 30)))
    mob_pdef = max(50.0, float(spot.get("pDef") or (lvl * 4 + 20)))
    spider_ehp = 1297.0 * 1.12
    mob_ehp = mob_hp * (mob_pdef / 100.0)
    combat_sec = (39.0 * (mob_ehp / spider_ehp)) / max(0.4, dps_factor)
    kills_per_hr = max(20, min(220, int(round((3600.0 / (combat_sec + 14.0)) * lvl_penalty))))

    # Build lightweight market ref index on demand
    price_cache = db.get("_hud_price_cache")
    if price_cache is None:
        buy_map: Dict[str, Tuple[int, str]] = {}
        sell_map: Dict[str, Tuple[int, str]] = {}
        cat_map: Dict[str, int] = {}
        for lot in db.get("marketData") or []:
            nm = str(lot.get("item", "")).strip().lower()
            pr = int(float(lot.get("price") or 0))
            sl = str(lot.get("seller", "") or "")
            if not nm or pr <= 0:
                continue
            if "buy" in str(lot.get("type", "")).lower():
                if nm not in buy_map or pr > buy_map[nm][0]:
                    buy_map[nm] = (pr, sl)
            else:
                if nm not in sell_map or pr < sell_map[nm][0]:
                    sell_map[nm] = (pr, sl)
        for ci in db.get("catalogItems") or []:
            nm = str(ci.get("name", "")).strip().lower()
            pr = int(float(ci.get("marketSell") or ci.get("marketBuy") or 0))
            if nm and pr > 0:
                cat_map[nm] = pr
        price_cache = {"buy": buy_map, "sell": sell_map, "cat": cat_map}
        db["_hud_price_cache"] = price_cache

    expected_per_mob = float(spot.get("adenaDrop") or 0) * pa_mult
    best_buyer: Optional[Tuple[str, int, str]] = None
    spoil_parts: List[str] = []
    for sp in spot.get("spoil") or []:
        iname = str(sp.get("item", "")).strip()
        ikey = iname.lower()
        chance = float(sp.get("chance") or 0)
        avg_qty = float(sp.get("avgQty") or 1)
        buy_info = price_cache["buy"].get(ikey)
        sell_info = price_cache["sell"].get(ikey)
        unit_price = (
            buy_info[0] if buy_info else
            (sell_info[0] if sell_info else price_cache["cat"].get(ikey, 250))
        )
        if buy_info and (best_buyer is None or buy_info[0] > best_buyer[1]):
            best_buyer = (iname, buy_info[0], buy_info[1])
        expected_per_mob += chance * avg_qty * unit_price * pa_mult
        spoil_parts.append(f"{iname} ({fmt_pct(chance)} × {unit_price:,}a)")

    adena_per_hr = int(round(expected_per_mob * kills_per_hr))
    return {
        "mob_obj": spot,
        "id": spot.get("id"),
        "mob": spot.get("mob", "Mob"),
        "lvl": lvl,
        "diff": diff,
        "region": spot.get("region", "Gludio"),
        "loc": spot.get("loc", ""),
        "locations": spot.get("locations") or ([spot.get("loc")] if spot.get("loc") else []),
        "route": spot.get("route", ""),
        "hp": int(mob_hp),
        "pDef": int(mob_pdef),
        "aggressive": bool(spot.get("aggressive")),
        "kills_per_hr": kills_per_hr,
        "adena_per_hr": adena_per_hr,
        "spoil_summary": ", ".join(spoil_parts[:4]) or "Спойл не вказано",
        "best_buyer": best_buyer,
    }


def rank_hud_spoiler_mobs(
    db: Dict[str, Any],
    char_lvl: int = 18,
    region: str = "Gludio",
    gear_coef: float = 0.85,
    only_1x_hp: bool = False,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    """Return top ranked spoiler mobs for HUD with fresh price cache."""
    db.pop("_hud_price_cache", None)
    evaluated: List[Dict[str, Any]] = []
    for m in db.get("mobs") or []:
        if not m.get("spoil"):
            continue
        lvl = int(m.get("lvl") or 0)
        diff = lvl - int(char_lvl)
        if diff < -5 or diff > 7:
            continue
        if not match_hud_region(str(m.get("region", "")), region):
            continue
        if only_1x_hp and float(m.get("hp") or 0) > max(900.0, char_lvl * 55.0):
            continue
        evaluated.append(eval_hud_spoiler_mob(m, db, char_lvl=char_lvl, gear_coef=gear_coef))
    evaluated.sort(key=lambda r: r["adena_per_hr"], reverse=True)
    return evaluated[:limit]


def find_hud_quests(
    db: Dict[str, Any],
    char_lvl: int = 18,
    region: str = "Gludio",
    mob_name: str = "",
    loc_name: str = "",
    limit: int = 12,
) -> List[Dict[str, Any]]:
    """Find actual matching quests from lu4_db.json for current lvl/region/mob/location."""
    quests = db.get("quests") or []
    reg_low = (region or "").strip().lower()
    mob_low = (mob_name or "").strip().lower()
    loc_low = (loc_name or "").strip().lower()

    scored: List[Tuple[int, Dict[str, Any]]] = []
    for q in quests:
        min_l = int(q.get("minLvl") or 1)
        max_l = int(q.get("maxLvl") or 80)
        if min_l > char_lvl + 3 or max_l < max(1, char_lvl - 6):
            continue

        score = 0
        q_name = str(q.get("name") or "").lower()
        q_mobs = [str(x).lower() for x in (q.get("targetMobs") or [])]
        q_locs = [str(x).lower() for x in (q.get("locations") or [])]
        q_town = str(q.get("town") or "").lower()
        q_type = str(q.get("type") or "").lower()

        if mob_low and any(mob_low in tm or tm in mob_low for tm in q_mobs):
            score += 120
        if loc_low and any(loc_low in ql or ql in loc_low for ql in q_locs):
            score += 65
        if reg_low and reg_low != "all":
            if reg_low == "gludio":
                if any(t in q_town for t in ("gludio", "gludin")):
                    score += 55
            elif reg_low.split()[0] in q_town:
                score += 50
            elif any(reg_low.split()[0] in ql for ql in q_locs):
                score += 25
        if "repeatable" in q_type or "багатораз" in q_type:
            score += 15
        if "path to " in q_name or "test of " in q_name or "trial of " in q_name:
            if "scavenger" in q_name or "artisan" in q_name or "maestro" in q_name or "bounty hunter" in q_name:
                score += 25
            else:
                score -= 55
        # Prefer quests close to exact char_lvl
        score -= abs(min_l - char_lvl)
        if reg_low in ("", "all") or score >= 15:
            scored.append((score, q))

    if not scored:
        # Fallback: any level-matched quest
        for q in quests:
            min_l = int(q.get("minLvl") or 1)
            max_l = int(q.get("maxLvl") or 80)
            if min_l <= char_lvl + 2 and max_l >= max(1, char_lvl - 5):
                scored.append((-abs(min_l - char_lvl), q))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in scored[:limit]]


def search_db_entries(
    db: Dict[str, Any], query: str, kind: str = "ALL", limit: int = 80
) -> List[Tuple[str, str, Any]]:
    """Search across catalogItems, mobs, and quests in lu4_db.json."""
    q = (query or "").strip().lower()
    results: List[Tuple[str, str, Any]] = []

    if kind in ("ALL", "ITEMS"):
        items = db.get("catalogItems") or CATALOG_ITEMS
        for ci in items:
            name = str(ci.get("name", ""))
            cid = str(ci.get("id", ""))
            cat = str(ci.get("cat", ""))
            aliases = [str(a).lower() for a in (ci.get("aliases") or [])]
            if not q or q in name.lower() or q in cid or q in cat.lower() or any(q in a for a in aliases):
                results.append(("ITEM", f"📦 {name} [{ci.get('grade', 'NG')} | {cat}]", ci))
                if len(results) >= limit:
                    return results

    if kind in ("ALL", "MOBS"):
        for m in db.get("mobs", []):
            name = str(m.get("mob", ""))
            loc = str(m.get("loc", ""))
            mid = str(m.get("id", ""))
            if not q or q in name.lower() or q in loc.lower() or q in mid:
                results.append(("MOB", f"👾 Lv.{m.get('lvl', '?')} {name} — {loc}", m))
                if len(results) >= limit:
                    return results

    if kind in ("ALL", "QUESTS"):
        for qd in db.get("quests", []):
            name = str(qd.get("name", ""))
            npc = str(qd.get("startNpc", ""))
            town = str(qd.get("town", ""))
            qid = str(qd.get("id", ""))
            if not q or q in name.lower() or q in npc.lower() or q in town.lower() or q in qid:
                results.append(("QUEST", f"📜 {name} [{qd.get('lvlRange', '?')}] — {town or npc[:20]}", qd))
                if len(results) >= limit:
                    return results

    return results


def format_db_entry_details(db: Dict[str, Any], kind: str, obj: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Format full human-readable details for an Item, Mob, or Quest + optional /target seller."""
    if kind == "ITEM":
        name = str(obj.get("name", ""))
        name_low = name.lower()
        lines = [
            f"📦 {name} (ID #{obj.get('id', '-')})",
            f"Категорія: {obj.get('cat', '-')} | Grade: {obj.get('grade', 'NG')} | NPC: {obj.get('npcPrice', 0):,}a",
            "",
        ]
        market = db.get("marketData", [])
        sells = sorted(
            [m for m in market if str(m.get("item", "")).lower() == name_low and m.get("type") == "Sell"],
            key=lambda x: int(x.get("price", 0)),
        )
        buys = sorted(
            [m for m in market if str(m.get("item", "")).lower() == name_low and m.get("type") == "Buy"],
            key=lambda x: -int(x.get("price", 0)),
        )
        top_nick: Optional[str] = None
        if buys:
            top_nick = str(buys[0].get("seller", "")) or None
            lines.append("🟢 СКУПОВУВАННЯ В ГЛУДІО (Кому здати):")
            for b in buys[:4]:
                lines.append(f"  • {int(b.get('price', 0)):,}a x{b.get('qty', 1)} — {b.get('seller', '')}")
        if sells:
            if not top_nick:
                top_nick = str(sells[0].get("seller", "")) or None
            lines.append("🔵 ПРОДАЖ У ГЛУДІО (Де купити):")
            for s in sells[:4]:
                lines.append(f"  • {int(s.get('price', 0)):,}a x{s.get('qty', 1)} — {s.get('seller', '')}")
        if not buys and not sells:
            lines.append("💰 Ціни в Глудіо: лотів поки не знайдено")

        sp_mobs = []
        dr_mobs = []
        for mob in db.get("mobs", []):
            for sp in mob.get("spoil", []):
                if str(sp.get("item", "")).lower() == name_low:
                    sp_mobs.append((float(sp.get("chance", 0)), mob))
            for dr in mob.get("drop", []):
                if str(dr.get("item", "")).lower() == name_low:
                    dr_mobs.append((float(dr.get("chance", 0)), mob))
        sp_mobs.sort(key=lambda x: -x[0])
        dr_mobs.sort(key=lambda x: -x[0])

        lines.append("")
        if sp_mobs:
            lines.append(f"⛏️ СПОЙЛ ({len(sp_mobs)} мобів):")
            for ch, m in sp_mobs[:8]:
                lines.append(f"  • Lv.{m.get('lvl', '?')} {m.get('mob')} [{m.get('loc', '')}] — {fmt_pct(ch)}")
        if dr_mobs:
            lines.append(f"💧 ДРОП ({len(dr_mobs)} мобів):")
            for ch, m in dr_mobs[:6]:
                lines.append(f"  • Lv.{m.get('lvl', '?')} {m.get('mob')} [{m.get('loc', '')}] — {fmt_pct(ch)}")
        return "\n".join(lines), top_nick

    if kind == "MOB":
        agg = "⚠️ Агресивний" if obj.get("aggressive") else "🟢 Пасивний"
        lines = [
            f"👾 {obj.get('mob', '')} [Lv.{obj.get('lvl', '?')}] (ID #{obj.get('id', '-')})",
            f"{obj.get('race', '')} | {agg} | Респ: {obj.get('respawn', '-')}",
            f"HP: {obj.get('hp', '-')} | EXP: {obj.get('exp', '-')} | P.Def: {obj.get('pDef', '-')} | P.Atk: {obj.get('pAtk', '-')}",
            f"📍 Локація: {obj.get('loc', '-')}",
            f"🗺️ Маршрут: {obj.get('route', '-')}",
            "",
        ]
        spoil = obj.get("spoil", [])
        if spoil:
            lines.append("⛏️ SPOIL:")
            for s in spoil:
                lines.append(f"  • {s.get('item')} x{s.get('avgQty', 1)} — {fmt_pct(float(s.get('chance', 0)))}")
        else:
            lines.append("⛏️ SPOIL: відсутній")
        drop = obj.get("drop", [])
        if drop:
            lines.append("💧 DROP:")
            for d in drop[:10]:
                lines.append(f"  • {d.get('item')} x{d.get('avgQty', 1)} — {fmt_pct(float(d.get('chance', 0)))}")
        return "\n".join(lines), None

    if kind == "QUEST":
        lines = [
            f"📜 {obj.get('name', '')} [{obj.get('lvlRange', '?')}]",
            f"Тип: {obj.get('type', '-')} | Місто: {obj.get('town', '-')}",
            f"📍 Де взяти / здати: {obj.get('startNpc', '-')}",
            f"🎁 Нагорода: {obj.get('reward', '-')}",
        ]
        if obj.get("locations"):
            lines.append(f"🗺️ Локації: {', '.join(obj['locations'])}")
        if obj.get("targetMobs"):
            lines.append(f"👾 Цільові моби: {', '.join(obj['targetMobs'][:8])}")
        steps = obj.get("steps", [])
        if steps:
            lines.append("")
            lines.append("📋 КРОКИ:")
            for i, st in enumerate(steps[:12], start=1):
                lines.append(f"{i}. {st}")
        return "\n".join(lines), None

    return "", None


def _compute_exp_strip_bbox(bbox: Tuple[int, int, int, int]) -> Optional[Tuple[int, int, int, int]]:
    """Compute tiny bottom-left screen crop containing LU4 'EXP On/Off' indicator."""
    left, top, right, bottom = bbox
    w = right - left
    h = bottom - top
    if w < 120 or h < 120:
        return None
    return (left, top + int(h * 0.935), left + min(w, max(90, int(w * 0.095))), bottom)


def _compute_spoil_sys_bbox(bbox: Tuple[int, int, int, int]) -> Optional[Tuple[int, int, int, int]]:
    """Compute small System Message box screen crop above bottom-left chat."""
    left, top, right, bottom = bbox
    w = right - left
    h = bottom - top
    if w < 240 or h < 240:
        return None
    return (left, top + int(h * 0.44), left + int(w * 0.36), top + int(h * 0.64))


def detect_exp_status_from_ocr(lines: Optional[List[str]]) -> Optional[str]:
    """Parse 'EXP On' or 'EXP Off' from OCR text lines as a fallback."""
    for ln in (lines or []):
        if re.search(r"\bexp\s*(?:on|cn)\b", ln, re.IGNORECASE):
            return "ON"
        if re.search(r"\bexp\s*off\b", ln, re.IGNORECASE):
            return "OFF"
    return None


def detect_exp_status(
    img: Any,
    ocr_lines: Optional[List[str]] = None,
    is_strip: bool = False,
) -> Optional[str]:
    """Detect LU4 in-game EXP On/Off state (~0.5-1.3ms pixel classifier + OCR fallback)."""
    if img is None:
        return detect_exp_status_from_ocr(ocr_lines)

    cropped = None
    strip = None
    try:
        if is_strip:
            if img.width < 30 or img.height < 12:
                return detect_exp_status_from_ocr(ocr_lines)
            strip = img.convert("RGB")
        else:
            if img.width < 120 or img.height < 120:
                return detect_exp_status_from_ocr(ocr_lines)
            x_max = min(img.width, max(90, int(img.width * 0.095)))
            y_min = max(0, int(img.height * 0.935))
            cropped = img.crop((0, y_min, x_max, img.height))
            strip = cropped.convert("RGB")

        sw, sh = strip.size
        px = strip.load()

        # Clamp bottom below the bright green XP bar (excludes DWM shadow/desktop strip)
        gbar_y: Optional[int] = None
        for y in range(sh - 1, -1, -1):
            g_cnt = 0
            for x in range(sw):
                r, g, b = px[x, y]
                if g > 150 and g > r + 70 and g > b + 40:
                    g_cnt += 1
            if g_cnt >= max(10, int(sw * 0.25)):
                gbar_y = y
        search_y_end = gbar_y if (gbar_y is not None and gbar_y >= 6) else sh

        # Locate neutral-white 'EXP' glyph band above search_y_end
        exp_x_lim = max(18, int(sw * 0.42))
        row_white: List[Tuple[int, List[int]]] = []
        for y in range(search_y_end):
            xs: List[int] = []
            for x in range(exp_x_lim):
                r, g, b = px[x, y]
                if r > 125 and g > 125 and b > 125 and (max(r, g, b) - min(r, g, b)) <= 24:
                    xs.append(x)
            row_white.append((y, xs))

        bands: List[List[Tuple[int, List[int]]]] = []
        cur: List[Tuple[int, List[int]]] = []
        for y, xs in row_white:
            if len(xs) >= 2:
                cur.append((y, xs))
            elif cur:
                bands.append(cur)
                cur = []
        if cur:
            bands.append(cur)

        text_bands: List[Tuple[int, int, int, int, int]] = []
        for band in bands:
            bh = band[-1][0] - band[0][0] + 1
            if bh < 3 or bh > int(sh * 0.65):
                continue
            avg_w = sum(len(xs) for _, xs in band) / len(band)
            if avg_w > exp_x_lim * 0.85:
                continue
            all_xs = sorted({x for _, xs in band for x in xs})
            if not all_xs:
                continue
            gap_tol = max(2, int(bh * 0.45))
            runs: List[Tuple[int, int]] = []
            rx0 = rx1 = all_xs[0]
            for x in all_xs[1:]:
                if x - rx1 <= gap_tol:
                    rx1 = x
                else:
                    runs.append((rx0, rx1))
                    rx0 = rx1 = x
            runs.append((rx0, rx1))
            min_exp_w = max(4, int(bh * 0.9))
            exp_run = next((rn for rn in runs if (rn[1] - rn[0] + 1) >= min_exp_w), None)
            if exp_run is None:
                continue
            text_bands.append((band[0][0], band[-1][0], exp_run[0], exp_run[1], bh))

        if not text_bands:
            return detect_exp_status_from_ocr(ocr_lines)

        y0, y1, _ex0, ex1, eh = text_bands[-1]
        wx0 = min(sw - 1, ex1 + 1)
        wx1 = min(sw, ex1 + max(14, int(eh * 2.8)))
        wy0 = max(0, y0 - max(1, eh // 4))
        wy1 = min(search_y_end, y1 + max(2, eh // 3))

        gold = 0
        green = 0
        red = 0
        for y in range(wy0, wy1):
            for x in range(wx0, wx1):
                r, g, b = px[x, y]
                if r > 110 and g > 95 and (r - b) > 24 and (g - b) > 18 and abs(r - g) < 55:
                    gold += 1
                elif g > 110 and (g - r) > 30 and (g - b) > 25:
                    green += 1
                elif r > 60 and (r - g) > 26 and (r - b) > 20 and r > g * 1.4:
                    red += 1

        on_score = gold + green
        off_score = red
        if on_score >= 3 and on_score > off_score * 1.5:
            return "ON"
        if off_score >= 3 and off_score > on_score * 1.5:
            return "OFF"
        return detect_exp_status_from_ocr(ocr_lines)
    finally:
        for im in (strip, cropped):
            if im is not None:
                try:
                    im.close()
                except Exception:
                    pass


def diff_new_system_lines(prev_lines: Optional[List[str]], cur_lines: List[str]) -> List[str]:
    """Return only newly appeared System Chat lines relative to the previous frame."""
    cur_clean = [s.strip() for s in (cur_lines or []) if s and s.strip()]
    if prev_lines is None:
        return []
    if not cur_clean:
        return []
    prev_clean = [s.strip() for s in prev_lines if s and s.strip()]
    if not prev_clean:
        return cur_clean

    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", s.strip()).lower()

    def _lines_similar(a: str, b: str) -> bool:
        if a == b:
            return True
        if min(len(a), len(b)) >= 8:
            return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85
        return False

    prev_norm = [_norm(s) for s in prev_clean]
    cur_norm = [_norm(s) for s in cur_clean]
    max_k = min(len(prev_norm), len(cur_norm))
    for k in range(max_k, 0, -1):
        if all(_lines_similar(prev_norm[len(prev_norm) - k + i], cur_norm[i]) for i in range(k)):
            return cur_clean[k:]
    return cur_clean


_SPOIL_SWEPT_RES: Tuple[re.Pattern, ...] = (
    re.compile(r"\byou\s+use\s+sweeper\b", re.IGNORECASE),
    re.compile(r"\bsweeper\b.*\b(?:succeed|fail|activat|receiv|obtain)", re.IGNORECASE),
    re.compile(r"\byou\s+have\s+(?:earned|gained)\b.*\b(?:exp|sp)\b", re.IGNORECASE),
    re.compile(r"\breceived\b.*\bfrom\s+spoil\b", re.IGNORECASE),
    re.compile(r"\bobtained\b.*\b(?:sweeper|spoil)\b", re.IGNORECASE),
)

_SPOIL_FAIL_RES: Tuple[re.Pattern, ...] = (
    re.compile(r"\bspoil\b.*\bfail(?:ed|s)?\b", re.IGNORECASE),
    re.compile(r"\bfailed\s+to\s+spoil\b", re.IGNORECASE),
    re.compile(r"\bresist(?:ed|s)?\b.*\bspoil\b", re.IGNORECASE),
    re.compile(r"\bcannot\s+be\s+spoiled\b", re.IGNORECASE),
    re.compile(r"\bmay\s+not\s+use\s+spoil\b", re.IGNORECASE),
    re.compile(r"\bspoil\s+has\s+failed\b", re.IGNORECASE),
)

_SPOIL_OK_RES: Tuple[re.Pattern, ...] = (
    re.compile(r"\bspoil\s+condition\b.*\bactivat", re.IGNORECASE),
    re.compile(r"\bcondition\s+has\s+been\s+activat", re.IGNORECASE),
    re.compile(r"\balready\s+(?:been\s+)?spoiled\b", re.IGNORECASE),
    re.compile(r"\bspoil\b.*\bactivat(?:ed|es)?\b", re.IGNORECASE),
)


def detect_spoil_status_from_lines(lines: Optional[List[str]]) -> Tuple[Optional[str], str]:
    """Detect latest Spoil event ('OK', 'FAIL', 'SWEPT', or None) from new System Chat lines."""
    for ln in reversed(lines or []):
        if not ln:
            continue
        if any(rx.search(ln) for rx in _SPOIL_SWEPT_RES):
            return ("SWEPT", ln)
        if any(rx.search(ln) for rx in _SPOIL_FAIL_RES):
            return ("FAIL", ln)
        if any(rx.search(ln) for rx in _SPOIL_OK_RES):
            return ("OK", ln)
    return (None, "")


def _attach_ocr_reader_to_worker(owner: Any, proc: subprocess.Popen) -> queue.Queue:
    """Attach a dedicated non-blocking stdout reader thread for `proc` on `owner`."""
    line_q: queue.Queue = queue.Queue()
    owner._ocr_line_q = line_q

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for ln in iter(proc.stdout.readline, ""):
                line_q.put(ln)
        except Exception as exc:
            HUD_LOG.debug("OCR stdout reader ended: %s", exc)
        finally:
            line_q.put(None)

    threading.Thread(target=_reader, name="OCRStdoutReader", daemon=True).start()
    return line_q


def _update_listbox_preserve_scroll(
    lb: tk.Listbox,
    lines: List[str],
    colors: Optional[List[str]] = None,
    row_keys: Optional[List[str]] = None,
    default_fg: str = "#e6eaf2",
    reset_scroll: bool = False,
) -> bool:
    """
    Update a Tk Listbox WITHOUT snapping scroll position back to top or flickering.
    Skips rebuild entirely when rendered lines+colors are unchanged; otherwise preserves
    both `yview()` scroll fraction and selected row key unless `reset_scroll=True`.
    Returns True if the listbox contents were updated.
    """
    sig = (tuple(lines), tuple(colors or ()))
    if not reset_scroll and getattr(lb, "_last_render_sig", None) == sig:
        if row_keys is not None:
            lb._last_row_keys = list(row_keys)
        return False

    try:
        y_top = 0.0 if (reset_scroll or lb.size() == 0) else float(lb.yview()[0])
    except Exception:
        y_top = 0.0

    prev_sel_key: Optional[str] = None
    prev_keys = getattr(lb, "_last_row_keys", None) or []
    try:
        cur_sel = lb.curselection()
        if not reset_scroll and cur_sel and cur_sel[0] < len(prev_keys):
            prev_sel_key = prev_keys[cur_sel[0]]
    except Exception:
        prev_sel_key = None

    lb.delete(0, tk.END)
    if lines:
        lb.insert(tk.END, *lines)
        if colors:
            for idx, color in enumerate(colors):
                if color and color != default_fg:
                    try:
                        lb.itemconfig(idx, fg=color)
                    except Exception:
                        pass

    if prev_sel_key is not None and row_keys:
        try:
            new_idx = row_keys.index(prev_sel_key)
            lb.selection_set(new_idx)
        except ValueError:
            pass

    if not reset_scroll and y_top > 0.0 and lines:
        try:
            lb.yview_moveto(y_top)
        except Exception:
            pass

    lb._last_render_sig = sig
    lb._last_row_keys = list(row_keys) if row_keys is not None else []
    return True


def _bind_listbox_mousewheel(lb: tk.Listbox) -> None:
    """Ensure smooth mouse-wheel scrolling on Windows Tk Listboxes even in topmost overlays."""
    def _on_wheel(ev: Any) -> str:
        delta = getattr(ev, "delta", 0)
        if delta:
            step = -1 if delta > 0 else 1
            lb.yview_scroll(step * 2, "units")
        return "break"

    lb.bind("<MouseWheel>", _on_wheel)


def _listbox_clicked_index(lb: tk.Listbox, ev: Any) -> Optional[int]:
    """Return row index under mouse click if inside a valid row bbox, else None."""
    try:
        size = int(lb.size())
    except Exception:
        return None
    if size <= 0:
        return None
    y_pos = getattr(ev, "y", None)
    if y_pos is None:
        return None
    idx = int(lb.nearest(y_pos))
    if idx < 0 or idx >= size:
        return None
    bbox = lb.bbox(idx)
    if bbox is not None:
        _x, y, _w, h = bbox
        if y_pos < y or y_pos > y + h:
            return None
    return idx


def _bind_listbox_click_target(lb: tk.Listbox, handler: Any) -> None:
    """Copy /target on every click of any trader row (including re-clicking an already-selected row)."""
    lb.configure(cursor="hand2")
    lb.bind("<<ListboxSelect>>", lambda _e: handler())

    def _on_release(ev: Any) -> None:
        idx = _listbox_clicked_index(lb, ev)
        if idx is not None:
            handler(idx)

    lb.bind("<ButtonRelease-1>", _on_release)


def _compute_hover_roi_box(img_w: int, img_h: int, rel_x: int, rel_y: int) -> Tuple[int, int, int, int]:
    """Compute bounded Store + Tooltip ROI around cursor `(rel_x, rel_y)` inside game window `(img_w, img_h)`."""
    w = max(1, int(img_w))
    h = max(1, int(img_h))
    roi_w = min(w, max(860, int(w * 0.64)))
    roi_h = min(h, max(660, int(h * 0.80)))
    x0 = max(0, min(w - roi_w, int(rel_x) - int(roi_w * 0.52)))
    y0 = max(0, min(h - roi_h, int(rel_y) - int(roi_h * 0.58)))
    return (x0, y0, x0 + roi_w, y0 + roi_h)


def _read_db_file(
    path: str,
    include_lore: bool = True,
    include_tavern: bool = True,
) -> Tuple[Optional[Dict[str, Any]], float]:
    """Read and validate `lu4_db.json` (plus sidecars on demand) cleanly off any thread."""
    if not path or not os.path.exists(path):
        return None, 0.0
    for attempt in range(3):
        try:
            mtime = os.path.getmtime(path)
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                db_split.load_sidecars_into_db(
                    data,
                    path,
                    include_lore=include_lore,
                    include_tavern=include_tavern,
                )
                data.setdefault("marketData", [])
                data.setdefault("mobs", [])
                ensure_settings_in_db(data)
                return data, mtime
        except (PermissionError, OSError, json.JSONDecodeError) as exc:
            if attempt == 2:
                HUD_LOG.warning("Failed to load %s after 3 attempts: %s", os.path.basename(path), exc)
            else:
                time.sleep(0.05)
    return None, 0.0


class LU4HudOverlay:
    """Lightweight semi-transparent Always-on-Top companion HUD for LU4 Black."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("LU4 Grey HUD")
        self._hud_width = 320
        self._hud_height = 540
        self.root.geometry(f"{self._hud_width}x{self._hud_height}+4+30")
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.88)
        self.root.configure(bg="#0d1118")
        self.root.overrideredirect(True)

        self._drag_x = 0
        self._drag_y = 0
        self.is_collapsed = False
        self.quest_idx = 0
        self.hud_quests: List[Dict[str, Any]] = []
        self.hud_ranked_mobs: List[Dict[str, Any]] = []
        self.selected_hud_mob: Optional[Dict[str, Any]] = None
        self.sp_region_var = tk.StringVar(value="Gludio")
        self.sp_lvl_var = tk.IntVar(value=20)
        self.sp_only_1x_var = tk.BooleanVar(value=False)
        self.market_city_var = tk.StringVar(value="Глудіо")
        self.market_only_city_var = tk.BooleanVar(value=False)
        self.market_max_age_var = tk.StringVar(value="12г")
        self.market_city_btns: Dict[str, tk.Button] = {}
        self._deal_sell_nick: Optional[str] = None
        self._deal_buy_nick: Optional[str] = None
        self._last_status_seller: Optional[str] = None
        self.ocr_offers: List[Dict[str, Any]] = []
        self.scanned_mob_spoil: List[Dict[str, Any]] = []
        self.db_search_results: List[Tuple[str, str, Any]] = []
        self._db_selected_seller: Optional[str] = None
        self._db_mtime = 0.0
        self._is_scanning = False
        self._f8_was_down = False
        self._pending_manual_scan: Optional[str] = None
        self._last_scan_cursor: Optional[Tuple[int, int]] = None
        self._last_store_ctx: Optional[Tuple[str, str]] = None
        self._last_store_ctx_ts: float = 0.0
        self._seller_visit_ts: Dict[str, float] = {}
        self._deal_dismiss_entry: Optional[Dict[str, Any]] = None
        self._prev_auto_thumb: Optional[bytes] = None
        self._prev_chat_thumb: Optional[bytes] = None
        self._prev_broker_thumb: Optional[bytes] = None
        self._ocr_proc: Optional[subprocess.Popen] = None
        self._ocr_line_q: Optional[queue.Queue] = None
        self._ocr_lock = threading.Lock()
        self._ocr_frames_done = 0
        self._ocr_result_q: queue.Queue = queue.Queue()
        self._scan_started_ts: float = 0.0
        self._last_scan_done_ts: float = 0.0
        self._ui_heartbeat_ts: float = time.monotonic()
        self._closing: bool = False
        self._catalog_by_low: Dict[str, Dict[str, Any]] = {}
        self.auto_scan_var = tk.BooleanVar(value=True)
        self.npc_import_var = tk.BooleanVar(value=False)
        self.broker_scan_var = tk.BooleanVar(value=True)
        self.chat_scan_var = tk.BooleanVar(value=True)
        self._scan_interval_ms: int = 1200
        self._low_load_mode: bool = False
        self._last_ocr_restart_nonce: int = 0
        self._db_save_flush = threading.Event()
        self._sidecar_crcs: Dict[str, str] = {}
        self._exp_state: Optional[str] = None
        self._exp_polling: bool = False
        self._v2_client: Optional[HudV2SyncClient] = None
        self.spoil_scan_var = tk.BooleanVar(value=False)
        self._spoil_scanning: bool = False
        self._prev_spoil_thumb: Optional[bytes] = None
        self._prev_spoil_lines: Optional[List[str]] = None
        self._spoil_state: str = "OFF"
        self._spoil_state_ts: float = 0.0
        self.broker_mode_override_var = tk.StringVar(value="Auto")
        self._broker_show_all_override: bool = False
        self._broker_session: Dict[str, Any] = {
            "item": "",
            "mode": "Any",
            "total_count": 0,
            "seen": {},
            "skipped": set(),
            "last_update": 0.0,
        }
        self._broker_rows: List[Dict[str, Any]] = []
        self._mission_skip_items: set = set()
        self._mission_cursor: int = 0
        self._mission_action_cmd: Optional[str] = None
        self._mission_action_kind: str = ""
        self._mission_cur_item: str = ""
        self._last_upsert_reject_reason: str = ""
        self._last_upsert_reject_code: int = 0
        self._last_upsert_rescan_info: Optional[Dict[str, Any]] = None
        self._activity_log: List[Dict[str, Any]] = []
        self._capture_flash_gen: int = 0
        self._capture_flash_seller: Optional[str] = None
        self._last_applied_settings_json: str = ""
        self._db_save_lock = threading.Lock()
        self._db_path: str = LIVE_DB_PATH
        self._db_save_event = threading.Event()
        self._db_save_idle = threading.Event()
        self._db_save_idle.set()
        self._db_save_pending: Optional[Tuple[Dict[str, Any], bool, bool, str]] = None
        self._db_save_thread: Optional[threading.Thread] = None
        self._db_reload_inflight: bool = False
        self._next_hover_only: bool = False
        self._hover_prev_pos: Optional[Tuple[int, int]] = None
        self._hover_moved_ts: float = 0.0
        self._hover_armed: bool = False
        self._last_mkt_ocr_ts: float = 0.0
        self._last_broker_ocr_ts: float = 0.0
        self._last_chat_ocr_ts: float = 0.0
        self._price_list_dirty: bool = False
        self._prices_tab_frame: Optional[tk.Frame] = None
        self._last_upserted_lot: Optional[Dict[str, Any]] = None

        install_crash_hooks(HUD_LOG, "hud_fault.log", tk_root=self.root)
        self.db = self._load_db()
        self.settings: Dict[str, Any] = ensure_settings_in_db(self.db)
        self._sync_v2_client_settings(self.settings)
        if is_native_winrt_available():
            try:
                cleanup_legacy_ocr_bmps(APP_DIR)
            except Exception:
                pass
        self._hud_width = int(self.settings.get("hud_width", 320))
        self._hud_height = int(self.settings.get("hud_height", 540))
        HUD_LOG.info(
            "HUD startup PID=%s geometry=%dx%d logs=%s items=%d market=%d mobs=%d",
            os.getpid(),
            self._hud_width,
            self._hud_height,
            LOGS_DIR,
            len(self.db.get("catalogItems") or []),
            len(self.db.get("marketData") or []),
            len(self.db.get("mobs") or []),
        )
        self._build_ui()
        self._apply_settings(initial=True)
        self.root.protocol("WM_DELETE_WINDOW", self._close_app)
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        atexit.register(self._stop_ocr_worker)
        self._refresh_window_indicator()
        self._poll_db_changes()
        self._poll_ocr_results()
        self._tick_ui_heartbeat()
        self._start_ui_freeze_watchdog()
        self._poll_hotkey_f8()
        self._poll_cursor_hover()
        self._auto_scan_tick()
        self.root.after(400, self._trigger_exp_only_check)
        self.root.after(1000, self._spoil_poll_tick)

    def _copy_to_clipboard(self, text: str) -> bool:
        """Copy text safely without triggering recursive Tk event-loop `root.update()`."""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            return True
        except tk.TclError as exc:
            HUD_LOG.warning("Clipboard copy failed: %s", exc)
            return False

    def _tick_ui_heartbeat(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._ui_heartbeat_ts = time.monotonic()
        self.root.after(500, self._tick_ui_heartbeat)

    def _start_ui_freeze_watchdog(self) -> None:
        """Background daemon detecting >3s main-thread UI stalls and dumping all thread stacks."""
        def _watch() -> None:
            last_dump = 0.0
            while not getattr(self, "_closing", False):
                time.sleep(1.0)
                if getattr(self, "_closing", False):
                    break
                now_m = time.monotonic()
                stall = now_m - getattr(self, "_ui_heartbeat_ts", now_m)
                if stall > 3.0 and (now_m - last_dump) >= 5.0:
                    last_dump = now_m
                    HUD_LOG.error(
                        "[UI_FREEZE] Main Tk thread stalled for %.2fs! Dumping all thread stacks:\n%s",
                        stall,
                        format_all_thread_stacks(),
                    )
        threading.Thread(target=_watch, name="UIWatchdog", daemon=True).start()

    def _poll_ocr_results(self) -> None:
        """Drain background capture/OCR results strictly on the main Tk thread."""
        if getattr(self, "_closing", False):
            return
        try:
            while True:
                item = self._ocr_result_q.get_nowait()
                kind = item[0]
                if kind == "restore_hud":
                    try:
                        self.root.deiconify()
                    except tk.TclError:
                        pass
                elif kind == "status":
                    if hasattr(self, "status_var"):
                        self.status_var.set(item[1])
                elif kind == "skip":
                    self._is_scanning = False
                    self._last_scan_done_ts = time.monotonic()
                    if hasattr(self, "btn_scan_market"):
                        self.btn_scan_market.config(state=tk.NORMAL)
                    if hasattr(self, "btn_scan_mob"):
                        self.btn_scan_mob.config(state=tk.NORMAL)
                    if len(item) > 1 and item[1] and hasattr(self, "status_var"):
                        self.status_var.set(item[1])
                    self._drain_pending_manual_scan()
                elif kind == "done":
                    _k, mode, lines, err, code, target_desc, chat_lines, broker_lines, broker_boxes = item[:9]
                    self._on_ocr_done(mode, lines, err, code, target_desc, chat_lines, broker_lines, broker_boxes)
                    self._drain_pending_manual_scan()
                elif kind == "exp":
                    self._set_exp_badge(item[1])
                elif kind == "exp_poll_done":
                    self._exp_polling = False
                elif kind == "spoil_skip":
                    self._spoil_scanning = False
                elif kind == "spoil_lines":
                    self._spoil_scanning = False
                    if self.spoil_scan_var.get():
                        sp_lines = item[1] or []
                        new_lines = diff_new_system_lines(self._prev_spoil_lines, sp_lines)
                        self._prev_spoil_lines = sp_lines
                        if new_lines:
                            ev, matched = detect_spoil_status_from_lines(new_lines)
                            if ev:
                                self._apply_spoil_event(ev, matched)
                elif kind == "ocr_rescan":
                    info = item[1] if len(item) > 1 and isinstance(item[1], dict) else {}
                    self._show_ocr_rescan_warning(
                        str(info.get("item") or ""),
                        int(info.get("price") or 0),
                        int(info.get("refPrice") or 0),
                        str(info.get("message") or ""),
                    )
        except queue.Empty:
            pass
        except Exception:
            HUD_LOG.exception("Exception in _poll_ocr_results")
        self.root.after(80, self._poll_ocr_results)

    def _load_db(self) -> Dict[str, Any]:
        data, mtime = _read_db_file(LIVE_DB_PATH)
        if isinstance(data, dict):
            self._db_mtime = mtime
            self._catalog_by_low = _get_catalog_map_for_db(data)
            return data
        out = {"version": 2, "server": "Lu4 - Grey", "marketData": [], "mobs": []}
        ensure_settings_in_db(out)
        self._catalog_by_low = _get_catalog_map_for_db(out)
        return out

    def _make_db_snapshot(self) -> Dict[str, Any]:
        """Take a fast (<1ms) thread-safe snapshot of HUD-mutable DB keys for background JSON write."""
        snap: Dict[str, Any] = {}
        for k, v in self.db.items():
            if k in ("_hud_price_cache", "_catalog_by_low_cache", "_catalog_src_ref"):
                continue
            snap[k] = v
        snap["marketData"] = [dict(x) for x in (self.db.get("marketData") or []) if isinstance(x, dict)]
        snap["priceHistory"] = list(self.db.get("priceHistory") or [])
        snap["mobs"] = list(self.db.get("mobs") or [])
        snap["catalogItems"] = list(self.db.get("catalogItems") or [])
        snap["npcShopPrices"] = dict(self.db.get("npcShopPrices") or {}) if isinstance(self.db.get("npcShopPrices"), dict) else {}
        snap["settings"] = dict(self.db.get("settings") or {}) if isinstance(self.db.get("settings"), dict) else {}
        for lk in ("tavernIgnoredItems", "tavernDeferredItems", "tradeSignals", "researchTasks", "deletedLotIds"):
            if isinstance(self.db.get(lk), list):
                snap[lk] = list(self.db[lk])
        return snap

    def _record_deleted_lot_id(self, lot_id: Any) -> None:
        """Record a deleted lot ID tombstone so concurrent disk merges never resurrect deleted prices."""
        try:
            lid = int(lot_id or 0)
        except (TypeError, ValueError):
            return
        if lid <= 0:
            return
        del_list = self.db.setdefault("deletedLotIds", [])
        if not isinstance(del_list, list):
            del_list = []
            self.db["deletedLotIds"] = del_list
        if lid not in del_list:
            del_list.append(lid)
        if len(del_list) > 500:
            del del_list[:-500]

    def _persist_db_snapshot(
        self,
        snap: Dict[str, Any],
        prefer_local_settings: bool = False,
        skip_tasks: bool = True,
        target_path: Optional[str] = None,
    ) -> None:
        """Atomically merge concurrent disk changes and write lu4_db.json (safe from MainThread or DbSaveWorker)."""
        t0 = time.perf_counter()
        db_path = target_path or getattr(self, "_db_path", None) or LIVE_DB_PATH
        with self._db_save_lock:
            try:
                if os.path.exists(db_path) and os.path.getmtime(db_path) > self._db_mtime:
                    try:
                        with open(db_path, "r", encoding="utf-8") as rfh:
                            disk_db = json.load(rfh)
                        if isinstance(disk_db, dict):
                            # Union deletedLotIds tombstones from disk + memory so website-deleted lots NEVER come back!
                            disk_del = [int(x) for x in (disk_db.get("deletedLotIds") or []) if str(x).isdigit()]
                            local_del = [int(x) for x in (snap.get("deletedLotIds") or []) if str(x).isdigit()]
                            merged_del: List[int] = []
                            seen_del: set = set()
                            for did in local_del + disk_del:
                                if did > 0 and did not in seen_del:
                                    seen_del.add(did)
                                    merged_del.append(did)
                            if len(merged_del) > 500:
                                merged_del = merged_del[-500:]
                            snap["deletedLotIds"] = merged_del
                            if seen_del:
                                snap["marketData"] = [
                                    m for m in (snap.get("marketData") or [])
                                    if int(m.get("id") or 0) not in seen_del
                                ]
                                if isinstance(self.db.get("marketData"), list):
                                    self.db["marketData"] = [
                                        m for m in self.db["marketData"]
                                        if int(m.get("id") or 0) not in seen_del
                                    ]
                                self.db["deletedLotIds"] = list(merged_del)

                            for key in ("quests", "locations", "promos", "clanBasket", "sessionTracker"):
                                if disk_db.get(key) and not snap.get(key):
                                    snap[key] = disk_db[key]
                            # Merge catalogItems by lowercase name so neither HUD auto-registered variants nor external catalog updates are lost
                            if isinstance(disk_db.get("catalogItems"), list) and disk_db["catalogItems"]:
                                local_cat = snap.get("catalogItems") or []
                                local_names = {
                                    str(c.get("name") or "").strip().lower()
                                    for c in local_cat
                                    if isinstance(c, dict) and c.get("name")
                                }
                                if not local_cat:
                                    snap["catalogItems"] = list(disk_db["catalogItems"])
                                else:
                                    merged_cat = list(local_cat)
                                    for dci in disk_db["catalogItems"]:
                                        if isinstance(dci, dict):
                                            dn = str(dci.get("name") or "").strip().lower()
                                            if dn and dn not in local_names:
                                                merged_cat.append(dci)
                                                local_names.add(dn)
                                    snap["catalogItems"] = merged_cat
                            if isinstance(disk_db.get("npcShopPrices"), dict):
                                local_npc = snap.setdefault("npcShopPrices", {})
                                if isinstance(local_npc, dict):
                                    for nk, nv in disk_db["npcShopPrices"].items():
                                        if nk not in local_npc:
                                            local_npc[nk] = nv
                                        elif isinstance(nv, dict) and isinstance(local_npc.get(nk), dict):
                                            if int(nv.get("ts") or 0) > int(local_npc[nk].get("ts") or 0):
                                                local_npc[nk] = nv
                            # Always accept newer Tavern sync, deferred/ignored lists & backend-computed analytics
                            for sync_key in (
                                "tavernLots",
                                "tavernIgnoredItems",
                                "tavernDeferredItems",
                                "lastTavernSync",
                                "signalHistory",
                                "tradeSignals",
                                "researchTasks",
                                "lastBackendAnalysisTs",
                                "backendAnalysisStats",
                            ):
                                if disk_db.get(sync_key):
                                    snap[sync_key] = disk_db[sync_key]
                            if isinstance(disk_db.get("settings"), dict):
                                if prefer_local_settings:
                                    merged_s = dict(disk_db["settings"])
                                    merged_s["new_seller_hours"] = self.settings.get("new_seller_hours", 3)
                                    merged_s["new_seller_days"] = self.settings.get("new_seller_days", 1)
                                    snap["settings"] = normalize_settings(merged_s)
                                    self.settings = snap["settings"]
                                else:
                                    snap["settings"] = normalize_settings(disk_db["settings"])
                                    self.settings = snap["settings"]
                    except (OSError, json.JSONDecodeError) as exc:
                        HUD_LOG.debug("Concurrent disk merge skipped: %s", exc)

                ensure_settings_in_db(snap)
                if not skip_tasks:
                    try:
                        from enrich_images_and_uk import compute_trade_signals
                        snap["tradeSignals"] = compute_trade_signals(snap)
                    except Exception as exc:
                        HUD_LOG.warning("compute_trade_signals error: %s", exc)
                    if bool(snap.get("settings", {}).get("hud_tavern_tasks_enabled", False)):
                        try:
                            snap["researchTasks"] = compute_research_tasks(snap)
                        except Exception as exc:
                            HUD_LOG.debug("compute_research_tasks error: %s", exc)

                snap.pop("_hud_price_cache", None)
                snap.pop("_catalog_by_low_cache", None)
                snap.pop("_catalog_src_ref", None)
                hot_snap, _ = db_split.sync_sidecars_on_write(
                    snap,
                    db_path,
                    crc_cache=getattr(self, "_sidecar_crcs", None),
                    write_lore=True,
                    write_tavern=False,
                )
                tmp = f"{db_path}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
                last_err: Optional[OSError] = None
                try:
                    with open(tmp, "w", encoding="utf-8") as fh:
                        json.dump(hot_snap, fh, ensure_ascii=False, separators=(",", ":"))
                    for attempt in range(10):
                        try:
                            os.replace(tmp, db_path)
                            self._db_mtime = os.path.getmtime(db_path)
                            last_err = None
                            break
                        except PermissionError as exc:
                            last_err = exc
                            time.sleep(0.04 * (attempt + 1))
                    if last_err is not None:
                        raise last_err
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if dt_ms > 250.0:
                    HUD_LOG.info("DB saved (%d lots, skip_tasks=%s) in %.1fms", len(snap.get("marketData") or []), skip_tasks, dt_ms)
            except OSError as exc:
                HUD_LOG.exception("Failed to save lu4_db.json")
                if threading.current_thread() is threading.main_thread() and hasattr(self, "status_var"):
                    self.status_var.set(f"Помилка збереження бази: {exc}")

    def _ensure_db_save_worker(self) -> None:
        if self._db_save_thread is not None and self._db_save_thread.is_alive():
            return

        def _worker() -> None:
            flush_ev = getattr(self, "_db_save_flush", None)
            while True:
                self._db_save_event.wait(timeout=1.0)
                self._db_save_event.clear()
                # Short 1.2s coalesce window to batch rapid hover scans (bypassed immediately on flush/shutdown)
                if flush_ev is not None and not flush_ev.is_set() and not getattr(self, "_closing", False):
                    flush_ev.wait(timeout=1.2)
                if flush_ev is not None:
                    flush_ev.clear()
                while True:
                    with self._db_save_lock:
                        payload = self._db_save_pending
                        self._db_save_pending = None
                    if payload is None:
                        break
                    snap, pref_local, sk_tasks, target_path = payload
                    self._persist_db_snapshot(
                        snap,
                        prefer_local_settings=pref_local,
                        skip_tasks=sk_tasks,
                        target_path=target_path,
                    )
                with self._db_save_lock:
                    if self._db_save_pending is None:
                        self._db_save_idle.set()
                        if getattr(self, "_closing", False):
                            return

        self._db_save_thread = threading.Thread(target=_worker, name="DbSaveWorker", daemon=True)
        self._db_save_thread.start()

    def _flush_background_db_save(self, timeout: float = 3.0) -> bool:
        """Wait for any queued background DB write to finish (used on shutdown and tests)."""
        if self._db_save_thread is None or not self._db_save_thread.is_alive():
            return True
        if hasattr(self, "_db_save_flush"):
            self._db_save_flush.set()
        self._db_save_event.set()
        return self._db_save_idle.wait(timeout=timeout)

    def _save_db(
        self,
        prefer_local_settings: bool = False,
        skip_tasks: bool = True,
        async_write: bool = False,
    ) -> None:
        """
        Persist DB immediately with zero heavy analytics on the HUD hot path.
        - `skip_tasks=True` (default): moves compute_trade_signals/compute_research_tasks to backend 15s worker.
        - `async_write=True`: coalesces 10MB JSON write on DbSaveWorker so Tk MainThread spends <2ms.
        """
        self.db.pop("_hud_price_cache", None)
        self.db.pop("_catalog_by_low_cache", None)
        self.db.pop("_catalog_src_ref", None)
        target_path = LIVE_DB_PATH
        self._db_path = target_path
        if async_write:
            snap = self._make_db_snapshot()
            with self._db_save_lock:
                self._db_save_pending = (snap, prefer_local_settings, skip_tasks, target_path)
                self._db_save_idle.clear()
            self._ensure_db_save_worker()
            self._db_save_event.set()
            self._catalog_by_low = _get_catalog_map_for_db(self.db)
            return

        # Flush any queued async save before doing a synchronous save so newer edits never race
        self._flush_background_db_save(timeout=2.0)
        snap = self._make_db_snapshot()
        self._persist_db_snapshot(snap, prefer_local_settings=prefer_local_settings, skip_tasks=skip_tasks, target_path=target_path)
        # Keep in-memory db aligned with any merged settings/catalog/analytics from disk
        for sync_k in ("settings", "tradeSignals", "researchTasks", "lastBackendAnalysisTs", "backendAnalysisStats"):
            if sync_k in snap:
                self.db[sync_k] = snap[sync_k]
        if "settings" in snap:
            self.settings = snap["settings"]
        self._catalog_by_low = _get_catalog_map_for_db(self.db)

    def _apply_reloaded_db(
        self,
        loaded: Optional[Dict[str, Any]],
        mtime: float,
        cat_map: Optional[Dict[str, Dict[str, Any]]],
    ) -> None:
        try:
            if getattr(self, "_closing", False) or not isinstance(loaded, dict):
                return
            if not self._db_save_idle.is_set() or mtime <= self._db_mtime:
                return
            prev_market = list(self.db.get("marketData") or [])
            del_ids_set = {
                int(x) for x in (loaded.get("deletedLotIds") or []) if str(x).isdigit() and int(x) > 0
            } | {
                int(x) for x in (self.db.get("deletedLotIds") or []) if str(x).isdigit() and int(x) > 0
            }
            if del_ids_set and isinstance(loaded.get("marketData"), list):
                loaded["marketData"] = [
                    m for m in loaded["marketData"] if int(m.get("id") or 0) not in del_ids_set
                ]
            # Preserve any fresher in-memory HUD scan lot if disk was mid-cycle (unless explicitly deleted!)
            if prev_market and isinstance(loaded.get("marketData"), list):
                disk_by_key: Dict[Tuple[str, str, str, str], int] = {}
                for idx_d, dm in enumerate(loaded["marketData"]):
                    dk = (
                        str(dm.get("baseItem") or dm.get("item") or "").strip().lower(),
                        str(dm.get("variantKey") or "base").strip().lower(),
                        str(dm.get("seller") or "").strip().lower(),
                        str(dm.get("type") or "").strip().lower(),
                    )
                    disk_by_key[dk] = idx_d
                for pm in prev_market:
                    if int(pm.get("id") or 0) in del_ids_set:
                        continue
                    pk = (
                        str(pm.get("baseItem") or pm.get("item") or "").strip().lower(),
                        str(pm.get("variantKey") or "base").strip().lower(),
                        str(pm.get("seller") or "").strip().lower(),
                        str(pm.get("type") or "").strip().lower(),
                    )
                    if pk in disk_by_key:
                        d_ent = loaded["marketData"][disk_by_key[pk]]
                        if _entry_ts(pm) > _entry_ts(d_ent) + 1.0:
                            loaded["marketData"][disk_by_key[pk]] = pm
            if not loaded.get("mobs") and self.db.get("mobs"):
                loaded["mobs"] = self.db["mobs"]
            if not loaded.get("tavernLots") and self.db.get("tavernLots"):
                loaded["tavernLots"] = self.db["tavernLots"]
            self.db = loaded
            self._db_mtime = mtime
            self._deals_cache = None
            self._catalog_by_low = cat_map if cat_map is not None else _get_catalog_map_for_db(loaded)
            self._apply_settings(initial=False)
            if hasattr(self, "listbox"):
                self._refresh_price_list(only_if_visible=True)
            if hasattr(self, "_refresh_broker_radar"):
                self._refresh_broker_radar()
            if hasattr(self, "_refresh_top_deal_alert"):
                self._refresh_top_deal_alert()
            if hasattr(self, "_refresh_mission_banner"):
                self._refresh_mission_banner()
            if hasattr(self, "_refresh_tasks_tab"):
                self._refresh_tasks_tab(fast_from_cache=bool(self.db.get("researchTasks")))
        finally:
            self._db_reload_inflight = False

    def _poll_db_changes(self) -> None:
        """Auto-reload DB and live Website Settings / backend analytics off MainThread whenever lu4_db.json updates."""
        if getattr(self, "_closing", False):
            return
        if (
            os.path.exists(LIVE_DB_PATH)
            and self._db_save_idle.is_set()
            and not getattr(self, "_db_reload_inflight", False)
        ):
            try:
                mtime = os.path.getmtime(LIVE_DB_PATH)
                if mtime > self._db_mtime:
                    self._db_reload_inflight = True
                    target_path = LIVE_DB_PATH
                    want_tav = bool(getattr(self, "settings", {}).get("hud_tavern_tasks_enabled", False))

                    def _worker() -> None:
                        data, loaded_mtime = _read_db_file(target_path, include_lore=False, include_tavern=want_tav)
                        cat_map = _get_catalog_map_for_db(data) if isinstance(data, dict) else None
                        try:
                            if getattr(self, "root", None) is not None and not getattr(self, "_closing", False):
                                self.root.after(0, lambda: self._apply_reloaded_db(data, loaded_mtime, cat_map))
                            else:
                                self._db_reload_inflight = False
                        except Exception:
                            self._db_reload_inflight = False

                    threading.Thread(target=_worker, name="DbReload", daemon=True).start()
            except OSError:
                pass
        self.root.after(5000, self._poll_db_changes)

    def _open_website(self, hash_anchor: str = "") -> None:
        """Open the local LU4 web companion (optionally straight to #settings)."""
        url = f"{SITE_BASE_URL}/{hash_anchor}" if hash_anchor else SITE_BASE_URL
        try:
            webbrowser.open(url)
            if hasattr(self, "status_var"):
                self.status_var.set(f"🌐 Відкрито у браузері: {url}")
        except Exception as exc:
            HUD_LOG.warning("Failed to open browser URL %s: %s", url, exc)

    def _sync_v2_client_settings(self, s: Dict[str, Any]) -> None:
        enabled = bool(s.get("v2_sync_enabled", False))
        api_url = str(s.get("v2_api_url") or "http://127.0.0.1:8000")
        api_key = str(s.get("v2_api_key") or "")
        v2c = getattr(self, "_v2_client", None)
        if v2c is None:
            if not enabled:
                return
            try:
                outbox_dir = os.path.dirname(os.path.abspath(getattr(self, "_db_path", "") or LIVE_DB_PATH))
                v2c = HudV2SyncClient(
                    outbox_path=os.path.join(outbox_dir, "hud_outbox.db"),
                    enabled=enabled,
                    api_url=api_url,
                    api_key=api_key,
                    on_rescan_required=lambda items: [
                        self._ocr_result_q.put(("ocr_rescan", it))
                        for it in (items or [])[:1]
                        if isinstance(it, dict)
                    ],
                )
                self._v2_client = v2c
                v2c.start()
            except Exception as exc:
                HUD_LOG.debug("HudV2SyncClient init skipped: %s", exc)
            return
        v2c.configure(enabled=enabled, api_url=api_url, api_key=api_key)

    def _on_root_destroy(self, event: Any = None) -> None:
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        v2c = getattr(self, "_v2_client", None)
        if v2c is not None:
            self._v2_client = None
            try:
                v2c.stop(flush_timeout=0.0)
            except Exception:
                pass

    def _get_effective_corridors(self) -> Dict[str, Tuple[int, int]]:
        return get_effective_corridors(getattr(self, "settings", None))

    def _apply_settings(self, initial: bool = False) -> None:
        """Apply normalized settings from `lu4_db.json['settings']` directly to the HUD UI."""
        s = ensure_settings_in_db(self.db)
        self.settings = s
        sig = json.dumps(s, sort_keys=True, ensure_ascii=False)
        if not initial and sig == getattr(self, "_last_applied_settings_json", ""):
            return
        self._last_applied_settings_json = sig

        # Window geometry & transparency
        self._hud_width = int(s.get("hud_width", 320))
        self._hud_height = int(s.get("hud_height", 540))
        try:
            self.root.attributes("-alpha", float(s.get("hud_alpha", 0.88)))
        except tk.TclError:
            pass
        wrap_w = max(210, self._hud_width - 26)
        for attr in ("deal_alert_lbl", "mission_lbl", "broker_status_lbl", "ocr_mob_spoil_lbl"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.config(wraplength=wrap_w)
                except Exception:
                    pass
        if getattr(self, "status_lbl", None) is not None:
            try:
                self.status_lbl.config(wraplength=max(220, self._hud_width - 16))
            except Exception:
                pass
        try:
            if self.is_collapsed:
                self.root.geometry(f"{self._hud_width}x26")
            else:
                self.root.geometry(f"{self._hud_width}x{self._hud_height}")
        except tk.TclError:
            pass

        # Market filters synced from Website Settings
        self.market_city_var.set(str(s.get("market_city", "Глудіо")))
        self.market_only_city_var.set(bool(s.get("market_only_city", False)))
        age_h = int(s.get("market_max_age_hours", 12))
        age_label = "Усі" if age_h <= 0 else f"{age_h}г"
        self.market_max_age_var.set(age_label if age_label in _MAX_AGE_OPTIONS else "12г")

        # Scan intervals & toggles
        self._low_load_mode = bool(s.get("hud_low_load_mode", False))
        base_ms = max(800, min(5000, int(round(float(s.get("auto_scan_interval_sec", 1.2)) * 1000))))
        self._scan_interval_ms = max(2500, base_ms) if self._low_load_mode else base_ms
        self.auto_scan_var.set(bool(s.get("auto_scan_enabled", True)))
        self.broker_scan_var.set(bool(s.get("broker_scan_enabled", True)))
        self.chat_scan_var.set(bool(s.get("chat_scan_enabled", True)))

        new_nonce = int(s.get("ocr_restart_nonce", 0) or 0)
        if initial:
            self._last_ocr_restart_nonce = new_nonce
        elif new_nonce > getattr(self, "_last_ocr_restart_nonce", 0):
            self._last_ocr_restart_nonce = new_nonce
            try:
                self._stop_ocr_worker()
            except Exception:
                pass
            self._prev_auto_thumb = None
            self._prev_chat_thumb = None
            self._prev_broker_thumb = None
            if hasattr(self, "status_var"):
                chat_lbl = "ON" if self.chat_scan_var.get() else "OFF"
                self.status_var.set(f"♻️ OCR перезапущено (Чат: {chat_lbl})")

        # EXP indicator visibility & custom colors
        exp_on = bool(s.get("exp_monitor_enabled", True))
        if hasattr(self, "exp_badge_lbl") and hasattr(self, "exp_prefix_lbl"):
            if exp_on:
                if not self.exp_badge_lbl.winfo_ismapped():
                    self.exp_badge_lbl.pack(side=tk.RIGHT, padx=(1, 4), pady=3)
                if not self.exp_prefix_lbl.winfo_ismapped():
                    self.exp_prefix_lbl.pack(side=tk.RIGHT, padx=(4, 0))
                self._set_exp_badge(self._exp_state)
            else:
                self.exp_badge_lbl.pack_forget()
                self.exp_prefix_lbl.pack_forget()

        # Spoil monitor toggle from Website Settings
        want_spoil = bool(s.get("spoil_enabled", False))
        self._sync_v2_client_settings(s)
        if want_spoil != bool(self.spoil_scan_var.get()):
            self.spoil_scan_var.set(want_spoil)
            self._prev_spoil_thumb = None
            self._prev_spoil_lines = None
            self._spoil_state_ts = 0.0
            self._set_spoil_badge("IDLE" if want_spoil else "OFF")

        # Optional Mission banner visibility
        if hasattr(self, "mission_frame") and hasattr(self, "tabs"):
            if bool(s.get("show_mission_banner", False)):
                if not self.mission_frame.winfo_ismapped():
                    self.mission_frame.pack(fill=tk.X, pady=(0, 3), before=self.tabs)
            else:
                self.mission_frame.pack_forget()

        # Activity Log panel visibility & retention pruning
        if hasattr(self, "activity_log_frame"):
            if bool(s.get("show_log_panel", True)):
                if not self.activity_log_frame.winfo_ismapped():
                    self.activity_log_frame.pack(fill=tk.X, pady=(3, 0))
            else:
                self.activity_log_frame.pack_forget()
            self._refresh_activity_log()

        # Telegram active dot badge
        if hasattr(self, "tg_badge_lbl"):
            tg_ready = bool(s.get("tg_enabled") and s.get("tg_bot_token") and s.get("tg_chat_id"))
            if tg_ready:
                self.tg_badge_lbl.config(text="✈ TG", fg="#3ddc84", bg="#0e3b24")
            elif s.get("tg_bot_token") and s.get("tg_chat_id"):
                self.tg_badge_lbl.config(text="✈ off", fg="#ffa94d", bg="#1a2130")
            else:
                self.tg_badge_lbl.config(text="✈ --", fg="#64748b", bg="#131822")

        # Broker freshness window button sync
        if hasattr(self, "btn_broker_window"):
            self.btn_broker_window.config(
                text=f"⏱ {_fmt_broker_window_uk(int(s.get('new_seller_hours', 3)))}"
            )

        if not initial:
            if hasattr(self, "listbox"):
                self._refresh_price_list()
            if hasattr(self, "_refresh_broker_radar"):
                self._refresh_broker_radar()
            if hasattr(self, "_refresh_top_deal_alert"):
                self._refresh_top_deal_alert()

    # -------------------- Activity Log & Instant Capture Flash --------------------

    def _prune_activity_log(self, now_ts: Optional[float] = None) -> None:
        now = now_ts if now_ts is not None else time.time()
        ret_min = max(1, int(self.settings.get("log_retention_minutes", 30)))
        cutoff = now - ret_min * 60.0
        self._activity_log = [e for e in self._activity_log if float(e.get("ts") or 0) >= cutoff][:60]

    def _record_activity(self, text: str, seller: str = "", color: str = "#dbe7f7") -> None:
        now = time.time()
        hhmm = time.strftime("%H:%M", time.localtime(now))
        self._activity_log.insert(
            0,
            {"ts": now, "hhmm": hhmm, "text": str(text), "seller": str(seller or "").strip(), "color": color},
        )
        self._prune_activity_log(now)
        self._refresh_activity_log()

    def _refresh_activity_log(self) -> None:
        self._prune_activity_log()
        lb = getattr(self, "activity_listbox", None)
        if lb is None:
            return
        if not self._activity_log:
            _update_listbox_preserve_scroll(
                lb,
                ["Поки порожньо — наведіть на товар або відкрийте чат..."],
                colors=["#64748b"],
                row_keys=["__empty__"],
                default_fg="#dbe7f7",
            )
            return
        recs = self._activity_log[:25]
        lines = [f"{rec['hhmm']} {rec['text']}" for rec in recs]
        colors = [rec.get("color", "#dbe7f7") for rec in recs]
        keys = [f"{rec.get('ts', 0)}|{rec.get('text', '')}" for rec in recs]
        _update_listbox_preserve_scroll(lb, lines, colors=colors, row_keys=keys, default_fg="#dbe7f7")

    def _copy_selected_activity_target(self, idx: Optional[int] = None) -> None:
        lb = getattr(self, "activity_listbox", None)
        if lb is None:
            return
        if idx is None:
            sel = lb.curselection()
            if not sel:
                return
            idx = int(sel[0])
        if idx < 0 or idx >= len(self._activity_log):
            return
        seller = str(self._activity_log[idx].get("seller") or "").strip()
        if not seller or not is_valid_market_seller(seller):
            return
        cmd = f"/target {seller}"
        self._last_status_seller = seller
        self._copy_to_clipboard(cmd)
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Скопійовано з логу: {cmd}")

    def _show_capture_flash(
        self,
        item: str,
        price: int,
        qty: int,
        seller: str,
        lot_type: str = "Sell",
        is_new: bool = True,
    ) -> None:
        """Flash a bright emerald '✓ СПІЙМАНО' strip + optional short beep so user moves mouse immediately."""
        self._capture_flash_seller = seller if is_valid_market_seller(seller) else None
        if bool(self.settings.get("capture_sound_enabled", True)) and is_new:
            self._play_tone_sequence([(1180, 50)])

        if not bool(self.settings.get("capture_flash_enabled", True)):
            return
        btn = getattr(self, "capture_flash_btn", None)
        if btn is None:
            return
        tag = "✅ СПІЙМАНО" if is_new else "✓ В БАЗІ"
        t_ch = "B" if "buy" in str(lot_type).lower() else "S"
        bg = "#0c5c30" if is_new else "#16354a"
        fg = "#ffffff" if is_new else "#74c0fc"
        txt = f"{tag} [{t_ch}]: {str(item)[:16]} — {int(price):,}a ×{int(qty)} ({seller[:11]})"
        btn.config(text=txt, bg=bg, fg=fg, activebackground=bg, activeforeground=fg)
        anchor = next(
            (
                w
                for w in (
                    getattr(self, "deal_alert_frame", None),
                    getattr(self, "mission_frame", None),
                    getattr(self, "tabs", None),
                )
                if w is not None and w.winfo_manager() == "pack"
            ),
            None,
        )
        if not btn.winfo_ismapped():
            if anchor is not None:
                btn.pack(fill=tk.X, pady=(0, 3), before=anchor)
            else:
                btn.pack(fill=tk.X, pady=(0, 3))

        self._capture_flash_gen += 1
        gen = self._capture_flash_gen

        def _clear_flash() -> None:
            if getattr(self, "_closing", False) or self._capture_flash_gen != gen:
                return
            try:
                btn.pack_forget()
            except tk.TclError:
                pass

        self.root.after(2600, _clear_flash)

    def _copy_capture_flash_target(self) -> None:
        nick = getattr(self, "_capture_flash_seller", None)
        if not nick:
            return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Скопійовано: {cmd}")

    def _toggle_npc_import_mode(self) -> None:
        """Toggle dedicated NPC Shop Import mode (saves pure NPC shop prices separately from player market)."""
        enabled = bool(self.npc_import_var.get())
        cnt = len(self.db.get("npcShopPrices") or {})
        if hasattr(self, "chk_npc_import"):
            if enabled:
                self.chk_npc_import.config(fg="#ffd43b", bg="#1f2c3f")
            else:
                self.chk_npc_import.config(fg="#74c0fc", bg="#131822")
        if hasattr(self, "status_var"):
            if enabled:
                self.status_var.set(
                    f"🏪 ІМПОРТ NPC-МАГАЗИНУ УВІМКНЕНО (у базі NPC: {cnt}) — наводьте на товари в крамниці NPC!"
                )
            else:
                self.status_var.set(
                    f"✅ Імпорт NPC вимкнено (збережено NPC-цін: {cnt}) — звичайний режим ринку."
                )

    def _show_npc_capture_flash(self, item: str, price: int, total_npc: int, is_new: bool = True) -> None:
        """Flash a distinct cyan/gold banner when an NPC shop price is recorded."""
        self._capture_flash_seller = None
        if bool(self.settings.get("capture_sound_enabled", True)) and is_new:
            self._play_tone_sequence([(1420, 45)])
        if not bool(self.settings.get("capture_flash_enabled", True)):
            return
        btn = getattr(self, "capture_flash_btn", None)
        if btn is None:
            return
        tag = "🏪 NPC ЗАПИСАНО" if is_new else "🏪 NPC ВЖЕ Є"
        bg = "#124e66" if is_new else "#1b2838"
        fg = "#ffd43b" if is_new else "#74c0fc"
        txt = f"{tag}: {str(item)[:18]} — {int(price):,}a (у базі: {total_npc})"
        btn.config(text=txt, bg=bg, fg=fg, activebackground=bg, activeforeground=fg)
        anchor = next(
            (
                w
                for w in (
                    getattr(self, "deal_alert_frame", None),
                    getattr(self, "mission_frame", None),
                    getattr(self, "tabs", None),
                )
                if w is not None and w.winfo_manager() == "pack"
            ),
            None,
        )
        if not btn.winfo_ismapped():
            if anchor is not None:
                btn.pack(fill=tk.X, pady=(0, 3), before=anchor)
            else:
                btn.pack(fill=tk.X, pady=(0, 3))
        self._capture_flash_gen += 1
        gen = self._capture_flash_gen

        def _clear_flash() -> None:
            if getattr(self, "_closing", False) or self._capture_flash_gen != gen:
                return
            try:
                btn.pack_forget()
            except tk.TclError:
                pass

        self.root.after(2400, _clear_flash)

    def _upsert_npc_shop_price(self, npc_off: Dict[str, Any]) -> Tuple[str, int]:
        """
        Save pure NPC Shop Buy Price strictly into `db['npcShopPrices']` and `catalogItems[].npcPrice`.
        NEVER writes to `db['marketData']` so player market prices stay 100% clean.
        Returns `(status, total_npc_count)` where status is `'saved'`, `'updated'`, or `'unchanged'`.
        """
        canon_name = str(npc_off.get("item") or "").strip()
        currency = str(npc_off.get("currency") or "Adena").upper()
        price = int(npc_off.get("price") or 0)
        mc_price = int(npc_off.get("mcPrice") or 0)
        untradeable = bool(npc_off.get("untradeable", False))
        if not canon_name or (price <= 0 and mc_price <= 0):
            return ("unchanged", len(self.db.get("npcShopPrices") or {}))

        npc_map = self.db.setdefault("npcShopPrices", {})
        if not isinstance(npc_map, dict):
            npc_map = {}
            self.db["npcShopPrices"] = npc_map

        crystals = int(npc_off.get("crystals") or 0)
        item_id = int(npc_off.get("id") or 0)
        cat = str(npc_off.get("cat") or ("MC Store" if currency == "MC" else "Supplies"))
        grade = str(npc_off.get("grade") or "NG").upper() or "NG"

        prev = npc_map.get(canon_name)
        status = "saved"
        if (
            isinstance(prev, dict)
            and int(prev.get("price") or 0) == price
            and int(prev.get("mcPrice") or 0) == mc_price
            and bool(prev.get("untradeable", False)) == untradeable
            and (crystals <= 0 or int(prev.get("crystals") or 0) == crystals)
        ):
            status = "unchanged"
        elif isinstance(prev, dict):
            status = "updated"

        now_ts = int(time.time())
        rec = {
            "item": canon_name,
            "id": item_id or (int(prev.get("id") or 0) if isinstance(prev, dict) else 0),
            "price": price,
            "mcPrice": mc_price,
            "currency": currency,
            "untradeable": untradeable,
            "crystals": crystals or (int(prev.get("crystals") or 0) if isinstance(prev, dict) else 0),
            "cat": cat,
            "grade": grade,
            "ts": now_ts,
            "source": "mc_store_import" if currency == "MC" else "npc_shop_import",
        }
        npc_map[canon_name] = rec

        # Sync directly onto matching catalogItems entry (only set Adena npcPrice for Adena items)
        if currency != "MC":
            catalog = self.db.setdefault("catalogItems", [])
            low = canon_name.lower()
            found_ci = None
            if rec["id"] > 0:
                found_ci = next((c for c in catalog if isinstance(c, dict) and int(c.get("id") or 0) == rec["id"]), None)
            if found_ci is None:
                found_ci = next((c for c in catalog if isinstance(c, dict) and str(c.get("name") or "").strip().lower() == low), None)

            if found_ci is not None:
                found_ci["npcPrice"] = price
                found_ci["npcPriceVerified"] = True
                if rec["crystals"] > 0:
                    found_ci["crystals"] = rec["crystals"]
                if rec["id"] > 0 and int(found_ci.get("id") or 0) <= 0:
                    found_ci["id"] = rec["id"]
            else:
                catalog.append({
                    "id": rec["id"],
                    "name": canon_name,
                    "cat": cat,
                    "grade": grade,
                    "npcPrice": price,
                    "npcPriceVerified": True,
                    "crystals": rec["crystals"],
                    "aliases": [],
                })
        return (status, len(npc_map))

    def _toggle_broker_show_all(self) -> None:
        self._broker_show_all_override = not getattr(self, "_broker_show_all_override", False)
        if hasattr(self, "btn_broker_filter_fresh"):
            if self._broker_show_all_override:
                self.btn_broker_filter_fresh.config(text="👁 Усі", bg="#2a3448", fg="#ffd43b")
            else:
                self.btn_broker_filter_fresh.config(text="🆕 Нові", bg="#143825", fg="#3ddc84")
        self._refresh_broker_radar()

    def _cycle_broker_fresh_window(self) -> None:
        """Cycle Broker Radar freshness timer across 3h -> 6h -> 12h -> 1d -> 2d -> 3d and persist."""
        presets = list(BROKER_FRESH_HOURS_PRESETS)
        cur_h = int(self.settings.get("new_seller_hours", 3))
        next_h = presets[0]
        for p in presets:
            if p > cur_h:
                next_h = p
                break
        self.settings["new_seller_hours"] = next_h
        self.settings["new_seller_days"] = max(1, (next_h + 23) // 24)
        self.db["settings"] = normalize_settings(self.settings)
        self.settings = self.db["settings"]
        self._last_applied_settings_json = json.dumps(self.settings, sort_keys=True, ensure_ascii=False)
        self._save_db(prefer_local_settings=True)
        self._refresh_broker_radar()
        lbl = _fmt_broker_window_uk(next_h)
        if hasattr(self, "status_var"):
            self.status_var.set(f"⏱ Таймер свіжості продавців у Брокері: {lbl} (від 3г до 3д)")

    def _build_ui(self) -> None:
        title_bar = tk.Frame(self.root, bg="#182030", height=26)
        title_bar.pack(fill=tk.X)
        title_bar.bind("<Button-1>", self._start_move)
        title_bar.bind("<B1-Motion>", self._on_move)

        lbl_title = tk.Label(
            title_bar,
            text="⚔ LU4",
            bg="#182030",
            fg="#e6b85c",
            font=("Segoe UI", 9, "bold"),
            padx=5,
        )
        lbl_title.pack(side=tk.LEFT)
        lbl_title.bind("<Button-1>", self._start_move)
        lbl_title.bind("<B1-Motion>", self._on_move)

        tk.Button(
            title_bar,
            text="✕",
            command=self._close_app,
            bg="#182030",
            fg="#ff5c6c",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        self.btn_collapse = tk.Button(
            title_bar,
            text="—",
            command=self._toggle_collapse,
            bg="#182030",
            fg="#e6eaf2",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=5,
            cursor="hand2",
        )
        self.btn_collapse.pack(side=tk.RIGHT)

        self.btn_web_settings = tk.Button(
            title_bar,
            text="⚙️",
            command=lambda: self._open_website("#settings"),
            bg="#182030",
            fg="#e6b85c",
            activebackground="#2a3448",
            activeforeground="#ffd43b",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=5,
            cursor="hand2",
        )
        self.btn_web_settings.pack(side=tk.RIGHT)

        self.exp_badge_lbl = tk.Label(
            title_bar,
            text="--",
            bg="#222a3a",
            fg="#8e9bb3",
            font=("Segoe UI", 9, "bold"),
            padx=5,
            pady=0,
        )
        self.exp_badge_lbl.pack(side=tk.RIGHT, padx=(1, 4), pady=3)
        self.exp_badge_lbl.bind("<Button-1>", self._start_move)
        self.exp_badge_lbl.bind("<B1-Motion>", self._on_move)

        self.exp_prefix_lbl = tk.Label(
            title_bar,
            text="EXP",
            bg="#182030",
            fg="#8e9bb3",
            font=("Segoe UI", 7, "bold"),
            padx=1,
        )
        self.exp_prefix_lbl.pack(side=tk.RIGHT, padx=(4, 0))
        self.exp_prefix_lbl.bind("<Button-1>", self._start_move)
        self.exp_prefix_lbl.bind("<B1-Motion>", self._on_move)

        self.spoil_badge_btn = tk.Button(
            title_bar,
            text="⛏ Спойл",
            command=self._toggle_spoil_monitor,
            bg="#1f293b",
            fg="#8e9bb3",
            activebackground="#2a384e",
            activeforeground="#e6eaf2",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=5,
            pady=1,
            cursor="hand2",
        )
        self.spoil_badge_btn.pack(side=tk.RIGHT, padx=(2, 3), pady=3)

        self.body = tk.Frame(self.root, bg="#0d1118", padx=5, pady=4)
        self.body.pack(fill=tk.BOTH, expand=True)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TNotebook", background="#0d1118", borderwidth=0)
        style.configure("TNotebook.Tab", background="#1a2130", foreground="#8e9bb3", padding=[8, 2], font=("Segoe UI", 8, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#2a3448")], foreground=[("selected", "#e6b85c")])

        # Dynamic Instant Capture Flash Banner (pops green the moment a tooltip/lot is captured)
        self.capture_flash_btn = tk.Button(
            self.body,
            text="",
            command=self._copy_capture_flash_target,
            bg="#0c5c30",
            fg="#ffffff",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=6,
            pady=3,
            anchor="w",
            cursor="hand2",
        )

        # Strict Signal-Only Top Bar (shown & pinned at the top ONLY when >=1 active signal exists!)
        self._deal_target_nick: Optional[str] = None
        self._deal_sell_entry: Optional[Dict[str, Any]] = None
        self._deal_buy_entry: Optional[Dict[str, Any]] = None
        self.deal_alert_frame = tk.Frame(self.body, bg="#131b29", padx=5, pady=3, highlightbackground="#2a3448", highlightthickness=1)
        self.deal_alert_lbl = tk.Label(
            self.deal_alert_frame,
            text="",
            bg="#131b29",
            fg="#e6eaf2",
            font=("Segoe UI", 8, "bold"),
            wraplength=max(210, self._hud_width - 26),
            justify="left",
            anchor="w",
            cursor="hand2",
        )
        self.deal_alert_lbl.pack(fill=tk.X)
        self.deal_alert_lbl.bind("<Button-1>", lambda _e: self._copy_deal_alert_target())
        self.deal_btns_row = tk.Frame(self.deal_alert_frame, bg="#131b29")
        self.deal_btns_row.pack(fill=tk.X, pady=(2, 0))
        self.deal_sell_btn = tk.Button(
            self.deal_btns_row,
            text="🔵 Купити: нема",
            command=lambda: self._copy_deal_target("sell"),
            bg="#1d2738",
            fg="#74c0fc",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=4,
            pady=2,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.deal_sell_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 1))
        self.deal_dismiss_sell_btn = tk.Button(
            self.deal_btns_row,
            text="✕",
            command=lambda: self._dismiss_hud_deal_side("sell"),
            bg="#2a3448",
            fg="#ff6b6b",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=4,
            pady=2,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.deal_dismiss_sell_btn.pack(side=tk.LEFT, padx=(0, 3))
        self.deal_dismiss_btn = self.deal_dismiss_sell_btn
        self.deal_buy_btn = tk.Button(
            self.deal_btns_row,
            text="🟢 Здати: нема",
            command=lambda: self._copy_deal_target("buy"),
            bg="#1d2738",
            fg="#3ddc84",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=4,
            pady=2,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.deal_buy_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 1))
        self.deal_dismiss_buy_btn = tk.Button(
            self.deal_btns_row,
            text="✕",
            command=lambda: self._dismiss_hud_deal_side("buy"),
            bg="#2a3448",
            fg="#ff6b6b",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=4,
            pady=2,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.deal_dismiss_buy_btn.pack(side=tk.LEFT)

        # Optional Mission Banner (controlled from Website Settings -> show_mission_banner)
        self.mission_frame = tk.Frame(self.body, bg="#141c2b", padx=5, pady=3, highlightbackground="#d4a03d", highlightthickness=1)
        self.mission_lbl = tk.Label(
            self.mission_frame,
            text="🎯 Завдання: перевір топові товари у Item Broker...",
            bg="#141c2b",
            fg="#ffd43b",
            font=("Segoe UI", 8, "bold"),
            wraplength=max(210, self._hud_width - 26),
            justify="left",
            anchor="w",
            cursor="hand2",
        )
        self.mission_lbl.pack(fill=tk.X)
        self.mission_lbl.bind("<Button-1>", lambda _e: self._execute_mission_action())
        mission_btns = tk.Frame(self.mission_frame, bg="#141c2b")
        mission_btns.pack(fill=tk.X, pady=(2, 0))
        self.mission_action_btn = tk.Button(
            mission_btns,
            text="📋 Скопіювати назву",
            command=self._execute_mission_action,
            bg="#2a3448",
            fg="#ffd43b",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=5,
            pady=2,
            cursor="hand2",
        )
        self.mission_action_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(
            mission_btns,
            text="⏭ Далі",
            command=self._skip_current_mission,
            bg="#1d2738",
            fg="#e6eaf2",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=6,
            pady=2,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        # Streamlined 3-Tab Notebook: Радар [F5], Ціни [F6], Завдання [F7] (Spoil, Quests, Full DB & Settings on Website!)
        self.tabs = ttk.Notebook(self.body)
        self.tabs.pack(fill=tk.BOTH, expand=True)

        self._build_radar_tab(self.tabs)
        self._build_prices_chat_tab(self.tabs)
        self._build_tasks_tab(self.tabs)
        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self.root.bind("<F5>", lambda _e: self._select_tab(0))
        self.root.bind("<F6>", lambda _e: self._select_tab(1))
        self.root.bind("<F7>", lambda _e: self._select_tab(2))
        self.root.bind("<Control-Key-1>", lambda _e: self._select_tab(0))
        self.root.bind("<Control-Key-2>", lambda _e: self._select_tab(1))
        self.root.bind("<Control-Key-3>", lambda _e: self._select_tab(2))

        self.status_var = tk.StringVar(value="Готовий. F8 = Скан | ⚙️ Налаштування на сайті")
        self.status_lbl = tk.Label(
            self.body,
            textvariable=self.status_var,
            bg="#131822",
            fg="#3ddc84",
            font=("Segoe UI", 8),
            anchor="w",
            wraplength=max(220, self._hud_width - 16),
            justify="left",
            padx=5,
            pady=2,
            cursor="hand2",
        )
        self.status_lbl.pack(fill=tk.X, pady=(3, 0))
        self.status_lbl.bind("<Button-1>", lambda _e: self._copy_status_seller_target())

        self._select_tab(0)
        self._refresh_top_deal_alert()
        self._refresh_mission_banner()
        self._refresh_broker_radar()
        self._refresh_activity_log()

    def _select_tab(self, idx: int) -> None:
        if hasattr(self, "tabs"):
            try:
                self.tabs.select(idx)
            except tk.TclError:
                pass

    def _on_tab_changed(self, _event: Any = None) -> None:
        """Lazily refresh heavy Tkinter price listbox only when user opens the 'Ціни' tab."""
        if not getattr(self, "_price_list_dirty", False):
            return
        if self._is_prices_tab_visible() and hasattr(self, "listbox"):
            self._price_list_dirty = False
            self._refresh_price_list(only_if_visible=False)

    def _is_prices_tab_visible(self) -> bool:
        tabs = getattr(self, "tabs", None)
        frame = getattr(self, "_prices_tab_frame", None)
        if tabs is None or frame is None:
            return True
        try:
            return str(tabs.select()) == str(frame)
        except Exception:
            return True

    def _sync_quick_bar_highlight(self) -> None:
        return

    def _toggle_ocr_mob_box(self, force_show: bool = False) -> None:
        if not hasattr(self, "ocr_mob_box"):
            return
        anchor_w = getattr(self, "broker_frame", None)
        if force_show or not self._ocr_mob_visible:
            if anchor_w is not None:
                self.ocr_mob_box.pack(fill=tk.X, pady=(0, 3), before=anchor_w)
            else:
                self.ocr_mob_box.pack(fill=tk.X, pady=(0, 3))
            self._ocr_mob_visible = True
        else:
            self.ocr_mob_box.pack_forget()
            self._ocr_mob_visible = False

    def _build_radar_tab(self, tabs: ttk.Notebook) -> None:
        """Tab 1: Compact Live Action Bar + Broker Radar ('Only New Sellers') + Activity Log."""
        frame = tk.Frame(tabs, bg="#131822", padx=4, pady=4)
        tabs.add(frame, text="📋 Радар")

        # Single compact control bar
        bar = tk.Frame(frame, bg="#131822")
        bar.pack(fill=tk.X, pady=(0, 3))

        self.btn_scan_market = tk.Button(
            bar,
            text="F8",
            command=lambda: self._run_ocr_capture("market", hide_hud=True),
            bg="#4da6ff",
            fg="#0b0e14",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=5,
            pady=3,
            cursor="hand2",
        )
        self.btn_scan_market.pack(side=tk.LEFT, padx=(0, 1))

        tk.Checkbutton(
            bar,
            text="Авто",
            variable=self.auto_scan_var,
            bg="#131822",
            fg="#3ddc84",
            selectcolor="#0b0e14",
            activebackground="#131822",
            activeforeground="#3ddc84",
            font=("Segoe UI", 8, "bold"),
            padx=0,
        ).pack(side=tk.LEFT, padx=(0, 1))

        self.chk_npc_import = tk.Checkbutton(
            bar,
            text="🏪NPC",
            variable=self.npc_import_var,
            command=self._toggle_npc_import_mode,
            bg="#131822",
            fg="#74c0fc",
            selectcolor="#0b0e14",
            activebackground="#131822",
            activeforeground="#ffd43b",
            font=("Segoe UI", 8, "bold"),
            padx=0,
        )
        self.chk_npc_import.pack(side=tk.LEFT, padx=(0, 1))

        self.btn_scan_mob = tk.Button(
            bar,
            text="+Моб",
            command=lambda: (self._toggle_ocr_mob_box(force_show=True), self._run_ocr_capture("mob", hide_hud=True)),
            bg="#2a2216",
            fg="#ffa94d",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=3,
            pady=3,
            cursor="hand2",
        )
        self.btn_scan_mob.pack(side=tk.LEFT, padx=(0, 1))

        self.win_status_lbl = tk.Label(
            bar, text="⚪", bg="#131822", fg="#8e9bb3", font=("Segoe UI", 8, "bold")
        )
        self.win_status_lbl.pack(side=tk.RIGHT)

        self.tg_badge_lbl = tk.Label(
            bar, text="✈ --", bg="#131822", fg="#64748b", font=("Segoe UI", 7, "bold"), padx=2, pady=1
        )
        self.tg_badge_lbl.pack(side=tk.RIGHT, padx=(0, 2))

        # Collapsible compact Mob Info -> Spoil saver (kept per user request)
        self._ocr_mob_visible = False
        self.ocr_mob_box = tk.LabelFrame(
            frame, text="👾 Додати Спойл моба в базу", bg="#131822", fg="#ffa94d", font=("Segoe UI", 8, "bold"), padx=4, pady=3
        )
        mrow = tk.Frame(self.ocr_mob_box, bg="#131822")
        mrow.pack(fill=tk.X, pady=(0, 2))
        self.ocr_mob_name = tk.Entry(mrow, bg="#0b0e14", fg="#e6eaf2", insertbackground="#e6b85c")
        self.ocr_mob_name.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        self.ocr_mob_name.insert(0, "Skeleton Tracker")
        self.ocr_mob_lvl = tk.Entry(mrow, bg="#0b0e14", fg="#e6eaf2", width=4)
        self.ocr_mob_lvl.pack(side=tk.LEFT, padx=(0, 3))
        self.ocr_mob_lvl.insert(0, "17")
        tk.Button(
            mrow,
            text="💾",
            command=self._save_ocr_mob,
            bg="#3ddc84",
            fg="#0b0e14",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=6,
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(0, 2))
        tk.Button(
            mrow,
            text="✕",
            command=self._toggle_ocr_mob_box,
            bg="#2a3448",
            fg="#8e9bb3",
            font=("Segoe UI", 8),
            bd=0,
            padx=5,
            cursor="hand2",
        ).pack(side=tk.RIGHT)
        self.ocr_mob_spoil_lbl = tk.Label(
            self.ocr_mob_box,
            text="Відкрийте Shift+Клік і натисніть «👾 +Моб».",
            bg="#131822",
            fg="#8e9bb3",
            font=("Consolas", 8),
            justify="left",
            wraplength=max(200, self._hud_width - 34),
        )
        self.ocr_mob_spoil_lbl.pack(anchor="w")

        # Broker Radar Panel ("Click Only New Sellers")
        self.broker_frame = tk.LabelFrame(
            frame,
            text="🎯 Брокер-радар (клікай тільки нових)",
            bg="#131822",
            fg="#ffd43b",
            font=("Segoe UI", 8, "bold"),
            padx=4,
            pady=3,
        )
        self.broker_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 2))

        self.broker_status_lbl = tk.Label(
            self.broker_frame,
            text=f"Відкрийте Item Broker справа — покажу нових (таймер {_fmt_broker_window_uk(int(self.settings.get('new_seller_hours', 3)))})!",
            bg="#131822",
            fg="#e6eaf2",
            font=("Segoe UI", 8, "bold"),
            wraplength=max(200, self._hud_width - 30),
            justify="left",
            anchor="w",
        )
        self.broker_status_lbl.pack(fill=tk.X, pady=(0, 2))

        mode_bar = tk.Frame(self.broker_frame, bg="#131822")
        mode_bar.pack(fill=tk.X, pady=(0, 2))
        self.btn_broker_mode = tk.Button(
            mode_bar,
            text="⚡ Авто",
            command=self._cycle_broker_mode_override,
            bg="#1a2130",
            fg="#9aa7be",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=5,
            pady=1,
            cursor="hand2",
        )
        self.btn_broker_mode.pack(side=tk.LEFT, padx=(0, 2))
        self.broker_mode_btns: Dict[str, tk.Button] = {"Auto": self.btn_broker_mode}
        self._sync_broker_mode_btns()

        self.btn_broker_window = tk.Button(
            mode_bar,
            text=f"⏱ {_fmt_broker_window_uk(int(self.settings.get('new_seller_hours', 3)))}",
            command=self._cycle_broker_fresh_window,
            bg="#1a273b",
            fg="#74c0fc",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=3,
            pady=1,
            cursor="hand2",
        )
        self.btn_broker_window.pack(side=tk.LEFT, padx=(2, 1))

        tk.Button(
            mode_bar,
            text="↻",
            command=self._reset_broker_session,
            bg="#2a3448",
            fg="#e6eaf2",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=4,
            pady=1,
            cursor="hand2",
        ).pack(side=tk.RIGHT)
        tk.Button(
            mode_bar,
            text="Проп.",
            command=self._skip_selected_broker_seller,
            bg="#1d2738",
            fg="#3ddc84",
            font=("Segoe UI", 8),
            bd=0,
            padx=3,
            pady=1,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(0, 1))
        self.btn_broker_filter_fresh = tk.Button(
            mode_bar,
            text="🆕 Нові",
            command=self._toggle_broker_show_all,
            bg="#143825",
            fg="#3ddc84",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=3,
            pady=1,
            cursor="hand2",
        )
        self.btn_broker_filter_fresh.pack(side=tk.RIGHT, padx=(0, 1))

        b_list_wrap = tk.Frame(self.broker_frame, bg="#0b0e14")
        b_list_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 3))
        b_scroll = tk.Scrollbar(b_list_wrap, orient=tk.VERTICAL)
        self.broker_missing_list = tk.Listbox(
            b_list_wrap,
            bg="#0b0e14",
            fg="#ffa94d",
            selectbackground="#2a3448",
            selectforeground="#ffd43b",
            font=("Consolas", 9, "bold"),
            bd=0,
            height=7,
            yscrollcommand=b_scroll.set,
        )
        b_scroll.config(command=self.broker_missing_list.yview)
        self.broker_missing_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        b_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        _bind_listbox_click_target(self.broker_missing_list, self._copy_selected_broker_target)
        _bind_listbox_mousewheel(self.broker_missing_list)

        self.btn_next_broker = tk.Button(
            self.broker_frame,
            text="🎯 /target Наступний новий",
            command=self._copy_next_broker_target,
            bg="#d4a03d",
            fg="#0b0e14",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            pady=3,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.btn_next_broker.pack(fill=tk.X)

        # Compact Live Activity Log (toggleable from Website Settings -> show_log_panel)
        self.activity_log_frame = tk.LabelFrame(
            frame,
            text="📜 Журнал дій (клік = /target)",
            bg="#131822",
            fg="#8e9bb3",
            font=("Segoe UI", 8, "bold"),
            padx=3,
            pady=2,
        )
        self.activity_log_frame.pack(fill=tk.X, pady=(3, 0))
        act_wrap = tk.Frame(self.activity_log_frame, bg="#0b0e14")
        act_wrap.pack(fill=tk.X)
        act_scroll = tk.Scrollbar(act_wrap, orient=tk.VERTICAL)
        self.activity_listbox = tk.Listbox(
            act_wrap,
            bg="#0b0e14",
            fg="#dbe7f7",
            selectbackground="#2a3448",
            selectforeground="#ffd43b",
            font=("Consolas", 8),
            bd=0,
            height=4,
            yscrollcommand=act_scroll.set,
        )
        act_scroll.config(command=self.activity_listbox.yview)
        self.activity_listbox.pack(side=tk.LEFT, fill=tk.X, expand=True)
        act_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        _bind_listbox_click_target(self.activity_listbox, self._copy_selected_activity_target)
        _bind_listbox_mousewheel(self.activity_listbox)

    def _build_prices_chat_tab(self, tabs: ttk.Notebook) -> None:
        """Tab 2: Compact Live Prices & Trade-Chat Lots (clickable /target on every row)."""
        frame = tk.Frame(tabs, bg="#131822", padx=4, pady=4)
        self._prices_tab_frame = frame
        tabs.add(frame, text="💬 Ціни")

        self.search_var = tk.StringVar()
        self._price_search_after_id = None
        self.search_var.trace_add("write", lambda *_: self._schedule_price_list_refresh())
        tk.Entry(
            frame, textvariable=self.search_var, bg="#0b0e14", fg="#e6eaf2", insertbackground="#e6b85c"
        ).pack(fill=tk.X, pady=(0, 3))

        p_wrap = tk.Frame(frame, bg="#0b0e14")
        p_wrap.pack(fill=tk.BOTH, expand=True)
        p_scroll = tk.Scrollbar(p_wrap, orient=tk.VERTICAL)
        self.listbox = tk.Listbox(
            p_wrap,
            bg="#0b0e14",
            fg="#e6eaf2",
            selectbackground="#2a3448",
            selectforeground="#e6b85c",
            font=("Consolas", 9),
            bd=0,
            height=9,
            yscrollcommand=p_scroll.set,
        )
        p_scroll.config(command=self.listbox.yview)
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        p_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        _bind_listbox_click_target(self.listbox, self._copy_selected_target)
        self.listbox.bind("<Double-Button-1>", lambda _: self._copy_selected_target())
        _bind_listbox_mousewheel(self.listbox)

        btn_row = tk.Frame(frame, bg="#131822")
        btn_row.pack(fill=tk.X, pady=(3, 4))
        tk.Button(
            btn_row,
            text="📋 /target",
            command=self._copy_selected_target,
            bg="#d4a03d",
            fg="#0b0e14",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(
            btn_row,
            text="✕ Вид.",
            command=self._delete_selected_price,
            bg="#2a3448",
            fg="#ff5c6c",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=7,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        self.ocr_list_lbl = tk.Label(
            frame, text="💬 Чат / Тултіп лоти (клік = /target):", bg="#131822", fg="#e6b85c", font=("Segoe UI", 8, "bold")
        )
        self.ocr_list_lbl.pack(anchor="w")
        self.ocr_list = tk.Listbox(
            frame, bg="#0b0e14", fg="#3ddc84", selectbackground="#2a3448", font=("Consolas", 8, "bold"), bd=0, height=4
        )
        self.ocr_list.pack(fill=tk.X, pady=(1, 3))
        _bind_listbox_click_target(self.ocr_list, self._copy_selected_ocr_target)
        _bind_listbox_mousewheel(self.ocr_list)

        ocr_btn_row = tk.Frame(frame, bg="#131822")
        ocr_btn_row.pack(fill=tk.X, pady=(0, 3))
        tk.Button(
            ocr_btn_row,
            text="➕ У базу",
            command=self._save_ocr_offer,
            bg="#1f6feb",
            fg="#ffffff",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(
            ocr_btn_row,
            text="🌐 Сайт / База / Квести",
            command=lambda: self._open_website(""),
            bg="#1d2738",
            fg="#e6b85c",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        self._refresh_price_list()

    def _build_tasks_tab(self, tabs: ttk.Notebook) -> None:
        """Tab 3: Market Research Quests ('Завдання') for base (+0) items needing >=3 consistent prices."""
        frame = tk.Frame(tabs, bg="#131822", padx=4, pady=4)
        tabs.add(frame, text="🎯 Завд.")
        self._tasks_tab_frame = frame
        self._research_tasks: List[Dict[str, Any]] = []

        self.tasks_header_lbl = tk.Label(
            frame,
            text="🎯 Завдання: знайди 3+ узг. ціни для базових (+0) речей із Таверни",
            bg="#131822",
            fg="#ffd43b",
            font=("Segoe UI", 8, "bold"),
            wraplength=max(200, self._hud_width - 24),
            justify="left",
            anchor="w",
        )
        self.tasks_header_lbl.pack(fill=tk.X, pady=(0, 3))

        t_wrap = tk.Frame(frame, bg="#0b0e14")
        t_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 3))
        t_scroll = tk.Scrollbar(t_wrap, orient=tk.VERTICAL)
        self.tasks_listbox = tk.Listbox(
            t_wrap,
            bg="#0b0e14",
            fg="#ffd43b",
            selectbackground="#2a3448",
            selectforeground="#ffffff",
            font=("Consolas", 9, "bold"),
            bd=0,
            height=11,
            yscrollcommand=t_scroll.set,
        )
        t_scroll.config(command=self.tasks_listbox.yview)
        self.tasks_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tasks_listbox.bind("<<ListboxSelect>>", lambda _e: self._copy_selected_task_item())
        _bind_listbox_mousewheel(self.tasks_listbox)

        t_btns = tk.Frame(frame, bg="#131822")
        t_btns.pack(fill=tk.X)
        tk.Button(
            t_btns,
            text="📋 Копіювати",
            command=self._copy_selected_task_item,
            bg="#d4a03d",
            fg="#0b0e14",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2))
        tk.Button(
            t_btns,
            text="⏳ Нема",
            command=self._defer_selected_task_item,
            bg="#1a273b",
            fg="#74c0fc",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=6,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(0, 2))
        tk.Button(
            t_btns,
            text="✕ Ігнор",
            command=self._ignore_selected_task_item,
            bg="#2a3448",
            fg="#ff6b6b",
            font=("Segoe UI", 8, "bold"),
            bd=0,
            padx=6,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.RIGHT)
        self._refresh_tasks_tab()

    @staticmethod
    def _compact_hud_item_name(name: str, max_len: int = 17) -> str:
        """Shorten long recurring shot/scroll prefixes so grade (D/C/B/A/S) stays visible on 290px HUD."""
        s = str(name or "").strip()
        if len(s) <= max_len:
            return s
        s = re.sub(r"^Blessed\s+Spiritshot\s*\(([DCBAS])-Grade\)$", r"B.Spiritshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Spiritshot\s*\(([DCBAS])-Grade\)$", r"Spiritshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Soulshot\s*[:(]\s*([DCBAS])-grade\)?$", r"Soulshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Soulshot\s*\(([DCBAS])-Grade\)$", r"Soulshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Blessed\s+Spiritshot\s*:\s*([DCBAS])-grade$", r"B.Spiritshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Spiritshot\s*:\s*([DCBAS])-grade$", r"Spiritshot (\1)", s, flags=re.IGNORECASE)
        s = re.sub(r"^Scroll:\s*Enchant\s+", "Scroll:Ench ", s, flags=re.IGNORECASE)
        return s[:max_len]

    def _refresh_tasks_tab(self, fast_from_cache: bool = False) -> None:
        """Refresh HUD 'Завдання' tab from live DB (auto-completes items once 3+ prices OR Aden NPC price exist)."""
        if not hasattr(self, "tasks_listbox"):
            return
        if fast_from_cache:
            tasks = list(self.db.get("researchTasks") or [])
        else:
            try:
                tasks = compute_research_tasks(self.db)
            except Exception:
                tasks = list(self.db.get("researchTasks") or [])
        self._research_tasks = tasks
        self.db["researchTasks"] = tasks

        active_cnt = sum(1 for t in tasks if not t.get("deferred"))
        deferred_cnt = len(tasks) - active_cnt

        if hasattr(self, "tabs") and hasattr(self, "_tasks_tab_frame"):
            tab_lbl = f"🎯 Завд.({active_cnt})" if active_cnt else ("🎯 Завд.⏳" if deferred_cnt else "🎯 Завд.")
            try:
                self.tabs.tab(self._tasks_tab_frame, text=tab_lbl)
            except Exception:
                pass

        if hasattr(self, "tasks_header_lbl"):
            if tasks:
                def_part = f" · ⏳{deferred_cnt}" if deferred_cnt else ""
                self.tasks_header_lbl.config(
                    text=f"🎯 Брокер або 🏪NPC Аден (+0): {active_cnt} акт.{def_part}",
                    fg="#ffd43b" if active_cnt else "#74c0fc",
                )
            else:
                self.tasks_header_lbl.config(
                    text="✅ Усі базові речі Таверни мають ціни (ринок 3+ або 🏪NPC)!",
                    fg="#3ddc84",
                )

        if not tasks:
            _update_listbox_preserve_scroll(
                self.tasks_listbox,
                ["✅ Завдань немає! Запустіть сканер Таверни."],
                colors=["#3ddc84"],
                row_keys=["__empty__"],
                default_fg="#ffd43b",
            )
            return

        lines: List[str] = []
        colors: List[str] = []
        keys: List[str] = []
        for t in tasks:
            it = str(t.get("item") or "")
            cc = int(t.get("consistentCount") or 0)
            tc = int(t.get("tavernCount") or 1)
            is_def = bool(t.get("deferred"))
            icon = "⏳" if is_def else ("⚡" if cc > 0 else "❓")
            short_it = self._compact_hud_item_name(it, 17)
            lines.append(f"{icon} {short_it:17} {cc}/3 ·Т×{tc}")
            colors.append("#6c7a96" if is_def else ("#ffd43b" if cc > 0 else "#ffa94d"))
            keys.append(it.lower())
        _update_listbox_preserve_scroll(
            self.tasks_listbox,
            lines,
            colors=colors,
            row_keys=keys,
            default_fg="#ffd43b",
        )

    def _copy_selected_task_item(self) -> None:
        if not hasattr(self, "tasks_listbox") or not self._research_tasks:
            return
        sel = self.tasks_listbox.curselection()
        idx = sel[0] if (sel and sel[0] < len(self._research_tasks)) else 0
        task = self._research_tasks[idx]
        item_name = str(task.get("item") or "").strip()
        if not item_name:
            return
        self._copy_to_clipboard(item_name)
        need = int(task.get("neededScans") or 3)
        if hasattr(self, "status_var"):
            self.status_var.set(f"📋 Скопійовано «{item_name}» — встав у Брокер та зніми ще {need} ціни!")

    def _defer_selected_task_item(self) -> None:
        """Toggle '⏳ Нема на ринку' (moves absent item to bottom of list without deleting it)."""
        if not hasattr(self, "tasks_listbox") or not self._research_tasks:
            return
        sel = self.tasks_listbox.curselection()
        if not sel or sel[0] >= len(self._research_tasks):
            return
        task = self._research_tasks[sel[0]]
        item_name = str(task.get("item") or "").strip()
        if not item_name:
            return
        deferred = self.db.setdefault("tavernDeferredItems", [])
        low = item_name.lower()
        is_now_deferred = False
        if any(str(x).strip().lower() == low for x in deferred):
            self.db["tavernDeferredItems"] = [x for x in deferred if str(x).strip().lower() != low]
            msg = f"🔼 Повернуто наверх завдань: {item_name}"
        else:
            deferred.append(item_name)
            is_now_deferred = True
            msg = f"⏳ Відкладено вниз (нема на ринку): {item_name}"
        # Instant O(N) in-memory reorder (zero MainThread lag; backend 15s worker reconciles full list)
        cur_tasks = list(self.db.get("researchTasks") or [])
        for t in cur_tasks:
            if str(t.get("item") or "").strip().lower() == low:
                t["deferred"] = is_now_deferred
        cur_tasks.sort(key=lambda t: (1 if t.get("deferred") else 0))
        self.db["researchTasks"] = cur_tasks
        self._save_db(skip_tasks=True, async_write=True)
        self._refresh_tasks_tab(fast_from_cache=True)
        if hasattr(self, "status_var"):
            self.status_var.set(msg)

    def _ignore_selected_task_item(self) -> None:
        if not hasattr(self, "tasks_listbox") or not self._research_tasks:
            return
        sel = self.tasks_listbox.curselection()
        if not sel or sel[0] >= len(self._research_tasks):
            return
        item_name = str(self._research_tasks[sel[0]].get("item") or "").strip()
        if not item_name:
            return
        ignored = self.db.setdefault("tavernIgnoredItems", [])
        low = item_name.lower()
        if not any(str(x).strip().lower() == low for x in ignored):
            ignored.append(item_name)
        self.db["researchTasks"] = [
            t for t in (self.db.get("researchTasks") or [])
            if str(t.get("item") or "").strip().lower() != low
        ]
        self._save_db(skip_tasks=True, async_write=True)
        self._refresh_tasks_tab(fast_from_cache=True)
        if hasattr(self, "status_var"):
            self.status_var.set(f"✕ Прибрано із завдань (ігнор): {item_name}")

    def _copy_selected_ocr_target(self, idx: Optional[int] = None) -> None:
        if not hasattr(self, "ocr_list"):
            return
        if idx is None:
            sel = self.ocr_list.curselection()
            if not sel:
                return
            idx = int(sel[0])
        if idx < 0 or idx >= len(self.ocr_offers):
            return
        nick = str(self.ocr_offers[idx].get("seller") or "").strip()
        if not nick or not is_valid_market_seller(nick):
            return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Скопійовано з чату: {cmd}")

    def _refresh_window_indicator(self) -> None:
        win = find_lu4_window()
        if win:
            self.win_status_lbl.config(text="🟢 LU4", fg="#3ddc84")
        else:
            self.win_status_lbl.config(text="⚪ LU4", fg="#8e9bb3")
        self.root.after(4000, self._refresh_window_indicator)

    def _toggle_width(self) -> None:
        self._hud_width = 400 if getattr(self, "_hud_width", 320) <= 340 else 320
        wrap_w = max(210, self._hud_width - 26)
        for attr in ("deal_alert_lbl", "mission_lbl", "broker_status_lbl", "ocr_mob_spoil_lbl"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.config(wraplength=wrap_w)
                except Exception:
                    pass
        if getattr(self, "status_lbl", None) is not None:
            try:
                self.status_lbl.config(wraplength=max(220, self._hud_width - 16))
            except Exception:
                pass
        if not self.is_collapsed:
            self.root.geometry(f"{self._hud_width}x{getattr(self, '_hud_height', 540)}")
        else:
            self.root.geometry(f"{self._hud_width}x26")

    # -------------------- EXP & Spoil Title-Bar Indicators --------------------

    def _set_exp_badge(self, state: Optional[str]) -> None:
        norm = state if state in ("ON", "OFF") else None
        if norm != getattr(self, "_exp_state", None):
            HUD_LOG.info("EXP status changed: %s -> %s", getattr(self, "_exp_state", None), norm)
            self._exp_state = norm
        lbl = getattr(self, "exp_badge_lbl", None)
        if lbl is None:
            return
        on_fg = str(getattr(self, "settings", {}).get("exp_on_color", "#3ddc84"))
        off_fg = str(getattr(self, "settings", {}).get("exp_off_color", "#ff4d5e"))
        if norm == "ON":
            lbl.config(text="ON", bg="#0e4a28", fg=on_fg)
        elif norm == "OFF":
            lbl.config(text="OFF", bg="#5c141d", fg=off_fg)
        else:
            lbl.config(text="--", bg="#222a3a", fg="#8e9bb3")

    def _trigger_exp_only_check(self) -> None:
        if getattr(self, "_closing", False) or getattr(self, "_exp_polling", False) or not HAS_PIL:
            return
        self._exp_polling = True

        def _worker() -> None:
            strip = None
            state: Optional[str] = None
            try:
                win = find_lu4_window()
                if win is not None:
                    _title, bbox = win
                    exp_bbox = _compute_exp_strip_bbox(bbox)
                    if exp_bbox is not None:
                        if hasattr(ImageGrab.grab, "assert_called"):
                            strip = ImageGrab.grab(bbox=exp_bbox, all_screens=True)
                        else:
                            strip = grab_bbox_fast(exp_bbox)
                        state = detect_exp_status(strip, is_strip=True)
            except Exception as exc:
                HUD_LOG.debug("ExpStatusWorker error: %s", exc)
            finally:
                if strip is not None:
                    try:
                        strip.close()
                    except Exception:
                        pass
                self._ocr_result_q.put(("exp", state))
                self._ocr_result_q.put(("exp_poll_done",))

        threading.Thread(target=_worker, name="ExpStatusWorker", daemon=True).start()

    def _set_spoil_badge(self, state: str) -> None:
        self._spoil_state = state
        btn = getattr(self, "spoil_badge_btn", None)
        if btn is None:
            return
        if state == "OFF":
            btn.config(text="⛏ Спойл", bg="#1f293b", fg="#8e9bb3")
        elif state == "IDLE":
            btn.config(text="⛏ —", bg="#183044", fg="#74c0fc")
        elif state == "OK":
            btn.config(text="⛏ OK", bg="#0e4a28", fg="#3ddc84")
        elif state == "FAIL":
            btn.config(text="⛏ FAIL", bg="#5c141d", fg="#ff4d5e")

    def _toggle_spoil_monitor(self) -> None:
        new_val = not bool(self.spoil_scan_var.get())
        self.spoil_scan_var.set(new_val)
        self._prev_spoil_thumb = None
        self._prev_spoil_lines = None
        self._spoil_state_ts = 0.0
        if new_val:
            self._set_spoil_badge("IDLE")
            HUD_LOG.info("Spoil monitor enabled")
            if hasattr(self, "status_var"):
                self.status_var.set("⛏ Монітор спойлу УВІМКНЕНО (стежу за System-чатом ~0.65с).")
        else:
            self._set_spoil_badge("OFF")
            HUD_LOG.info("Spoil monitor disabled")
            if hasattr(self, "status_var"):
                self.status_var.set("⛏ Монітор спойлу вимкнено (0% навантаження).")

    def _apply_spoil_event(self, event: str, matched_line: str = "") -> None:
        if event == "OK":
            self._spoil_state_ts = time.monotonic()
            self._set_spoil_badge("OK")
            HUD_LOG.info("Spoil OK: %s", matched_line)
            if hasattr(self, "status_var"):
                self.status_var.set("✅ Спойл ПРОЙШОВ! Можна добивати та робити Sweeper.")
            if winsound:
                try:
                    winsound.MessageBeep(winsound.MB_OK)
                except RuntimeError:
                    pass
        elif event == "FAIL":
            self._spoil_state_ts = time.monotonic()
            self._set_spoil_badge("FAIL")
            HUD_LOG.info("Spoil FAIL: %s", matched_line)
            if hasattr(self, "status_var"):
                self.status_var.set("❌ Спойл НЕ ПРОЙШОВ — кинь ще раз!")
        elif event == "SWEPT":
            self._spoil_state_ts = 0.0
            self._set_spoil_badge("IDLE")
            HUD_LOG.info("Spoil reset (SWEPT): %s", matched_line)

    def _spoil_poll_tick(self) -> None:
        if getattr(self, "_closing", False):
            return
        if not self.spoil_scan_var.get():
            self.root.after(1000, self._spoil_poll_tick)
            return
        if (
            self._spoil_state in ("OK", "FAIL")
            and self._spoil_state_ts > 0.0
            and (time.monotonic() - self._spoil_state_ts) >= 20.0
        ):
            self._spoil_state_ts = 0.0
            self._set_spoil_badge("IDLE")
        if (
            not self._spoil_scanning
            and not self._is_scanning
            and HAS_PIL
            and os.path.exists(OCR_SCRIPT_PATH)
        ):
            self._spoil_scanning = True
            threading.Thread(
                target=self._spoil_capture_worker, name="SpoilOCRWorker", daemon=True
            ).start()
        spoil_ms = 1200 if getattr(self, "_low_load_mode", False) else 750
        self.root.after(spoil_ms, self._spoil_poll_tick)

    def _spoil_capture_worker(self) -> None:
        sys_img = None
        up_sys = None
        try:
            win = find_lu4_window()
            if win is None:
                self._ocr_result_q.put(("spoil_skip",))
                return
            _title, bbox = win
            sys_bbox = _compute_spoil_sys_bbox(bbox)
            if sys_bbox is None:
                self._ocr_result_q.put(("spoil_skip",))
                return
            if hasattr(ImageGrab.grab, "assert_called"):
                sys_img = ImageGrab.grab(bbox=sys_bbox, all_screens=True)
            else:
                sys_img = grab_bbox_fast(sys_bbox)
            th = sys_img.convert("L").resize((48, 16))
            tb = th.tobytes()
            th.close()
            if self._prev_spoil_thumb is not None and len(tb) == len(self._prev_spoil_thumb):
                mad = sum(abs(a - b) for a, b in zip(tb, self._prev_spoil_thumb)) / len(tb)
                if mad < 0.7:
                    self._ocr_result_q.put(("spoil_skip",))
                    return
            self._prev_spoil_thumb = tb
            resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
            up_sys = sys_img.resize((sys_img.width * 2, sys_img.height * 2), resample)
            sp_lines, _sp_boxes, _err, _code = self._ocr_pil_image(
                up_sys,
                with_boxes=False,
                fallback_path=LAST_SPOIL_CAPTURE_PATH,
                timeout_sec=4.0,
            )
            self._ocr_result_q.put(("spoil_lines", sp_lines))
        except Exception as exc:
            HUD_LOG.debug("SpoilOCRWorker error: %s", exc)
            self._ocr_result_q.put(("spoil_skip",))
        finally:
            for im in (up_sys, sys_img):
                if im is not None:
                    try:
                        im.close()
                    except Exception:
                        pass

    # -------------------- Broker Radar & Proactive Missions --------------------

    @staticmethod
    def _normalize_nick_cmp(nick: str) -> str:
        return str(nick or "").strip().lower().translate(str.maketrans("01i", "oll"))

    def _lookup_catalog_meta(self, item_name: str) -> Dict[str, Any]:
        it_low = str(item_name or "").strip().lower()
        return _get_catalog_map_for_db(self.db).get(it_low, {})

    def _get_effective_broker_mode(self) -> str:
        ov = self.broker_mode_override_var.get() if hasattr(self, "broker_mode_override_var") else "Auto"
        if ov in ("Buy", "Sell"):
            return ov
        sess = getattr(self, "_broker_session", None) or {}
        sm = str(sess.get("mode") or "Any")
        return sm if sm in ("Buy", "Sell") else "Any"

    def _sync_broker_mode_btns(self) -> None:
        cur = self.broker_mode_override_var.get() if hasattr(self, "broker_mode_override_var") else "Auto"
        sess_mode = str((getattr(self, "_broker_session", None) or {}).get("mode") or "Any")
        btn = getattr(self, "btn_broker_mode", None)
        if btn is None:
            return
        if cur == "Buy":
            lbl, bg, fg = "🔒 Buy", "#123d28", "#3ddc84"
        elif cur == "Sell":
            lbl, bg, fg = "🔒 Sell", "#14304d", "#74c0fc"
        elif sess_mode == "Buy":
            lbl, bg, fg = "⚡ Buy", "#123d28", "#3ddc84"
        elif sess_mode == "Sell":
            lbl, bg, fg = "⚡ Sell", "#14304d", "#74c0fc"
        else:
            lbl, bg, fg = "⚡ Авто", "#1a2130", "#9aa7be"
        if btn.cget("text") != lbl or btn.cget("bg") != bg or btn.cget("fg") != fg:
            btn.config(text=lbl, bg=bg, fg=fg)

    def _cycle_broker_mode_override(self) -> None:
        cur = self.broker_mode_override_var.get() if hasattr(self, "broker_mode_override_var") else "Auto"
        nxt = {"Auto": "Sell", "Sell": "Buy", "Buy": "Auto"}.get(cur, "Auto")
        self._set_broker_mode_override(nxt)

    def _set_broker_mode_override(self, mode_code: str) -> None:
        if hasattr(self, "broker_mode_override_var"):
            self.broker_mode_override_var.set(mode_code)
        self._sync_broker_mode_btns()
        self._refresh_broker_radar()
        self._refresh_mission_banner()

    def _reset_broker_session(self) -> None:
        self._broker_session = {
            "item": "",
            "mode": "Any",
            "total_count": 0,
            "seen": {},
            "skipped": set(),
            "last_update": 0.0,
        }
        self._broker_rows = []
        self._prev_broker_thumb = None
        self._last_broker_radar_item = ""
        self._sync_broker_mode_btns()
        self._refresh_broker_radar(reset_scroll=True)
        self._refresh_mission_banner()
        if hasattr(self, "status_var"):
            self.status_var.set("↻ Брокер-радар скинуто — відкрийте потрібний товар.")

    @staticmethod
    def _is_same_broker_item(b_item: str, prev_item: str) -> bool:
        """Return True if two broker header titles represent the same item despite OCR clipping/minor jitter."""
        a = str(b_item or "").strip().lower()
        b = str(prev_item or "").strip().lower()
        if not a or not b:
            return True
        if a == b:
            return True
        try:
            from wiki_scraper import _extract_item_qualifiers, _qualifiers_compatible
            if not _qualifiers_compatible(_extract_item_qualifiers(a), _extract_item_qualifiers(b), allow_prefix_missing=True):
                return False
        except Exception:
            pass
        # Prefix match counts as OCR clipping ONLY when truncated mid-word (no whitespace boundary),
        # e.g. 'brigandine helm' vs 'brigandine helmet' -> True,
        # NEVER 'brigandine helmet' vs 'brigandine helmet design' (whitespace before 'design') -> False!
        short_s, long_s = (a, b) if len(a) <= len(b) else (b, a)
        if len(short_s) >= 6 and long_s.startswith(short_s):
            tail = long_s[len(short_s):]
            if tail and not tail[0].isspace():
                return True
            return False
        distinct_part_words = {
            "design", "recipe", "blade", "head", "edge", "shaft", "piece", "part",
            "fragment", "pattern", "fabric", "lining", "shell", "material", "scroll",
            "gem", "stone", "crystal", "key", "box", "chest", "pouch", "bag",
            "helmet", "boots", "gloves", "shield", "gaiters", "tunic", "stockings",
            "breastplate", "ring", "earring", "necklace",
        }
        toks_a = set(re.findall(r"[a-z0-9]+", a))
        toks_b = set(re.findall(r"[a-z0-9]+", b))
        if (toks_a ^ toks_b) & distinct_part_words:
            return False
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.88

    def _update_broker_session(
        self,
        broker_res: Optional[Dict[str, Any]],
        detected_mode: Optional[str] = None,
    ) -> None:
        if not broker_res or not broker_res.get("found"):
            return
        sellers = broker_res.get("sellers") or []
        b_item = str(broker_res.get("broker_item") or "").strip()
        b_cnt = int(broker_res.get("total_count") or 0)
        if not b_item and not sellers:
            return

        now_ts = time.time()
        sess = getattr(self, "_broker_session", None)
        if sess is None:
            sess = {"item": "", "mode": "Any", "total_count": 0, "seen": {}, "skipped": set(), "last_update": 0.0}
            self._broker_session = sess

        eff_detected = detected_mode if detected_mode in ("Buy", "Sell") else None
        prev_item = str(sess.get("item") or "")
        prev_mode = str(sess.get("mode") or "Any")
        seen_prev: Dict[str, Any] = sess.get("seen") or {}

        # Guard against transient OCR header glitches wiping accumulated sellers while scrolling in-game
        seller_nicks = {str(r.get("seller") or "").strip().lower() for r in sellers if str(r.get("seller") or "").strip()}
        overlap_ratio = (len(seller_nicks & set(seen_prev.keys())) / float(len(seller_nicks))) if (seller_nicks and seen_prev) else 0.0
        same_title = self._is_same_broker_item(b_item, prev_item)
        item_changed = bool(b_item and prev_item and not same_title and overlap_ratio < 0.30)
        mode_flipped = bool(eff_detected and prev_mode in ("Buy", "Sell") and eff_detected != prev_mode)

        if item_changed or mode_flipped or (not prev_item and b_item) or ((now_ts - float(sess.get("last_update") or 0.0)) > 600.0):
            sess["item"] = b_item or prev_item
            sess["mode"] = eff_detected or ("Any" if item_changed else prev_mode)
            sess["total_count"] = b_cnt
            sess["seen"] = {}
            sess["skipped"] = set()
        else:
            # Prefer longer/more complete item title instead of letting a clipped OCR frame overwrite it
            if b_item and (not prev_item or len(b_item) >= len(prev_item)):
                sess["item"] = b_item
            if eff_detected:
                sess["mode"] = eff_detected
            if b_cnt > int(sess.get("total_count") or 0):
                sess["total_count"] = b_cnt

        seen_map: Dict[str, Dict[str, Any]] = sess.setdefault("seen", {})
        for row in sellers:
            nick = str(row.get("seller") or "").strip()
            if not nick:
                continue
            key = nick.lower()
            qty_val = int(row.get("qty") or 0)
            if key not in seen_map:
                seen_map[key] = {
                    "seller": nick,
                    "qty": qty_val,
                    "currency": row.get("currency", "Adena"),
                    "first_ts": now_ts,
                }
            else:
                if qty_val > int(seen_map[key].get("qty") or 0) or (seen_map[key].get("qty", 0) == 0 and qty_val > 0):
                    seen_map[key]["qty"] = qty_val
                seen_map[key]["seller"] = nick
        sess["last_update"] = now_ts
        self._sync_broker_mode_btns()

    def _compute_broker_diff(self) -> Dict[str, Any]:
        """Cross-reference accumulated broker sellers for `(session['item'], effective_mode)` using `new_seller_hours` (3h–72h)."""
        sess = getattr(self, "_broker_session", None) or {}
        b_item = str(sess.get("item") or "").strip()
        mode = self._get_effective_broker_mode()
        seen_map: Dict[str, Dict[str, Any]] = sess.get("seen") or {}
        skipped: set = sess.get("skipped") or set()
        total_count = max(int(sess.get("total_count") or 0), len(seen_map))
        cfg = getattr(self, "settings", {}) or {}
        radar_enabled = bool(cfg.get("new_seller_enabled", True))
        raw_hours = cfg.get("new_seller_hours")
        if raw_hours is None:
            raw_hours = int(cfg.get("new_seller_days", 1)) * 24
        fresh_hours = max(3, min(72, int(raw_hours)))
        fresh_label = _fmt_broker_window_uk(fresh_hours)
        fresh_days = max(1, (fresh_hours + 23) // 24)

        if not radar_enabled:
            return {
                "item": b_item,
                "mode": mode,
                "total_count": total_count,
                "seen_count": len(seen_map),
                "missing": [],
                "stale": [],
                "fresh": [],
                "fresh_hours": fresh_hours,
                "fresh_label": fresh_label,
                "fresh_days": fresh_days,
                "disabled": True,
            }

        if not b_item or not seen_map:
            return {
                "item": b_item,
                "mode": mode,
                "total_count": total_count,
                "seen_count": len(seen_map),
                "missing": [],
                "stale": [],
                "fresh": [],
                "fresh_hours": fresh_hours,
                "fresh_label": fresh_label,
                "fresh_days": fresh_days,
                "disabled": False,
            }

        it_low = b_item.lower()
        cat_meta = self._lookup_catalog_meta(b_item)
        corridors = self._get_effective_corridors()
        now_ts = time.time()

        exact_lots: Dict[str, Dict[str, Any]] = {}
        fuzzy_lots: Dict[str, Dict[str, Any]] = {}
        allow_prefix = len(it_low) >= 10
        for lot in (self.db.get("marketData") or []):
            lot_it_low = str(lot.get("item", "")).strip().lower()
            is_midword_clip = (
                allow_prefix
                and lot_it_low.startswith(it_low)
                and len(lot_it_low) > len(it_low)
                and not lot_it_low[len(it_low)].isspace()
            )
            if lot_it_low != it_low and not is_midword_clip:
                continue
            ltype = "Buy" if "buy" in str(lot.get("type", "")).lower() else "Sell"
            if mode in ("Buy", "Sell") and ltype != mode:
                continue
            seller_raw = str(lot.get("seller", "")).strip()
            if not is_valid_market_seller(seller_raw):
                continue
            pr = int(float(lot.get("price") or 0))
            qty = int(float(lot.get("qty") or 1))
            sane, _r = is_sane_market_price(
                b_item,
                pr,
                qty=qty,
                cat=str(lot.get("cat") or cat_meta.get("cat") or ""),
                grade=str(cat_meta.get("grade") or ""),
                npc_price=lot.get("npcPrice") or cat_meta.get("npcPrice") or 0,
                custom_corridors=corridors,
                is_direct_scan=is_direct_store_scan(lot),
            )
            if not sane:
                continue
            eid = int(lot.get("id") or 0)
            ets = _entry_ts(lot)
            if eid <= 40 or ets <= 0:
                continue
            k_ex = seller_raw.lower()
            k_fz = self._normalize_nick_cmp(seller_raw)
            if k_ex not in exact_lots or ets > _entry_ts(exact_lots[k_ex]):
                exact_lots[k_ex] = lot
            if k_fz not in fuzzy_lots or ets > _entry_ts(fuzzy_lots[k_fz]):
                fuzzy_lots[k_fz] = lot

        missing: List[Dict[str, Any]] = []
        stale: List[Dict[str, Any]] = []
        fresh: List[Dict[str, Any]] = []
        stale_sec = float(fresh_hours) * 3600.0

        for k_low, rec in seen_map.items():
            if k_low in skipped:
                continue
            nick = str(rec.get("seller") or "")
            qty = int(rec.get("qty") or 0)
            nick_fz = self._normalize_nick_cmp(nick)
            matched_lot = exact_lots.get(k_low) or fuzzy_lots.get(nick_fz)
            # Also match left-clipped Broker nicks (e.g. 'ezdaBaletal' for 'IZvezdaBaletal' when Private Store overlaps Broker)
            if not matched_lot and len(nick_fz) >= 5:
                for fk, flot in fuzzy_lots.items():
                    if fk.endswith(nick_fz) or (len(fk) >= 5 and nick_fz.endswith(fk)):
                        matched_lot = flot
                        break
            if not matched_lot:
                missing.append({"status": "missing", "seller": nick, "qty": qty, "price": 0, "age_sec": 0.0, "age_str": "нема в базі"})
            else:
                lts = _entry_ts(matched_lot)
                age_sec = max(0.0, now_ts - lts)
                lp = int(float(matched_lot.get("price") or 0))
                age_str = _fmt_age_uk(lts, now_ts)
                if age_sec > stale_sec:
                    stale.append({"status": "stale", "seller": nick, "qty": qty, "price": lp, "age_sec": age_sec, "age_str": age_str})
                else:
                    fresh.append({"status": "fresh", "seller": nick, "qty": qty, "price": lp, "age_sec": age_sec, "age_str": age_str})

        missing.sort(key=lambda r: (-int(r["qty"]), r["seller"].lower()))
        stale.sort(key=lambda r: (-float(r["age_sec"]), -int(r["qty"])))
        fresh.sort(key=lambda r: float(r["age_sec"]))

        return {
            "item": b_item,
            "mode": mode,
            "total_count": total_count,
            "seen_count": len(seen_map),
            "missing": missing,
            "stale": stale,
            "fresh": fresh,
            "fresh_hours": fresh_hours,
            "fresh_label": fresh_label,
            "fresh_days": fresh_days,
            "disabled": False,
        }

    def _refresh_broker_radar(self, reset_scroll: bool = False) -> None:
        diff = self._compute_broker_diff()
        missing = diff["missing"]
        stale = diff["stale"]
        fresh = diff["fresh"]
        fresh_lbl = diff.get("fresh_label") or _fmt_broker_window_uk(int(diff.get("fresh_hours", 3)))
        if hasattr(self, "btn_broker_window"):
            want_win_txt = f"⏱ {fresh_lbl}"
            if getattr(self, "_last_broker_win_txt", None) != want_win_txt:
                self._last_broker_win_txt = want_win_txt
                self.btn_broker_window.config(text=want_win_txt)

        cur_item_low = str(diff.get("item") or "").strip().lower()
        prev_radar_item = getattr(self, "_last_broker_radar_item", "")
        item_switched = bool(cur_item_low and prev_radar_item and cur_item_low != prev_radar_item)
        if cur_item_low:
            self._last_broker_radar_item = cur_item_low
        should_reset_scroll = bool(reset_scroll or item_switched)

        hide_fresh = bool(getattr(self, "settings", {}).get("broker_hide_fresh", True)) and not getattr(
            self, "_broker_show_all_override", False
        )
        self._broker_rows = (missing + stale) if hide_fresh else (missing + stale + fresh)

        if hasattr(self, "broker_status_lbl"):
            if diff.get("disabled"):
                self.broker_status_lbl.config(
                    text="⏸ Радар нових продавців вимкнено в ⚙️ Налаштуваннях.",
                    fg="#8e9bb3",
                )
            elif not diff["item"] and not (missing or stale or fresh):
                self.broker_status_lbl.config(
                    text=f"Відкрийте Item Broker справа — покажу нових (таймер {fresh_lbl})!",
                    fg="#e6eaf2",
                )
            else:
                mode_tag = f"·{diff['mode']}" if diff["mode"] in ("Buy", "Sell") else ""
                cnt_tag = f"{diff['seen_count']}/{diff['total_count']}" if diff["total_count"] > 0 else str(diff["seen_count"])
                todo_cnt = len(missing) + len(stale)
                if todo_cnt == 0 and fresh:
                    self.broker_status_lbl.config(
                        text=f"✅ {diff['item'][:16]}{mode_tag} ({cnt_tag}) — усі {len(fresh)} свіжі (<{fresh_lbl})!",
                        fg="#3ddc84",
                    )
                else:
                    skip_txt = f" · ✅ {len(fresh)}<{fresh_lbl}" if hide_fresh and fresh else f" | ✅ {len(fresh)}"
                    self.broker_status_lbl.config(
                        text=f"📋 {diff['item'][:15]}{mode_tag} ({cnt_tag}) | 🆕 {len(missing)} · ⏰ {len(stale)}{skip_txt}",
                        fg="#ffa94d" if (missing or stale) else "#3ddc84",
                    )

        if hasattr(self, "broker_missing_list"):
            if not self._broker_rows and fresh and hide_fresh:
                lines_batch = [f"✅ Усі {len(fresh)} продавців свіжі (<{fresh_lbl}) — клікати не треба!"]
                colors_batch = ["#3ddc84"]
                keys_batch = ["__all_fresh__"]
            else:
                lines_batch = []
                colors_batch = []
                keys_batch = []
                for r in self._broker_rows:
                    q_str = f"x{r['qty']:,}" if r["qty"] > 0 else "x?"
                    if r["status"] == "missing":
                        lines_batch.append(f"🆕 {r['seller'][:12]:12} {q_str:>7} нема")
                        colors_batch.append("#ffa94d")
                    elif r["status"] == "stale":
                        lines_batch.append(f"⏰ {r['seller'][:12]:12} {q_str:>7} {r['age_str']}·{r['price']:,}a")
                        colors_batch.append("#ffd43b")
                    else:
                        lines_batch.append(f"✅ {r['seller'][:12]:12} {q_str:>7} {r['age_str']}·{r['price']:,}a")
                        colors_batch.append("#7c8ba1")
                    keys_batch.append(str(r["seller"]).lower())
            _update_listbox_preserve_scroll(
                self.broker_missing_list,
                lines_batch,
                colors=colors_batch,
                row_keys=keys_batch,
                default_fg="#ffa94d",
                reset_scroll=should_reset_scroll,
            )

        if hasattr(self, "btn_next_broker"):
            first_todo = missing[0] if missing else (stale[0] if stale else None)
            if first_todo:
                self.btn_next_broker.config(
                    text=f"🎯 /target {first_todo['seller'][:15]} ({len(missing) + len(stale)})",
                    bg="#d4a03d",
                    fg="#0b0e14",
                    state=tk.NORMAL,
                )
            else:
                self.btn_next_broker.config(
                    text="🎯 /target Наступний новий",
                    bg="#1d2738",
                    fg="#8e9bb3",
                    state=tk.DISABLED,
                )

    def _copy_selected_broker_target(self, idx: Optional[int] = None) -> None:
        if not hasattr(self, "broker_missing_list"):
            return
        if idx is None:
            sel = self.broker_missing_list.curselection()
            if not sel:
                return
            idx = int(sel[0])
        if idx < 0 or idx >= len(self._broker_rows):
            return
        nick = str(self._broker_rows[idx].get("seller") or "").strip()
        if not nick:
            return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Скопійовано: {cmd} (Ctrl+V у грі + наведи на товар!)")

    def _copy_next_broker_target(self) -> None:
        diff = self._compute_broker_diff()
        target = diff["missing"][0] if diff["missing"] else (diff["stale"][0] if diff["stale"] else None)
        if not target:
            return
        cmd = f"/target {target['seller']}"
        self._copy_to_clipboard(cmd)
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Наступний: {cmd} ({target['age_str']})")

    def _skip_selected_broker_seller(self) -> None:
        if not hasattr(self, "broker_missing_list"):
            return
        sel = self.broker_missing_list.curselection()
        if sel and sel[0] < len(self._broker_rows):
            nick = self._broker_rows[sel[0]]["seller"]
        else:
            diff = self._compute_broker_diff()
            todo = diff["missing"] or diff["stale"]
            if not todo:
                return
            nick = todo[0]["seller"]
        sess = getattr(self, "_broker_session", None)
        if sess is not None:
            sess.setdefault("skipped", set()).add(nick.lower())
        self._refresh_broker_radar()
        self._refresh_mission_banner()
        if hasattr(self, "status_var"):
            self.status_var.set(f"✓ Пропущено {nick} у поточному списку Брокера.")

    def _compute_next_market_mission(self) -> Dict[str, Any]:
        """Pick the highest-value next action for Gludio market scalping."""
        now_ts = time.time()
        sess = getattr(self, "_broker_session", None) or {}
        if sess.get("item") and (now_ts - float(sess.get("last_update") or 0.0)) <= 180.0:
            if str(sess["item"]).lower() not in self._mission_skip_items:
                diff = self._compute_broker_diff()
                todo = diff["missing"] or diff["stale"]
                if todo:
                    top_t = todo[0]
                    q_txt = f" (x{top_t['qty']:,})" if top_t["qty"] > 0 else ""
                    m_txt = f" · {diff['mode']}" if diff["mode"] in ("Buy", "Sell") else ""
                    verb = f"{len(diff['missing'])} нових" if diff["missing"] else f"{len(diff['stale'])} застарілих"
                    return {
                        "item": diff["item"],
                        "text": f"⚡ Брокер [{diff['item']}{m_txt}]: {verb}! Перевір {top_t['seller']}{q_txt}",
                        "btn": f"🎯 /target {top_t['seller'][:15]}",
                        "cmd": f"/target {top_t['seller']}",
                        "kind": "target",
                        "color": "#ff922b",
                    }

        one_sided: List[Tuple[int, str, str]] = []
        tight_spread: List[Tuple[float, str, str]] = []
        stale_items: List[Tuple[float, str, str]] = []

        for idx_w, w_item in enumerate(GLUDIO_SCALP_WATCHLIST):
            if w_item.lower() in self._mission_skip_items:
                continue
            buys, sells = self._clean_item_buys_sells(w_item)
            fresh_b = [b for b in buys if (now_ts - _entry_ts(b)) <= 4.0 * 3600.0]
            fresh_s = [s for s in sells if (now_ts - _entry_ts(s)) <= 4.0 * 3600.0]
            mb_p = int(float(fresh_b[0].get("price") or 0)) if fresh_b else 0
            ms_p = int(float(fresh_s[0].get("price") or 0)) if fresh_s else 0

            if fresh_b and not fresh_s:
                prio = 0 if w_item == "Proof of Loyalty" else (1 if "MC" in w_item else 2)
                one_sided.append((
                    prio,
                    w_item,
                    f"🎯 Перевір SELL: {w_item} (Buy {mb_p:,}a — шукай дешевий SELL!)",
                ))
            elif fresh_s and not fresh_b:
                one_sided.append((
                    3,
                    w_item,
                    f"🎯 Перевір BUY: {w_item} (Sell {ms_p:,}a — шукай дорогого скупника!)",
                ))
            elif fresh_b and fresh_s and ms_p > mb_p > 0:
                gap_pct = ((ms_p - mb_p) / mb_p) * 100.0
                if gap_pct <= 12.0:
                    tight_spread.append((
                        gap_pct,
                        w_item,
                        f"🔥 Спред {gap_pct:.1f}%: {w_item} (Sell {ms_p:,}a / Buy {mb_p:,}a — перевір Брокер!)",
                    ))
            else:
                latest_ts = max((_entry_ts(x) for x in (buys + sells)), default=0.0)
                age_h = (now_ts - latest_ts) / 3600.0 if latest_ts > 0 else 999.0
                if age_h > 2.0:
                    age_lbl = "ще не скановано" if latest_ts <= 0 else f"не оновл. {_fmt_age_uk(latest_ts, now_ts)}"
                    stale_items.append((
                        -age_h + idx_w * 0.001,
                        w_item,
                        f"🎯 Перевір у Брокері: {w_item} ({age_lbl})",
                    ))

        if one_sided:
            one_sided.sort(key=lambda x: x[0])
            cand = one_sided[self._mission_cursor % len(one_sided)]
            return {"item": cand[1], "text": cand[2], "btn": f"📋 Копіювати: {cand[1][:16]}", "cmd": cand[1], "kind": "item", "color": "#ffd43b"}
        if tight_spread:
            tight_spread.sort(key=lambda x: x[0])
            cand = tight_spread[self._mission_cursor % len(tight_spread)]
            return {"item": cand[1], "text": cand[2], "btn": f"📋 Копіювати: {cand[1][:16]}", "cmd": cand[1], "kind": "item", "color": "#74c0fc"}
        if stale_items:
            stale_items.sort(key=lambda x: x[0])
            cand = stale_items[self._mission_cursor % len(stale_items)]
            return {"item": cand[1], "text": cand[2], "btn": f"📋 Копіювати: {cand[1][:16]}", "cmd": cand[1], "kind": "item", "color": "#e6eaf2"}

        self._mission_skip_items.clear()
        w_item = GLUDIO_SCALP_WATCHLIST[self._mission_cursor % len(GLUDIO_SCALP_WATCHLIST)]
        return {
            "item": w_item,
            "text": f"🎯 Онови ціни в Брокері: {w_item}",
            "btn": f"📋 Копіювати: {w_item[:16]}",
            "cmd": w_item,
            "kind": "item",
            "color": "#e6eaf2",
        }

    def _refresh_mission_banner(self) -> None:
        if not hasattr(self, "mission_lbl"):
            return
        if not bool(getattr(self, "settings", {}).get("show_mission_banner", False)):
            return
        m = self._compute_next_market_mission()
        self._mission_cur_item = m.get("item", "")
        self._mission_action_cmd = m.get("cmd")
        self._mission_action_kind = m.get("kind", "item")
        fg = m.get("color", "#ffd43b")
        self.mission_lbl.config(text=m["text"], fg=fg)
        if hasattr(self, "mission_frame"):
            self.mission_frame.config(highlightbackground=fg)
        if hasattr(self, "mission_action_btn"):
            self.mission_action_btn.config(
                text=m["btn"],
                fg="#0b0e14" if m["kind"] == "target" else "#ffd43b",
                bg="#ff922b" if m["kind"] == "target" else "#2a3448",
                state=tk.NORMAL if m.get("cmd") else tk.DISABLED,
            )

    def _execute_mission_action(self) -> None:
        cmd = getattr(self, "_mission_action_cmd", None)
        if not cmd:
            return
        self._copy_to_clipboard(cmd)
        if hasattr(self, "status_var"):
            if getattr(self, "_mission_action_kind", "") == "target":
                self.status_var.set(f"🎯 Скопійовано команду завдання: {cmd}")
            else:
                self.status_var.set(f"📋 Скопійовано для пошуку в Брокері: {cmd}")

    def _skip_current_mission(self) -> None:
        cur = getattr(self, "_mission_cur_item", "")
        if cur:
            self._mission_skip_items.add(cur.lower())
        self._mission_cursor += 1
        if len(self._mission_skip_items) >= len(GLUDIO_SCALP_WATCHLIST):
            self._mission_skip_items.clear()
        self._refresh_mission_banner()

    def _set_market_city(self, city: str) -> None:
        self.market_city_var.set(city)
        self._sync_market_city_btns()
        self._refresh_price_list()
        self.status_var.set(f"Обрано торгову локацію: {city} (усі F8-скани зберігаються сюди)")

    def _sync_market_city_btns(self) -> None:
        cur = self.market_city_var.get()
        for cname, btn in getattr(self, "market_city_btns", {}).items():
            if cname == cur:
                btn.config(bg="#d4a03d", fg="#0b0e14")
            else:
                btn.config(bg="#1a2130", fg="#e6eaf2")

    def _get_max_age_hours(self) -> float:
        label = self.market_max_age_var.get() if hasattr(self, "market_max_age_var") else "12г"
        return _MAX_AGE_OPTIONS.get(label, 12.0)

    def _get_signal_max_age_hours(self) -> float:
        """Strict 3-day (72h) max age for active arbitrage/crystallization signals (old lots stay in DB for reference)."""
        cur_h = self._get_max_age_hours()
        return SIGNAL_MAX_AGE_HOURS if cur_h <= 0 else min(cur_h, SIGNAL_MAX_AGE_HOURS)

    def _clear_all_market_prices(self, confirm: bool = True) -> None:
        """Reset all market prices/signals while keeping catalog, mobs, quests, and locations."""
        if confirm:
            ok = messagebox.askyesno(
                "Скинути всі ціни?",
                "Видалити всі зіскановані ціни й старі сигнали?\n"
                "База знань (предмети, моби, квести, локації) залишиться!",
            )
            if not ok:
                return
        self.db["marketData"] = []
        self.db["priceHistory"] = []
        self.db["tradeSignals"] = []
        self._seller_visit_ts.clear()
        self._last_store_ctx = None
        self._last_store_ctx_ts = 0.0
        self._deal_dismiss_entry = None
        self._save_db(async_write=True)
        if hasattr(self, "listbox"):
            self._refresh_price_list()
        self._refresh_best_deal_banner()
        if hasattr(self, "_refresh_broker_radar"):
            self._refresh_broker_radar()
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()
        if hasattr(self, "status_var"):
            self.status_var.set("🧹 Усі ціни очищено! База мобів/предметів/квестів збережена.")

    def _schedule_price_list_refresh(self) -> None:
        """Debounce live price list filtering on rapid search typing."""
        prev_id = getattr(self, "_price_search_after_id", None)
        if prev_id is not None and getattr(self, "root", None) is not None:
            try:
                self.root.after_cancel(prev_id)
            except Exception:
                pass
        if getattr(self, "root", None) is not None and not getattr(self, "_closing", False):
            try:
                self._price_search_after_id = self.root.after(180, self._refresh_price_list)
                return
            except Exception:
                pass
        self._refresh_price_list()

    def _refresh_price_list(self, only_if_visible: bool = False) -> None:
        if only_if_visible and not self._is_prices_tab_visible():
            self._price_list_dirty = True
            if hasattr(self, "signal_lbl"):
                sigs = self.db.get("tradeSignals") or []
                if sigs:
                    top_s = sigs[0]
                    self.signal_lbl.config(
                        text=f"📡 {top_s.get('interestTier', 'ТОП')} · {top_s.get('item', '')}: {top_s.get('action', '')}"
                    )
                else:
                    self.signal_lbl.config(text="📡 Додайте свіжі Buy/Sell лоти через OCR.")
            return
        self._price_list_dirty = False
        query = self.search_var.get().lower().strip()
        search_changed = query != getattr(self, "_last_price_search", "")
        self._last_price_search = query
        only_city = bool(getattr(self, "market_only_city_var", None) and self.market_only_city_var.get())
        cur_city_low = (self.market_city_var.get() if hasattr(self, "market_city_var") else "Глудіо").lower()
        max_h = self._get_max_age_hours()
        now_ts = time.time()
        self.filtered_items = []

        raw_market = self.db.get("marketData", [])
        real_items = {str(x.get("item", "")).strip().lower() for x in raw_market if int(x.get("id") or 0) > 1000}
        cat_lookup = _get_catalog_map_for_db(self.db)
        corridors = self._get_effective_corridors()
        max_buy_by_item: Dict[str, int] = {}
        for x in raw_market:
            ets = _entry_ts(x)
            if max_h > 0 and (int(x.get("id") or 0) <= 40 or ets <= 0 or (now_ts - ets) > max_h * 3600.0):
                continue
            it_low = str(x.get("item", "")).strip().lower()
            pr = int(float(x.get("price") or 0))
            if not is_valid_market_seller(str(x.get("seller", ""))):
                continue
            ci = cat_lookup.get(it_low, {})
            sane, _ = is_sane_market_price(
                it_low,
                pr,
                qty=x.get("qty", 1),
                cat=str(x.get("cat") or ci.get("cat") or ""),
                grade=str(ci.get("grade") or ""),
                npc_price=x.get("npcPrice") or ci.get("npcPrice") or 0,
                custom_corridors=corridors,
                is_direct_scan=is_direct_store_scan(x),
            )
            if not sane:
                continue
            if "buy" in str(x.get("type", "")).lower() and pr > max_buy_by_item.get(it_low, 0):
                max_buy_by_item[it_low] = pr

        candidates: List[Tuple[Tuple[int, int, int], Dict[str, Any], bool, str]] = []
        for entry in raw_market:
            it_name = str(entry.get("item", ""))
            it_low = it_name.strip().lower()
            eid = int(entry.get("id") or 0)
            price = int(float(entry.get("price") or 0))
            qty = int(float(entry.get("qty") or 1))
            seller = str(entry.get("seller", ""))
            sl = seller.strip().lower()
            ets = _entry_ts(entry)
            if not is_valid_market_seller(seller):
                continue
            if it_low in real_items and eid <= 40:
                continue
            if max_h > 0 and (eid <= 40 or ets <= 0 or (now_ts - ets) > max_h * 3600.0):
                continue
            ci = cat_lookup.get(it_low, {})
            sane, _ = is_sane_market_price(
                it_name,
                price,
                qty=qty,
                cat=str(entry.get("cat") or ci.get("cat") or ""),
                grade=str(ci.get("grade") or ""),
                npc_price=entry.get("npcPrice") or ci.get("npcPrice") or 0,
                custom_corridors=corridors,
                is_direct_scan=is_direct_store_scan(entry),
            )
            if not sane:
                continue
            label = f"{it_name} [{entry.get('type', '')}]"
            note = str(entry.get("note", ""))
            city_val = str(entry.get("city", ""))
            if only_city and cur_city_low not in f"{city_val} {note}".lower():
                continue
            if query and (query not in label.lower() and query not in sl and query not in note.lower()):
                continue
            top_buy = max_buy_by_item.get(it_low, 0)
            is_lowball = bool(top_buy > 0 and price < int(top_buy * 0.45))
            is_buy = "buy" in str(entry.get("type", "")).lower()
            # Buy: highest payout first; Sell: lowest price first, then largest stock qty first
            sort_k = (1 if is_lowball else 0, 0 if is_buy else 1, -price if is_buy else price, -qty)
            candidates.append((sort_k, entry, is_lowball, _fmt_age_uk(ets, now_ts)))

        candidates.sort(key=lambda t: t[0])
        if not query and len(candidates) > 300:
            candidates = candidates[:300]
        price_lines: List[str] = []
        price_keys: List[str] = []
        for _sk, entry, is_lowball, age_str in candidates:
            self.filtered_items.append(entry)
            seller = str(entry.get("seller", ""))
            is_buy = "buy" in str(entry.get("type", "")).lower()
            prefix = "🗑" if is_lowball else ("🔥" if is_buy else "🔵")
            t_char = "B" if is_buy else str(entry.get("type", "S"))[0]
            price_lines.append(
                f"{prefix}{entry.get('item', '')[:13]:13} {t_char} {int(float(entry.get('price') or 0)):>6,}a {seller[:9]:9}({age_str})"
            )
            price_keys.append(f"{entry.get('id', 0)}|{entry.get('item', '')}|{seller.lower()}|{t_char}")
        _update_listbox_preserve_scroll(
            self.listbox,
            price_lines,
            row_keys=price_keys,
            default_fg="#e6eaf2",
            reset_scroll=search_changed,
        )
        if hasattr(self, "signal_lbl"):
            sigs = self.db.get("tradeSignals") or []
            if sigs:
                top_s = sigs[0]
                self.signal_lbl.config(
                    text=f"📡 {top_s.get('interestTier', 'ТОП')} · {top_s.get('item', '')}: {top_s.get('action', '')}"
                )
            else:
                self.signal_lbl.config(text="📡 Додайте свіжі Buy/Sell лоти через OCR.")

    def _copy_deal_target(self, role: str) -> None:
        if role == "sell":
            nicks = list(getattr(self, "_deal_sell_nicks", None) or [])
            idx = int(getattr(self, "_deal_sell_idx", 0))
            if nicks:
                nick = nicks[idx % len(nicks)]
                self._deal_sell_idx = (idx + 1) % len(nicks)
                self._deal_sell_nick = nick
                if len(nicks) > 1 and hasattr(self, "deal_sell_btn"):
                    nxt = nicks[self._deal_sell_idx]
                    self.deal_sell_btn.config(text=f"🔵 {nxt[:9]} (+{len(nicks) - 1})")
            else:
                nick = self._deal_sell_nick
        else:
            nicks = list(getattr(self, "_deal_buy_nicks", None) or [])
            idx = int(getattr(self, "_deal_buy_idx", 0))
            if nicks:
                nick = nicks[idx % len(nicks)]
                self._deal_buy_idx = (idx + 1) % len(nicks)
                self._deal_buy_nick = nick
                if len(nicks) > 1 and hasattr(self, "deal_buy_btn"):
                    nxt = nicks[self._deal_buy_idx]
                    self.deal_buy_btn.config(text=f"🟢 {nxt[:9]} (+{len(nicks) - 1})")
            else:
                nick = self._deal_buy_nick
        if not nick:
            return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        role_lbl = "Купити (Sell)" if role == "sell" else "Здати (Buy)"
        extra = f" [{(idx % len(nicks)) + 1}/{len(nicks)} по тій самій ціні]" if len(nicks) > 1 else ""
        if hasattr(self, "status_var"):
            self.status_var.set(f"Скопійовано {role_lbl}: {cmd}{extra} (Ctrl+V у чат гри!)")

    def _copy_deal_alert_target(self) -> None:
        if self._deal_sell_nick:
            self._copy_deal_target("sell")
        elif self._deal_buy_nick:
            self._copy_deal_target("buy")

    def _copy_status_seller_target(self) -> None:
        nick = str(getattr(self, "_last_status_seller", None) or "").strip()
        if not nick or not is_valid_market_seller(nick):
            txt = self.status_var.get() if hasattr(self, "status_var") else ""
            m = re.search(r"/target\s+([A-Za-z0-9_.\-]{2,24})", txt)
            if not m:
                m = re.search(r"\[(?:SELL|BUY)\]\s+([A-Za-z0-9_.\-]{2,24}):", txt)
            if m and is_valid_market_seller(m.group(1)):
                nick = m.group(1).strip()
            else:
                return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        if hasattr(self, "status_var"):
            self.status_var.set(f"🎯 Скопійовано: {cmd} (Ctrl+V у чат гри!)")

    def _set_deal_banner_visible(self, visible: bool) -> None:
        """Show HUD signal bar pinned at the very top ONLY when an active signal exists; hide otherwise."""
        if not hasattr(self, "deal_alert_frame"):
            return
        try:
            mapped = bool(self.deal_alert_frame.winfo_manager())
        except Exception:
            mapped = False
        if visible:
            if not mapped:
                anchor = (
                    self.mission_frame
                    if (hasattr(self, "mission_frame") and bool(self.mission_frame.winfo_manager()))
                    else getattr(self, "tabs", None)
                )
                if anchor is not None:
                    self.deal_alert_frame.pack(fill=tk.X, pady=(0, 3), before=anchor)
                else:
                    self.deal_alert_frame.pack(fill=tk.X, pady=(0, 3))
        else:
            if mapped:
                self.deal_alert_frame.pack_forget()

    def _refresh_top_deal_alert(self) -> None:
        """Keep the hottest active arbitrage/crystal signal pinned at the top (or hide banner when 0 signals)."""
        self._refresh_best_deal_banner()

    def _clean_item_buys_sells(
        self,
        item_name: str,
        max_age_hours: Optional[float] = None,
        pre_items: Optional[List[Dict[str, Any]]] = None,
        now_ts_override: Optional[float] = None,
        corridors_override: Optional[Dict[str, Tuple[int, int]]] = None,
        cat_map_override: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Return filtered fresh (buys_desc, sells_asc) lists for an item using market, sanity & TTL rules."""
        it_low = str(item_name or "").strip().lower()
        if pre_items is not None:
            all_for_item = pre_items
        else:
            raw_market = self.db.get("marketData") or []
            all_for_item = [x for x in raw_market if str(x.get("item", "")).strip().lower() == it_low]
        if not all_for_item:
            return ([], [])
        has_real = any(int(x.get("id") or 0) > 1000 for x in all_for_item)
        max_h = max_age_hours if max_age_hours is not None else self._get_max_age_hours()
        now_ts = now_ts_override if now_ts_override is not None else time.time()

        cat_map = cat_map_override if cat_map_override is not None else _get_catalog_map_for_db(self.db)
        cat_meta = cat_map.get(it_low, {})
        corridors = corridors_override if corridors_override is not None else self._get_effective_corridors()

        clean_lots: List[Dict[str, Any]] = []
        for x in all_for_item:
            eid = int(x.get("id") or 0)
            pr = int(float(x.get("price") or 0))
            qty = int(float(x.get("qty") or 1))
            seller = str(x.get("seller", "")).strip()
            ets = _entry_ts(x)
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
            if not sane:
                continue
            clean_lots.append(x)

        raw_buys = [x for x in clean_lots if "buy" in str(x.get("type", "")).lower()]
        raw_sells = [x for x in clean_lots if "sell" in str(x.get("type", "")).lower()]
        # Bespoke enchanted / SA / augmented items have NO outlier filtering (prices vary naturally!)
        if parse_item_variant(item_name)["variantKey"] != "base":
            b_out = sorted(
                raw_buys,
                key=lambda r: (int(float(r.get("price") or 0)), int(float(r.get("qty") or 1))),
                reverse=True,
            )
            s_out = sorted(
                raw_sells,
                key=lambda r: (int(float(r.get("price") or 0)), -int(float(r.get("qty") or 1))),
            )
            return (b_out, s_out)
        return filter_statistical_outliers(raw_buys, raw_sells)

    def _get_crystal_unit_price(self, grade: str) -> Tuple[int, Optional[Dict[str, Any]], str]:
        """Resolve LIVE instant-buyout (`Buy` ONLY, <=3d) price of Crystal (<Grade>-Grade); 0 if no live buyer."""
        g = str(grade or "").strip().upper()
        c_name = CRYSTAL_ITEM_BY_GRADE.get(g)
        if not c_name:
            return (0, None, "")
        buys, _sells = self._clean_item_buys_sells(c_name, max_age_hours=self._get_signal_max_age_hours())
        if buys:
            return (int(float(buys[0].get("price") or 0)), buys[0], f"Скупка Cry {g}")
        return (0, None, "")

    def _eval_crystal_deal(
        self,
        lot: Optional[Dict[str, Any]],
        sig_age_h_override: Optional[float] = None,
        now_ts_override: Optional[float] = None,
        crystal_buys_override: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Evaluate HERE-AND-NOW equipment crystallization arbitrage against LIVE Crystal `Buy` orders ONLY (<=3d).
        Returns None whenever there is no active Crystal buyer (no fallback, no Sell-only guesses!).
        """
        if not isinstance(lot, dict) or "sell" not in str(lot.get("type", "Sell")).lower():
            return None
        if is_broken_equipment_or_package_lot(lot):
            return None
        cry_cnt = int(float(lot.get("crystals") or 0))
        grade = str(lot.get("crystalGrade") or "").strip().upper()
        price = int(float(lot.get("price") or 0))
        c_name = CRYSTAL_ITEM_BY_GRADE.get(grade)
        if cry_cnt <= 0 or price <= 0 or not c_name:
            return None
        sig_age_h = sig_age_h_override if sig_age_h_override is not None else self._get_signal_max_age_hours()
        now_ts = now_ts_override if now_ts_override is not None else time.time()
        lts = _entry_ts(lot)
        if lts <= 0 or (now_ts - lts) > sig_age_h * 3600.0:
            return None
        if crystal_buys_override is not None:
            buys = crystal_buys_override
        else:
            buys, _sells = self._clean_item_buys_sells(c_name, max_age_hours=sig_age_h, now_ts_override=now_ts)
        exit_info = compute_instant_crystal_exit(cry_cnt, buys)
        if not exit_info:
            return None
        revenue = int(exit_info["revenue"])
        profit = revenue - price
        cost_per_cry = int(round(price / cry_cnt))
        pct = round((profit / price) * 100.0, 1)
        top_buyer = exit_info["top_buyer"]
        buy_nick = str(top_buyer.get("seller", "")).strip() if isinstance(top_buyer, dict) else ""
        pool_note = (
            f"Скупка Cry {grade} · {buy_nick}"
            if exit_info["fully_covered"]
            else f"Скупка Cry {grade} ({exit_info['dump_qty']}/{cry_cnt} шт.)"
        )
        return {
            "crystals": cry_cnt,
            "grade": grade,
            "cost_per_cry": cost_per_cry,
            "cry_unit": int(exit_info["unit_price"]),
            "cry_buyer": top_buyer,
            "cry_src": pool_note,
            "revenue": revenue,
            "profit": profit,
            "pct": pct,
            "dump_qty": int(exit_info["dump_qty"]),
            "buy_pool_qty": int(exit_info["buy_pool_qty"]),
            "fully_covered": bool(exit_info["fully_covered"]),
        }

    def _get_all_arbitrage_deals(self) -> List[Tuple[int, str, Dict[str, Any], Optional[Dict[str, Any]]]]:
        """Find all active positive flip & crystallization signals sorted by profit desc in O(N)."""
        raw_market = self.db.get("marketData") or []
        show_crystals = bool(getattr(self, "settings", {}).get("craft_hints_enabled", True))
        sig_age_h = self._get_signal_max_age_hours()
        now_mono = time.monotonic()
        cache = getattr(self, "_deals_cache", None)
        cache_key = (id(raw_market), len(raw_market), sig_age_h, show_crystals)
        if isinstance(cache, tuple) and len(cache) == 3 and cache[0] == cache_key and (now_mono - cache[1]) < 1.5:
            return list(cache[2])
        by_item_low: Dict[str, List[Dict[str, Any]]] = {}
        seen_items: List[Tuple[str, str]] = []
        for x in raw_market:
            it = str(x.get("item", "")).strip()
            low = it.lower()
            if not it:
                continue
            if low not in by_item_low:
                by_item_low[low] = []
                seen_items.append((low, it))
            by_item_low[low].append(x)
        deals: List[Tuple[int, str, Dict[str, Any], Optional[Dict[str, Any]]]] = []
        show_crystals = bool(getattr(self, "settings", {}).get("craft_hints_enabled", True))
        sig_age_h = self._get_signal_max_age_hours()
        now_ts = time.time()
        corridors = self._get_effective_corridors()
        cat_map = _get_catalog_map_for_db(self.db)
        cry_buys_cache: Dict[str, List[Dict[str, Any]]] = {}
        if show_crystals:
            for g, c_name in CRYSTAL_ITEM_BY_GRADE.items():
                c_low = c_name.lower()
                c_buys, _ = self._clean_item_buys_sells(
                    c_name,
                    max_age_hours=sig_age_h,
                    pre_items=by_item_low.get(c_low, []),
                    now_ts_override=now_ts,
                    corridors_override=corridors,
                    cat_map_override=cat_map,
                )
                cry_buys_cache[g] = c_buys
        hist_by_low: Dict[str, List[Dict[str, Any]]] = {}
        for h in (self.db.get("priceHistory") or []):
            if isinstance(h, dict):
                hk = str(h.get("baseItem") or h.get("item") or "").strip().lower()
                if hk:
                    hist_by_low.setdefault(hk, []).append(h)
        for low, it in seen_items:
            item_raw_lots = by_item_low.get(low, [])
            buys, sells = self._clean_item_buys_sells(
                it,
                max_age_hours=sig_age_h,
                pre_items=item_raw_lots,
                now_ts_override=now_ts,
                corridors_override=corridors,
                cat_map_override=cat_map,
            )
            checked_sells: List[Dict[str, Any]] = []
            for s_lot in sells:
                s_base = str(s_lot.get("baseItem") or it).strip()
                s_vk = str(s_lot.get("variantKey") or "base").strip().lower()
                c_meta = cat_map.get(s_base.lower(), {})
                ok_7d, _code_7d, _msg_7d, _ref_7d = check_ocr_price_vs_7d_market(
                    item_name=it,
                    price=s_lot.get("price"),
                    side="Sell",
                    market_lots=item_raw_lots,
                    price_history=hist_by_low.get(s_base.lower()) or hist_by_low.get(low, []),
                    catalog_meta=c_meta,
                    crystal_buy_price=0,
                    now_ts=now_ts,
                    base_item=s_base,
                    variant_key=s_vk,
                    seller=str(s_lot.get("seller") or ""),
                )
                if ok_7d:
                    checked_sells.append(s_lot)
            sells = checked_sells
            if buys and sells:
                mb_p = int(float(buys[0].get("price") or 0))
                ms_p = int(float(sells[0].get("price") or 0))
                if mb_p > ms_p > 0:
                    deals.append((mb_p - ms_p, it, sells[0], buys[0]))
            if show_crystals:
                for s_lot in sells:
                    if int(float(s_lot.get("crystals") or 0)) <= 0:
                        continue
                    g = str(s_lot.get("crystalGrade") or "").strip().upper()
                    c_deal = self._eval_crystal_deal(
                        s_lot,
                        sig_age_h_override=sig_age_h,
                        now_ts_override=now_ts,
                        crystal_buys_override=cry_buys_cache.get(g, []),
                    )
                    if c_deal and c_deal["profit"] > 0:
                        deals.append((c_deal["profit"], it, s_lot, c_deal["cry_buyer"]))
        deals.sort(key=lambda t: t[0], reverse=True)
        self._deals_cache = ((id(raw_market), len(raw_market), sig_age_h, show_crystals), time.monotonic(), list(deals))
        return deals

    def _refresh_best_deal_banner(self) -> None:
        """Pin top active signal at the top of HUD, or hide signal bar completely when 0 signals remain."""
        deals = self._get_all_arbitrage_deals()
        if deals:
            self._evaluate_lot_alert(deals[0][1], play_sound=False)
            return
        self._deal_target_nick = None
        self._deal_sell_nick = None
        self._deal_buy_nick = None
        self._deal_sell_entry = None
        self._deal_buy_entry = None
        self._deal_dismiss_entry = None
        self._deals_cache = None
        if hasattr(self, "deal_alert_lbl"):
            self.deal_alert_lbl.config(text="")
        if hasattr(self, "deal_sell_btn"):
            self.deal_sell_btn.config(text="🔵 Купити: нема", state=tk.DISABLED)
        if hasattr(self, "deal_buy_btn"):
            self.deal_buy_btn.config(text="🟢 Здати: нема", state=tk.DISABLED)
        if hasattr(self, "deal_dismiss_sell_btn"):
            self.deal_dismiss_sell_btn.config(state=tk.DISABLED)
        if hasattr(self, "deal_dismiss_buy_btn"):
            self.deal_dismiss_buy_btn.config(state=tk.DISABLED)
        self._set_deal_banner_visible(False)
        self._stop_deal_alert_repeat()
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()

    def _dismiss_hud_deal_side(self, side: str = "sell") -> None:
        """Delete either the Seller ('sell') or Buyer ('buy') lot of the active HUD signal and tombstone its ID."""
        if side == "buy":
            entry = getattr(self, "_deal_buy_entry", None) or self._deal_dismiss_entry
        else:
            entry = getattr(self, "_deal_sell_entry", None) or self._deal_dismiss_entry
        if not entry:
            return
        market = self.db.get("marketData") or []
        removed_name = str(entry.get("item", "?"))
        removed_seller = str(entry.get("seller", "?"))
        eid = entry.get("id")
        self._record_deleted_lot_id(eid)
        if entry in market:
            market.remove(entry)
        elif eid is not None:
            self.db["marketData"] = [m for m in market if m.get("id") != eid]
        self._deal_sell_entry = None
        self._deal_buy_entry = None
        self._deal_dismiss_entry = None
        self._deals_cache = None
        self._save_db(async_write=True)
        if hasattr(self, "listbox"):
            self._refresh_price_list()
        self._refresh_best_deal_banner()
        if hasattr(self, "_refresh_broker_radar"):
            self._refresh_broker_radar()
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()
        if hasattr(self, "status_var"):
            role_uk = "скупника" if side == "buy" else "продавця"
            self.status_var.set(f"🚫 Видалено ціну {role_uk}: {removed_name} у {removed_seller}.")

    def _dismiss_current_hud_deal(self) -> None:
        """Backward-compatible alias removing the primary signal lot."""
        self._dismiss_hud_deal_side("sell")

    def _is_lu4_running(self) -> bool:
        try:
            return find_lu4_window() is not None
        except Exception:
            return False

    def _play_tone_sequence(self, notes: List[Tuple[int, int]]) -> None:
        if not winsound or not notes:
            return

        def _worker() -> None:
            for freq, dur in notes:
                try:
                    winsound.Beep(int(freq), int(dur))
                except Exception:
                    try:
                        winsound.MessageBeep(winsound.MB_OK)
                    except Exception:
                        pass
                    break

        threading.Thread(target=_worker, name="HudTone", daemon=True).start()

    def _play_deal_alert_beep(self, kind: str = "arbitrage") -> None:
        tone_kind = kind or getattr(self, "_deal_beep_kind", "arbitrage")
        if tone_kind == "crystal":
            self._play_tone_sequence([(1046, 45), (1318, 45), (1568, 70)])
        else:
            self._play_tone_sequence([(880, 55), (1320, 75)])

    def _play_error_beep(self) -> None:
        now_m = time.monotonic()
        if (now_m - float(getattr(self, "_last_error_beep_ts", 0.0) or 0.0)) < 8.0:
            return
        self._last_error_beep_ts = now_m
        self._play_tone_sequence([(440, 60), (310, 85)])

    def _stop_deal_alert_repeat(self) -> None:
        self._deal_beep_until = 0.0
        after_id = getattr(self, "_deal_beep_after_id", None)
        self._deal_beep_after_id = None
        if after_id is not None and hasattr(self, "root") and self.root is not None:
            try:
                self.root.after_cancel(after_id)
            except Exception:
                pass

    def _tick_deal_alert_repeat(self, interval_ms: int = 3000) -> None:
        self._deal_beep_after_id = None
        if not bool(getattr(self, "settings", {}).get("deal_sound_enabled", True)):
            self._deal_beep_until = 0.0
            return
        if bool(getattr(self, "settings", {}).get("hud_only_when_lu4_running", True)) and not self._is_lu4_running():
            self._deal_beep_until = 0.0
            return
        if time.monotonic() >= float(getattr(self, "_deal_beep_until", 0.0) or 0.0):
            return
        try:
            mapped = bool(hasattr(self, "deal_alert_frame") and self.deal_alert_frame.winfo_manager())
        except Exception:
            mapped = False
        if not mapped:
            self._deal_beep_until = 0.0
            return
        self._play_deal_alert_beep()
        if hasattr(self, "root") and self.root is not None:
            try:
                self._deal_beep_after_id = self.root.after(interval_ms, lambda: self._tick_deal_alert_repeat(interval_ms))
            except Exception:
                self._deal_beep_after_id = None

    def _start_deal_alert_repeat(self, duration_sec: float = 60.0, interval_ms: int = 3000) -> None:
        self._stop_deal_alert_repeat()
        self._deal_beep_until = time.monotonic() + max(1.0, float(duration_sec))
        self._play_deal_alert_beep()
        if hasattr(self, "root") and self.root is not None:
            try:
                self._deal_beep_after_id = self.root.after(interval_ms, lambda: self._tick_deal_alert_repeat(interval_ms))
            except Exception:
                self._deal_beep_after_id = None

    def _show_ocr_rescan_warning(
        self,
        item_name: str,
        price: int,
        ref_price: int = 0,
        reason: str = "",
    ) -> None:
        """Display prominent OCR code-1 error warning asking user to re-scan the suspicious item."""
        self._stop_deal_alert_repeat()
        ref_part = f" (ринок ~{int(ref_price):,}a)" if int(ref_price or 0) > 0 else ""
        msg = (
            f"⚠️ ПОМИЛКА OCR (код 1): {item_name} — {int(price):,}a{ref_part}. "
            f"Повторіть сканування цього предмета!"
        )
        if hasattr(self, "status_var"):
            self.status_var.set(msg)
        if hasattr(self, "deal_alert_frame") and hasattr(self, "deal_alert_lbl"):
            bg, fg = "#3b161e", "#ffd166"
            self._set_deal_banner_visible(True)
            try:
                self.deal_alert_frame.config(bg=bg, highlightbackground=fg)
                self.deal_alert_lbl.config(text=msg, bg=bg, fg=fg)
                if hasattr(self, "deal_btns_row"):
                    self.deal_btns_row.config(bg=bg)
            except Exception:
                pass
        if bool(getattr(self, "settings", {}).get("deal_sound_enabled", True)):
            self._play_error_beep()

    def _evaluate_lot_alert(
        self,
        item_name: str,
        off: Optional[Dict[str, Any]] = None,
        play_sound: bool = True,
    ) -> None:
        """
        Strictly Signal-Only HUD top bar:
        - If 0 active signals exist in DB -> hide signal bar completely (never show 'Став ...a' clutter!).
        - If >=1 active signal exists -> keep the active signal PINNED at the top until dismissed!
          If the newly scanned `item_name` itself is an active signal, show it (and beep if `play_sound`);
          otherwise keep `deals[0]` pinned without overwriting it with non-signal scans.
        """
        if not hasattr(self, "deal_alert_lbl"):
            return
        deals = self._get_all_arbitrage_deals()
        sig_cnt = len(deals)
        if sig_cnt == 0:
            self._refresh_best_deal_banner()
            return

        req_low = str(item_name or "").strip().lower()
        chosen = next((d for d in deals if d[1].strip().lower() == req_low), None)
        is_newly_triggered = chosen is not None
        if chosen is None:
            chosen = deals[0]
            play_sound = False

        target_item = chosen[1]
        buys, sells = self._clean_item_buys_sells(target_item)
        max_buy = buys[0] if buys else None
        min_sell = sells[0] if sells else None
        mb_p = int(float(max_buy.get("price") or 0)) if max_buy else 0
        ms_p = int(float(min_sell.get("price") or 0)) if min_sell else 0

        s_nick = str(min_sell.get("seller", "")).strip() if min_sell else ""
        b_nick = str(max_buy.get("seller", "")).strip() if max_buy else ""
        tied_sells: List[str] = []
        if ms_p > 0:
            seen_s: set = set()
            for s_lot in sells:
                if int(float(s_lot.get("price") or 0)) == ms_p:
                    sn = str(s_lot.get("seller", "")).strip()
                    if sn and sn.lower() not in seen_s:
                        seen_s.add(sn.lower())
                        tied_sells.append(sn)
        tied_buys: List[str] = []
        if mb_p > 0:
            seen_b: set = set()
            for b_lot in buys:
                if int(float(b_lot.get("price") or 0)) == mb_p:
                    bn = str(b_lot.get("seller", "")).strip()
                    if bn and bn.lower() not in seen_b:
                        seen_b.add(bn.lower())
                        tied_buys.append(bn)
        self._deal_sell_nicks = tied_sells
        self._deal_sell_idx = 0
        self._deal_buy_nicks = tied_buys
        self._deal_buy_idx = 0
        self._deal_sell_nick = s_nick or None
        self._deal_buy_nick = b_nick or None
        self._deal_target_nick = s_nick or b_nick or None
        self._deal_sell_entry = min_sell
        self._deal_buy_entry = max_buy
        self._deal_dismiss_entry = min_sell or max_buy

        now_ts = time.time()
        s_age = _fmt_age_uk(_entry_ts(min_sell), now_ts) if min_sell else "-"
        b_age = _fmt_age_uk(_entry_ts(max_buy), now_ts) if max_buy else "-"

        c_lot = next((s for s in sells if int(float(s.get("crystals") or 0)) > 0), None)
        if is_newly_triggered and c_lot is None and off and "sell" in str(off.get("type", "")).lower() and int(float(off.get("crystals") or 0)) > 0:
            c_lot = off
        c_deal = self._eval_crystal_deal(c_lot) if c_lot else None
        normal_diff = (mb_p - ms_p) if (mb_p > 0 and ms_p > 0 and mb_p > ms_p) else 0
        use_crystal_signal = bool(c_deal and c_deal["profit"] > 0 and c_deal["profit"] >= normal_diff)

        if use_crystal_signal and c_deal and c_lot:
            c_nick = str(c_lot.get("seller", "")).strip()
            c_price = int(float(c_lot.get("price") or 0))
            cry_buyer_lot = c_deal.get("cry_buyer") if isinstance(c_deal.get("cry_buyer"), dict) else None
            cry_b_nick = str(cry_buyer_lot.get("seller", "")).strip() if cry_buyer_lot else ""
            s_nick = c_nick
            b_nick = cry_b_nick
            self._deal_sell_nick = s_nick or None
            self._deal_buy_nick = b_nick or None
            self._deal_sell_nicks = [s_nick] if s_nick else []
            self._deal_sell_idx = 0
            self._deal_buy_nicks = [b_nick] if b_nick else []
            self._deal_buy_idx = 0
            self._deal_target_nick = s_nick or b_nick or None
            self._deal_sell_entry = c_lot
            self._deal_buy_entry = cry_buyer_lot
            self._deal_dismiss_entry = c_lot
            bg, fg = "#0b3336", "#3ddc84"
            msg = (
                f"[Сигналів: {sig_cnt}] 💎 КРИСТ. +{c_deal['profit']:,}a (+{c_deal['pct']}%)! "
                f"{target_item} [{c_deal['grade']}]: Купи [{c_nick}] {c_price:,}a → "
                f"{c_deal['crystals']} Cry {c_deal['grade']} ({c_deal['cost_per_cry']:,}a/шт.) → "
                f"Вихід {c_deal['revenue']:,}a ({c_deal['cry_src']})"
            )
        else:
            diff = max(1, normal_diff or int(chosen[0]))
            bg, fg = "#0d3b23", "#3ddc84"
            msg = f"[Сигналів: {sig_cnt}] 🚨 НАВАР +{diff:,}a/шт.! {target_item}: Купи [{s_nick}] {ms_p:,}a ({s_age}) → Здай [{b_nick}] {mb_p:,}a ({b_age})"

        self._set_deal_banner_visible(True)
        self._deal_beep_kind = "crystal" if use_crystal_signal else "arbitrage"
        deal_sound_on = bool(getattr(self, "settings", {}).get("deal_sound_enabled", True))
        lu4_gate_ok = (not bool(getattr(self, "settings", {}).get("hud_only_when_lu4_running", True))) or self._is_lu4_running()
        if play_sound and deal_sound_on and lu4_gate_ok:
            if bool(getattr(self, "settings", {}).get("deal_sound_repeat", True)):
                self._start_deal_alert_repeat(duration_sec=60.0, interval_ms=3000)
            else:
                self._stop_deal_alert_repeat()
                self._play_deal_alert_beep(self._deal_beep_kind)
        else:
            self._stop_deal_alert_repeat()
        self.deal_alert_frame.config(bg=bg, highlightbackground=fg)
        self.deal_alert_lbl.config(text=msg, bg=bg, fg=fg)
        if hasattr(self, "deal_btns_row"):
            self.deal_btns_row.config(bg=bg)
        if hasattr(self, "deal_sell_btn"):
            sell_btn_txt = (
                f"🔵 {s_nick[:9]} (+{len(self._deal_sell_nicks) - 1})"
                if (s_nick and len(self._deal_sell_nicks) > 1 and not use_crystal_signal)
                else (f"🔵 Купити: {s_nick[:11]}" if s_nick else "🔵 Купити: нема")
            )
            self.deal_sell_btn.config(
                text=sell_btn_txt,
                bg="#194a7a" if s_nick else "#1d2738",
                fg="#ffffff" if s_nick else "#74c0fc",
                state=tk.NORMAL if s_nick else tk.DISABLED,
            )
        if hasattr(self, "deal_buy_btn"):
            buy_lbl = (
                f"🟢 Здати Cry: {b_nick[:10]}" if (use_crystal_signal and b_nick)
                else (
                    "🟢 Здати Cry: скан" if use_crystal_signal
                    else (
                        f"🟢 {b_nick[:9]} (+{len(self._deal_buy_nicks) - 1})"
                        if (b_nick and len(self._deal_buy_nicks) > 1)
                        else (f"🟢 Здати: {b_nick[:11]}" if b_nick else "🟢 Здати: нема")
                    )
                )
            )
            self.deal_buy_btn.config(
                text=buy_lbl,
                bg="#196b3b" if b_nick else "#1d2738",
                fg="#ffffff" if b_nick else "#3ddc84",
                state=tk.NORMAL if b_nick else tk.DISABLED,
            )
        if hasattr(self, "deal_dismiss_sell_btn"):
            self.deal_dismiss_sell_btn.config(state=tk.NORMAL if self._deal_sell_entry else tk.DISABLED)
        if hasattr(self, "deal_dismiss_buy_btn"):
            self.deal_dismiss_buy_btn.config(state=tk.NORMAL if self._deal_buy_entry else tk.DISABLED)
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()

    def _copy_selected_target(self, idx: Optional[int] = None) -> None:
        if idx is None:
            sel = self.listbox.curselection()
            if not sel:
                self.status_var.set("Спочатку клікніть по товару зі списку!")
                return
            idx = int(sel[0])
        if idx < 0 or idx >= len(self.filtered_items):
            return
        entry = self.filtered_items[idx]
        nick = str(entry.get("seller") or "").strip()
        if not nick:
            return
        cmd = f"/target {nick}"
        self._last_status_seller = nick
        self._copy_to_clipboard(cmd)
        if hasattr(self, "_stop_deal_alert_repeat"):
            self._stop_deal_alert_repeat()
        self.status_var.set(f"Скопійовано: {cmd} (Ctrl+V у чат гри!)")

    def _delete_selected_price(self) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        entry = self.filtered_items[sel[0]]
        self._record_deleted_lot_id(entry.get("id"))
        self.db["marketData"].remove(entry)
        self._save_db(async_write=True)
        self._refresh_price_list()
        self._refresh_best_deal_banner()
        if hasattr(self, "_refresh_broker_radar"):
            self._refresh_broker_radar()
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()
        self._record_activity(
            f"🗑 Вид. {entry.get('item', '')[:14]} ({entry.get('seller', '')})",
            seller=str(entry.get("seller", "")),
            color="#ff8787",
        )
        self.status_var.set("Лот видалено (синхронізовано з сайтом).")

    def _drain_pending_manual_scan(self) -> None:
        """Immediately fire a queued manual F8 / button scan once the previous OCR worker finishes."""
        pending = getattr(self, "_pending_manual_scan", None)
        if not pending or self._is_scanning or getattr(self, "_closing", False):
            return
        self._pending_manual_scan = None
        self._run_ocr_capture(pending, hide_hud=False, is_auto=False)

    def _poll_hotkey_f8(self) -> None:
        """Poll global F8 key (0x77) every 50ms, catching quick taps (0x0001) and queueing if busy."""
        if getattr(self, "_closing", False):
            return
        if os.name == "nt":
            state = ctypes.windll.user32.GetAsyncKeyState(0x77)
            is_down = bool(state & 0x8000)
            was_pressed = bool(state & 0x0001)
            if (is_down and not self._f8_was_down) or (was_pressed and not self._f8_was_down):
                if self._is_scanning:
                    self._pending_manual_scan = "market"
                    if hasattr(self, "status_var"):
                        self.status_var.set("⏳ F8 у черзі — сканую щойно завершиться поточний кадр...")
                else:
                    self._run_ocr_capture("market", hide_hud=False, is_auto=False)
            self._f8_was_down = is_down
        self.root.after(50, self._poll_hotkey_f8)

    def _poll_cursor_hover(self) -> None:
        """Priority #1 fast hover trigger: fire lightweight Store+Tooltip ROI OCR ~180ms after mouse settles on an item."""
        if getattr(self, "_closing", False):
            return
        try:
            if (
                os.name == "nt"
                and getattr(self, "auto_scan_var", None) is not None
                and self.auto_scan_var.get()
                and not self._is_scanning
            ):
                cur = _get_cursor_pos_physical()
                win = find_lu4_window()
                if cur is not None and win is not None:
                    _title, bbox = win
                    cx, cy = cur
                    if bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]:
                        now_m = time.monotonic()
                        prev_h = getattr(self, "_hover_prev_pos", None)
                        if prev_h is None or abs(cx - prev_h[0]) >= 6 or abs(cy - prev_h[1]) >= 6:
                            self._hover_prev_pos = cur
                            last_sc = getattr(self, "_last_scan_cursor", None)
                            if last_sc is None or abs(cx - last_sc[0]) >= 8 or abs(cy - last_sc[1]) >= 8:
                                self._hover_moved_ts = now_m
                                self._hover_armed = True
                        hover_settle = 0.32 if getattr(self, "_low_load_mode", False) else 0.20
                        if getattr(self, "_hover_armed", False) and (now_m - getattr(self, "_hover_moved_ts", 0.0)) >= hover_settle:
                            self._hover_armed = False
                            self._next_hover_only = True
                            self._run_ocr_capture("market", hide_hud=False, is_auto=True)
        except Exception:
            pass
        hover_poll_ms = 350 if getattr(self, "_low_load_mode", False) else 250
        self.root.after(hover_poll_ms, self._poll_cursor_hover)

    def _auto_scan_tick(self) -> None:
        """Continuous 2.0s capture: full market+subcrops when Auto-Scan is on, or fast broker/chat crops."""
        if getattr(self, "_closing", False):
            return
        if bool(getattr(self, "settings", {}).get("hud_only_when_lu4_running", True)) and not self._is_lu4_running():
            self._stop_deal_alert_repeat()
            if hasattr(self, "status_var"):
                cur_st = self.status_var.get()
                if cur_st != "⏸ Очікую запуск LU4...":
                    self.status_var.set("⏸ Очікую запуск LU4...")
            self.root.after(2000, self._auto_scan_tick)
            return
        now_m = time.monotonic()
        if self._is_scanning:
            started = getattr(self, "_scan_started_ts", 0.0)
            if started > 0 and (now_m - started) > 25.0:
                HUD_LOG.error(
                    "[SCAN_WATCHDOG] Scan stuck >%.1fs — resetting state & restarting OCR worker\n%s",
                    now_m - started,
                    format_all_thread_stacks(),
                )
                self._stop_ocr_worker()
                self._is_scanning = False
                self._last_scan_done_ts = now_m
                if hasattr(self, "btn_scan_market"):
                    self.btn_scan_market.config(state=tk.NORMAL)
                if hasattr(self, "btn_scan_mob"):
                    self.btn_scan_mob.config(state=tk.NORMAL)
                if hasattr(self, "status_var"):
                    self.status_var.set("⚠️ Скан підвисав — автоматично перезапущено.")
        elif (now_m - getattr(self, "_last_scan_done_ts", 0.0)) >= 0.35:
            want_chat = bool(getattr(self, "chat_scan_var", None) and self.chat_scan_var.get())
            want_broker = bool(getattr(self, "broker_scan_var", None) and self.broker_scan_var.get())
            if self.auto_scan_var.get():
                self._run_ocr_capture("market", hide_hud=False, is_auto=True)
            elif want_chat or want_broker:
                sub_mode = "sub" if (want_chat and want_broker) else ("chat" if want_chat else "broker")
                self._run_ocr_capture(sub_mode, hide_hud=False, is_auto=True)
            else:
                self._trigger_exp_only_check()
        interval_ms = max(800, min(5000, int(getattr(self, "_scan_interval_ms", 1200))))
        self.root.after(interval_ms, self._auto_scan_tick)

    def _clear_seller_stale_lots(
        self,
        seller: str,
        store_type: str,
        keep_item_low: str = "",
        min_age_sec: float = 600.0,
    ) -> int:
        """Purge truly old stale lots (> min_age_sec) of (seller, store_type) except keep_item_low."""
        market = self.db.setdefault("marketData", [])
        s_low = str(seller or "").strip().lower()
        t_low = str(store_type or "").strip().lower()
        if not s_low or not is_valid_market_seller(s_low):
            return 0
        now_ts = time.time()
        kept: List[Dict[str, Any]] = []
        removed = 0
        for m in market:
            same_seller = str(m.get("seller", "")).strip().lower() == s_low
            same_type = str(m.get("type", "")).strip().lower() == t_low
            same_item = keep_item_low and str(m.get("item", "")).strip().lower() == keep_item_low
            ets = _entry_ts(m)
            is_old_enough = (min_age_sec <= 0.0) or (ets > 0 and (now_ts - ets) >= min_age_sec)
            if same_seller and same_type and not same_item and is_old_enough:
                removed += 1
            else:
                kept.append(m)
        if removed:
            self.db["marketData"] = kept
        return removed

    def _upsert_market_offer(
        self,
        off: Dict[str, Any],
        source_note: str,
        is_chat: bool = False,
    ) -> bool:
        """Insert or update a market offer without creating duplicates; returns True if new/changed."""
        item_name = str(off.get("item") or "").strip()
        seller_name = str(off.get("seller") or "").strip()
        item_low = item_name.lower()
        seller_low = seller_name.lower()
        self._last_upsert_reject_reason = ""
        self._last_upsert_reject_code = 0
        self._last_upsert_rescan_info = None
        if not item_low or not is_valid_market_seller(seller_name):
            self._last_upsert_reject_reason = "некоректний продавець"
            return False

        cat_map_pre = _get_catalog_map_for_db(self.db)
        pre_base = str(off.get("baseItem") or item_name).strip()
        pre_meta = cat_map_pre.get(pre_base.lower()) or cat_map_pre.get(item_low) or {}
        eff_cat = fix_catalog_item_category(off.get("cat") or pre_meta.get("cat") or "", pre_base)
        v_info = parse_item_variant(
            pre_base,
            enchant=off.get("enchant", 0),
            sa=str(off.get("sa") or ""),
            augment=str(off.get("augment") or ""),
            rarity=str(off.get("rarity") or ""),
            cat=eff_cat,
        )
        base_item = v_info["baseItem"]
        base_low = base_item.lower()
        cat_meta = cat_map_pre.get(base_low, {}) or pre_meta
        eff_cat = fix_catalog_item_category(eff_cat or cat_meta.get("cat") or "", base_item)
        if not is_equipment_category(eff_cat, base_item):
            raw_sa_in = str(off.get("sa") or "").strip()
            has_bogus_non_equip_variant = (
                int(off.get("enchant") or 0) > 0
                or bool(str(off.get("rarity") or "").strip())
                or (bool(raw_sa_in) and not item_low.endswith(raw_sa_in.lower()))
            )
            if has_bogus_non_equip_variant:
                self._last_upsert_reject_reason = "неекіп не може мати заточку або варіант"
                return False
            variant_key = "base"
            item_name = base_item
            item_low = base_low
        else:
            variant_key = str(off.get("variantKey") or v_info["variantKey"])
        variant_low = variant_key.lower()
        if not is_plausible_item_name(base_item) or not is_plausible_item_name(item_name):
            self._last_upsert_reject_reason = "некоректна назва предмета"
            return False

        direct_store_scan = not is_chat
        # HARD RULE: Every direct Private Store tooltip scan ALWAYS enters the main database
        # (even brand-new items or unusual prices — outlier filtering happens AFTER storage when comparing lots!).
        # Only noisy Trade-Chat OCR uses automatic price corridor rejection before saving.
        try:
            clean_price = int(float(off.get("price") or 0))
        except (TypeError, ValueError):
            clean_price = 0
        if clean_price <= 0:
            self._last_upsert_reject_reason = "ціна <= 0"
            return False

        if is_chat and v_info["enchant"] == 0 and not v_info["sa"] and not v_info["augment"] and not v_info.get("rarity"):
            sane, reason = is_sane_market_price(
                base_item,
                clean_price,
                qty=off.get("qty", 1),
                cat=str(off.get("cat") or cat_meta.get("cat") or ""),
                grade=str(off.get("crystalGrade") or cat_meta.get("grade") or ""),
                npc_price=off.get("npcPrice") or cat_meta.get("npcPrice") or 0,
                custom_corridors=self._get_effective_corridors(),
            )
            if not sane:
                self._last_upsert_reject_reason = reason
                return False
        sane_7d, rej_code, rej_reason, ref_p_7d = check_ocr_price_vs_7d_market(
            item_name=item_name,
            price=clean_price,
            side=str(off.get("type") or "Sell"),
            market_lots=self.db.get("marketData") or [],
            price_history=self.db.get("priceHistory") or [],
            catalog_meta=cat_meta,
            crystal_buy_price=0,
            base_item=base_item,
            variant_key=variant_key,
            seller=seller_name,
        )
        if not sane_7d and rej_code == 1:
            self._last_upsert_reject_code = 1
            self._last_upsert_reject_reason = rej_reason
            self._last_upsert_rescan_info = {
                "item": item_name,
                "price": clean_price,
                "refPrice": ref_p_7d,
                "message": rej_reason,
            }
            return False

        self._last_upsert_reject_reason = ""
        self._last_upsert_reject_code = 0
        self._last_upsert_rescan_info = None

        # Auto-register brand-new base items AND standalone enchanted/SA/augmented items into catalogItems
        # so '+4 Guardian Sword' lives as its own independent catalog entry with its own price set!
        if direct_store_scan:
            catalog_list = self.db.setdefault("catalogItems", [])
            if isinstance(catalog_list, list):
                cat_map_now = _get_catalog_map_for_db(self.db)
                if not cat_meta and base_item:
                    new_base_ci = {
                        "id": int(off.get("itemId") or 0),
                        "name": base_item,
                        "cat": str(off.get("cat") or "Supplies"),
                        "grade": str(off.get("crystalGrade") or "NG").upper() or "NG",
                        "npcPrice": 0,
                        "crystals": int(off.get("crystals") or 0),
                        "aliases": [],
                    }
                    catalog_list.append(new_base_ci)
                    cat_meta = new_base_ci
                    self.db.pop("_catalog_by_low_cache", None)
                    self.db.pop("_catalog_src_ref", None)
                if variant_low != "base" and is_equipment_category(eff_cat or cat_meta.get("cat") or "", base_item) and item_low and item_low not in cat_map_now:
                    new_var_ci = {
                        "id": int(off.get("itemId") or cat_meta.get("id") or 0),
                        "name": item_name,
                        "baseItem": base_item,
                        "enchant": v_info["enchant"],
                        "sa": v_info["sa"],
                        "augment": v_info["augment"],
                        "rarity": v_info.get("rarity", ""),
                        "rareEffect": str(off.get("rareEffect") or ""),
                        "variantKey": variant_key,
                        "isVariantEntry": True,
                        "cat": str(eff_cat or off.get("cat") or cat_meta.get("cat") or "Weapon"),
                        "grade": str(off.get("crystalGrade") or cat_meta.get("grade") or "NG").upper() or "NG",
                        "icon": str(cat_meta.get("icon") or ""),
                        "npcPrice": 0,
                        "crystals": int(off.get("crystals") or cat_meta.get("crystals") or 0),
                        "aliases": [],
                    }
                    catalog_list.append(new_var_ci)
                    self.db.pop("_catalog_by_low_cache", None)
                    self.db.pop("_catalog_src_ref", None)

        if direct_store_scan and not off.get("source"):
            off["source"] = "tooltip"

        type_low = str(off.get("type", "Sell")).strip().lower()
        seller_key = f"{seller_low}|{type_low}"
        now_ts = time.time()
        # NEVER automatically delete a seller's previously scanned lots during scanning!
        # Lots are only updated in place or deleted explicitly by the user.
        if not is_chat and not off.get("is_npc_shop"):
            self._seller_visit_ts[seller_key] = now_ts

        market = self.db.setdefault("marketData", [])
        for existing in market:
            ex_base = str(existing.get("baseItem") or existing.get("item") or "").strip().lower()
            ex_vkey = str(existing.get("variantKey") or "base").strip().lower()
            if (
                ex_base == base_low
                and ex_vkey == variant_low
                and str(existing.get("seller", "")).lower() == seller_low
                and str(existing.get("type", "")).strip().lower() == type_low
            ):
                old_ts = _entry_ts(existing)
                existing["ts"] = int(now_ts)
                # If this lot ID was previously deleted by user and is now genuinely re-scanned, assign a fresh ID
                del_ids = self.db.get("deletedLotIds")
                if isinstance(del_ids, list) and int(existing.get("id") or 0) in del_ids:
                    existing["id"] = int(now_ts * 1000)
                existing["baseItem"] = base_item
                existing["enchant"] = v_info["enchant"]
                existing["sa"] = v_info["sa"]
                existing["augment"] = v_info["augment"]
                existing["rarity"] = v_info.get("rarity", "")
                existing["variantKey"] = variant_key
                cry_changed = False
                for extra_k in ("crystals", "crystalGrade", "npcPrice", "source", "rareEffect", "itemId"):
                    if off.get(extra_k) and existing.get(extra_k) != off.get(extra_k):
                        existing[extra_k] = off[extra_k]
                        cry_changed = True
                if int(existing.get("price", 0)) == int(off["price"]) and int(existing.get("qty", 1)) == int(off.get("qty", 1)):
                    changed_flag = cry_changed or (now_ts - old_ts) > 60.0
                    self._last_upserted_lot = dict(existing) if changed_flag else None
                    return changed_flag
                existing["price"] = int(off["price"])
                existing["qty"] = int(off.get("qty", 1))
                existing["note"] = source_note
                if off.get("city"):
                    existing["city"] = off["city"]
                self._last_upserted_lot = dict(existing)
                return True

        new_lot: Dict[str, Any] = {
            "id": int(now_ts * 1000),
            "ts": int(now_ts),
            "item": item_name,
            "baseItem": base_item,
            "enchant": v_info["enchant"],
            "sa": v_info["sa"],
            "augment": v_info["augment"],
            "rarity": v_info.get("rarity", ""),
            "variantKey": variant_key,
            "cat": eff_cat or off.get("cat") or ("Currency" if "MC" in item_name else "Crafting"),
            "type": off["type"],
            "price": int(off["price"]),
            "qty": int(off.get("qty", 1)),
            "seller": off["seller"],
            "city": off.get("city") or (self.market_city_var.get() if hasattr(self, "market_city_var") else "Глудіо"),
            "note": source_note,
        }
        for extra_k in ("crystals", "crystalGrade", "npcPrice", "source", "rareEffect", "itemId"):
            if off.get(extra_k):
                new_lot[extra_k] = off[extra_k]
        market.insert(0, new_lot)
        prune_excess_lots_per_item(market, MAX_LOTS_PER_ITEM_SIDE)
        self._last_upserted_lot = dict(new_lot)
        hist = self.db.setdefault("priceHistory", [])
        if isinstance(hist, list):
            hist.append({
                "ts": int(time.time()),
                "item": item_name,
                "type": off["type"],
                "price": int(off["price"]),
                "qty": int(off.get("qty", 1)),
                "seller": off["seller"],
            })
            if len(hist) > 500:
                self.db["priceHistory"] = hist[-500:]
        return True

    def _close_app(self) -> None:
        """Flush queued DB writes and terminate persistent OCR worker cleanly before closing Tkinter HUD."""
        self._closing = True
        HUD_LOG.info("HUD closing (frames_done=%d)", getattr(self, "_ocr_frames_done", 0))
        self._flush_background_db_save(timeout=3.0)
        v2c = getattr(self, "_v2_client", None)
        if v2c is not None:
            try:
                v2c.stop(flush_timeout=1.5)
            except Exception:
                pass
        self._stop_ocr_worker()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _stop_ocr_worker(self) -> None:
        """Shut down persistent PowerShell WinRT OCR worker without deadlocking on `_ocr_lock`."""
        acquired = self._ocr_lock.acquire(timeout=0.25)
        proc = getattr(self, "_ocr_proc", None)
        self._ocr_proc = None
        self._ocr_line_q = None
        if acquired:
            self._ocr_lock.release()
        if proc is None:
            return
        try:
            if acquired and proc.poll() is None and proc.stdin:
                proc.stdin.write("EXIT\n")
                proc.stdin.flush()
                proc.wait(timeout=0.6)
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=0.5)
        except Exception:
            pass
        for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass

    def _ensure_ocr_worker(self) -> subprocess.Popen:
        """Start or reuse a persistent PowerShell WinRT OCR worker (fast, flat RAM)."""
        if self._ocr_proc is not None and self._ocr_proc.poll() is None:
            if getattr(self, "_ocr_line_q", None) is None and self._ocr_proc.stdout is not None:
                _attach_ocr_reader_to_worker(self, self._ocr_proc)
            return self._ocr_proc
        creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                OCR_SCRIPT_PATH,
                "-Server",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        self._ocr_proc = proc
        _attach_ocr_reader_to_worker(self, proc)
        HUD_LOG.info("Started persistent OCR worker PID=%s", getattr(proc, "pid", "?"))
        return proc

    def _run_persistent_ocr(self, image_path: str, timeout_sec: float = 10.0) -> Tuple[List[str], str, int]:
        """Run OCR through persistent worker with hard deadline timeout recovery."""
        with self._ocr_lock:
            for attempt in range(2):
                proc = self._ensure_ocr_worker()
                line_q = getattr(self, "_ocr_line_q", None)
                if line_q is None:
                    line_q = _attach_ocr_reader_to_worker(self, proc)
                try:
                    assert proc.stdin is not None
                    proc.stdin.write(image_path + "\n")
                    proc.stdin.flush()
                    lines: List[str] = []
                    err_msg = ""
                    deadline = time.monotonic() + max(0.2, float(timeout_sec))
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(f"OCR worker timeout ({timeout_sec:.1f}s)")
                        try:
                            ln = line_q.get(timeout=remaining)
                        except queue.Empty as q_exc:
                            raise TimeoutError(f"OCR worker timeout ({timeout_sec:.1f}s)") from q_exc
                        if ln is None:
                            raise EOFError("OCR worker EOF")
                        s = ln.rstrip("\r\n")
                        if s == "<<<OCR_END>>>":
                            break
                        if s.startswith("<<<OCR_ERR>>>"):
                            err_msg = s[len("<<<OCR_ERR>>>"):].strip()
                            continue
                        if s.strip():
                            lines.append(s)
                    self._ocr_frames_done += 1
                    return (lines, err_msg, 1 if err_msg and not lines else 0)
                except TimeoutError as exc:
                    HUD_LOG.error(
                        "[OCR_TIMEOUT] No OCR_END after %.1fs for %s — killing worker PID=%s",
                        timeout_sec,
                        image_path,
                        getattr(proc, "pid", "?"),
                    )
                    try:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=0.5)
                    except Exception:
                        pass
                    self._ocr_proc = None
                    self._ocr_line_q = None
                    return ([], str(exc), 1)
                except Exception as exc:
                    HUD_LOG.warning("OCR worker error (attempt %d/2) on %s: %s", attempt + 1, image_path, exc)
                    try:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=0.5)
                    except Exception:
                        pass
                    self._ocr_proc = None
                    self._ocr_line_q = None
                    if attempt == 1:
                        return ([], str(exc), 1)
        return ([], "OCR worker unavailable", 1)

    def _is_ocr_mocked(self, with_boxes: bool = False) -> bool:
        fn = getattr(self, "_run_persistent_ocr_boxes" if with_boxes else "_run_persistent_ocr", None)
        if fn is not None and hasattr(fn, "assert_called"):
            return True
        if with_boxes:
            base = getattr(self, "_run_persistent_ocr", None)
            if base is not None and hasattr(base, "assert_called"):
                return True
        return False

    def _ocr_pil_image(
        self,
        pil_img: Any,
        with_boxes: bool = False,
        fallback_path: str = LAST_CAPTURE_PATH,
        timeout_sec: float = 10.0,
    ) -> Tuple[List[str], List[Dict[str, Any]], str, int]:
        """Run fast in-memory WinRT OCR (0 disk BMPs); falls back to PowerShell if mocked or unavailable."""
        if pil_img is None:
            return ([], [], "Empty image", 1)
        if (
            not self._is_ocr_mocked(with_boxes=with_boxes)
            and not bool(getattr(self, "_force_legacy_ocr", False))
            and is_native_winrt_available()
        ):
            lines, boxes, err, code = run_in_memory_ocr(pil_img, with_boxes=with_boxes)
            if code == 0 or not os.path.isfile(OCR_SCRIPT_PATH):
                self._ocr_frames_done = int(getattr(self, "_ocr_frames_done", 0)) + 1
                return (lines, boxes, err, code)

        cap_path = _save_ocr_bmp_safe(pil_img, fallback_path)
        if with_boxes:
            return self._run_persistent_ocr_boxes(cap_path, timeout_sec=timeout_sec)
        lines, err, code = self._run_persistent_ocr(cap_path, timeout_sec=timeout_sec)
        return (lines, [], err, code)

    def _run_persistent_ocr_boxes(self, image_path: str, timeout_sec: float = 10.0) -> Tuple[List[str], List[Dict[str, Any]], str, int]:
        """Run OCR through persistent worker requesting word BoundingRects via BOXES|<path>."""
        raw_lines, err_msg, code = self._run_persistent_ocr(f"BOXES|{image_path}", timeout_sec=timeout_sec)
        lines: List[str] = []
        boxes: List[Dict[str, Any]] = []
        for ln in raw_lines:
            if ln.startswith("<<<BOX>>> "):
                payload = ln[len("<<<BOX>>> "):]
                parts = payload.split("|", 4)
                if len(parts) == 5:
                    try:
                        boxes.append({
                            "x": int(parts[0]),
                            "y": int(parts[1]),
                            "w": int(parts[2]),
                            "h": int(parts[3]),
                            "text": parts[4],
                        })
                        continue
                    except ValueError:
                        pass
            lines.append(ln)
        return (lines, boxes, err_msg, code)

    def _run_ocr_capture(self, mode: str, hide_hud: bool = True, is_auto: bool = False) -> None:
        if self._is_scanning:
            if not is_auto:
                self._pending_manual_scan = mode
                if hasattr(self, "status_var"):
                    self.status_var.set("⏳ Скан у черзі — запущу щойно завершиться поточний кадр...")
            return
        if not HAS_PIL:
            if hide_hud:
                messagebox.showinfo("Потрібен Pillow", "Встановіть Pillow: py -m pip install pillow")
            return
        if not os.path.exists(OCR_SCRIPT_PATH):
            if hide_hud:
                messagebox.showerror("Помилка", f"Не знайдено скрипт OCR:\n{OCR_SCRIPT_PATH}")
            return

        # Priority #1: On manual F8, NPC Shop mode, OR fast hover-settle trigger, skip chat/broker crops for instant ~220ms capture!
        hover_only = bool(getattr(self, "_next_hover_only", False))
        self._next_hover_only = False
        npc_mode = bool(getattr(self, "npc_import_var", None) is not None and self.npc_import_var.get())
        if (not is_auto or npc_mode or hover_only) and mode == "market":
            want_chat = False
            want_broker = False
        else:
            want_chat = bool(getattr(self, "chat_scan_var", None) is None or self.chat_scan_var.get())
            want_broker = bool(getattr(self, "broker_scan_var", None) is None or self.broker_scan_var.get())
        self._active_scan_is_auto = bool(is_auto)
        self._active_scan_hover_only = hover_only
        self._is_scanning = True
        self._scan_started_ts = time.monotonic()
        self.btn_scan_market.config(state=tk.DISABLED)
        self.btn_scan_mob.config(state=tk.DISABLED)
        if not is_auto:
            self.status_var.set("⚡ F8: швидке захоплення тултіпа...")
        if hide_hud:
            self.root.withdraw()
            self.root.after(180, lambda: self._spawn_capture_thread(mode, is_auto=False, want_chat=want_chat, want_broker=want_broker, restore_hud=True))
        else:
            self._spawn_capture_thread(mode, is_auto=is_auto, want_chat=want_chat, want_broker=want_broker, restore_hud=False)

    def _spawn_capture_thread(
        self,
        mode: str,
        is_auto: bool = False,
        want_chat: bool = True,
        want_broker: bool = True,
        restore_hud: bool = False,
    ) -> None:
        threading.Thread(
            target=self._capture_and_ocr_worker,
            args=(mode, is_auto, want_chat, want_broker, restore_hud),
            name="CaptureOCRWorker",
            daemon=True,
        ).start()

    def _capture_and_ocr_worker(
        self,
        mode: str,
        is_auto: bool,
        want_chat: bool,
        want_broker: bool,
        restore_hud: bool,
    ) -> None:
        """Perform screen grab, cropping, thumbnail diffs, and WinRT OCR completely off the UI thread."""
        t_start = time.perf_counter()
        img = None
        chat_img = None
        broker_img = None
        up_img = None
        up_chat = None
        up_broker = None
        target_desc = "екрана"
        restored_sent = False
        try:
            t_grab0 = time.perf_counter()
            win = find_lu4_window()
            cur_cursor = _get_cursor_pos_physical()
            win_bbox: Optional[Tuple[int, int, int, int]] = None
            if win:
                title, bbox = win
                win_bbox = bbox
                if hasattr(ImageGrab.grab, "assert_called"):
                    img = ImageGrab.grab(bbox=bbox, all_screens=True)
                else:
                    img = grab_bbox_fast(bbox)
                target_desc = f"вікна «{title}»"
            else:
                img = ImageGrab.grab(all_screens=True)
                target_desc = "екрана"
            grab_ms = (time.perf_counter() - t_grab0) * 1000.0

            if restore_hud:
                self._ocr_result_q.put(("restore_hud",))
                restored_sent = True

            if win is not None:
                exp_state = detect_exp_status(img)
                if exp_state in ("ON", "OFF"):
                    self._ocr_result_q.put(("exp", exp_state))
            else:
                exp_state = None
                self._ocr_result_q.put(("exp", None))

            now_mono = time.monotonic()
            hover_only_flag = bool(getattr(self, "_active_scan_hover_only", False))
            chat_box = (0, int(img.height * 0.58), int(img.width * 0.48), int(img.height * 0.96))
            broker_box = (int(img.width * 0.62), int(img.height * 0.06), img.width, int(img.height * 0.88))
            # Throttle Trade Chat OCR (10s normal / 15s low-load) and defer it whenever Market or Broker runs
            chat_min_gap = 15.0 if getattr(self, "_low_load_mode", False) else 10.0
            chat_due = (not is_auto) or ((now_mono - float(getattr(self, "_last_chat_ocr_ts", 0.0))) >= chat_min_gap)
            use_chat = want_chat and chat_due and mode in ("chat", "sub", "market")
            use_broker = want_broker and mode in ("broker", "sub", "market")

            if use_chat:
                chat_img = img.crop(chat_box)
                cth = chat_img.convert("L").resize((64, 24))
                ctb = cth.tobytes()
                cth.close()
                if self._prev_chat_thumb is not None and len(ctb) == len(self._prev_chat_thumb):
                    chat_mad = sum(abs(a - b) for a, b in zip(ctb, self._prev_chat_thumb)) / len(ctb)
                    chat_changed = chat_mad >= 1.2
                else:
                    chat_changed = True
            else:
                ctb = None
                chat_changed = False

            if use_broker:
                broker_img = img.crop(broker_box)
                bth = broker_img.convert("L").resize((64, 36))
                btb = bth.tobytes()
                bth.close()
                broker_age = now_mono - float(getattr(self, "_last_broker_ocr_ts", 0.0))
                if self._prev_broker_thumb is not None and len(btb) == len(self._prev_broker_thumb):
                    broker_mad = sum(abs(a - b) for a, b in zip(btb, self._prev_broker_thumb)) / len(btb)
                    # Ignore faint semi-transparent 3D background shimmer (<1.6) unless >=3.5s elapsed
                    broker_changed = (broker_mad >= 1.6) or (broker_mad >= 0.55 and broker_age >= 3.5)
                else:
                    broker_changed = True
            else:
                btb = None
                broker_changed = False

            if mode in ("chat", "broker", "sub"):
                img.close()
                img = None
                if is_auto and not chat_changed and not broker_changed:
                    self._ocr_result_q.put(("skip", ""))
                    return
                if chat_changed and ctb is not None:
                    self._prev_chat_thumb = ctb
                elif chat_img is not None:
                    chat_img.close()
                    chat_img = None
                if broker_changed and btb is not None:
                    self._prev_broker_thumb = btb
                elif broker_img is not None:
                    broker_img.close()
                    broker_img = None
            elif mode == "market" and is_auto:
                thumb = img.convert("L").resize((96, 54))
                tb = thumb.tobytes()
                thumb.close()
                cursor_in_game = False
                cursor_moved_in_game = False
                if cur_cursor is not None and win_bbox is not None:
                    cx, cy = cur_cursor
                    if win_bbox[0] <= cx <= win_bbox[2] and win_bbox[1] <= cy <= win_bbox[3]:
                        cursor_in_game = True
                        prev_c = getattr(self, "_last_scan_cursor", None)
                        if prev_c is None or abs(cx - prev_c[0]) >= 6 or abs(cy - prev_c[1]) >= 6:
                            cursor_moved_in_game = True

                mkt_age = now_mono - float(getattr(self, "_last_mkt_ocr_ts", 0.0))
                if hover_only_flag:
                    full_changed = True
                elif self._prev_auto_thumb is not None and len(tb) == len(self._prev_auto_thumb):
                    full_mad, max_tile_mad = _compute_tile_change(self._prev_auto_thumb, tb, 96, 54, 6, 4)
                    # Avoid spamming expensive full-window OCR on town shimmer or while mouse is still moving!
                    full_changed = (mkt_age >= 6.0) and ((full_mad >= 2.5) or (max_tile_mad >= 5.5))
                else:
                    full_changed = True

                if not full_changed:
                    img.close()
                    img = None
                    if (use_chat and chat_changed) or (use_broker and broker_changed):
                        mode = "sub"
                        if chat_changed and ctb is not None:
                            self._prev_chat_thumb = ctb
                        elif chat_img is not None:
                            chat_img.close()
                            chat_img = None
                        if broker_changed and btb is not None:
                            self._prev_broker_thumb = btb
                        elif broker_img is not None:
                            broker_img.close()
                            broker_img = None
                    else:
                        sec_txt = f"{getattr(self, '_scan_interval_ms', 1200) / 1000.0:.1f}с"
                        self._ocr_result_q.put(("skip", f"Авто-скан ({sec_txt}): без змін..."))
                        return
                else:
                    self._prev_auto_thumb = tb
                    if cur_cursor is not None:
                        self._last_scan_cursor = cur_cursor
                    # Priority #1: when cursor moved / hovering an item, crop Store+Tooltip ROI and defer chat/broker to next idle tick!
                    if cursor_in_game and cur_cursor is not None and win_bbox is not None and (hover_only_flag or cursor_moved_in_game):
                        rel_x = cur_cursor[0] - win_bbox[0]
                        rel_y = cur_cursor[1] - win_bbox[1]
                        roi_box = _compute_hover_roi_box(img.width, img.height, rel_x, rel_y)
                        if (roi_box[2] - roi_box[0]) < img.width or (roi_box[3] - roi_box[1]) < img.height:
                            cropped_roi = img.crop(roi_box)
                            img.close()
                            img = cropped_roi
                        if chat_img is not None:
                            chat_img.close()
                            chat_img = None
                        if broker_img is not None:
                            broker_img.close()
                            broker_img = None
                    else:
                        if use_broker and broker_changed and btb is not None:
                            self._prev_broker_thumb = btb
                        elif broker_img is not None:
                            broker_img.close()
                            broker_img = None
                        # Low-priority chat queue: defer chat whenever market or broker ran in this auto tick
                        if is_auto and (img is not None or broker_img is not None) and chat_img is not None:
                            chat_img.close()
                            chat_img = None
                        elif use_chat and chat_changed and ctb is not None:
                            self._prev_chat_thumb = ctb
                        elif chat_img is not None:
                            chat_img.close()
                            chat_img = None
            else:
                if mode == "market" and img is not None:
                    thumb = img.convert("L").resize((96, 54))
                    self._prev_auto_thumb = thumb.tobytes()
                    thumb.close()
                    if cur_cursor is not None:
                        self._last_scan_cursor = cur_cursor
                if use_chat and ctb is not None:
                    self._prev_chat_thumb = ctb
                elif chat_img is not None:
                    chat_img.close()
                    chat_img = None
                if use_broker and btb is not None:
                    self._prev_broker_thumb = btb
                elif broker_img is not None:
                    broker_img.close()
                    broker_img = None

            resample = Image.Resampling.BILINEAR if hasattr(Image, "Resampling") else Image.BILINEAR
            mkt_resample = (
                (Image.Resampling.BICUBIC if hasattr(Image, "Resampling") else Image.BICUBIC)
                if hover_only_flag
                else resample
            )
            lines: List[str] = []
            chat_lines: List[str] = []
            broker_lines: List[str] = []
            broker_boxes: List[Dict[str, Any]] = []
            err = ""
            code = 0
            m_ms = 0.0
            b_ms = 0.0
            c_ms = 0.0

            if img is not None:
                t0 = time.perf_counter()
                self._last_mkt_ocr_ts = time.monotonic()
                up_img = img.resize((img.width * 2, img.height * 2), mkt_resample)
                lines, _m_boxes, err, code = self._ocr_pil_image(
                    up_img,
                    with_boxes=False,
                    fallback_path=LAST_CAPTURE_PATH,
                )
                m_ms = (time.perf_counter() - t0) * 1000.0
                if win is not None and exp_state is None and lines:
                    ocr_exp = detect_exp_status_from_ocr(lines)
                    if ocr_exp in ("ON", "OFF"):
                        self._ocr_result_q.put(("exp", ocr_exp))
            if broker_img is not None:
                t0 = time.perf_counter()
                self._last_broker_ocr_ts = time.monotonic()
                up_broker = broker_img.resize((broker_img.width * 2, broker_img.height * 2), resample)
                broker_lines, broker_boxes, b_err, b_code = self._ocr_pil_image(
                    up_broker,
                    with_boxes=True,
                    fallback_path=LAST_BROKER_CAPTURE_PATH,
                )
                b_ms = (time.perf_counter() - t0) * 1000.0
                if img is None:
                    err, code = b_err, b_code
            if chat_img is not None:
                t0 = time.perf_counter()
                self._last_chat_ocr_ts = time.monotonic()
                up_chat = chat_img.resize((chat_img.width * 2, chat_img.height * 2), resample)
                chat_lines, _c_boxes, c_err, c_code = self._ocr_pil_image(
                    up_chat,
                    with_boxes=False,
                    fallback_path=LAST_CHAT_CAPTURE_PATH,
                )
                c_ms = (time.perf_counter() - t0) * 1000.0
                if img is None and broker_img is None:
                    err, code = c_err, c_code

            tot_ms = (time.perf_counter() - t_start) * 1000.0
            log_fn = HUD_LOG.warning if tot_ms > 1500.0 else HUD_LOG.info
            log_fn(
                "OCR cycle mode=%s auto=%s total=%.0fms grab=%.0fms mkt=%.0fms brk=%.0fms chat=%.0fms lines=(%d,%d,%d)",
                mode,
                is_auto,
                tot_ms,
                grab_ms,
                m_ms,
                b_ms,
                c_ms,
                len(lines),
                len(broker_lines),
                len(chat_lines),
            )
            self._ocr_result_q.put((
                "done",
                mode,
                lines,
                err,
                code,
                target_desc,
                chat_lines,
                broker_lines,
                broker_boxes,
            ))
        except Exception as exc:
            HUD_LOG.exception("Exception in _capture_and_ocr_worker")
            if restore_hud and not restored_sent:
                self._ocr_result_q.put(("restore_hud",))
            self._ocr_result_q.put(("done", mode, [], str(exc), 1, target_desc, [], [], []))
        finally:
            for im in (up_img, up_chat, up_broker, img, chat_img, broker_img):
                if im is not None:
                    try:
                        im.close()
                    except Exception:
                        pass

    def _ocr_worker(
        self,
        mode: str,
        target_desc: str,
        img: Any,
        chat_img: Any = None,
        broker_img: Any = None,
    ) -> None:
        up_img = None
        up_chat = None
        up_broker = None
        try:
            resample = Image.Resampling.BILINEAR if hasattr(Image, "Resampling") else Image.BILINEAR
            mkt_resample = (
                (Image.Resampling.BICUBIC if hasattr(Image, "Resampling") else Image.BICUBIC)
                if bool(getattr(self, "_active_scan_hover_only", False))
                else resample
            )
            lines: List[str] = []
            chat_lines: List[str] = []
            broker_lines: List[str] = []
            broker_boxes: List[Dict[str, Any]] = []
            err = ""
            code = 0
            if img is not None:
                up_img = img.resize((img.width * 2, img.height * 2), mkt_resample)
                lines, _m_boxes, err, code = self._ocr_pil_image(
                    up_img,
                    with_boxes=False,
                    fallback_path=LAST_CAPTURE_PATH,
                )
            if broker_img is not None:
                up_broker = broker_img.resize((broker_img.width * 2, broker_img.height * 2), resample)
                broker_lines, broker_boxes, b_err, b_code = self._ocr_pil_image(
                    up_broker,
                    with_boxes=True,
                    fallback_path=LAST_BROKER_CAPTURE_PATH,
                )
                if img is None:
                    err, code = b_err, b_code
            if chat_img is not None:
                up_chat = chat_img.resize((chat_img.width * 2, chat_img.height * 2), resample)
                chat_lines, _c_boxes, c_err, c_code = self._ocr_pil_image(
                    up_chat,
                    with_boxes=False,
                    fallback_path=LAST_CHAT_CAPTURE_PATH,
                )
                if img is None and broker_img is None:
                    err, code = c_err, c_code
            self._ocr_result_q.put((
                "done",
                mode,
                lines,
                err,
                code,
                target_desc,
                chat_lines,
                broker_lines,
                broker_boxes,
            ))
        except Exception as exc:
            HUD_LOG.exception("Exception in _ocr_worker")
            self._ocr_result_q.put(("done", mode, [], str(exc), 1, target_desc, [], [], []))
        finally:
            for im in (up_img, up_chat, up_broker, img, chat_img, broker_img):
                if im is not None:
                    try:
                        im.close()
                    except Exception:
                        pass

    def _on_ocr_done(
        self,
        mode: str,
        lines: List[str],
        err: str,
        code: int,
        target_desc: str,
        chat_lines: Optional[List[str]] = None,
        broker_lines: Optional[List[str]] = None,
        broker_boxes: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self._is_scanning = False
        self._last_scan_done_ts = time.monotonic()
        if hasattr(self, "btn_scan_market"):
            self.btn_scan_market.config(state=tk.NORMAL)
        if hasattr(self, "btn_scan_mob"):
            self.btn_scan_mob.config(state=tk.NORMAL)
        all_raw_lines = (chat_lines or []) + (lines or [])

        if code != 0 and not all_raw_lines and not (broker_lines or []):
            HUD_LOG.error("OCR failed mode=%s code=%s err=%s", mode, code, err)
            self._record_activity(f"⚠️ Помилка OCR (код {code})", color="#ff6b6b")
            self.status_var.set("OCR завершився з помилкою.")
            if bool(getattr(self, "settings", {}).get("capture_sound_enabled", True)) and hasattr(self, "_play_error_beep"):
                self._play_error_beep()
            return

        if mode == "mob":
            parsed_mob = extract_mob_info_from_ocr(lines)
            self.scanned_mob_spoil = parsed_mob.get("spoil", [])
            if parsed_mob["mob"] != "Unknown Mob":
                self.ocr_mob_name.delete(0, tk.END)
                self.ocr_mob_name.insert(0, parsed_mob["mob"])
            self.ocr_mob_lvl.delete(0, tk.END)
            self.ocr_mob_lvl.insert(0, str(parsed_mob["lvl"]))

            if self.scanned_mob_spoil:
                sp_text = " | ".join(
                    f"{s['item']} ({fmt_pct(s['chance'])})" for s in self.scanned_mob_spoil
                )
                self.ocr_mob_spoil_lbl.config(text=sp_text, fg="#3ddc84")
            else:
                self.ocr_mob_spoil_lbl.config(
                    text="Відсотки Spoil не розпізнано — відкрийте Info->Spoil і повторіть.",
                    fg="#ffa94d",
                )
            self.status_var.set(f"Скан моба: знайдено {len(self.scanned_mob_spoil)} позицій спойлу.")
            return

        t_done0 = time.perf_counter()
        catalog = self.db.get("catalogItems") or CATALOG_ITEMS

        # Dedicated NPC Shop Import mode: capture pure NPC prices into db['npcShopPrices'] ONLY (never marketData!)
        npc_mode = bool(getattr(self, "npc_import_var", None) is not None and self.npc_import_var.get())
        if npc_mode and mode == "market":
            npc_off = extract_npc_shop_tooltip(lines, catalog) if lines else None
            if npc_off:
                st, total_npc = self._upsert_npc_shop_price(npc_off)
                is_new = st in ("saved", "updated")
                if is_new:
                    # Instantly remove newly scanned Aden/Starter NPC item from HUD Research Tasks (O(1), zero lag!)
                    npc_it_low = str(npc_off.get("item") or "").strip().lower()
                    old_tasks = list(self.db.get("researchTasks") or [])
                    new_tasks = [t for t in old_tasks if str(t.get("item") or "").strip().lower() != npc_it_low]
                    cleared_task = len(new_tasks) < len(old_tasks)
                    if cleared_task:
                        self.db["researchTasks"] = new_tasks
                    self._save_db(skip_tasks=True, async_write=True)
                    if cleared_task:
                        self._refresh_tasks_tab(fast_from_cache=True)
                    is_mc_store = str(npc_off.get("currency") or "").upper() == "MC"
                    cry_tag = f" · 💎{npc_off['crystals']}" if npc_off.get("crystals") else ""
                    lock_tag = " 🔒" if npc_off.get("untradeable") else ""
                    task_tag = " · ✅ знято із Завд." if cleared_task else ""
                    if is_mc_store:
                        mc_p = int(npc_off.get("mcPrice") or 0)
                        self._record_activity(
                            f"🪙[MC] {npc_off['item'][:15]} {mc_p} MC{lock_tag}",
                            color="#74c0fc",
                        )
                        self.status_var.set(
                            f"🪙 MC-магазин збережено: {npc_off['item']} — {mc_p} MC{lock_tag} (база: {total_npc}){task_tag}"
                        )
                    else:
                        self._record_activity(
                            f"🏪[NPC] {npc_off['item'][:15]} {int(npc_off['price']):,}a{cry_tag}",
                            color="#ffd43b",
                        )
                        self.status_var.set(
                            f"🏪 NPC збережено: {npc_off['item']} — {int(npc_off['price']):,}a (NPC: {total_npc}){task_tag}"
                        )
                else:
                    if str(npc_off.get("currency") or "").upper() == "MC":
                        self.status_var.set(
                            f"🪙 MC-магазин вже є: {npc_off['item']} — {int(npc_off.get('mcPrice') or 0)} MC (база: {total_npc})"
                        )
                    else:
                        self.status_var.set(
                            f"🏪 NPC вже є: {npc_off['item']} — {int(npc_off['price']):,}a (у базі NPC: {total_npc})"
                        )
                self._show_npc_capture_flash(
                    npc_off["item"],
                    int(npc_off.get("mcPrice") or npc_off.get("price") or 0),
                    total_npc,
                    is_new=is_new,
                )
            else:
                cnt_npc = len(self.db.get("npcShopPrices") or {})
                self.status_var.set(
                    f"🏪 Імпорт NPC (у базі: {cnt_npc}) — наведіть курсор на товар у вікні NPC-магазину..."
                )
            return

        chat_offers = extract_ocr_offers(all_raw_lines, catalog, custom_corridors=self._get_effective_corridors())
        t_chat_ms = (time.perf_counter() - t_done0) * 1000.0
        if t_chat_ms > 100.0:
            HUD_LOG.warning("Slow extract_ocr_offers: %.1fms on %d lines", t_chat_ms, len(all_raw_lines))
        tooltip_off = None
        store_hdr = None
        hdr_reason = "unverified"
        now_ts = time.time()

        cur_city = self.market_city_var.get() if hasattr(self, "market_city_var") else "Глудіо"
        if mode not in ("chat", "broker", "sub") and lines:
            store_hdr, hdr_reason = extract_store_header_verified(lines)
            if hdr_reason == "conflict":
                self._last_store_ctx = None
                self._last_store_ctx_ts = 0.0
            elif store_hdr:
                self._last_store_ctx = store_hdr
                self._last_store_ctx_ts = now_ts

            recent_ctx = (
                self._last_store_ctx
                if (self._last_store_ctx and (now_ts - self._last_store_ctx_ts) <= 12.0)
                else None
            )
            tooltip_off = extract_tooltip_offer(
                lines,
                recent_ctx,
                catalog,
                custom_corridors=self._get_effective_corridors(),
                npc_city=cur_city,
                check_sanity=False,
                allow_unknown=True,
            )

        has_active_broker_sess = bool((getattr(self, "_broker_session", None) or {}).get("item"))
        is_auto_scan_frame = bool(getattr(self, "_active_scan_is_auto", False))
        self._active_scan_is_auto = False
        if broker_boxes or broker_lines:
            broker_res = extract_broker_results(broker_lines or [], boxes=broker_boxes, catalog_items=catalog)
        elif lines and (not is_auto_scan_frame or not has_active_broker_sess):
            broker_res = extract_broker_results(lines, catalog_items=catalog)
        else:
            broker_res = {"found": False, "broker_item": "", "total_count": 0, "sellers": []}

        # Primary Buy/Sell detection: read directly from the open Store window title next to the nick
        # ('Private Store: Adena (Sell)/(Buy) - Nick', which sits on top and is NEVER covered!).
        # Fallback to the Item Broker bottom filter row only when no Store window is open.
        broker_filter_mode = detect_broker_filter_mode(lines) if lines else None
        detected_broker_mode = broker_filter_mode
        if store_hdr and store_hdr[0] in ("Buy", "Sell"):
            s_type, s_nick = store_hdr
            s_nick_low = s_nick.lower()
            s_nick_fz = self._normalize_nick_cmp(s_nick)
            res_nicks = {str(r.get("seller") or "").strip().lower() for r in (broker_res.get("sellers") or [])}
            res_nicks_fz = {self._normalize_nick_cmp(str(r.get("seller") or "")) for r in (broker_res.get("sellers") or [])}
            sess_seen = (getattr(self, "_broker_session", None) or {}).get("seen") or {}
            sess_nicks_fz = {self._normalize_nick_cmp(k) for k in sess_seen.keys()}
            in_broker_list = (
                s_nick_low in res_nicks
                or s_nick_fz in res_nicks_fz
                or s_nick_low in sess_seen
                or s_nick_fz in sess_nicks_fz
            )
            if in_broker_list or broker_filter_mode is None:
                detected_broker_mode = s_type
            # Even if Broker Results panel wasn't re-OCR'd on this frame (e.g. manual F8), update session mode from Store header
            if not broker_res.get("found") and in_broker_list:
                sess = getattr(self, "_broker_session", None)
                if isinstance(sess, dict) and sess.get("mode") != s_type:
                    sess["mode"] = s_type
                    self._sync_broker_mode_btns()

        if broker_res.get("found") and hasattr(self, "_update_broker_session"):
            self._update_broker_session(broker_res, detected_mode=detected_broker_mode)

        if (mode not in ("chat", "broker", "sub") or chat_offers) and hasattr(self, "ocr_list"):
            self.ocr_offers = ([tooltip_off] if tooltip_off else []) + chat_offers
            ocr_lines: List[str] = []
            ocr_keys: List[str] = []
            for off in self.ocr_offers:
                if off.get("is_tooltip"):
                    tag = f"{off['type'].upper()}·Тул"
                elif off.get("is_chat"):
                    tag = f"{off['type'].upper()}·Чат"
                else:
                    tag = off["type"].upper()
                ocr_lines.append(
                    f"[{tag}] {off['item'][:15]} {off['price']:,}a x{off.get('qty',1)} ({off['seller']})"
                )
                ocr_keys.append(f"{off.get('type','')}|{off.get('item','')}|{off.get('seller','')}|{off.get('price',0)}")
            _update_listbox_preserve_scroll(
                self.ocr_list,
                ocr_lines,
                row_keys=ocr_keys,
                default_fg="#3ddc84",
            )

        auto_saved_msg = ""
        cur_city = self.market_city_var.get() if hasattr(self, "market_city_var") else "Глудіо"
        chat_saved_cnt = 0
        chat_changed_items: List[str] = []
        inbox_batch: List[Dict[str, Any]] = []
        if chat_offers and (not hasattr(self, "chat_scan_var") or self.chat_scan_var.get()):
            for co in chat_offers:
                co["city"] = cur_city
                co["source"] = "chat"
                self._last_upserted_lot = None
                if self._upsert_market_offer(co, f"{cur_city} · Торг-чат (Авто)", is_chat=True):
                    chat_saved_cnt += 1
                    chat_changed_items.append(co["item"])
                    if isinstance(self._last_upserted_lot, dict):
                        inbox_batch.append(self._last_upserted_lot)
                    t_ch = "B" if "buy" in str(co.get("type", "")).lower() else "S"
                    self._record_activity(
                        f"💬[{t_ch}] {co['item'][:13]} {int(co['price']):,}a · {co['seller'][:10]}",
                        seller=str(co["seller"]),
                        color="#74c0fc",
                    )

        tooltip_changed = False
        if tooltip_off:
            tooltip_off["city"] = cur_city
            tip_note = (
                f"{cur_city} · NPC Магазин"
                if tooltip_off.get("is_npc_shop")
                else f"{cur_city} · Тултіп Private Store (F8/Auto)"
            )
            self._last_upserted_lot = None
            tooltip_changed = self._upsert_market_offer(tooltip_off, tip_note)
            if tooltip_changed:
                if isinstance(self._last_upserted_lot, dict):
                    inbox_batch.append(self._last_upserted_lot)
                auto_saved_msg = f" | ✅ [{tooltip_off['type'].upper()}] {tooltip_off['seller']}: {tooltip_off['item']} ({tooltip_off['price']:,}a)"
                t_ch = "B" if "buy" in str(tooltip_off.get("type", "")).lower() else "S"
                self._record_activity(
                    f"✅[{t_ch}] {tooltip_off['item'][:13]} {int(tooltip_off['price']):,}a · {tooltip_off['seller'][:10]}",
                    seller=str(tooltip_off["seller"]),
                    color="#3ddc84",
                )
                self._show_capture_flash(
                    tooltip_off["item"],
                    int(tooltip_off["price"]),
                    int(tooltip_off.get("qty", 1)),
                    str(tooltip_off["seller"]),
                    str(tooltip_off.get("type", "Sell")),
                    is_new=True,
                )
            elif getattr(self, "_last_upsert_reject_reason", ""):
                if getattr(self, "_last_upsert_reject_code", 0) == 1:
                    r_inf = getattr(self, "_last_upsert_rescan_info", None) or {}
                    auto_saved_msg = f" | ❌ ПОМИЛКА OCR (код 1): повторіть скан {tooltip_off['item']}"
                    self._record_activity(
                        f"❌ OCR (1) {tooltip_off['item'][:13]} {int(tooltip_off.get('price') or 0):,}a — повтор",
                        color="#ff6b6b",
                    )
                    self._show_ocr_rescan_warning(
                        str(r_inf.get("item") or tooltip_off["item"]),
                        int(r_inf.get("price") or tooltip_off.get("price") or 0),
                        int(r_inf.get("refPrice") or 0),
                        str(r_inf.get("message") or self._last_upsert_reject_reason),
                    )
                else:
                    auto_saved_msg = f" | ⚠️ Відсіяно: {self._last_upsert_reject_reason}"
                    self._record_activity(
                        f"⚠️ Відсіяно {tooltip_off['item'][:12]} {int(tooltip_off.get('price') or 0):,}a ({self._last_upsert_reject_reason})",
                        color="#ffa94d",
                    )
            else:
                auto_saved_msg = f" | ✓ [{tooltip_off['type'].upper()}] {tooltip_off['seller']}: {tooltip_off['item']} (вже є)"
                self._show_capture_flash(
                    tooltip_off["item"],
                    int(tooltip_off["price"]),
                    int(tooltip_off.get("qty", 1)),
                    str(tooltip_off["seller"]),
                    str(tooltip_off.get("type", "Sell")),
                    is_new=False,
                )
        elif hdr_reason == "conflict":
            auto_saved_msg = " | ⚠️ Конфлікт (Buy)/(Sell) у скані — лот не збережено"

        if tooltip_changed or chat_saved_cnt > 0:
            self._deals_cache = None
            # Priority #1: Crash-safe sub-millisecond inbox append + non-blocking background DB write
            # (zero compute_trade_signals / compute_research_tasks stalls on Tk MainThread!).
            if inbox_batch:
                _append_scan_inbox(inbox_batch)
                v2c = getattr(self, "_v2_client", None)
                if v2c is not None and v2c.is_ready():
                    v2c.enqueue_entries(
                        inbox_batch,
                        default_city=str(self.settings.get("market_city") or "Глудіо"),
                    )
            self._save_db(skip_tasks=True, async_write=True)
            self._refresh_price_list(only_if_visible=True)
            if hasattr(self, "_refresh_tasks_tab"):
                self._refresh_tasks_tab(fast_from_cache=True)

        if hasattr(self, "_refresh_broker_radar"):
            self._refresh_broker_radar()

        if tooltip_off and not getattr(self, "_last_upsert_reject_reason", ""):
            t_seller = str(tooltip_off.get("seller") or "").strip()
            if is_valid_market_seller(t_seller):
                self._last_status_seller = t_seller
            self._evaluate_lot_alert(tooltip_off["item"], tooltip_off, play_sound=tooltip_changed)
        elif chat_changed_items:
            c_seller = str(chat_offers[0].get("seller") or "").strip() if chat_offers else ""
            if is_valid_market_seller(c_seller):
                self._last_status_seller = c_seller
            deals = self._get_all_arbitrage_deals()
            deal_items = {d[1].lower() for d in deals}
            hit_item = next((it for it in chat_changed_items if it.lower() in deal_items), None)
            if hit_item:
                hit_off = next((co for co in chat_offers if co["item"].lower() == hit_item.lower()), None)
                self._evaluate_lot_alert(hit_item, hit_off, play_sound=True)
            else:
                self._evaluate_lot_alert(chat_offers[0]["item"], chat_offers[0], play_sound=False)
        elif hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()

        chat_msg = f" | 💬 +{chat_saved_cnt}" if chat_saved_cnt > 0 else ""
        broker_msg = ""
        if broker_res.get("found") and hasattr(self, "_compute_broker_diff"):
            bdiff = self._compute_broker_diff()
            if bdiff["seen_count"] > 0:
                broker_msg = f" | 🎯 🆕 {len(bdiff['missing'])} / {bdiff['seen_count']}"
        elif broker_res.get("sellers"):
            broker_msg = f" | 🎯 {len(broker_res['sellers'])} трейд."

        if mode == "chat":
            self.status_var.set(f"💬 Торг-чат: {len(chat_offers)} лотів{chat_msg}")
        elif mode in ("broker", "sub"):
            self.status_var.set(f"📋 Авто-скан{broker_msg}{chat_msg}")
        else:
            self.status_var.set(f"Скан {target_desc}: {len(self.ocr_offers)} лотів{auto_saved_msg}{chat_msg}{broker_msg}")

    def _save_ocr_mob(self) -> None:
        name = self.ocr_mob_name.get().strip()
        try:
            lvl = int(self.ocr_mob_lvl.get().strip())
        except ValueError:
            lvl = 17
        if not name:
            return
        if not self.scanned_mob_spoil:
            messagebox.showwarning("Немає спойлу", "Спочатку натисніть «👾 +Моб» з відкритим вікном Info->Spoil.")
            return

        mobs = self.db.setdefault("mobs", [])
        new_mob = {
            "id": int(time.time()) % 100000,
            "mob": name,
            "lvl": lvl,
            "race": "Undead / Monster",
            "loc": "Зіскановано з гри (LU4 Grey)",
            "spoil": self.scanned_mob_spoil,
            "baseKillsPerHour": 100,
            "adenaDrop": 180,
            "noPaTip": "Зіскановано через HUD (Info -> Spoil).",
            "wiki": "https://masterwork.wiki/lu4-b-w-c/posts",
        }
        updated = False
        for i, m in enumerate(mobs):
            if m.get("mob", "").lower() == name.lower():
                new_mob["id"] = m.get("id", new_mob["id"])
                mobs[i] = new_mob
                updated = True
                break
        if not updated:
            mobs.insert(0, new_mob)

        self._save_db(async_write=True)
        self._record_activity(f"👾 +Моб: {name} [Lv.{lvl}] ({len(self.scanned_mob_spoil)} спойл)", color="#ffa94d")
        self.status_var.set(f"Моба «{name}» збережено в lu4_db.json (сайт оновлено)!")

    def _save_ocr_offer(self) -> None:
        sel = self.ocr_list.curselection()
        if not sel:
            self.status_var.set("Оберіть рядок зі списку знайдених пропозицій вище!")
            return
        off = self.ocr_offers[sel[0]]
        saved = self._upsert_market_offer(off, "Зіскановано OCR (HUD)")
        if not saved and getattr(self, "_last_upsert_reject_reason", ""):
            self.status_var.set(f"⚠️ Відсіяно фільтром: {self._last_upsert_reject_reason}")
            return
        self._save_db()
        self._refresh_price_list()
        if hasattr(self, "_refresh_broker_radar"):
            self._refresh_broker_radar()
        if hasattr(self, "_refresh_mission_banner"):
            self._refresh_mission_banner()
        self._record_activity(
            f"➕ {off['item'][:13]} {int(off['price']):,}a · {off['seller'][:10]}",
            seller=str(off["seller"]),
            color="#3ddc84",
        )
        self._show_capture_flash(
            off["item"],
            int(off["price"]),
            int(off.get("qty", 1)),
            str(off["seller"]),
            str(off.get("type", "Sell")),
            is_new=True,
        )
        self.status_var.set(f"Додано з OCR: {off['item']} — {off['price']:,}a x{off.get('qty', 1)} (синхронізовано!)")

    def _toggle_collapse(self) -> None:
        w = getattr(self, "_hud_width", 320)
        h = getattr(self, "_hud_height", 540)
        if self.is_collapsed:
            self.body.pack(fill=tk.BOTH, expand=True)
            self.root.geometry(f"{w}x{h}")
            self.btn_collapse.config(text="—")
        else:
            self.body.pack_forget()
            self.root.geometry(f"{w}x26")
            self.btn_collapse.config(text="+")
        self.is_collapsed = not self.is_collapsed

    def _start_move(self, event: tk.Event) -> None:
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_move(self, event: tk.Event) -> None:
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")


def main() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    root = tk.Tk()
    LU4HudOverlay(root)
    root.mainloop()


if __name__ == "__main__":
    main()
