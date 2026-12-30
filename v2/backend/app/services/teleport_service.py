"""LU4 Gatekeeper teleport routing engine (nearest town, TP slot number, and compass direction)."""

import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings


_TP_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def _teleports_path() -> str:
    return os.path.abspath(os.path.join(settings.repo_root, "v2", "data", "knowledge", "teleports_lu4.json"))


def _load_teleport_points() -> List[Dict[str, Any]]:
    path = _teleports_path()
    if not os.path.isfile(path):
        return []
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return []
    cached = _TP_CACHE.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return []
    points = [p for p in (data.get("points") or []) if isinstance(p, dict)]
    _TP_CACHE[path] = (mtime, points)
    return points


def compass_direction_uk(dx: float, dy: float) -> str:
    """Return Ukrainian compass direction for Lineage 2 world coords (+dx = East, -dy = North)."""
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return "поруч"
    # Angle clockwise from North (0 = North, 90 = East, 180 = South, 270 = West)
    angle = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
    sectors = (
        "на північ",
        "на північний схід",
        "на схід",
        "на південний схід",
        "на південь",
        "на південний захід",
        "на захід",
        "на північний захід",
    )
    idx = int(((angle + 22.5) % 360.0) // 45.0)
    return sectors[idx]


def distance_label_uk(dist: float) -> str:
    """Human-readable distance bucket in Lineage 2 world units."""
    if dist < 2500.0:
        return "прямо біля ТП"
    if dist < 8000.0:
        return "близько"
    if dist < 18000.0:
        return "середня відстань"
    return "далеко"


def compute_teleport_route(
    gx: Optional[float],
    gy: Optional[float],
    locations: Optional[List[Dict[str, Any]]] = None,
    points: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Compute the nearest Gatekeeper route summary for a Raid Boss or mob world coordinate."""
    if gx is None or gy is None:
        return None
    try:
        tx = float(gx)
        ty = float(gy)
    except (TypeError, ValueError):
        return None

    tp_list = points if points is not None else _load_teleport_points()
    if not tp_list:
        return None

    best_pt: Optional[Dict[str, Any]] = None
    best_dist = float("inf")
    loc_names = {str(loc.get("name") or "").strip().lower() for loc in (locations or []) if isinstance(loc, dict)}

    for pt in tp_list:
        try:
            px = float(pt["gx"])
            py = float(pt["gy"])
        except (KeyError, TypeError, ValueError):
            continue
        dist = math.hypot(tx - px, ty - py)
        # Mild tie-breaker when a TP destination matches the boss's declared region name
        tp_en_low = str(pt.get("tpNameEn") or "").strip().lower()
        effective = dist * 0.85 if (tp_en_low and tp_en_low in loc_names) else dist
        if effective < best_dist:
            best_dist = effective
            best_pt = {**pt, "_realDist": dist, "_px": px, "_py": py}

    if best_pt is None:
        return None

    real_dist = float(best_pt["_realDist"])
    dx = tx - float(best_pt["_px"])
    dy = ty - float(best_pt["_py"])
    direction = compass_direction_uk(dx, dy)
    dist_label = distance_label_uk(real_dist)

    town_uk = str(best_pt.get("townUk") or best_pt.get("townEn") or "").strip()
    town_en = str(best_pt.get("townEn") or "").strip()
    tp_name_en = str(best_pt.get("tpNameEn") or "").strip()
    tp_name_uk = str(best_pt.get("tpNameUk") or tp_name_en).strip()
    raw_num = best_pt.get("number")
    tp_num: Optional[int] = int(raw_num) if raw_num is not None and str(raw_num).isdigit() else None
    verified = bool(best_pt.get("verified") and tp_num is not None)
    is_town = bool(best_pt.get("isTown"))

    move_part = "прямо біля ТП" if real_dist < 2500.0 else f"{direction} ({dist_label})"
    if tp_num is not None:
        dest_part = f"№{tp_num} ({tp_name_en})" if tp_name_en else f"№{tp_num}"
        summary_uk = f"ТП {town_uk} → {dest_part} → {move_part}"
    elif is_town or not tp_name_en or tp_name_en.lower() == town_en.lower():
        summary_uk = f"ТП {town_uk} → {move_part}"
    else:
        summary_uk = f"ТП {town_uk} → {tp_name_en} → {move_part}"

    return {
        "townUk": town_uk,
        "townEn": town_en,
        "tpNumber": tp_num,
        "tpNameEn": tp_name_en,
        "tpNameUk": tp_name_uk,
        "directionUk": direction,
        "distanceLabel": dist_label,
        "distanceUnits": int(round(real_dist)),
        "verified": verified,
        "summaryUk": summary_uk,
    }
