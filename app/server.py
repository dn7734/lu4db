"""
LU4 Black — Local Sync Server & MasterWork Wiki Parser (Flask)

Serves the web companion at http://127.0.0.1:5000 and synchronizes the shared
JSON database (lu4_db.json) between the desktop HUD overlay and the browser.
"""

import json
import logging
import os
import re
import socket
import sys
import threading
import time
import zlib
from typing import Any, Dict, List, Optional, Tuple

from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS
from lxml import html as lxml_html
import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from app_settings import (  # noqa: E402
    DEFAULT_SETTINGS,
    ensure_settings_in_db,
    get_default_corridors_display,
    get_effective_corridors,
    normalize_settings,
)
from armor_sets import enrich_catalog_with_armor_sets  # noqa: E402
import db_split  # noqa: E402
from hud_logger import get_app_logger, install_crash_hooks  # noqa: E402
from wiki_scraper import CATALOG_ITEMS, _enrich_mob_defaults, match_catalog_item, rebuild_and_save_db  # noqa: E402
from market_filters import (  # noqa: E402
    BARE_INVALID_ITEM_NAMES,
    MAX_LOTS_PER_ITEM_SIDE,
    compute_cheapest_npc_crystal_prices,
    deduplicate_catalog_items,
    filter_statistical_outliers,
    is_broken_equipment_or_package_lot,
    is_direct_store_scan,
    is_plausible_item_name,
    is_sane_market_price,
    is_seat_holder_outlier_lot,
    is_valid_market_seller,
    prune_excess_lots_per_item,
)
from tavern_engine import (  # noqa: E402
    build_catalog_lookup,
    build_market_index,
    compute_research_tasks,
    detect_character_role,
    evaluate_tavern_lot,
    fix_catalog_item_category,
    get_live_mc_rate,
    is_equipment_category,
    normalize_tavern_skills,
    parse_gender_from_chibi,
    parse_item_variant,
    parse_tavern_list_html,
    resolve_tavern_chibi,
    parse_tavern_purchase_html,
    sanitize_non_equip_variants_in_db,
    search_tavern_lots,
)
from telegram_notifier import (  # noqa: E402
    TelegramAlertEngine,
    detect_telegram_chat_id,
    send_telegram_message,
)

SRV_LOG = get_app_logger("lu4_server", "server.log")
install_crash_hooks(SRV_LOG, "server_fault.log")

DB_PATH = os.path.join(APP_DIR, "lu4_db.json")
BACKEND_ANALYTICS_INTERVAL_SEC = 15.0
DB_LOCK = threading.Lock()
_ANALYTICS_LOCK = threading.Lock()
_DB_CACHE: Dict[str, Any] = {"path": "", "mtime": -1.0, "text": None, "data": None, "get_payload": None}
_SECTION_CACHE: Dict[str, Any] = {"path": "", "mtime": -1.0, "lore_mtime": -1.0, "tavern_mtime": -1.0, "parts": {}}
_SIDECAR_CACHE: Dict[str, Any] = {
    "db_path": "",
    "lore_mtime": -1.0,
    "lore_data": None,
    "lore_parts": {},
    "tavern_mtime": -1.0,
    "tavern_data": None,
    "tavern_parts": {},
    "crcs": {},
}
_ANALYTICS_STATE: Dict[str, Any] = {
    "last_sig": None,
    "last_run_ts": 0.0,
    "last_seen_db_mtime": 0.0,
    "tasks_sig": None,
    "tasks_ts": 0.0,
    "runs": 0,
    "last_stats": {},
}
TG_ENGINE = TelegramAlertEngine()

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024
CORS(
    app,
    resources={
        r"/api/.*": {
            "origins": [
                r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
                r"^chrome-extension://.*$",
                "https://lu4.org",
            ]
        }
    },
)


def _default_db() -> Dict[str, Any]:
    return {
        "version": 2,
        "server": "Lu4 - Grey",
        "wikiBase": "https://masterwork.wiki/lu4-b-w-c/posts",
        "marketData": [],
        "npcShopPrices": {},
        "tavernLots": [],
        "researchTasks": [],
        "tavernIgnoredItems": [],
        "tavernDeferredItems": [],
        "mobs": [],
        "promos": [],
        "questProgress": {},
        "clanBasket": [],
        "signalHistory": [],
        "settings": normalize_settings(None),
    }


def _invalidate_db_cache() -> None:
    _DB_CACHE["path"] = ""
    _DB_CACHE["mtime"] = -1.0
    _DB_CACHE["text"] = None
    _DB_CACHE["data"] = None
    _DB_CACHE["get_payload"] = None
    _SECTION_CACHE["path"] = ""
    _SECTION_CACHE["mtime"] = -1.0
    _SECTION_CACHE["lore_mtime"] = -1.0
    _SECTION_CACHE["tavern_mtime"] = -1.0
    _SECTION_CACHE["parts"] = {}
    _SIDECAR_CACHE["db_path"] = ""
    _SIDECAR_CACHE["lore_mtime"] = -1.0
    _SIDECAR_CACHE["lore_data"] = None
    _SIDECAR_CACHE["lore_parts"] = {}
    _SIDECAR_CACHE["tavern_mtime"] = -1.0
    _SIDECAR_CACHE["tavern_data"] = None
    _SIDECAR_CACHE["tavern_parts"] = {}
    _SIDECAR_CACHE["crcs"] = {}
    _ANALYTICS_STATE["last_sig"] = None
    _ANALYTICS_STATE["last_seen_db_mtime"] = 0.0
    _ANALYTICS_STATE["tasks_sig"] = None
    _ANALYTICS_STATE["tasks_ts"] = 0.0


def slim_tavern_lot(lot: Dict[str, Any]) -> None:
    """Strip duplicated derived fields (`evaluation.items`, redundant `inventory` string) in-place."""
    if not isinstance(lot, dict):
        return
    ev = lot.get("evaluation")
    if isinstance(ev, dict):
        if "items" in ev:
            ev_items = ev.get("items")
            ev["itemsCount"] = len(ev_items) if isinstance(ev_items, list) else int(ev.get("itemsCount") or 0)
            del ev["items"]
        elif "itemsCount" not in ev:
            inv_items = lot.get("inventoryItems")
            if isinstance(inv_items, list):
                ev["itemsCount"] = len(inv_items)
    inv_list = lot.get("inventoryItems")
    if isinstance(inv_list, list) and inv_list:
        lot.pop("inventory", None)


def slim_tavern_lots(data: Dict[str, Any]) -> None:
    """Apply `slim_tavern_lot` across all `tavernLots` in a DB dict."""
    if not isinstance(data, dict):
        return
    lots = data.get("tavernLots")
    if isinstance(lots, list):
        for lot in lots:
            slim_tavern_lot(lot)


def _serialize_db_and_sections(data: Dict[str, Any]) -> Tuple[str, Dict[str, Tuple[str, str]]]:
    """Serialize DB once into full JSON string + per-section `(crc32_hex, json_str)` cache."""
    parts: Dict[str, Tuple[str, str]] = {}
    json_chunks: List[str] = []
    for k, v in data.items():
        key_str = str(k)
        if key_str.startswith("_"):
            continue
        val_json = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        ver = format(zlib.crc32(val_json.encode("utf-8")) & 0xFFFFFFFF, "x")
        parts[key_str] = (ver, val_json)
        json_chunks.append(f"{json.dumps(key_str, ensure_ascii=False)}:{val_json}")
    raw_txt = "{" + ",".join(json_chunks) + "}"
    return raw_txt, parts


def _atomic_write_json_text(target_path: str, raw_txt: str, label: str = "write_db") -> None:
    """Write JSON atomically using a unique per-process/thread temp file so HUD & server never collide."""
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    last_err: Optional[Exception] = None
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(raw_txt)
        for attempt in range(10):
            try:
                os.replace(tmp_path, target_path)
                return
            except PermissionError as exc:
                last_err = exc
                if attempt == 9:
                    SRV_LOG.error("%s PermissionError exhausted: %s", label, exc)
                time.sleep(0.04 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _reset_caches_if_db_path_changed() -> None:
    if _SIDECAR_CACHE.get("db_path") != DB_PATH:
        _DB_CACHE.update({"path": DB_PATH, "mtime": -1.0, "text": None, "data": None, "get_payload": None})
        _SECTION_CACHE.update({"path": DB_PATH, "mtime": -1.0, "lore_mtime": -1.0, "tavern_mtime": -1.0, "parts": {}})
        _SIDECAR_CACHE.update({
            "db_path": DB_PATH,
            "lore_mtime": -1.0,
            "lore_data": None,
            "lore_parts": {},
            "tavern_mtime": -1.0,
            "tavern_data": None,
            "tavern_parts": {},
            "crcs": {},
        })


def _refresh_sidecar_cache_locked(need_parts: bool = False) -> Tuple[float, float]:
    _reset_caches_if_db_path_changed()
    lore_path, tavern_path = db_split.get_sidecar_paths(DB_PATH)
    lore_mtime = os.path.getmtime(lore_path) if os.path.exists(lore_path) else -1.0
    if lore_mtime < 0:
        _SIDECAR_CACHE["lore_mtime"] = -1.0
        _SIDECAR_CACHE["lore_data"] = None
        _SIDECAR_CACHE["lore_parts"] = {}
    elif abs(float(_SIDECAR_CACHE.get("lore_mtime", -1.0)) - lore_mtime) > 1e-6 or _SIDECAR_CACHE["lore_data"] is None or (need_parts and not _SIDECAR_CACHE["lore_parts"]):
        ld = db_split.read_json_retry(lore_path)
        if isinstance(ld, dict):
            _SIDECAR_CACHE["lore_data"] = ld
            _SIDECAR_CACHE["lore_mtime"] = lore_mtime
            if need_parts or not _SIDECAR_CACHE["lore_parts"]:
                _, lparts = db_split._build_group_payload_and_parts(ld, db_split.LORE_KEYS)
                _SIDECAR_CACHE["lore_parts"] = lparts

    tav_mtime = os.path.getmtime(tavern_path) if os.path.exists(tavern_path) else -1.0
    if tav_mtime < 0:
        _SIDECAR_CACHE["tavern_mtime"] = -1.0
        _SIDECAR_CACHE["tavern_data"] = None
        _SIDECAR_CACHE["tavern_parts"] = {}
    elif abs(float(_SIDECAR_CACHE.get("tavern_mtime", -1.0)) - tav_mtime) > 1e-6 or _SIDECAR_CACHE["tavern_data"] is None or (need_parts and not _SIDECAR_CACHE["tavern_parts"]):
        td = db_split.read_json_retry(tavern_path)
        if isinstance(td, dict):
            _SIDECAR_CACHE["tavern_data"] = td
            _SIDECAR_CACHE["tavern_mtime"] = tav_mtime
            if need_parts or not _SIDECAR_CACHE["tavern_parts"]:
                _, tparts = db_split._build_group_payload_and_parts(td, db_split.TAVERN_KEYS)
                _SIDECAR_CACHE["tavern_parts"] = tparts
    return lore_mtime, tav_mtime


def _read_db_locked() -> Dict[str, Any]:
    _reset_caches_if_db_path_changed()
    if not os.path.exists(DB_PATH):
        return _default_db()
    mtime = os.path.getmtime(DB_PATH)
    if _DB_CACHE["text"] is not None and abs(_DB_CACHE["mtime"] - mtime) < 1e-6:
        parsed = json.loads(_DB_CACHE["text"])
        _refresh_sidecar_cache_locked(need_parts=False)
        lore_d = _SIDECAR_CACHE.get("lore_data")
        if isinstance(lore_d, dict):
            for k in db_split.LORE_KEYS:
                if k in lore_d and not parsed.get(k):
                    parsed[k] = lore_d[k]
        tav_d = _SIDECAR_CACHE.get("tavern_data")
        if isinstance(tav_d, dict):
            for k in db_split.TAVERN_KEYS:
                if k in tav_d and not parsed.get(k):
                    parsed[k] = tav_d[k]
        ensure_settings_in_db(parsed)
        if isinstance(parsed.get("catalogItems"), list):
            enrich_catalog_with_armor_sets(parsed["catalogItems"])
        return parsed
    last_err: Optional[Exception] = None
    for attempt in range(6):
        try:
            with open(DB_PATH, "r", encoding="utf-8") as fh:
                raw_txt = fh.read()
            parsed = json.loads(raw_txt)
            _DB_CACHE["mtime"] = os.path.getmtime(DB_PATH)
            _DB_CACHE["text"] = raw_txt
            _DB_CACHE["data"] = parsed
            _DB_CACHE["get_payload"] = None
            _refresh_sidecar_cache_locked(need_parts=False)
            lore_d = _SIDECAR_CACHE.get("lore_data")
            if isinstance(lore_d, dict):
                for k in db_split.LORE_KEYS:
                    if k in lore_d and not parsed.get(k):
                        parsed[k] = lore_d[k]
            tav_d = _SIDECAR_CACHE.get("tavern_data")
            if isinstance(tav_d, dict):
                for k in db_split.TAVERN_KEYS:
                    if k in tav_d and not parsed.get(k):
                        parsed[k] = tav_d[k]
            ensure_settings_in_db(parsed)
            if isinstance(parsed.get("catalogItems"), list):
                enrich_catalog_with_armor_sets(parsed["catalogItems"])
            return parsed
        except (PermissionError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt == 5:
                SRV_LOG.warning("read_db retry exhausted: %s", exc)
            time.sleep(0.05)
    raise last_err  # type: ignore[misc]


def read_db() -> Dict[str, Any]:
    with DB_LOCK:
        return _read_db_locked()


def _write_db_locked(data: Dict[str, Any], label: str = "write_db") -> float:
    _reset_caches_if_db_path_changed()
    slim_tavern_lots(data)
    del_raw = data.get("deletedLotIds")
    if isinstance(del_raw, list) and del_raw:
        del_clean: List[int] = []
        del_set: set = set()
        for x in del_raw:
            try:
                xi = int(x)
                if xi > 0 and xi not in del_set:
                    del_set.add(xi)
                    del_clean.append(xi)
            except (TypeError, ValueError):
                continue
        if len(del_clean) > 500:
            del_clean = del_clean[-500:]
        data["deletedLotIds"] = del_clean
        if del_set and isinstance(data.get("marketData"), list):
            data["marketData"] = [
                m for m in data["marketData"]
                if isinstance(m, dict) and int(m.get("id") or 0) not in del_set
            ]
    if isinstance(data.get("catalogItems"), list):
        enrich_catalog_with_armor_sets(data["catalogItems"])
    hot_db, sidecar_parts = db_split.sync_sidecars_on_write(data, DB_PATH, crc_cache=_SIDECAR_CACHE["crcs"])
    raw_txt, hot_parts = _serialize_db_and_sections(hot_db)
    _atomic_write_json_text(DB_PATH, raw_txt, label=label)
    mtime = os.path.getmtime(DB_PATH)
    lore_path, tavern_path = db_split.get_sidecar_paths(DB_PATH)
    lore_mtime = os.path.getmtime(lore_path) if os.path.exists(lore_path) else -1.0
    tav_mtime = os.path.getmtime(tavern_path) if os.path.exists(tavern_path) else -1.0
    if lore_mtime >= 0:
        _SIDECAR_CACHE["lore_mtime"] = lore_mtime
        _SIDECAR_CACHE["lore_data"] = {k: data[k] for k in db_split.LORE_KEYS if k in data}
        _SIDECAR_CACHE["lore_parts"] = {k: v for k, v in sidecar_parts.items() if k in db_split.LORE_KEYS}
    if tav_mtime >= 0:
        _SIDECAR_CACHE["tavern_mtime"] = tav_mtime
        _SIDECAR_CACHE["tavern_data"] = {k: data[k] for k in db_split.TAVERN_KEYS if k in data}
        _SIDECAR_CACHE["tavern_parts"] = {k: v for k, v in sidecar_parts.items() if k in db_split.TAVERN_KEYS}
    merged_parts = dict(sidecar_parts)
    merged_parts.update(hot_parts)
    _DB_CACHE["mtime"] = mtime
    _DB_CACHE["text"] = raw_txt
    _DB_CACHE["data"] = data
    _DB_CACHE["get_payload"] = None
    _SECTION_CACHE["path"] = DB_PATH
    _SECTION_CACHE["mtime"] = mtime
    _SECTION_CACHE["lore_mtime"] = lore_mtime
    _SECTION_CACHE["tavern_mtime"] = tav_mtime
    _SECTION_CACHE["parts"] = merged_parts
    return mtime


def _ensure_sections() -> Tuple[float, Dict[str, Tuple[str, str]]]:
    with DB_LOCK:
        _reset_caches_if_db_path_changed()
        exists = os.path.exists(DB_PATH)
        mtime = os.path.getmtime(DB_PATH) if exists else 0.0
        lore_path, tavern_path = db_split.get_sidecar_paths(DB_PATH)
        lore_mtime = os.path.getmtime(lore_path) if os.path.exists(lore_path) else -1.0
        tav_mtime = os.path.getmtime(tavern_path) if os.path.exists(tavern_path) else -1.0
        if (not exists) and _SECTION_CACHE["mtime"] == 0.0 and _SECTION_CACHE["parts"]:
            return 0.0, dict(_SECTION_CACHE["parts"])
        if (
            exists
            and _SECTION_CACHE["parts"]
            and abs(_SECTION_CACHE["mtime"] - mtime) < 1e-6
            and abs(float(_SECTION_CACHE.get("lore_mtime", -1.0)) - lore_mtime) < 1e-6
            and abs(float(_SECTION_CACHE.get("tavern_mtime", -1.0)) - tav_mtime) < 1e-6
        ):
            return mtime, dict(_SECTION_CACHE["parts"])
        # Re-serialize ONLY the light hot DB when it changed, reusing cached sidecar parts!
        _refresh_sidecar_cache_locked(need_parts=True)
        hot_parsed = db_split.read_json_retry(DB_PATH) if exists else _default_db()
        if not isinstance(hot_parsed, dict):
            hot_parsed = _default_db()
        ensure_settings_in_db(hot_parsed)
        if isinstance(hot_parsed.get("catalogItems"), list):
            enrich_catalog_with_armor_sets(hot_parsed["catalogItems"])
        cur_mtime = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0.0
        _raw_txt, hot_parts = _serialize_db_and_sections(hot_parsed)
        merged_parts: Dict[str, Tuple[str, str]] = {}
        merged_parts.update(_SIDECAR_CACHE.get("lore_parts") or {})
        merged_parts.update(_SIDECAR_CACHE.get("tavern_parts") or {})
        merged_parts.update(hot_parts)
        _SECTION_CACHE["path"] = DB_PATH
        _SECTION_CACHE["mtime"] = cur_mtime
        _SECTION_CACHE["lore_mtime"] = lore_mtime
        _SECTION_CACHE["tavern_mtime"] = tav_mtime
        _SECTION_CACHE["parts"] = merged_parts
        return cur_mtime, dict(merged_parts)


def write_db(data: Dict[str, Any]) -> None:
    with DB_LOCK:
        _write_db_locked(data, label="write_db")


def _clean_wiki_item_row(row_text: str) -> Optional[Dict[str, Any]]:
    """Parse 'Haste Potion NG 1 3.444200%' or 'Animal Bone 1 - 3 12.500000%' into item dict."""
    pct_match = re.search(r"(\d{1,3}(?:[.,]\d{1,8})?)\s*%", row_text)
    if not pct_match:
        return None
    pct_val = float(pct_match.group(1).replace(",", "."))
    if not (0.0001 <= pct_val <= 100.0):
        return None

    left = row_text[: pct_match.start()].strip(" -:|•\t")
    avg_qty = 1.0
    qty_range = re.search(r"\s+(\d+)\s*-\s*(\d+)\s*$", left)
    if qty_range:
        avg_qty = (int(qty_range.group(1)) + int(qty_range.group(2))) / 2.0
        left = left[: qty_range.start()].strip()
    else:
        qty_single = re.search(r"\s+(\d+)\s*$", left)
        if qty_single:
            avg_qty = float(qty_single.group(1))
            left = left[: qty_single.start()].strip()

    # Strip grade badges like 'NG', 'D', 'C', 'B', 'A', 'S' at the end of item name (NEVER strip 'Tier D/C/B/A/S'!)
    left = re.sub(
        r"(?<!\btier)(?<!\bgrade)(?<!\brank)\s+(?:NG|D|C|B|A|S)\s*$",
        "",
        left,
        flags=re.IGNORECASE,
    ).strip()
    if not (2 <= len(left) <= 52):
        return None
    return {
        "item": left,
        "chance": round(pct_val / 100.0, 6),
        "avgQty": avg_qty if avg_qty != int(avg_qty) else int(avg_qty),
    }


def _extract_json_drop_spoil(raw_html: str) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """Inspect Next.js / SSR embedded JSON scripts for explicit 'spoil' and 'drop' lists."""
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", raw_html, re.DOTALL | re.IGNORECASE)
    found_spoil: List[Dict[str, Any]] = []
    found_drop: List[Dict[str, Any]] = []

    def walk(node: Any, parent_key: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k.lower())
        elif isinstance(node, list) and node and isinstance(node[0], dict):
            target = None
            if "spoil" in parent_key:
                target = found_spoil
            elif "drop" in parent_key:
                target = found_drop
            if target is not None:
                for entry in node:
                    name = entry.get("name") or entry.get("itemName") or (
                        entry.get("item", {}).get("name") if isinstance(entry.get("item"), dict) else entry.get("item")
                    )
                    chance_raw = entry.get("chance") or entry.get("rate") or entry.get("dropChance")
                    if name and chance_raw is not None:
                        try:
                            c_val = float(chance_raw)
                            # Normalize if provided as percentage (>1) vs probability (0..1)
                            prob = round(c_val / 100.0, 6) if c_val > 1.0 else round(c_val, 6)
                            clean_n = re.sub(r"\s+(?:NG|D|C|B|A|S)\s*$", "", str(name)).strip()
                            target.append({
                                "item": clean_n,
                                "chance": prob,
                                "avgQty": entry.get("amount") or entry.get("minCount") or 1,
                            })
                        except (TypeError, ValueError):
                            pass
            for item in node:
                walk(item, parent_key)

    for script_body in scripts:
        if "spoil" not in script_body.lower():
            continue
        stripped = script_body.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                walk(json.loads(stripped))
            except json.JSONDecodeError:
                pass

    if found_spoil or found_drop:
        return {"spoil": found_spoil, "drop": found_drop}
    return None


def parse_wiki_html(raw_html: str, url: str) -> Dict[str, Any]:
    """
    Parse MasterWork Wiki HTML into separated `spoil` and `drop` lists with
    6-decimal precision (never rounding 0.446000% down to 0%).
    """
    tree = lxml_html.fromstring(raw_html)

    h1_texts = [t.strip() for t in tree.xpath("//h1//text()") if t.strip()]
    title_texts = [t.strip() for t in tree.xpath("//title//text()") if t.strip()]
    page_title = h1_texts[0] if h1_texts else (title_texts[0] if title_texts else "Wiki Page")

    lvl_match = re.search(r"(?:Lv\.?|Level|Уровень)\s*(\d{1,2})", raw_html, re.IGNORECASE)
    mob_lvl = int(lvl_match.group(1)) if lvl_match else 17

    id_match = re.search(r"/(?:npc|mobs)/(\d+)-([a-z0-9-]+)", url, re.IGNORECASE)
    mob_id = int(id_match.group(1)) if id_match else int(time.time()) % 100000
    if id_match and not h1_texts:
        page_title = id_match.group(2).replace("-", " ").title()

    clean_name = re.sub(r"\s*[-|].*$", "", page_title).strip()
    clean_name = re.sub(r"\s*(?:Lv\.?|Level)\s*\d+.*$", "", clean_name, flags=re.IGNORECASE).strip()

    spoil_items: List[Dict[str, Any]] = []
    drop_items: List[Dict[str, Any]] = []

    json_parsed = _extract_json_drop_spoil(raw_html)
    if json_parsed:
        spoil_items = json_parsed["spoil"]
        drop_items = json_parsed["drop"]
    else:
        item_tables: List[Tuple[str, List[Dict[str, Any]]]] = []
        for tbl in tree.xpath("//table"):
            rows_parsed: List[Dict[str, Any]] = []
            for tr in tbl.xpath(".//tr"):
                row_text = " ".join(t.strip() for t in tr.xpath(".//text()") if t.strip())
                if len(row_text) < 4 or len(row_text) > 180:
                    continue
                parsed_row = _clean_wiki_item_row(row_text)
                if parsed_row:
                    rows_parsed.append(parsed_row)
            if not rows_parsed:
                continue

            # Detect table role via ancestor id/class/data-tab or preceding heading
            ctx_parts = tbl.xpath("ancestor-or-self::*/@id | ancestor-or-self::*/@data-tab | ancestor-or-self::*/@aria-labelledby | preceding::h2[1]//text() | preceding::h3[1]//text()")
            ctx_str = " ".join(str(x).lower() for x in ctx_parts)
            role = "spoil" if "spoil" in ctx_str else ("drop" if "drop" in ctx_str else "unknown")
            item_tables.append((role, rows_parsed))

        if item_tables:
            for idx, (role, rows) in enumerate(item_tables):
                if role == "spoil":
                    spoil_items.extend(rows)
                elif role == "drop":
                    drop_items.extend(rows)
                else:
                    # MasterWork Wiki puts Drop tab table first, Spoil tab table second
                    if idx == 0 and len(item_tables) > 1:
                        drop_items.extend(rows)
                    elif idx == 1:
                        spoil_items.extend(rows)
                    else:
                        drop_items.extend(rows)

    discovered_links: List[Dict[str, str]] = []
    for a in tree.xpath("//a[@href]"):
        href = a.get("href", "").strip()
        label = " ".join(t.strip() for t in a.xpath(".//text()") if t.strip())
        if ("/lu4-b-w-c/" in href or "/posts/" in href or "/npc/" in href or "/mobs/" in href or "/items/" in href) and len(label) >= 3:
            base_host = "https://lu4.click" if "lu4.click" in url else "https://masterwork.wiki"
            full_href = href if href.startswith("http") else f"{base_host}{href}"
            discovered_links.append({"title": label[:80], "url": full_href})

    mob_dict = None
    if spoil_items or drop_items or "/npc/" in url.lower() or "/mobs/" in url.lower():
        mob_dict = _enrich_mob_defaults({
            "id": mob_id,
            "mob": clean_name or "Unknown Mob",
            "lvl": mob_lvl,
            "race": "Undead / Monster",
            "loc": "Wiki Import (lu4-b-w-c / lu4.click)",
            "spoil": spoil_items[:15],
            "drop": drop_items[:15],
            "baseKillsPerHour": 95,
            "adenaDrop": 180,
            "noPaTip": f"Імпортовано з {url}",
            "wiki": url,
            "lu4Click": url if "lu4.click" in url else f"https://lu4.click/mobs/{mob_id}-{re.sub(r'[^a-z0-9]+', '-', (clean_name or 'mob').lower()).strip('-')}/",
        })

    return {
        "url": url,
        "title": page_title,
        "mob": mob_dict,
        "links": discovered_links[:30],
    }


def parse_wiki_url(url: str) -> Dict[str, Any]:
    """Fetch URL from masterwork.wiki and parse Drop vs Spoil."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    resp = requests.get(url, headers=headers, timeout=12)
    resp.raise_for_status()
    return parse_wiki_html(resp.text, url)


@app.route("/")
def serve_index():
    return send_from_directory(APP_DIR, "index.html")


@app.route("/assets/<path:filename>")
def serve_asset(filename: str):
    assets_dir = os.path.join(APP_DIR, "assets")
    resp = send_from_directory(assets_dir, filename)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/api/spawns", methods=["GET"])
def api_get_spawns():
    spawns_path = os.path.join(APP_DIR, "lu4_spawns.json")
    if os.path.exists(spawns_path):
        with open(spawns_path, "r", encoding="utf-8") as fh:
            raw_sp = fh.read()
        resp = Response(raw_sp, mimetype="application/json")
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp
    return jsonify({"map": {"url": "/assets/detail_map.webp", "width": 3004, "height": 3004}, "spawns": {}})


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({"ok": True, "server": "LU4 Local Sync", "dbPath": DB_PATH})


@app.route("/api/db", methods=["GET"])
def api_get_db():
    if request.args.get("sections") == "1":
        have_raw = str(request.args.get("have") or "").strip()
        have_map: Dict[str, str] = {}
        if have_raw:
            for pair in have_raw.split(","):
                if ":" in pair:
                    hk, hv = pair.split(":", 1)
                    hk_s = hk.strip()
                    if hk_s and not hk_s.startswith("_"):
                        have_map[hk_s] = hv.strip()
        mtime, parts = _ensure_sections()
        versions = {k: ver for k, (ver, _vj) in parts.items() if not k.startswith("_")}
        diff_chunks = [
            f"{json.dumps(k, ensure_ascii=False)}:{val_json}"
            for k, (ver, val_json) in parts.items()
            if not k.startswith("_") and have_map.get(k) != ver
        ]
        versions_json = json.dumps(versions, ensure_ascii=False, separators=(",", ":"))
        data_json = "{" + ",".join(diff_chunks) + "}"
        payload = f'{{"mtime":{json.dumps(mtime)},"versions":{versions_json},"data":{data_json}}}'
        resp = Response(payload, mimetype="application/json")
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return resp

    since_raw = request.args.get("since")
    with DB_LOCK:
        exists = os.path.exists(DB_PATH)
        mtime = os.path.getmtime(DB_PATH) if exists else 0
        if since_raw is not None and exists:
            try:
                if abs(float(since_raw) - float(mtime)) <= 1e-4:
                    resp = jsonify({"mtime": mtime, "unchanged": True})
                    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                    return resp
            except ValueError:
                pass
        if exists and _DB_CACHE["get_payload"] is not None and abs(_DB_CACHE["mtime"] - mtime) < 1e-6:
            resp = Response(_DB_CACHE["get_payload"], mimetype="application/json")
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            return resp
    data = read_db()
    with DB_LOCK:
        mtime = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0
        clean_data = {k: v for k, v in data.items() if not str(k).startswith("_")}
        payload = json.dumps({"mtime": mtime, "data": clean_data}, ensure_ascii=False, separators=(",", ":"))
        if os.path.exists(DB_PATH) and abs(_DB_CACHE["mtime"] - mtime) < 1e-6:
            _DB_CACHE["get_payload"] = payload
    resp = Response(payload, mimetype="application/json")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/api/db", methods=["POST"])
def api_replace_db():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid JSON body"}), 400
    current = read_db()
    for key in ("marketData", "mobs", "promos", "tavernLots", "questProgress", "clanBasket", "sessionTracker", "signalHistory"):
        if key in payload:
            current[key] = payload[key]
    if "settings" in payload and isinstance(payload["settings"], dict):
        merged = dict(current.get("settings") or {})
        merged.update(payload["settings"])
        current["settings"] = normalize_settings(merged)
    if "marketData" in payload or "settings" in payload:
        try:
            from enrich_images_and_uk import compute_trade_signals
            current["tradeSignals"] = compute_trade_signals(current)
        except Exception:
            pass
    write_db(current)
    return jsonify({"ok": True, "data": current})


@app.route("/api/market", methods=["POST"])
def api_add_market():
    entry = request.get_json(silent=True) or {}
    if not entry.get("item") or not entry.get("price"):
        return jsonify({"error": "item and price required"}), 400
    db = read_db()
    settings = ensure_settings_in_db(db)
    custom_corridors = get_effective_corridors(settings)
    catalog = db.get("catalogItems") or CATALOG_ITEMS
    matched = match_catalog_item(str(entry["item"]), catalog)
    cat_grade = ""
    cat_npc_price = 0
    explicit_or_cat_category = str(entry.get("cat") or "").strip()
    if matched:
        entry["item"] = matched["name"]
        explicit_or_cat_category = str(matched.get("cat") or explicit_or_cat_category).strip()
        cat_grade = str(matched.get("grade") or "")
        cat_npc_price = int(float(matched.get("npcPrice") or 0))
    else:
        it_low = str(entry["item"]).strip().lower()
        found_ci = next((c for c in catalog if str(c.get("name", "")).strip().lower() == it_low), None)
        if found_ci:
            explicit_or_cat_category = str(found_ci.get("cat") or explicit_or_cat_category).strip()
            cat_grade = str(found_ci.get("grade") or "")
            cat_npc_price = int(float(found_ci.get("npcPrice") or 0))

    now_sec = int(time.time())
    entry.setdefault("id", int(time.time() * 1000))
    entry.setdefault("ts", now_sec)
    entry.setdefault("type", "Sell")
    entry.setdefault("qty", 1)
    entry.setdefault("seller", "GludioTrader")
    entry.setdefault("note", "Глудіо")

    raw_item_req = str(entry.get("item") or "").strip()
    pre_v = parse_item_variant(
        str(entry.get("baseItem") or raw_item_req),
        enchant=entry.get("enchant", 0),
        sa=str(entry.get("sa") or ""),
        augment=str(entry.get("augment") or ""),
        rarity=str(entry.get("rarity") or ""),
        cat=explicit_or_cat_category,
    )
    if not explicit_or_cat_category:
        base_ci_match = next(
            (c for c in catalog if str(c.get("name") or "").strip().lower() == pre_v["baseItem"].lower() and not c.get("isVariantEntry")),
            None,
        )
        if base_ci_match:
            explicit_or_cat_category = str(base_ci_match.get("cat") or "").strip()
            cat_grade = cat_grade or str(base_ci_match.get("grade") or "")
            cat_npc_price = cat_npc_price or int(float(base_ci_match.get("npcPrice") or 0))

    eff_cat_in = fix_catalog_item_category(explicit_or_cat_category, pre_v["baseItem"])

    # Populate canonical variant metadata (baseItem, enchant, sa, augment, rarity, variantKey)
    v_info = parse_item_variant(
        str(entry.get("baseItem") or entry.get("item") or ""),
        enchant=entry.get("enchant", 0),
        sa=str(entry.get("sa") or ""),
        augment=str(entry.get("augment") or ""),
        rarity=str(entry.get("rarity") or ""),
        cat=eff_cat_in,
    )
    if not v_info.get("rarity") and entry.get("item") and entry.get("baseItem"):
        v_raw = parse_item_variant(str(entry.get("item") or ""), cat=eff_cat_in)
        if v_raw.get("rarity"):
            v_info = parse_item_variant(
                v_info["baseItem"],
                enchant=v_info["enchant"],
                sa=v_info["sa"],
                augment=v_info["augment"],
                rarity=v_raw["rarity"],
                cat=eff_cat_in,
            )
    if not is_equipment_category(eff_cat_in, v_info["baseItem"]):
        raw_req_low = raw_item_req.lower()
        raw_sa_req = str(entry.get("sa") or "").strip()
        if (
            int(entry.get("enchant") or 0) > 0
            or bool(str(entry.get("rarity") or "").strip())
            or (bool(raw_sa_req) and not raw_req_low.endswith(raw_sa_req.lower()))
            or bool(re.match(r"^\+\s*\d{1,2}\s+", raw_req_low))
        ):
            return jsonify({"ok": False, "rejected": True, "error": "Ресурси та витратники не можуть мати заточки або рарності"}), 400
        entry["item"] = v_info["baseItem"]
    if eff_cat_in:
        entry["cat"] = eff_cat_in
    elif v_info["variantKey"] != "base" or "*" in v_info["baseItem"]:
        entry["cat"] = "Weapon"
    else:
        entry["cat"] = "Crafting"
    entry["baseItem"] = v_info["baseItem"]
    entry["enchant"] = v_info["enchant"]
    entry["sa"] = v_info["sa"]
    entry["augment"] = v_info["augment"]
    entry["rarity"] = v_info.get("rarity", "")
    entry["variantKey"] = v_info["variantKey"]

    if v_info["enchant"] == 0 and not v_info["sa"] and not v_info["augment"] and not v_info.get("rarity") and not is_direct_store_scan(entry):
        sane, reason = is_sane_market_price(
            entry["baseItem"],
            entry["price"],
            qty=entry.get("qty", 1),
            cat=entry.get("cat", ""),
            grade=cat_grade,
            npc_price=entry.get("npcPrice") or cat_npc_price,
            custom_corridors=custom_corridors,
        )
        if not sane:
            return jsonify({"ok": False, "rejected": True, "error": f"Нереалістична ціна ({reason})"}), 400
    if not is_valid_market_seller(str(entry.get("seller", ""))):
        return jsonify({"ok": False, "rejected": True, "error": "Некоректний нік продавця"}), 400

    # Ensure brand-new or standalone Rare/Epic/enchanted/SA items exist in catalogItems automatically
    cat_list = db.setdefault("catalogItems", [])
    item_disp_low = str(entry.get("item") or "").strip().lower()
    if isinstance(cat_list, list) and item_disp_low and not any(
        str(c.get("name") or "").strip().lower() == item_disp_low for c in cat_list
    ):
        base_ci = next(
            (c for c in cat_list if str(c.get("name") or "").strip().lower() == str(entry["baseItem"]).lower()),
            None,
        )
        cat_list.append({
            "id": int(entry.get("itemId") or (base_ci.get("id") if base_ci else 0) or 0),
            "name": str(entry["item"]),
            "baseItem": entry["baseItem"],
            "enchant": entry["enchant"],
            "sa": entry["sa"],
            "augment": entry["augment"],
            "rarity": entry.get("rarity", ""),
            "rareEffect": str(entry.get("rareEffect") or ""),
            "variantKey": entry["variantKey"],
            "isVariantEntry": entry["variantKey"] != "base" and is_equipment_category(entry.get("cat") or "", entry["baseItem"]),
            "cat": str(entry.get("cat") or (base_ci.get("cat") if base_ci else "Supplies")),
            "grade": str((base_ci.get("grade") if base_ci else "") or cat_grade or "NG"),
            "icon": str((base_ci.get("icon") if base_ci else "") or ""),
            "npcPrice": 0,
            "crystals": int(entry.get("crystals") or (base_ci.get("crystals") if base_ci else 0) or 0),
            "aliases": [],
        })

    market = db.setdefault("marketData", [])
    updated = False
    for existing in market:
        ex_base = str(existing.get("baseItem") or existing.get("item") or "").lower()
        ex_vkey = str(existing.get("variantKey") or "base").lower()
        if (
            ex_base == str(entry["baseItem"]).lower()
            and ex_vkey == str(entry["variantKey"]).lower()
            and str(existing.get("seller", "")).lower() == str(entry["seller"]).lower()
            and existing.get("type") == entry["type"]
        ):
            existing["price"] = int(entry["price"])
            existing["qty"] = int(entry["qty"])
            existing["note"] = entry["note"]
            existing["ts"] = now_sec
            for extra_k in ("crystals", "crystalGrade", "npcPrice", "source", "baseItem", "enchant", "sa", "augment", "rarity", "rareEffect", "itemId", "variantKey"):
                if entry.get(extra_k) not in (None, ""):
                    existing[extra_k] = entry[extra_k]
            updated = True
            break
    if not updated:
        market.insert(0, entry)
        prune_excess_lots_per_item(market, MAX_LOTS_PER_ITEM_SIDE)

    # Phase 1-2: record price history snapshot (capped at 500) & refresh trade signals + HUD tasks
    hist = db.setdefault("priceHistory", [])
    if not isinstance(hist, list):
        hist = []
        db["priceHistory"] = hist
    hist.append({
        "ts": int(time.time()),
        "item": str(entry["item"]),
        "variantKey": str(entry.get("variantKey") or "base"),
        "type": str(entry.get("type", "Sell")),
        "price": int(entry["price"]),
        "qty": int(entry.get("qty", 1)),
        "seller": str(entry.get("seller", "")),
    })
    if len(hist) > 500:
        db["priceHistory"] = hist[-500:]

    try:
        from enrich_images_and_uk import compute_trade_signals
        db["tradeSignals"] = compute_trade_signals(db)
    except Exception:
        pass
    try:
        db["researchTasks"] = compute_research_tasks(db)
    except Exception:
        pass

    write_db(db)
    try:
        TG_ENGINE.process_new_lot(db, entry)
    except Exception as exc:
        SRV_LOG.debug("Telegram process_new_lot error: %s", exc)
    return jsonify({"ok": True, "entry": entry, "signals": len(db.get("tradeSignals", []))})


@app.route("/api/rebuild_catalog", methods=["POST"])
def api_rebuild_catalog():
    db = rebuild_and_save_db(attempt_live_scrape=True)
    return jsonify({
        "ok": True,
        "items": len(db.get("catalogItems", [])),
        "mobs": len(db.get("mobs", [])),
        "marketData": len(db.get("marketData", [])),
    })


@app.route("/api/market/clear", methods=["POST", "DELETE"])
def api_clear_market():
    db = read_db()
    db["marketData"] = []
    db["priceHistory"] = []
    db["tradeSignals"] = []
    write_db(db)
    return jsonify({"ok": True, "marketData": 0})


@app.route("/api/market/<int:item_id>", methods=["DELETE"])
def api_delete_market(item_id: int):
    with DB_LOCK:
        db = _read_db_locked()
        del_ids = db.setdefault("deletedLotIds", [])
        if not isinstance(del_ids, list):
            del_ids = []
            db["deletedLotIds"] = del_ids
        if item_id > 0 and item_id not in del_ids:
            del_ids.append(item_id)
        if len(del_ids) > 500:
            del del_ids[:-500]
        db["marketData"] = [x for x in db.get("marketData", []) if int(x.get("id", 0)) != item_id]
        _write_db_locked(db, label="api_delete_market")
    return jsonify({"ok": True, "deletedId": item_id})


@app.route("/api/mobs", methods=["POST"])
def api_upsert_mob():
    mob_in = request.get_json(silent=True) or {}
    name = str(mob_in.get("mob", "")).strip()
    if not name:
        return jsonify({"error": "mob name is required"}), 400

    db = read_db()
    mobs = db.setdefault("mobs", [])
    mob_id = int(mob_in.get("id") or int(time.time()) % 100000)

    new_mob = {
        "id": mob_id,
        "mob": name,
        "lvl": int(mob_in.get("lvl", 17)),
        "race": str(mob_in.get("race", "Undead")),
        "loc": str(mob_in.get("loc", "Ruins of Agony")),
        "spoil": mob_in.get("spoil", []),
        "drop": mob_in.get("drop", []),
        "baseKillsPerHour": int(mob_in.get("baseKillsPerHour", 100)),
        "adenaDrop": int(mob_in.get("adenaDrop", 160)),
        "noPaTip": str(mob_in.get("noPaTip", "Додано вручну / OCR")),
        "wiki": str(mob_in.get("wiki", "https://masterwork.wiki/lu4-b-w-c/posts")),
    }

    updated = False
    for idx, existing in enumerate(mobs):
        if existing.get("mob", "").lower() == name.lower() or int(existing.get("id", -1)) == mob_id:
            mobs[idx] = new_mob
            updated = True
            break
    if not updated:
        mobs.insert(0, new_mob)

    write_db(db)
    return jsonify({"ok": True, "mob": new_mob, "updated": updated})


@app.route("/api/mobs/<int:mob_id>", methods=["DELETE"])
def api_delete_mob(mob_id: int):
    db = read_db()
    db["mobs"] = [m for m in db.get("mobs", []) if int(m.get("id", 0)) != mob_id]
    write_db(db)
    return jsonify({"ok": True})


@app.route("/api/quests", methods=["POST"])
def api_save_quests():
    payload = request.get_json(silent=True) or {}
    db = read_db()
    db["questProgress"] = payload.get("questProgress", {})
    write_db(db)
    return jsonify({"ok": True})


@app.route("/api/session", methods=["POST"])
def api_save_session():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid session payload"}), 400
    db = read_db()
    sess = db.setdefault("sessionTracker", {})
    sess.update(payload)
    write_db(db)
    return jsonify({"ok": True, "sessionTracker": sess})


@app.route("/api/promos", methods=["POST"])
def api_add_promo():
    promo = request.get_json(silent=True) or {}
    if not promo.get("streamer") or not promo.get("code"):
        return jsonify({"error": "streamer and code required"}), 400
    db = read_db()
    promo.setdefault("id", int(time.time() * 1000))
    promo.setdefault("status", "Активний")
    db.setdefault("promos", []).insert(0, promo)
    write_db(db)
    return jsonify({"ok": True, "promo": promo})


@app.route("/api/promos/<int:promo_id>", methods=["DELETE"])
def api_delete_promo(promo_id: int):
    db = read_db()
    db["promos"] = [p for p in db.get("promos", []) if int(p.get("id", 0)) != promo_id]
    write_db(db)
    return jsonify({"ok": True})


@app.route("/api/tavern", methods=["POST"])
def api_add_tavern_lot():
    lot = request.get_json(silent=True) or {}
    if not lot.get("title") or not lot.get("mcPrice"):
        return jsonify({"error": "title and mcPrice required"}), 400
    db = read_db()
    lot.setdefault("id", int(time.time() * 1000))
    lot.setdefault("role", detect_character_role(str(lot.get("title") or "")))
    lot.setdefault("lvl", 52)
    lot.setdefault("inventory", "")
    lot.setdefault("status", "active")
    lot.setdefault("note", "Лот Таверни E-Global")
    lots = db.setdefault("tavernLots", [])
    lots.insert(0, lot)
    ev = evaluate_tavern_lot(lot, db)
    compact_ev = {k: v for k, v in ev.items() if k != "items"}
    compact_ev["itemsCount"] = len(ev.get("items") or [])
    lot["evaluation"] = compact_ev
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    return jsonify({"ok": True, "lot": lot, "evaluation": ev, "tasksCount": len(db["researchTasks"])})


@app.route("/api/tavern/<int:lot_id>", methods=["DELETE"])
def api_delete_tavern_lot(lot_id: int):
    db = read_db()
    db["tavernLots"] = [
        t for t in db.get("tavernLots", [])
        if int(t.get("id", 0)) != lot_id and int(t.get("shopId", 0)) != lot_id
    ]
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    return jsonify({"ok": True})


@app.route("/api/tavern/lot/<int:shop_id>", methods=["GET"])
def api_get_tavern_lot_items(shop_id: int):
    db = read_db()
    lots = db.get("tavernLots") or []
    target_lot = None
    for lot in lots:
        if not isinstance(lot, dict):
            continue
        if int(lot.get("shopId") or 0) == shop_id or int(lot.get("id") or 0) == shop_id:
            target_lot = lot
            break
    if target_lot is None:
        return jsonify({"ok": False, "error": f"Лот #{shop_id} не знайдено"}), 404
    ev = evaluate_tavern_lot(target_lot, db)
    compact_items = [
        {
            "baseItem": it.get("baseItem") or it.get("name"),
            "rarity": it.get("rarity") or "",
            "enchant": int(it.get("enchant") or 0),
            "sa": it.get("sa") or "",
            "augment": it.get("augment") or "",
            "qty": int(it.get("qty") or 1),
            "isTradeable": bool(it.get("isTradeable")),
            "confirmed": bool(it.get("confirmed")),
            "confirmedAdena": int(it.get("confirmedAdena") or 0),
            "estimatedAdena": int(it.get("estimatedAdena") or 0),
            "priceSource": it.get("priceSource") or "",
            "needsTask": bool(it.get("needsTask")),
        }
        for it in (ev.get("items") or [])
    ]
    return jsonify({
        "ok": True,
        "shopId": shop_id,
        "items": compact_items,
        "skills": target_lot.get("skills") or [],
    })


def _split_csv_param(raw_val: str) -> List[str]:
    return [x.strip() for x in re.split(r"[,|;]+", str(raw_val or "")) if x.strip()]


@app.route("/api/tavern/search", methods=["GET"])
def api_tavern_search():
    db = read_db()
    lots = db.get("tavernLots") or []
    q = str(request.args.get("q") or "").strip()
    scope = str(request.args.get("scope") or "all").strip().lower()
    status = str(request.args.get("status") or "all").strip().lower()
    has_skills = str(request.args.get("has_skills") or "").strip().lower() in ("1", "true", "yes")
    has_subclass = str(request.args.get("has_subclass") or "").strip().lower() in ("1", "true", "yes")
    has_enchanted = str(request.args.get("has_enchanted") or "").strip().lower() in ("1", "true", "yes")
    has_rare = str(request.args.get("has_rare") or "").strip().lower() in ("1", "true", "yes")
    only_deals = str(request.args.get("only_deals") or "").strip().lower() in ("1", "true", "yes")
    races = _split_csv_param(request.args.get("races") or "")
    classes = _split_csv_param(request.args.get("classes") or "")
    roles = _split_csv_param(request.args.get("roles") or "")
    genders = _split_csv_param(request.args.get("genders") or "")
    sort_by = str(request.args.get("sort") or "").strip().lower()
    try:
        min_lvl = max(0, int(request.args.get("min_lvl") or 0))
    except (TypeError, ValueError):
        min_lvl = 0
    try:
        max_lvl = max(0, int(request.args.get("max_lvl") or 0))
    except (TypeError, ValueError):
        max_lvl = 0
    try:
        max_mc = max(0.0, float(request.args.get("max_mc") or 0.0))
    except (TypeError, ValueError):
        max_mc = 0.0
    try:
        limit = max(1, min(3000, int(request.args.get("limit") or 200)))
    except (TypeError, ValueError):
        limit = 200

    hits = search_tavern_lots(
        lots,
        query=q,
        scope=scope,
        status=status,
        has_skills=has_skills,
        races=races,
        classes=classes,
        roles=roles,
        genders=genders,
        has_subclass=has_subclass,
        has_enchanted=has_enchanted,
        has_rare=has_rare,
        only_deals=only_deals,
        min_lvl=min_lvl,
        max_lvl=max_lvl,
        max_mc=max_mc,
        sort_by=sort_by,
    )
    with_skills_count = sum(1 for l in lots if isinstance(l, dict) and l.get("skills"))
    out_items: List[Dict[str, Any]] = []
    for h in hits[:limit]:
        lot = h["lot"]
        inv_list = lot.get("inventoryItems") or []
        out_items.append({
            "shopId": int(lot.get("shopId") or 0),
            "title": str(lot.get("title") or ""),
            "race": str(lot.get("race") or ""),
            "gender": str(lot.get("gender") or ""),
            "chibi": str(lot.get("chibi") or ""),
            "avatarUrl": resolve_tavern_chibi(
                chibi=str(lot.get("chibi") or ""),
                race=str(lot.get("race") or ""),
                main_class=str(lot.get("mainClass") or ""),
                title=str(lot.get("title") or ""),
                gender=str(lot.get("gender") or ""),
            ),
            "mainClass": str(lot.get("mainClass") or ""),
            "subclasses": list(lot.get("subclasses") or []),
            "lvl": int(lot.get("lvl") or 0),
            "mcPrice": float(lot.get("mcPrice") or 0),
            "status": str(lot.get("status") or "active"),
            "purchaseUrl": str(lot.get("purchaseUrl") or ""),
            "itemsCount": len(inv_list),
            "skillsCount": int(h.get("skillsCount") or 0),
            "matchedItems": h.get("matchedItems") or [],
            "matchedSkills": h.get("matchedSkills") or [],
            "evaluation": lot.get("evaluation"),
        })
    return jsonify({
        "ok": True,
        "total": len(hits),
        "withSkillsCount": with_skills_count,
        "items": out_items,
    })


@app.route("/api/tavern/known_ids", methods=["GET"])
def api_tavern_known_ids():
    db = read_db()
    lots = db.get("tavernLots") or []
    known_ids: List[int] = []
    missing_skills_ids: List[int] = []
    with_skills_count = 0
    evaluations: Dict[str, Any] = {}
    _cat_map = None
    _mkt_idx = None
    _conf_cache: Dict[Any, Any] = {}
    _mc_rate = None
    _corridors = None
    _ignored = None
    for lot in lots:
        if not isinstance(lot, dict):
            continue
        sid = int(lot.get("shopId") or 0)
        has_sk = bool(isinstance(lot.get("skills"), list) and lot["skills"])
        if has_sk:
            with_skills_count += 1
        if sid > 0 and lot.get("inventoryItems") is not None:
            known_ids.append(sid)
            if not has_sk and str(lot.get("status") or "active") != "sold":
                missing_skills_ids.append(sid)
            saved_ev = lot.get("evaluation")
            if isinstance(saved_ev, dict) and saved_ev.get("verdictCode"):
                evaluations[str(sid)] = {k: v for k, v in saved_ev.items() if k != "items"}
            else:
                if _cat_map is None:
                    _cat_map = build_catalog_lookup(db.get("catalogItems") or [])
                    _mkt_idx = build_market_index(db.get("marketData") or [])
                    _mc_rate = get_live_mc_rate(db.get("marketData") or [])
                    _corridors = get_effective_corridors(ensure_settings_in_db(db))
                    _ignored = {str(x).strip().lower() for x in (db.get("tavernIgnoredItems") or []) if str(x).strip()}
                ev = evaluate_tavern_lot(
                    lot,
                    db,
                    _catalog_map=_cat_map,
                    _market_index=_mkt_idx,
                    _conf_cache=_conf_cache,
                    _custom_corridors=_corridors,
                    _mc_rate=_mc_rate,
                    _ignored_items=_ignored,
                )
                evaluations[str(sid)] = {k: v for k, v in ev.items() if k != "items"}
    return jsonify({
        "ok": True,
        "knownIds": sorted(set(known_ids)),
        "missingSkillsIds": sorted(set(missing_skills_ids)),
        "withSkillsCount": with_skills_count,
        "evaluations": evaluations,
        "tasksCount": len(db.get("researchTasks") or []),
        "tavernSoundEnabled": bool(ensure_settings_in_db(db).get("tavern_sound_enabled", True)),
    })


def _trim_tavern_lots(
    lots: List[Dict[str, Any]],
    max_active: int = 3000,
    max_sold: int = 1000,
) -> List[Dict[str, Any]]:
    """Keep all active Tavern lots (up to max_active) and recent sold lots separately so sold history never evicts active lots."""
    active_lots: List[Dict[str, Any]] = []
    sold_lots: List[Dict[str, Any]] = []
    for lot in lots:
        if not isinstance(lot, dict):
            continue
        if str(lot.get("status") or "active").strip().lower() == "sold":
            sold_lots.append(lot)
        else:
            active_lots.append(lot)
    return active_lots[:max_active] + sold_lots[:max_sold]


def _sync_tavern_lots_into_db(
    incoming_lots: List[Dict[str, Any]],
    visible_ids: Optional[List[int]] = None,
    is_default_p1: bool = False,
    server_name: str = "Lu4 - Grey",
    note_label: Optional[str] = None,
    visible_meta: Optional[List[Dict[str, Any]]] = None,
    sold_ids: Optional[List[int]] = None,
    is_unfiltered_list: bool = False,
) -> Dict[str, Any]:
    vis_list = [int(x) for x in (visible_ids or []) if str(x).isdigit()]
    sold_id_set = {int(x) for x in (sold_ids or []) if str(x).isdigit() and int(x) > 0}
    now_ts = int(time.time())

    db = read_db()
    lots = db.setdefault("tavernLots", [])
    by_shop_id: Dict[int, Dict[str, Any]] = {}
    for existing in lots:
        if isinstance(existing, dict) and int(existing.get("shopId") or 0) > 0:
            by_shop_id[int(existing["shopId"])] = existing

    newly_added: List[Dict[str, Any]] = []
    updated_ids: List[int] = []

    for raw in incoming_lots:
        if not isinstance(raw, dict):
            continue
        sid = int(raw.get("shopId") or 0)
        if sid <= 0 or sid in sold_id_set:
            continue
        prev = by_shop_id.get(sid)
        raw_inv = raw.get("inventoryItems") if isinstance(raw.get("inventoryItems"), list) else []
        raw_skills_pre = normalize_tavern_skills(raw.get("skills"))
        if float(raw.get("mcPrice") or 0) <= 0 and not raw_inv and not raw_skills_pre:
            # Never resurrect/add an empty 404/broken purchase-page scrape!
            continue
        # Never overwrite an already-scanned rich inventory with an empty list-only row!
        if not raw_inv and prev is not None and isinstance(prev.get("inventoryItems"), list) and prev["inventoryItems"]:
            inv_items = prev["inventoryItems"]
        else:
            inv_items = raw_inv

        raw_skills = normalize_tavern_skills(raw.get("skills"))
        if not raw_skills and prev is not None and isinstance(prev.get("skills"), list) and prev["skills"]:
            skills_list = prev["skills"]
        else:
            skills_list = raw_skills

        title = str(raw.get("title") or (prev.get("title") if prev else "") or f"Персонаж #{sid}").strip()
        lvl = max(1, min(85, int(raw.get("lvl") or (prev.get("lvl") if prev else 52) or 52)))
        mc_price = max(1.0, float(raw.get("mcPrice") or (prev.get("mcPrice") if prev else 1000) or 1000))
        subclasses = (
            raw.get("subclasses")
            if isinstance(raw.get("subclasses"), list) and raw.get("subclasses")
            else (prev.get("subclasses") if prev and isinstance(prev.get("subclasses"), list) else [])
        )

        is_new = prev is None
        raw_chibi = str(raw.get("chibi") or (prev.get("chibi") if prev else "") or "").strip()[:64]
        raw_gender = str(raw.get("gender") or "").strip().lower()
        if raw_gender not in ("male", "female"):
            raw_gender, parsed_chibi = parse_gender_from_chibi(raw_chibi)
            if not raw_chibi and parsed_chibi:
                raw_chibi = parsed_chibi
        if not raw_gender and prev is not None:
            prev_g = str(prev.get("gender") or "").strip().lower()
            if prev_g in ("male", "female"):
                raw_gender = prev_g

        rec = prev if prev is not None else {
            "id": sid,
            "shopId": sid,
            "firstSeenTs": now_ts,
        }
        rec.update({
            "shopId": sid,
            "server": str(raw.get("server") or server_name),
            "race": str(raw.get("race") or (prev.get("race") if prev else "") or ""),
            "gender": raw_gender,
            "chibi": raw_chibi,
            "title": title,
            "mainClass": str(raw.get("mainClass") or (prev.get("mainClass") if prev else "") or ""),
            "role": str(raw.get("role") or detect_character_role(title)),
            "lvl": lvl,
            "subclasses": subclasses,
            "mcPrice": mc_price,
            "purchaseUrl": str(raw.get("purchaseUrl") or f"https://lu4.org/panel/market/purchase-character/{sid}"),
            "inventoryItems": inv_items,
            "skills": skills_list,
            "status": "active",
            "lastSeenTs": now_ts,
            "lastSeenAt": time.strftime("%H:%M %d.%m"),
            "note": note_label or f"Онлайн-сканер ({server_name})",
        })
        # Drop duplicated text summary when structured inventoryItems exists
        if inv_items:
            rec.pop("inventory", None)
        elif raw.get("inventory"):
            rec["inventory"] = str(raw["inventory"])
        else:
            rec.pop("inventory", None)
        rec.pop("soldTs", None)
        rec.pop("soldAt", None)
        if is_new:
            lots.insert(0, rec)
            by_shop_id[sid] = rec
            newly_added.append(rec)
        updated_ids.append(sid)

    # Zero-request gender/chibi backfill for already-known lots visible on Tavern list page
    if isinstance(visible_meta, list):
        for vm in visible_meta:
            if not isinstance(vm, dict):
                continue
            try:
                vsid = int(vm.get("shopId") or 0)
            except (TypeError, ValueError):
                vsid = 0
            if vsid <= 0 or vsid not in by_shop_id:
                continue
            target = by_shop_id[vsid]
            v_chibi = str(vm.get("chibi") or "").strip()[:64]
            v_gender = str(vm.get("gender") or "").strip().lower()
            if v_gender not in ("male", "female") and v_chibi:
                v_gender, parsed_vc = parse_gender_from_chibi(v_chibi)
                if not v_chibi and parsed_vc:
                    v_chibi = parsed_vc
            if v_gender in ("male", "female") and not target.get("gender"):
                target["gender"] = v_gender
            if v_chibi and not target.get("chibi"):
                target["chibi"] = v_chibi

    # Mark explicit 404 / sold IDs AND disappeared IDs inside unfiltered page ID window as sold!
    sold_count = 0
    if sold_id_set:
        for esid in sold_id_set:
            existing = by_shop_id.get(esid)
            if isinstance(existing, dict) and str(existing.get("status") or "active") != "sold":
                existing["status"] = "sold"
                existing["soldTs"] = now_ts
                existing["soldAt"] = time.strftime("%H:%M %d.%m")
                sold_count += 1

    if len(vis_list) >= 5:
        vis_set = set(vis_list)
        min_vis = min(vis_list)
        max_vis = max(vis_list)
        for existing in lots:
            if not isinstance(existing, dict):
                continue
            esid = int(existing.get("shopId") or 0)
            if esid > 0:
                if esid in vis_set and esid not in sold_id_set:
                    existing["status"] = "active"
                    existing["lastSeenTs"] = now_ts
                    existing["lastSeenAt"] = time.strftime("%H:%M %d.%m")
                elif (
                    (is_default_p1 and esid > min_vis)
                    or (is_unfiltered_list and min_vis < esid < max_vis)
                ) and str(existing.get("status") or "active") == "active":
                    existing["status"] = "sold"
                    existing["soldTs"] = now_ts
                    existing["soldAt"] = time.strftime("%H:%M %d.%m")
                    sold_count += 1

    # Re-evaluate ONLY incoming/updated lots (or lots lacking cached evaluation), keeping O(1) for unchanged lots
    updated_set = set(updated_ids)
    _cat_map = None
    _mkt_idx = None
    _conf_cache: Dict[Any, Any] = {}
    _mc_rate = None
    _corridors = None
    _ignored = None
    evaluations: Dict[str, Any] = {}
    for lot in lots:
        if not isinstance(lot, dict):
            continue
        sid = int(lot.get("shopId") or 0)
        saved_ev = lot.get("evaluation")
        if sid in updated_set or not isinstance(saved_ev, dict):
            if _cat_map is None:
                _cat_map = build_catalog_lookup(db.get("catalogItems") or [])
                _mkt_idx = build_market_index(db.get("marketData") or [])
                _mc_rate = get_live_mc_rate(db.get("marketData") or [])
                _corridors = get_effective_corridors(ensure_settings_in_db(db))
                _ignored = {str(x).strip().lower() for x in (db.get("tavernIgnoredItems") or []) if str(x).strip()}
            ev = evaluate_tavern_lot(
                lot,
                db,
                _catalog_map=_cat_map,
                _market_index=_mkt_idx,
                _conf_cache=_conf_cache,
                _custom_corridors=_corridors,
                _mc_rate=_mc_rate,
                _ignored_items=_ignored,
            )
            compact_ev = {k: v for k, v in ev.items() if k != "items"}
            compact_ev["itemsCount"] = len(ev.get("items") or [])
            lot["evaluation"] = compact_ev
            if sid > 0:
                evaluations[str(sid)] = compact_ev
            if lot in newly_added:
                TG_ENGINE.notify_tavern_deal(db, lot, ev)
        else:
            slim_tavern_lot(lot)
            if sid > 0:
                evaluations[str(sid)] = {k: v for k, v in lot["evaluation"].items() if k != "items"}

    db["tavernLots"] = _trim_tavern_lots(lots)
    db["lastTavernSync"] = time.strftime("%Y-%m-%d %H:%M:%S")
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    SRV_LOG.info(
        "Tavern sync: +%d new, %d updated, %d sold, %d total, %d HUD tasks",
        len(newly_added), len(updated_ids), sold_count, len(db["tavernLots"]), len(db["researchTasks"]),
    )
    return {
        "ok": True,
        "newCount": len(newly_added),
        "updatedCount": len(updated_ids),
        "soldCount": sold_count,
        "totalTracked": len(db["tavernLots"]),
        "tasksCount": len(db["researchTasks"]),
        "evaluations": evaluations,
        "tasks": db["researchTasks"][:15],
        "tavernSoundEnabled": bool(ensure_settings_in_db(db).get("tavern_sound_enabled", True)),
    }


@app.route("/api/tavern/sync", methods=["POST"])
def api_tavern_sync():
    payload = request.get_json(silent=True) or {}
    res = _sync_tavern_lots_into_db(
        incoming_lots=payload.get("lots") or [],
        visible_ids=payload.get("visibleIds") or [],
        is_default_p1=bool(payload.get("isDefaultPage1", False)),
        server_name=str(payload.get("server") or "Lu4 - Grey").strip(),
        visible_meta=payload.get("visibleMeta") or [],
        sold_ids=payload.get("soldIds") or [],
        is_unfiltered_list=bool(payload.get("isUnfilteredList", False)),
    )
    return jsonify(res)


@app.route("/api/tavern/mark_sold", methods=["POST"])
def api_tavern_mark_sold():
    payload = request.get_json(silent=True) or {}
    try:
        sid = int(payload.get("shopId") or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid <= 0:
        return jsonify({"ok": False, "error": "invalid shopId"}), 400
    res = _sync_tavern_lots_into_db(incoming_lots=[], sold_ids=[sid])
    return jsonify({"ok": True, "shopId": sid, "soldCount": res.get("soldCount", 0)})


@app.route("/api/lu4db/sync", methods=["POST"])
def api_lu4db_sync():
    try:
        from lu4db_sync import sync_lu4db_to_live_db
        stats = sync_lu4db_to_live_db()
        return jsonify({"ok": True, **stats})
    except Exception as exc:
        SRV_LOG.warning("lu4db sync error: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


def import_saved_tavern_html_files(root_dir: Optional[str] = None) -> Dict[str, Any]:
    """
    Parse saved `Таверна.html` and `Покупка персонажа.html` from the workspace root
    and merge them into `lu4_db.json`.
    """
    base_dir = root_dir or os.path.dirname(APP_DIR)
    list_path = os.path.join(base_dir, "Таверна.html")
    purch_path = os.path.join(base_dir, "Покупка персонажа.html")

    by_id: Dict[int, Dict[str, Any]] = {}
    visible_ids: List[int] = []
    list_count = 0
    purchase_count = 0
    purchase_items_count = 0

    if os.path.exists(list_path):
        with open(list_path, "r", encoding="utf-8", errors="ignore") as fh:
            list_rows = parse_tavern_list_html(fh.read())
        for row in list_rows:
            sid = int(row.get("shopId") or 0)
            if sid > 0:
                by_id[sid] = row
                visible_ids.append(sid)
                list_count += 1

    if os.path.exists(purch_path):
        with open(purch_path, "r", encoding="utf-8", errors="ignore") as fh:
            purch_lot = parse_tavern_purchase_html(fh.read())
        sid = int(purch_lot.get("shopId") or 0)
        if sid > 0:
            merged = dict(by_id.get(sid) or {})
            merged.update(purch_lot)
            by_id[sid] = merged
            purchase_count = 1
            purchase_items_count = len(purch_lot.get("inventoryItems") or [])

    if not by_id:
        return {
            "ok": False,
            "error": "Файли Таверна.html або Покупка персонажа.html не знайдено в папці проєкту.",
        }

    # Keep list order (highest shopId first)
    ordered_lots = sorted(by_id.values(), key=lambda x: int(x.get("shopId") or 0))
    res = _sync_tavern_lots_into_db(
        incoming_lots=ordered_lots,
        visible_ids=visible_ids,
        is_default_p1=len(visible_ids) >= 20,
        server_name="Lu4 - Grey",
        note_label="Імпорт збережених HTML (Таверна + Покупка)",
    )
    res["listParsed"] = list_count
    res["purchaseParsed"] = purchase_count
    res["purchaseItemsCount"] = purchase_items_count
    return res


@app.route("/api/tavern/import_local_files", methods=["POST"])
def api_tavern_import_local_files():
    res = import_saved_tavern_html_files()
    status_code = 200 if res.get("ok") else 404
    return jsonify(res), status_code


@app.route("/api/tasks", methods=["GET"])
def api_get_tasks():
    db = read_db()
    cached = db.get("researchTasks")
    if isinstance(cached, list) and (db.get("lastTavernSync") or db.get("lastBackendAnalysisTs")):
        tasks = cached
    else:
        tasks = compute_research_tasks(db)
    return jsonify({
        "ok": True,
        "count": len(tasks),
        "tasks": tasks,
        "ignored": db.get("tavernIgnoredItems") or [],
    })


@app.route("/api/tasks/ignore", methods=["POST"])
def api_ignore_task():
    payload = request.get_json(silent=True) or {}
    item_name = str(payload.get("item") or "").strip()
    if not item_name:
        return jsonify({"ok": False, "error": "Потрібна назва предмета"}), 400
    db = read_db()
    ignored = db.setdefault("tavernIgnoredItems", [])
    if payload.get("restore"):
        ignored = [x for x in ignored if str(x).strip().lower() != item_name.lower()]
    elif not any(str(x).strip().lower() == item_name.lower() for x in ignored):
        ignored.append(item_name)
    db["tavernIgnoredItems"] = ignored
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    return jsonify({"ok": True, "count": len(db["researchTasks"]), "tasks": db["researchTasks"]})


@app.route("/api/tasks/defer", methods=["POST"])
def api_defer_task():
    payload = request.get_json(silent=True) or {}
    item_name = str(payload.get("item") or "").strip()
    if not item_name:
        return jsonify({"ok": False, "error": "Потрібна назва предмета"}), 400
    db = read_db()
    deferred = db.setdefault("tavernDeferredItems", [])
    low = item_name.lower()
    if payload.get("restore") or any(str(x).strip().lower() == low for x in deferred):
        deferred = [x for x in deferred if str(x).strip().lower() != low]
        is_def = False
    else:
        deferred.append(item_name)
        is_def = True
    db["tavernDeferredItems"] = deferred
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    return jsonify({"ok": True, "deferred": is_def, "count": len(db["researchTasks"]), "tasks": db["researchTasks"]})


@app.route("/api/parse_wiki", methods=["POST"])
def api_parse_wiki():
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url", "")).strip()
    auto_save = bool(payload.get("autoSave", True))
    allowed_hosts = ("https://masterwork.wiki/", "https://mw2.wiki/", "https://lu4.click/")
    if not any(url.startswith(h) for h in allowed_hosts):
        return jsonify({"error": "URL має починатися з https://masterwork.wiki/, https://mw2.wiki/ або https://lu4.click/"}), 400

    try:
        parsed = parse_wiki_url(url)
    except Exception as exc:
        return jsonify({"error": f"Не вдалося завантажити сторінку: {exc}"}), 502

    if auto_save and parsed.get("mob"):
        db = read_db()
        mobs = db.setdefault("mobs", [])
        mob_obj = parsed["mob"]
        mobs = [m for m in mobs if m.get("mob", "").lower() != mob_obj["mob"].lower()]
        mobs.insert(0, mob_obj)
        db["mobs"] = mobs
        write_db(db)

    return jsonify({"ok": True, "result": parsed})


@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    db = read_db()
    settings = ensure_settings_in_db(db)
    return jsonify({
        "ok": True,
        "settings": settings,
        "defaults": normalize_settings(None),
        "defaultCorridors": get_default_corridors_display(),
        "telegramStatus": TG_ENGINE.get_status(),
    })


@app.route("/api/settings", methods=["POST"])
def api_save_settings():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Некоректний JSON"}), 400
    incoming = payload.get("settings") if isinstance(payload.get("settings"), dict) else payload
    db = read_db()
    if payload.get("reset"):
        db["settings"] = normalize_settings(None)
    else:
        merged = dict(ensure_settings_in_db(db))
        merged.update(incoming)
        if "new_seller_days" in incoming and "new_seller_hours" not in incoming:
            try:
                merged["new_seller_hours"] = int(round(float(incoming["new_seller_days"]))) * 24
            except (TypeError, ValueError):
                pass
        db["settings"] = normalize_settings(merged)
    try:
        from enrich_images_and_uk import compute_trade_signals
        db["tradeSignals"] = compute_trade_signals(db)
    except Exception:
        pass
    write_db(db)
    SRV_LOG.info("Settings updated (tg_enabled=%s, hud_width=%s, new_seller_hours=%sh)",
                 db["settings"]["tg_enabled"], db["settings"]["hud_width"], db["settings"]["new_seller_hours"])
    return jsonify({
        "ok": True,
        "settings": db["settings"],
        "telegramStatus": TG_ENGINE.get_status(),
    })


@app.route("/api/hud/restart-ocr", methods=["POST"])
def api_restart_hud_ocr():
    payload = request.get_json(silent=True) or {}
    db = read_db()
    cur_settings = dict(ensure_settings_in_db(db))
    if "chat_scan_enabled" in payload:
        cur_settings["chat_scan_enabled"] = bool(payload["chat_scan_enabled"])
    if "hud_low_load_mode" in payload:
        cur_settings["hud_low_load_mode"] = bool(payload["hud_low_load_mode"])
    cur_settings["ocr_restart_nonce"] = int(cur_settings.get("ocr_restart_nonce") or 0) + 1
    db["settings"] = normalize_settings(cur_settings)
    write_db(db)
    SRV_LOG.info(
        "HUD OCR restart queued (nonce=%s, chat=%s, low_load=%s)",
        db["settings"]["ocr_restart_nonce"],
        db["settings"]["chat_scan_enabled"],
        db["settings"]["hud_low_load_mode"],
    )
    return jsonify({"ok": True, "settings": db["settings"]})


@app.route("/api/npc_prices", methods=["GET", "POST"])
def api_npc_prices():
    db = read_db()
    npc_map = db.get("npcShopPrices")
    if not isinstance(npc_map, dict):
        npc_map = {}
    if request.method == "GET":
        rows = sorted(npc_map.values(), key=lambda r: str(r.get("item") or "").lower())
        return jsonify({"ok": True, "count": len(rows), "items": rows, "map": npc_map})

    payload = request.get_json(silent=True) or {}
    item_name = str(payload.get("item") or "").strip()
    if not item_name:
        return jsonify({"ok": False, "error": "Потрібна назва предмета"}), 400
    if payload.get("delete"):
        removed = npc_map.pop(item_name, None)
        db["npcShopPrices"] = npc_map
        for ci in (db.get("catalogItems") or []):
            if isinstance(ci, dict) and str(ci.get("name") or "").strip().lower() == item_name.lower():
                ci.pop("npcPriceVerified", None)
        db["researchTasks"] = compute_research_tasks(db)
        write_db(db)
        return jsonify({"ok": True, "removed": bool(removed), "count": len(npc_map), "tasksCount": len(db["researchTasks"])})

    try:
        price = int(float(payload.get("price") or 0))
    except (TypeError, ValueError):
        price = 0
    if price <= 0:
        return jsonify({"ok": False, "error": "Ціна NPC має бути > 0"}), 400

    crystals = int(float(payload.get("crystals") or 0))
    rec = {
        "item": item_name,
        "id": int(float(payload.get("id") or 0)),
        "price": price,
        "crystals": crystals,
        "cat": str(payload.get("cat") or "Supplies"),
        "grade": str(payload.get("grade") or "NG").upper() or "NG",
        "ts": int(time.time()),
        "source": str(payload.get("source") or "manual_npc"),
    }
    npc_map[item_name] = rec
    db["npcShopPrices"] = npc_map
    for ci in (db.get("catalogItems") or []):
        if isinstance(ci, dict) and str(ci.get("name") or "").strip().lower() == item_name.lower():
            ci["npcPrice"] = price
            ci["npcPriceVerified"] = True
            if crystals > 0:
                ci["crystals"] = crystals
            break
    db["researchTasks"] = compute_research_tasks(db)
    write_db(db)
    return jsonify({"ok": True, "entry": rec, "count": len(npc_map), "tasksCount": len(db["researchTasks"])})


@app.route("/api/telegram/status", methods=["GET"])
def api_telegram_status():
    db = read_db()
    s = ensure_settings_in_db(db)
    return jsonify({
        "ok": True,
        "enabled": bool(s["tg_enabled"]),
        "configured": bool(s["tg_bot_token"] and s["tg_chat_id"]),
        "status": TG_ENGINE.get_status(),
    })


@app.route("/api/telegram/detect_chat_id", methods=["POST"])
def api_telegram_detect_chat_id():
    payload = request.get_json(silent=True) or {}
    db = read_db()
    settings = ensure_settings_in_db(db)
    token = str(payload.get("botToken") or settings.get("tg_bot_token") or "").strip()
    ok, chat_id, label = detect_telegram_chat_id(token)
    if not ok:
        return jsonify({"ok": False, "error": label}), 400
    if payload.get("save", True):
        settings["tg_bot_token"] = token
        settings["tg_chat_id"] = chat_id
        db["settings"] = normalize_settings(settings)
        write_db(db)
    return jsonify({"ok": True, "chatId": chat_id, "label": label})


@app.route("/api/telegram/test", methods=["POST"])
def api_telegram_test():
    payload = request.get_json(silent=True) or {}
    db = read_db()
    settings = ensure_settings_in_db(db)
    token = str(payload.get("botToken") or settings.get("tg_bot_token") or "").strip()
    chat_id = str(payload.get("chatId") or settings.get("tg_chat_id") or "").strip()
    test_text = (
        "✅ <b>LU4 Grey — Telegram підключено!</b>\n"
        "Сповіщення про навар, цільові ціни та торг-чат працюватимуть автоматично.\n"
        "<code>/target PoTAToP</code>"
    )
    ok, detail = send_telegram_message(token, chat_id, test_text)
    if not ok:
        return jsonify({"ok": False, "error": detail}), 400
    return jsonify({"ok": True, "message": "Тестове повідомлення успішно надіслано в Telegram!"})


def _get_scan_inbox_path() -> str:
    """Return crash-safe HUD scan inbox JSONL path colocated with DB_PATH."""
    return os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "hud_scan_inbox.jsonl")


def _drain_scan_inbox() -> List[Dict[str, Any]]:
    """Atomically drain raw scanned lots from hud_scan_inbox.jsonl without blocking HUD appends."""
    inbox_path = _get_scan_inbox_path()
    if not os.path.exists(inbox_path):
        return []
    proc_path = inbox_path + f".proc.{int(time.time() * 1000)}"
    try:
        os.replace(inbox_path, proc_path)
    except OSError:
        return []
    entries: List[Dict[str, Any]] = []
    try:
        with open(proc_path, "r", encoding="utf-8", errors="replace") as fh:
            for raw_ln in fh:
                ln = raw_ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict) and obj.get("item") and int(float(obj.get("price") or 0)) > 0:
                        entries.append(obj)
                except (ValueError, TypeError):
                    continue
    except OSError as exc:
        SRV_LOG.debug("Inbox read error: %s", exc)
    finally:
        try:
            os.remove(proc_path)
        except OSError:
            pass
    return entries


def _market_lot_key(lot: Dict[str, Any]) -> Tuple[str, str, str, str]:
    base = str(lot.get("baseItem") or lot.get("item") or "").strip().lower()
    vkey = str(lot.get("variantKey") or "base").strip().lower()
    seller = str(lot.get("seller") or "").strip().lower()
    ltype = "buy" if "buy" in str(lot.get("type") or "").strip().lower() else "sell"
    return (base, vkey, seller, ltype)


def _market_lot_ts(lot: Dict[str, Any]) -> int:
    try:
        ts = int(float(lot.get("ts") or 0))
        if ts > 0:
            return ts
    except (TypeError, ValueError):
        pass
    try:
        lid = int(float(lot.get("id") or 0))
        if lid > 10**12:
            return lid // 1000
    except (TypeError, ValueError):
        pass
    return 0


def _compute_tavern_tasks_signature(db: Dict[str, Any]) -> Tuple[Any, ...]:
    t_lots = db.get("tavernLots") or []
    max_seen = 0
    for lt in t_lots:
        if isinstance(lt, dict):
            try:
                ts_v = int(float(lt.get("lastSeenTs") or 0))
                if ts_v > max_seen:
                    max_seen = ts_v
            except (TypeError, ValueError):
                pass
    return (
        len(t_lots),
        max_seen,
        len(db.get("tavernIgnoredItems") or []),
        len(db.get("tavernDeferredItems") or []),
        len(db.get("npcShopPrices") or {}),
    )


def _analytics_should_run(
    now: float,
    last_run_ts: float,
    inbox_has_data: bool,
    db_mtime: float,
    last_seen_db_mtime: float,
    min_gap: float = 2.0,
    max_idle: float = 15.0,
) -> bool:
    """Return True when the backend analytics worker should trigger a cycle."""
    elapsed = float(now) - float(last_run_ts or 0.0)
    if elapsed < float(min_gap):
        return False
    if inbox_has_data:
        return True
    if abs(float(db_mtime or 0.0) - float(last_seen_db_mtime or 0.0)) > 1e-6:
        return True
    return elapsed >= float(max_idle)


def _compute_db_analysis_signature(db: Dict[str, Any]) -> Tuple[Any, ...]:
    market = db.get("marketData") or []
    max_ts = 0
    for m in market:
        if isinstance(m, dict):
            mts = _market_lot_ts(m)
            if mts > max_ts:
                max_ts = mts
    settings_json = json.dumps(db.get("settings") or {}, sort_keys=True, ensure_ascii=False)
    return (
        len(market),
        max_ts,
        len(db.get("tavernLots") or []),
        len(db.get("npcShopPrices") or {}),
        len(db.get("tavernIgnoredItems") or []),
        len(db.get("tavernDeferredItems") or []),
        settings_json,
        int(db.get("lastBackendAnalysisTs") or 0) > 0,
    )


def run_backend_analytics_cycle(force: bool = False) -> Dict[str, Any]:
    """
    Periodic (15s) backend validation, hygiene, and heavy analytics worker.
    - Drains any crash-safe HUD scan inbox lots into marketData (never dropping direct scans).
    - Normalizes variants & auto-registers standalone enchanted/SA items into catalogItems.
    - Tags statistical +0 price outliers (metadata flag ONLY — never deletes scanned lots, never flags +N/SA/augm!).
    - Recomputes tradeSignals (resale + live-Buy crystallization) and researchTasks off the HUD thread.
    - Re-merges disk under DB_LOCK right before writing so concurrent HUD scans are NEVER overwritten.
    """
    t0 = time.perf_counter()
    with _ANALYTICS_LOCK:
        inbox_lots = _drain_scan_inbox()
        if not os.path.exists(DB_PATH) and not inbox_lots and not force:
            return {"ok": True, "ran": False, "reason": "no_db"}

        db = read_db()
        cur_sig = _compute_db_analysis_signature(db)
        if not force and not inbox_lots and cur_sig == _ANALYTICS_STATE.get("last_sig"):
            return {"ok": True, "ran": False, "reason": "unchanged"}

        prev_sigs_json = json.dumps(db.get("tradeSignals") or [], sort_keys=True, ensure_ascii=False)
        prev_tasks_len = len(db.get("researchTasks") or [])
        prev_cat_len = len(db.get("catalogItems") or [])
        prev_analyzed = bool(db.get("lastBackendAnalysisTs"))
        market = db.setdefault("marketData", [])
        if not isinstance(market, list):
            market = []
            db["marketData"] = market
        prev_market_len = len(market)

        # 1. Merge any inbox lots that didn't make it to lu4_db.json yet (crash safety)
        inbox_merged = 0
        if inbox_lots:
            idx_by_key: Dict[Tuple[str, str, str, str], int] = {}
            for idx_m, lot in enumerate(market):
                if isinstance(lot, dict):
                    idx_by_key[_market_lot_key(lot)] = idx_m
            for raw_in in inbox_lots:
                if not is_valid_market_seller(str(raw_in.get("seller") or "")):
                    continue
                k_in = _market_lot_key(raw_in)
                if k_in in idx_by_key:
                    ex = market[idx_by_key[k_in]]
                    if _market_lot_ts(raw_in) > _market_lot_ts(ex):
                        market[idx_by_key[k_in]] = raw_in
                        inbox_merged += 1
                else:
                    market.insert(0, raw_in)
                    idx_by_key = {_market_lot_key(m): i for i, m in enumerate(market) if isinstance(m, dict)}
                    inbox_merged += 1

        # 1b. Sanitize non-equipment variants/enchants/SA/Augm/garbage before outlier & signal calculation
        sanitize_non_equip_variants_in_db(db)

        # 2. Variant normalization & auto-registration of standalone enchanted/SA/unknown items into catalogItems
        cat_list = db.setdefault("catalogItems", [])
        if not isinstance(cat_list, list):
            cat_list = []
            db["catalogItems"] = cat_list
        deduplicate_catalog_items(cat_list)
        cat_by_low: Dict[str, Dict[str, Any]] = {
            str(c.get("name") or "").strip().lower(): c
            for c in cat_list
            if isinstance(c, dict) and c.get("name")
        }
        effective_corridors = get_effective_corridors(db.get("settings"))

        groups_base: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for lot in market:
            if not isinstance(lot, dict):
                continue
            raw_item = str(lot.get("item") or "").strip()
            if not raw_item:
                continue
            src_name = str(lot.get("baseItem") or raw_item)
            lot_cat_meta = cat_by_low.get(src_name.lower(), {})
            lot_eff_cat = fix_catalog_item_category(lot.get("cat") or lot_cat_meta.get("cat") or "", src_name)
            v_info = parse_item_variant(
                src_name,
                enchant=lot.get("enchant", 0),
                sa=str(lot.get("sa") or ""),
                augment=str(lot.get("augment") or ""),
                rarity=str(lot.get("rarity") or ""),
                cat=lot_eff_cat,
            )
            if not v_info.get("rarity") and raw_item != src_name:
                v_raw = parse_item_variant(raw_item, cat=lot_eff_cat)
                if v_raw.get("rarity"):
                    v_info = parse_item_variant(
                        v_info["baseItem"],
                        enchant=v_info["enchant"],
                        sa=v_info["sa"],
                        augment=v_info["augment"],
                        rarity=v_raw["rarity"],
                        cat=lot_eff_cat,
                    )
            base_name = v_info["baseItem"]
            sa_val = v_info["sa"]
            rar_val = str(v_info.get("rarity") or "")
            if sa_val and sa_val.lower() in base_name.lower():
                sa_val = ""
                v_info = parse_item_variant(base_name, enchant=v_info["enchant"], sa="", augment=v_info["augment"], rarity=rar_val, cat=lot_eff_cat)
            lot["baseItem"] = base_name
            lot["enchant"] = int(v_info["enchant"])
            lot["sa"] = sa_val
            lot["augment"] = v_info["augment"]
            lot["rarity"] = rar_val
            lot["variantKey"] = str(v_info["variantKey"])
            if lot_eff_cat:
                lot["cat"] = lot_eff_cat

            # Ensure scanned base/variant item exists in catalogItems so Website Catalog displays it
            it_low = raw_item.lower()
            base_low = base_name.lower()
            is_valid_cat_name = is_plausible_item_name(raw_item) and is_plausible_item_name(base_name)
            if is_valid_cat_name and it_low not in cat_by_low and not (lot["variantKey"] != "base" and not is_equipment_category(lot_eff_cat, base_name)):
                base_ci = cat_by_low.get(base_low)
                new_ci_cat = fix_catalog_item_category(lot.get("cat") or (base_ci.get("cat") if base_ci else "Supplies"), base_name)
                new_ci = {
                    "id": int(lot.get("itemId") or (base_ci.get("id") if base_ci else 0) or 0),
                    "name": raw_item,
                    "baseItem": base_name,
                    "enchant": lot["enchant"],
                    "sa": lot["sa"],
                    "augment": lot["augment"],
                    "rarity": rar_val,
                    "rareEffect": str(lot.get("rareEffect") or ""),
                    "variantKey": lot["variantKey"],
                    "isVariantEntry": lot["variantKey"] != "base" and is_equipment_category(new_ci_cat, base_name),
                    "cat": str(new_ci_cat or "Supplies"),
                    "grade": str((base_ci.get("grade") if base_ci else "") or lot.get("crystalGrade") or "NG"),
                    "icon": str((base_ci.get("icon") if base_ci else "") or ""),
                    "npcPrice": 0,
                    "crystals": int(lot.get("crystals") or (base_ci.get("crystals") if base_ci else 0) or 0),
                    "aliases": [],
                }
                cat_list.append(new_ci)
                cat_by_low[it_low] = new_ci
            elif it_low in cat_by_low:
                # Populate informational unverified base shop price from scanned tooltip if catalog entry has 0
                # (NEVER sets npcPriceVerified=True — only dedicated 🏪NPC mode marks prices verified!)
                ex_ci = cat_by_low[it_low]
                lot_npc_p = int(float(lot.get("npcPrice") or 0))
                if lot_npc_p > 0 and int(float(ex_ci.get("npcPrice") or 0)) <= 0 and not ex_ci.get("npcPriceVerified"):
                    ex_ci["npcPrice"] = lot_npc_p
                if lot.get("rareEffect") and not ex_ci.get("rareEffect"):
                    ex_ci["rareEffect"] = str(lot.get("rareEffect") or "")
                if rar_val and not ex_ci.get("rarity"):
                    ex_ci["rarity"] = rar_val

            if is_broken_equipment_or_package_lot(lot):
                lot["backendPriceFlag"] = "outlier"
            elif lot["variantKey"] == "base" and lot["enchant"] == 0 and not lot["sa"] and not lot["augment"] and not rar_val:
                ltype = "Buy" if "buy" in str(lot.get("type") or "").lower() else "Sell"
                groups_base.setdefault(base_low, {"Buy": [], "Sell": []})[ltype].append(lot)
            else:
                # Rare/Epic, enchanted (+1..+25), SA & augmented items NEVER get flagged as base price outliers
                lot["backendPriceFlag"] = "ok"

        # 3. Seat-holder placeholder & statistical outlier tagging on +0 base lots ONLY (NEVER deleting any scanned lot!)
        flagged_outliers = 0
        for _b_low, sides in groups_base.items():
            cat_meta = cat_by_low.get(_b_low)
            sane_buys: List[Dict[str, Any]] = []
            sane_sells: List[Dict[str, Any]] = []
            for lot in sides["Buy"]:
                bad, _reason = is_seat_holder_outlier_lot(lot, catalog_meta=cat_meta, custom_corridors=effective_corridors)
                if bad:
                    lot["backendPriceFlag"] = "outlier"
                    flagged_outliers += 1
                else:
                    sane_buys.append(lot)
            for lot in sides["Sell"]:
                bad, _reason = is_seat_holder_outlier_lot(lot, catalog_meta=cat_meta, custom_corridors=effective_corridors)
                if bad:
                    lot["backendPriceFlag"] = "outlier"
                    flagged_outliers += 1
                else:
                    sane_sells.append(lot)

            sane_all = sane_buys + sane_sells
            if not sane_all:
                continue
            if len(sane_all) < 3:
                for lot in sane_all:
                    lot["backendPriceFlag"] = "ok"
                continue
            clean_b, clean_s = filter_statistical_outliers(sane_buys, sane_sells)
            kept_ids = {id(x) for x in clean_b} | {id(x) for x in clean_s}
            for lot in sane_all:
                if id(lot) in kept_ids:
                    lot["backendPriceFlag"] = "ok"
                else:
                    lot["backendPriceFlag"] = "outlier"
                    flagged_outliers += 1

        # 3a. Deduplicate identical (id) or (baseItem, variantKey, seller, type) duplicates keeping newest ts (never losing distinct sellers!)
        deduped_market: List[Dict[str, Any]] = []
        dedup_by_key: Dict[Tuple[str, str, str, str], int] = {}
        for lot in market:
            if not isinstance(lot, dict):
                continue
            lk = _market_lot_key(lot)
            if lk in dedup_by_key:
                prev_idx = dedup_by_key[lk]
                if _market_lot_ts(lot) > _market_lot_ts(deduped_market[prev_idx]):
                    deduped_market[prev_idx] = lot
            else:
                dedup_by_key[lk] = len(deduped_market)
                deduped_market.append(lot)
        market[:] = deduped_market

        # 3b. Only evict oldest lot(s) when a single (item, variant, Buy/Sell) exceeds 20 lots — NEVER delete by age!
        evicted_over_cap = prune_excess_lots_per_item(market, MAX_LOTS_PER_ITEM_SIDE)

        # 3c. Compute cheapest verified NPC-store crystal prices (e.g. Crystal (D-Grade) from Crafted Leather Gloves)
        npc_map = db.setdefault("npcShopPrices", {})
        if isinstance(npc_map, dict):
            derived_crystals = compute_cheapest_npc_crystal_prices(db)
            for cry_name, cry_rec in derived_crystals.items():
                existing_npc = npc_map.get(cry_name)
                if not isinstance(existing_npc, dict) or existing_npc.get("source") in ("", None, "npc_crystal_calc"):
                    rec_with_ts = dict(cry_rec)
                    rec_with_ts["ts"] = int(time.time())
                    npc_map[cry_name] = rec_with_ts
                ci_cry = cat_by_low.get(cry_name.lower())
                if isinstance(ci_cry, dict):
                    ci_cry["npcPrice"] = int(cry_rec["price"])
                    ci_cry["npcPriceVerified"] = True
                    ci_cry["npcDerivedFrom"] = cry_rec["derivedFrom"]

        # 4. Heavy analytics moved off HUD MainThread
        try:
            from enrich_images_and_uk import compute_trade_signals
            new_signals = compute_trade_signals(db)
        except Exception as exc:
            SRV_LOG.warning("Backend compute_trade_signals error: %s", exc)
            new_signals = db.get("tradeSignals") or []

        tasks_sig = _compute_tavern_tasks_signature(db)
        now_tasks_ts = time.time()
        tasks_elapsed = now_tasks_ts - float(_ANALYTICS_STATE.get("tasks_ts") or 0.0)
        if force or tasks_sig != _ANALYTICS_STATE.get("tasks_sig") or tasks_elapsed >= 120.0:
            try:
                new_tasks = compute_research_tasks(db)
                _ANALYTICS_STATE["tasks_sig"] = tasks_sig
                _ANALYTICS_STATE["tasks_ts"] = now_tasks_ts
            except Exception as exc:
                SRV_LOG.warning("Backend compute_research_tasks error: %s", exc)
                new_tasks = db.get("researchTasks") or []
        else:
            new_tasks = db.get("researchTasks") or []

        now_sec = int(time.time())
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        stats = {
            "ts": now_sec,
            "intervalSec": int(BACKEND_ANALYTICS_INTERVAL_SEC),
            "marketLots": len(market),
            "signals": len(new_signals),
            "tasks": len(new_tasks),
            "inboxMerged": inbox_merged,
            "flaggedOutliers": flagged_outliers,
            "durationMs": dt_ms,
        }

        new_sigs_json = json.dumps(new_signals, sort_keys=True, ensure_ascii=False)
        anything_changed = (
            bool(force)
            or (not prev_analyzed)
            or inbox_merged > 0
            or len(market) != prev_market_len
            or len(cat_list) != prev_cat_len
            or len(new_tasks) != prev_tasks_len
            or new_sigs_json != prev_sigs_json
        )
        if not anything_changed:
            _ANALYTICS_STATE["last_sig"] = _compute_db_analysis_signature(db)
            _ANALYTICS_STATE["last_run_ts"] = time.time()
            _ANALYTICS_STATE["runs"] = int(_ANALYTICS_STATE.get("runs") or 0) + 1
            _ANALYTICS_STATE["last_stats"] = stats
            return {"ok": True, "ran": True, "skippedWrite": True, **stats}

        # 5. Zero-data-loss concurrent merge write under DB_LOCK (never clobbers fresh HUD scans!)
        with DB_LOCK:
            final_db = db
            if os.path.exists(DB_PATH):
                try:
                    with open(DB_PATH, "r", encoding="utf-8") as rfh:
                        disk_now = json.load(rfh)
                    if isinstance(disk_now, dict):
                        # Preserve any concurrent HUD marketData additions/updates that arrived while we computed
                        # (match by BOTH normalized key AND lot `id` so re-normalized variants NEVER duplicate!)
                        disk_market = disk_now.get("marketData") or []
                        merged_market = list(market)
                        by_key_idx: Dict[Tuple[str, str, str, str], int] = {
                            _market_lot_key(m): i for i, m in enumerate(merged_market) if isinstance(m, dict)
                        }
                        by_id_idx: Dict[int, int] = {
                            int(m.get("id") or 0): i
                            for i, m in enumerate(merged_market)
                            if isinstance(m, dict) and int(m.get("id") or 0) > 1000
                        }
                        fresh_prepends: List[Dict[str, Any]] = []
                        seen_fresh_ids: set = set()
                        for dm in disk_market:
                            if not isinstance(dm, dict):
                                continue
                            dm_id = int(dm.get("id") or 0)
                            dk = _market_lot_key(dm)
                            match_idx = by_key_idx.get(dk)
                            if match_idx is None and dm_id > 1000:
                                match_idx = by_id_idx.get(dm_id)
                            if match_idx is None:
                                if dm_id > 1000 and dm_id in seen_fresh_ids:
                                    continue
                                if dm_id > 1000:
                                    seen_fresh_ids.add(dm_id)
                                fresh_prepends.append(dm)
                            else:
                                cur_m = merged_market[match_idx]
                                if _market_lot_ts(dm) > _market_lot_ts(cur_m):
                                    merged_market[match_idx] = dm
                        if fresh_prepends:
                            merged_market = fresh_prepends + merged_market
                            prune_excess_lots_per_item(merged_market, MAX_LOTS_PER_ITEM_SIDE)

                        # Merge any concurrently added catalogItems & npcShopPrices from disk
                        if isinstance(disk_now.get("catalogItems"), list):
                            our_cat_names = {
                                str(c.get("name") or "").strip().lower()
                                for c in cat_list
                                if isinstance(c, dict) and c.get("name")
                            }
                            for dci in disk_now["catalogItems"]:
                                if isinstance(dci, dict):
                                    dn = str(dci.get("name") or "").strip().lower()
                                    if dn and dn not in our_cat_names:
                                        cat_list.append(dci)
                                        our_cat_names.add(dn)
                        if isinstance(disk_now.get("npcShopPrices"), dict):
                            our_npc = db.setdefault("npcShopPrices", {})
                            if isinstance(our_npc, dict):
                                for nk, nv in disk_now["npcShopPrices"].items():
                                    if nk not in our_npc:
                                        our_npc[nk] = nv
                                    elif isinstance(nv, dict) and isinstance(our_npc.get(nk), dict):
                                        if int(nv.get("ts") or 0) > int(our_npc[nk].get("ts") or 0):
                                            our_npc[nk] = nv
                        for keep_k in ("tavernLots", "tavernIgnoredItems", "tavernDeferredItems", "lastTavernSync", "settings", "mobs", "promos", "questProgress", "clanBasket", "sessionTracker", "signalHistory"):
                            if disk_now.get(keep_k) is not None:
                                db[keep_k] = disk_now[keep_k]
                        # Union deletedLotIds tombstones so concurrent DELETE /api/market/<id> is NEVER overwritten!
                        union_del: List[int] = []
                        union_del_set: set = set()
                        for raw_did in list(db.get("deletedLotIds") or []) + list(disk_now.get("deletedLotIds") or []):
                            try:
                                did_i = int(raw_did)
                                if did_i > 0 and did_i not in union_del_set:
                                    union_del_set.add(did_i)
                                    union_del.append(did_i)
                            except (TypeError, ValueError):
                                continue
                        if len(union_del) > 500:
                            union_del = union_del[-500:]
                        db["deletedLotIds"] = union_del
                        if union_del_set:
                            before_cnt = len(merged_market)
                            merged_market = [
                                m for m in merged_market
                                if isinstance(m, dict) and int(m.get("id") or 0) not in union_del_set
                            ]
                            if len(merged_market) != before_cnt:
                                db["marketData"] = merged_market
                                try:
                                    from enrich_images_and_uk import compute_trade_signals
                                    new_signals = compute_trade_signals(db)
                                except Exception:
                                    pass
                        db["marketData"] = merged_market
                        db["catalogItems"] = cat_list
                        stats["marketLots"] = len(merged_market)
                        final_db = db
                except (OSError, json.JSONDecodeError) as exc:
                    SRV_LOG.debug("Backend pre-write disk merge skipped: %s", exc)

            ensure_settings_in_db(final_db)
            final_db["tradeSignals"] = new_signals
            final_db["researchTasks"] = new_tasks
            final_db["lastBackendAnalysisTs"] = now_sec
            final_db["backendAnalysisStats"] = stats

            mtime = _write_db_locked(final_db, label="Backend analytics write")

        _ANALYTICS_STATE["last_sig"] = _compute_db_analysis_signature(final_db)
        _ANALYTICS_STATE["last_run_ts"] = time.time()
        _ANALYTICS_STATE["last_seen_db_mtime"] = mtime
        _ANALYTICS_STATE["runs"] = int(_ANALYTICS_STATE.get("runs") or 0) + 1
        _ANALYTICS_STATE["last_stats"] = stats

        try:
            TG_ENGINE.process_db_update(final_db)
        except Exception as exc:
            SRV_LOG.debug("Telegram update after backend analytics error: %s", exc)

        SRV_LOG.info(
            "Backend 15s analysis done: lots=%d (+%d inbox) sigs=%d tasks=%d outliers=%d in %.1fms",
            stats["marketLots"],
            inbox_merged,
            len(new_signals),
            len(new_tasks),
            flagged_outliers,
            dt_ms,
        )
        return {"ok": True, "ran": True, **stats}


def compute_signal_profit_stats(history: List[Dict[str, Any]], now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Compute positive profit statistics across today (24h), 7 days, 30 days, and all time."""
    now_s = float(now_ts if now_ts is not None else time.time())
    buckets = {
        "today": {"windowSec": 86400.0, "profit": 0, "successCount": 0, "missedCount": 0},
        "week": {"windowSec": 7 * 86400.0, "profit": 0, "successCount": 0, "missedCount": 0},
        "month": {"windowSec": 30 * 86400.0, "profit": 0, "successCount": 0, "missedCount": 0},
        "allTime": {"windowSec": 0.0, "profit": 0, "successCount": 0, "missedCount": 0},
    }
    for row in (history or []):
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").strip().lower()
        if status not in ("success", "missed"):
            continue
        ts = float(row.get("ts") or 0)
        age_s = max(0.0, now_s - ts) if ts > 0 else 0.0
        profit = int(float(row.get("totalProfit") or 0)) if status == "success" else 0
        for b in buckets.values():
            if b["windowSec"] <= 0.0 or age_s <= b["windowSec"]:
                if status == "success":
                    b["profit"] += max(0, profit)
                    b["successCount"] += 1
                else:
                    b["missedCount"] += 1

    out: Dict[str, Any] = {}
    for k, b in buckets.items():
        tot = b["successCount"] + b["missedCount"]
        out[k] = {
            "profit": b["profit"],
            "successCount": b["successCount"],
            "missedCount": b["missedCount"],
            "totalCount": tot,
            "successRatePct": round((b["successCount"] / float(tot)) * 100.0, 1) if tot > 0 else 0.0,
        }
    return out


@app.route("/api/signals/history", methods=["GET", "POST"])
def api_signals_history():
    db = read_db()
    history = db.get("signalHistory")
    if not isinstance(history, list):
        history = []
        db["signalHistory"] = history

    if request.method == "GET":
        return jsonify({
            "ok": True,
            "history": history,
            "stats": compute_signal_profit_stats(history),
        })

    payload = request.get_json(silent=True) or {}
    item = str(payload.get("item") or "").strip()
    status = str(payload.get("status") or "success").strip().lower()
    if not item or status not in ("success", "missed"):
        return jsonify({"ok": False, "error": "Потрібна назва предмета та статус success/missed"}), 400

    now_sec = int(time.time())
    qty = max(1, int(float(payload.get("qty") or 1)))
    buy_price = max(0, int(float(payload.get("buyPrice") or 0)))
    sell_price = max(0, int(float(payload.get("sellPrice") or 0)))
    profit_unit = int(float(payload.get("profitUnit") or max(0, sell_price - buy_price)))
    total_profit = int(float(payload.get("totalProfit") or (profit_unit * qty))) if status == "success" else 0
    if status == "success" and total_profit < 0:
        total_profit = 0

    entry = {
        "id": int(payload.get("id") or int(time.time() * 1000)),
        "ts": int(payload.get("ts") or now_sec),
        "status": status,
        "kind": "crystal" if str(payload.get("kind") or "").lower() == "crystal" else "flip",
        "item": item,
        "buyPrice": buy_price,
        "sellPrice": sell_price,
        "qty": qty,
        "profitUnit": profit_unit,
        "totalProfit": total_profit,
        "buySeller": str(payload.get("buySeller") or "").strip(),
        "sellBuyer": str(payload.get("sellBuyer") or "").strip(),
        "note": str(payload.get("note") or "").strip()[:160],
    }
    history.insert(0, entry)
    if len(history) > 500:
        db["signalHistory"] = history[:500]
        history = db["signalHistory"]
    write_db(db)
    return jsonify({
        "ok": True,
        "entry": entry,
        "history": history,
        "stats": compute_signal_profit_stats(history),
    })


@app.route("/api/signals/history/<int:entry_id>", methods=["DELETE"])
def api_delete_signal_history(entry_id: int):
    db = read_db()
    history = [x for x in (db.get("signalHistory") or []) if int(x.get("id") or 0) != entry_id]
    db["signalHistory"] = history
    write_db(db)
    return jsonify({
        "ok": True,
        "history": history,
        "stats": compute_signal_profit_stats(history),
    })


@app.route("/api/analytics/status", methods=["GET"])
def api_analytics_status():
    return jsonify({
        "ok": True,
        "intervalSec": BACKEND_ANALYTICS_INTERVAL_SEC,
        "runs": int(_ANALYTICS_STATE.get("runs") or 0),
        "lastRunTs": _ANALYTICS_STATE.get("last_run_ts", 0.0),
        "stats": _ANALYTICS_STATE.get("last_stats") or {},
    })


@app.route("/api/analytics/run", methods=["POST"])
def api_analytics_run():
    payload = request.get_json(silent=True) or {}
    res = run_backend_analytics_cycle(force=bool(payload.get("force", True)))
    return jsonify(res)


def _start_backend_analytics_worker(interval_sec: float = BACKEND_ANALYTICS_INTERVAL_SEC) -> None:
    """Event-driven backend worker (1s poll, >=2s min gap, <=15s max idle) off HUD thread."""
    def _loop() -> None:
        try:
            init_db = read_db()
            TG_ENGINE.seed_from_db(init_db)
            _ANALYTICS_STATE["last_seen_db_mtime"] = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0.0
        except Exception as exc:
            SRV_LOG.warning("Backend analytics worker init error: %s", exc)
        time.sleep(1.5)
        last_check_ts = 0.0
        max_idle = max(3.0, float(interval_sec))
        while True:
            try:
                inbox_path = _get_scan_inbox_path()
                inbox_has_data = False
                try:
                    if os.path.exists(inbox_path) and os.path.getsize(inbox_path) > 0:
                        inbox_has_data = True
                except OSError:
                    pass
                try:
                    cur_db_mtime = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0.0
                except OSError:
                    cur_db_mtime = 0.0
                now_t = time.time()
                last_seen_mtime = float(_ANALYTICS_STATE.get("last_seen_db_mtime") or 0.0)
                if _analytics_should_run(
                    now=now_t,
                    last_run_ts=last_check_ts,
                    inbox_has_data=inbox_has_data,
                    db_mtime=cur_db_mtime,
                    last_seen_db_mtime=last_seen_mtime,
                    min_gap=8.0,
                    max_idle=max_idle,
                ):
                    run_backend_analytics_cycle(force=False)
                    last_check_ts = time.time()
                    try:
                        _ANALYTICS_STATE["last_seen_db_mtime"] = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0.0
                    except OSError:
                        pass
            except Exception as exc:
                SRV_LOG.warning("Backend analytics tick error: %s", exc)
            time.sleep(1.0)

    threading.Thread(target=_loop, name="BackendAnalyticsWorker", daemon=True).start()


def _ensure_windowless_stdio() -> None:
    """Redirect None stdio streams under pyw/pythonw so Flask/Werkzeug never crashes on consoleless launches."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _is_local_port_in_use(host: str = "127.0.0.1", port: int = 5000) -> bool:
    """Return True if a local sync server instance is already listening on `host:port`."""
    try:
        with socket.create_connection((host, port), timeout=0.45):
            return True
    except OSError:
        return False


if __name__ == "__main__":
    _ensure_windowless_stdio()
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    if _is_local_port_in_use("127.0.0.1", 5000):
        SRV_LOG.info("LU4 Local Sync Server is already running on http://127.0.0.1:5000 — exiting cleanly.")
        sys.exit(0)
    _start_backend_analytics_worker(BACKEND_ANALYTICS_INTERVAL_SEC)
    SRV_LOG.info("LU4 Local Sync Server starting at http://127.0.0.1:5000 (PID=%s, analytics=%.0fs)", os.getpid(), BACKEND_ANALYTICS_INTERVAL_SEC)
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
