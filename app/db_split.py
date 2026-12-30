"""
Transparent sidecar storage for heavy semi-static sections of LU4 DB (`mobs`,
`locations`, `locs`, `huntSpots`, `tavernLots`) so the hot file `lu4_db.json`
stays tiny (~2.5-3 MB instead of 11+ MB) for instant HUD/server sync.
"""

import json
import os
import threading
import time
import zlib
from typing import Any, Dict, Optional, Tuple


LORE_KEYS: Tuple[str, ...] = ("mobs", "locations", "locs", "huntSpots")
TAVERN_KEYS: Tuple[str, ...] = ("tavernLots",)
ALL_SIDECAR_KEYS: Tuple[str, ...] = LORE_KEYS + TAVERN_KEYS


def get_sidecar_paths(db_path: str) -> Tuple[str, str]:
    """Return `(lore_path, tavern_path)` paired cleanly with `db_path`."""
    stem, _ext = os.path.splitext(str(db_path))
    return (f"{stem}_lore.json", f"{stem}_tavern.json")


def atomic_write_text(target_path: str, raw_txt: str) -> None:
    """Atomically write UTF-8 text via a unique temp file with Windows PermissionError retry."""
    parent = os.path.dirname(os.path.abspath(target_path))
    if parent and not os.path.exists(parent):
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    last_err: Optional[OSError] = None
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(raw_txt)
        for attempt in range(10):
            try:
                os.replace(tmp_path, target_path)
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.04 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def read_json_retry(path: str, attempts: int = 6) -> Optional[Dict[str, Any]]:
    """Read a JSON dict file with short retries on transient locks/mid-replace states."""
    if not path or not os.path.exists(path):
        return None
    for attempt in range(attempts):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            return parsed if isinstance(parsed, dict) else None
        except (PermissionError, json.JSONDecodeError, OSError):
            if attempt + 1 >= attempts:
                return None
            time.sleep(0.04)
    return None


def _is_non_empty(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, (list, dict, str)):
        return len(val) > 0
    return True


def load_sidecars_into_db(
    db: Dict[str, Any],
    db_path: str,
    include_lore: bool = True,
    include_tavern: bool = True,
) -> Dict[str, Any]:
    """
    Merge sidecar sections from `*_lore.json` and `*_tavern.json` into `db`
    ONLY for keys missing or empty in `db` (preserving single-file inputs).
    """
    if not isinstance(db, dict) or not db_path:
        return db
    lore_path, tavern_path = get_sidecar_paths(db_path)
    if include_lore and os.path.exists(lore_path):
        lore_data = read_json_retry(lore_path)
        if isinstance(lore_data, dict):
            for k in LORE_KEYS:
                if k in lore_data and not _is_non_empty(db.get(k)):
                    db[k] = lore_data[k]
    if include_tavern and os.path.exists(tavern_path):
        tav_data = read_json_retry(tavern_path)
        if isinstance(tav_data, dict):
            for k in TAVERN_KEYS:
                if k in tav_data and not _is_non_empty(db.get(k)):
                    db[k] = tav_data[k]
    return db


def strip_sidecar_keys_for_hot_db(db: Dict[str, Any], db_path: str) -> Dict[str, Any]:
    """Return a shallow copy of `db` omitting keys whose sidecar file already exists on disk."""
    if not isinstance(db, dict):
        return {}
    lore_path, tavern_path = get_sidecar_paths(db_path)
    drop_keys = set()
    if os.path.exists(lore_path):
        drop_keys.update(LORE_KEYS)
    if os.path.exists(tavern_path):
        drop_keys.update(TAVERN_KEYS)
    if not drop_keys:
        return dict(db)
    return {k: v for k, v in db.items() if k not in drop_keys}


def _build_group_payload_and_parts(
    db: Dict[str, Any],
    keys: Tuple[str, ...],
) -> Tuple[str, Dict[str, Tuple[str, str]]]:
    parts: Dict[str, Tuple[str, str]] = {}
    chunks = []
    for k in keys:
        if k not in db:
            continue
        v = db[k]
        val_json = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        ver = format(zlib.crc32(val_json.encode("utf-8")) & 0xFFFFFFFF, "x")
        parts[k] = (ver, val_json)
        chunks.append(f"{json.dumps(k, ensure_ascii=False)}:{val_json}")
    return "{" + ",".join(chunks) + "}", parts


def sync_sidecars_on_write(
    db: Dict[str, Any],
    db_path: str,
    crc_cache: Optional[Dict[str, str]] = None,
    write_lore: bool = True,
    write_tavern: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, Tuple[str, str]]]:
    """
    Write changed sidecars (`*_lore.json`, `*_tavern.json`) only when their CRC32
    changed (or file doesn't exist yet), and return `(hot_db, sidecar_parts)`.
    """
    lore_path, tavern_path = get_sidecar_paths(db_path)
    sidecar_parts: Dict[str, Tuple[str, str]] = {}
    written_keys = set()

    if write_lore and any(_is_non_empty(db.get(k)) for k in LORE_KEYS):
        raw_lore, lore_parts = _build_group_payload_and_parts(db, LORE_KEYS)
        sidecar_parts.update(lore_parts)
        lore_crc = format(zlib.crc32(raw_lore.encode("utf-8")) & 0xFFFFFFFF, "x")
        need_write = (not os.path.exists(lore_path)) or (
            crc_cache is None or crc_cache.get(lore_path) != lore_crc
        )
        if need_write:
            atomic_write_text(lore_path, raw_lore)
        if crc_cache is not None:
            crc_cache[lore_path] = lore_crc
        written_keys.update(LORE_KEYS)

    if write_tavern and any(_is_non_empty(db.get(k)) for k in TAVERN_KEYS):
        raw_tav, tav_parts = _build_group_payload_and_parts(db, TAVERN_KEYS)
        sidecar_parts.update(tav_parts)
        tav_crc = format(zlib.crc32(raw_tav.encode("utf-8")) & 0xFFFFFFFF, "x")
        need_write = (not os.path.exists(tavern_path)) or (
            crc_cache is None or crc_cache.get(tavern_path) != tav_crc
        )
        if need_write:
            atomic_write_text(tavern_path, raw_tav)
        if crc_cache is not None:
            crc_cache[tavern_path] = tav_crc
        written_keys.update(TAVERN_KEYS)

    # Also drop sidecar keys if their sidecar already exists on disk even when empty in partial snapshots
    if os.path.exists(lore_path):
        written_keys.update(LORE_KEYS)
    if os.path.exists(tavern_path):
        written_keys.update(TAVERN_KEYS)

    hot_db = {k: v for k, v in db.items() if k not in written_keys}
    return hot_db, sidecar_parts
