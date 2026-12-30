"""Knowledge & public LU4 data services for v2 (mob map, spoil, raid bosses, books, alchemy, guides, @GiranInfo_bot)."""

from datetime import datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import CatalogItem, MarketLot, RaidBossStatus, TavernLot, TavernLotItem
from app.realtime import broker
from app.services import teleport_service


_JSON_CACHE: Dict[str, Tuple[float, Any]] = {}


def _knowledge_dir() -> str:
    return os.path.abspath(os.path.join(settings.repo_root, "v2", "data", "knowledge"))


def _maps_dir() -> str:
    return os.path.abspath(os.path.join(settings.repo_root, "v2", "data", "maps"))


def _load_json_cached(filename: str, default_val: Any) -> Any:
    path = os.path.join(_knowledge_dir(), filename)
    if not os.path.isfile(path):
        return default_val
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return default_val
    cached = _JSON_CACHE.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return default_val
    _JSON_CACHE[path] = (mtime, data)
    return data


def _norm_name(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_live_price_map(db: Session) -> Dict[str, Dict[str, int]]:
    """Return base_item_norm -> {minSell, maxBuy, giranInfoPrice} using valid non-deleted lots & catalog metadata."""
    out: Dict[str, Dict[str, int]] = {}
    for base_norm, side, price in db.execute(
        select(MarketLot.base_item_norm, MarketLot.side, MarketLot.price).where(
            MarketLot.deleted_at.is_(None),
            MarketLot.backend_price_flag == "ok",
            MarketLot.variant_key == "base",
        )
    ):
        bn = _norm_name(base_norm)
        if not bn:
            continue
        rec = out.setdefault(bn, {"minSell": 0, "maxBuy": 0, "giranInfoPrice": 0})
        p = int(price or 0)
        if p <= 0:
            continue
        if side == "sell":
            if rec["minSell"] == 0 or p < rec["minSell"]:
                rec["minSell"] = p
        elif side == "buy":
            if p > rec["maxBuy"]:
                rec["maxBuy"] = p

    for base_norm, g_price in db.execute(
        select(CatalogItem.base_item_norm, CatalogItem.giran_info_price).where(
            CatalogItem.giran_info_price > 0,
            CatalogItem.variant_key == "base",
        )
    ):
        bn = _norm_name(base_norm)
        if not bn:
            continue
        rec = out.setdefault(bn, {"minSell": 0, "maxBuy": 0, "giranInfoPrice": 0})
        gp = int(g_price or 0)
        if gp > 0 and rec["giranInfoPrice"] == 0:
            rec["giranInfoPrice"] = gp
    return out


def _best_ref_price(price_map: Dict[str, Dict[str, int]], item_name: str) -> Dict[str, int]:
    bn = _norm_name(item_name)
    rec = price_map.get(bn)
    if not rec:
        return {"minSell": 0, "maxBuy": 0, "giranInfoPrice": 0, "refPrice": 0}
    ref = rec["maxBuy"] or rec["minSell"] or rec["giranInfoPrice"]
    return {
        "minSell": rec["minSell"],
        "maxBuy": rec["maxBuy"],
        "giranInfoPrice": rec["giranInfoPrice"],
        "refPrice": ref,
    }


def _enrich_loot_rows(rows: List[Dict[str, Any]], price_map: Dict[str, Dict[str, int]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows:
        item_name = str(row.get("name") or "")
        pinfo = _best_ref_price(price_map, item_name)
        avg_qty = (float(row.get("min") or 1) + float(row.get("max") or 1)) / 2.0
        chance_pct = float(row.get("chance") or 0.0)
        expected = round((chance_pct / 100.0) * avg_qty * pinfo["refPrice"], 1) if pinfo["refPrice"] > 0 else 0.0
        out.append({
            **row,
            "minSell": pinfo["minSell"],
            "maxBuy": pinfo["maxBuy"],
            "giranInfoPrice": pinfo["giranInfoPrice"],
            "refPrice": pinfo["refPrice"],
            "expectedAdena": expected,
        })
    return out


# ==================== MOB MAP ====================


def query_mobmap(
    db: Session,
    q: str = "",
    location: str = "",
    min_lvl: int = 1,
    max_lvl: int = 85,
    dungeon_only: bool = False,
    limit: int = 250,
) -> Dict[str, Any]:
    raw = _load_json_cached("mobmap.json", {})
    dungeons = _load_json_cached("dungeons.json", {})
    all_mobs: List[Dict[str, Any]] = raw.get("mobs") or []
    price_map = _get_live_price_map(db)

    q_low = q.strip().lower()
    loc_low = location.strip().lower()

    matched: List[Dict[str, Any]] = []
    for m in all_mobs:
        lvl = int(m.get("level") or 0)
        if lvl < min_lvl or lvl > max_lvl:
            continue
        if dungeon_only and not (m.get("dungeonSlugs") or []):
            continue
        if loc_low and loc_low != "all":
            if not any(loc_low == str(l.get("slug") or "").lower() or loc_low in str(l.get("name") or "").lower() for l in (m.get("locations") or [])):
                continue
        if q_low:
            name_hit = q_low in str(m.get("name") or "").lower()
            loc_hit = any(q_low in str(l.get("name") or "").lower() for l in (m.get("locations") or []))
            loot_hit = any(q_low in str(x.get("name") or "").lower() for x in (m.get("drops") or []) + (m.get("spoils") or []))
            if not (name_hit or loc_hit or loot_hit):
                continue
        matched.append(m)

    total_matched = len(matched)
    sliced = matched[:limit]
    mobs_out: List[Dict[str, Any]] = []
    for m in sliced:
        mobs_out.append({
            **m,
            "drops": _enrich_loot_rows(m.get("drops") or [], price_map),
            "spoils": _enrich_loot_rows(m.get("spoils") or [], price_map),
        })

    return {
        "mapWidth": int(raw.get("mapWidth") or 3072),
        "mapHeight": int(raw.get("mapHeight") or 4096),
        "mapImageUrl": str(raw.get("mapImageUrl") or "/maps/map-lu4.webp"),
        "dungeons": dungeons,
        "locations": raw.get("locations") or [],
        "totalMatched": total_matched,
        "mobs": mobs_out,
    }


# ==================== SPOILER & DROP EXPLORER ====================


def query_spoil(
    db: Session,
    q: str = "",
    location: str = "",
    min_lvl: int = 40,
    max_lvl: int = 58,
    mode: str = "spoil",
    sort_by: str = "profit",
    limit: int = 150,
) -> Dict[str, Any]:
    raw = _load_json_cached("mobmap.json", {})
    all_mobs: List[Dict[str, Any]] = raw.get("mobs") or []
    price_map = _get_live_price_map(db)

    q_low = q.strip().lower()
    loc_low = location.strip().lower()
    mode_low = mode.strip().lower()

    results: List[Dict[str, Any]] = []
    for m in all_mobs:
        lvl = int(m.get("level") or 0)
        if lvl < min_lvl or lvl > max_lvl:
            continue
        if loc_low and loc_low != "all":
            if not any(loc_low == str(l.get("slug") or "").lower() for l in (m.get("locations") or [])):
                continue

        spoils = _enrich_loot_rows(m.get("spoils") or [], price_map)
        drops = _enrich_loot_rows(m.get("drops") or [], price_map)

        if mode_low == "spoil" and not spoils:
            continue
        if mode_low == "drop" and not drops:
            continue
        if mode_low == "all" and not (spoils or drops):
            continue

        if q_low:
            name_hit = q_low in str(m.get("name") or "").lower()
            loc_hit = any(q_low in str(l.get("name") or "").lower() for l in (m.get("locations") or []))
            spoil_hit = any(q_low in str(x.get("name") or "").lower() for x in spoils)
            drop_hit = any(q_low in str(x.get("name") or "").lower() for x in drops)
            if not (name_hit or loc_hit or spoil_hit or (mode_low != "spoil" and drop_hit)):
                continue

        active_pool = spoils if mode_low == "spoil" else (drops if mode_low == "drop" else spoils + drops)
        expected_spoil = round(sum(float(x.get("expectedAdena") or 0.0) for x in spoils), 1)
        expected_drop = round(sum(float(x.get("expectedAdena") or 0.0) for x in drops), 1)
        expected_total = expected_spoil if mode_low == "spoil" else (expected_drop if mode_low == "drop" else round(expected_spoil + expected_drop, 1))
        best_chance = max((float(x.get("chance") or 0.0) for x in active_pool), default=0.0)
        matching_best_chance = (
            max((float(x.get("chance") or 0.0) for x in active_pool if q_low in str(x.get("name") or "").lower()), default=best_chance)
            if q_low
            else best_chance
        )

        results.append({
            "id": int(m.get("id") or 0),
            "name": str(m.get("name") or ""),
            "level": lvl,
            "slug": str(m.get("slug") or ""),
            "locations": m.get("locations") or [],
            "dungeonSlugs": m.get("dungeonSlugs") or [],
            "points": m.get("points") or [],
            "spoils": spoils,
            "drops": drops if mode_low != "spoil" else [],
            "expectedSpoilAdena": expected_spoil,
            "expectedDropAdena": expected_drop,
            "expectedProfitAdena": expected_total,
            "bestChance": round(matching_best_chance, 3),
        })

    if sort_by == "level":
        results.sort(key=lambda r: (r["level"], -r["expectedProfitAdena"], r["name"]))
    elif sort_by == "level_desc":
        results.sort(key=lambda r: (-r["level"], -r["expectedProfitAdena"], r["name"]))
    elif sort_by == "chance":
        results.sort(key=lambda r: (-r["bestChance"], -r["expectedProfitAdena"], r["level"]))
    elif sort_by == "name":
        results.sort(key=lambda r: (r["name"], r["level"]))
    else:
        results.sort(key=lambda r: (-r["expectedProfitAdena"], -r["bestChance"], r["level"]))

    return {
        "totalMatched": len(results),
        "locations": raw.get("locations") or [],
        "mobs": results[:limit],
    }


# ==================== RAID BOSSES & LIVE TRACKER ====================


def parse_respawn_window(
    respawn_hours: Any,
    window_hours: Any,
    window_variance: Any,
    respawn_text: str,
) -> Tuple[Optional[float], Optional[float]]:
    """Return (min_hours, max_hours) until respawn if determinable."""
    try:
        wr = float(window_hours) if window_hours is not None else 0.0
        wv = float(window_variance) if window_variance is not None else 0.0
        if wr > 0:
            lo = max(0.5, wr - abs(wv))
            hi = max(lo, wr + abs(wv))
            return (lo, hi)
        if isinstance(respawn_hours, (list, tuple)) and len(respawn_hours) >= 2:
            lo = float(respawn_hours[0])
            hi = float(respawn_hours[1])
            if hi >= lo > 0:
                return (lo, hi)
    except (TypeError, ValueError):
        pass

    txt = str(respawn_text or "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours|год)\s*(?:\+/-|±)\s*(\d+(?:\.\d+)?)", txt, re.I)
    if m:
        base_h = float(m.group(1))
        var_h = float(m.group(2))
        return (max(0.5, base_h - var_h), base_h + var_h)
    m_single = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours|год)", txt, re.I)
    if m_single:
        base_h = float(m_single.group(1))
        return (base_h, base_h)
    return (None, None)


def _compute_effective_rb_status(row: Optional[RaidBossStatus], now: datetime) -> Dict[str, Any]:
    if row is None:
        return {
            "status": "unknown",
            "killedAt": None,
            "respawnStartAt": None,
            "respawnEndAt": None,
            "note": "",
            "updatedBy": "",
            "updatedAt": None,
        }
    raw_st = str(row.status or "unknown")
    killed_at = _ensure_utc(row.killed_at)
    rs_start = _ensure_utc(row.respawn_start_at)
    rs_end = _ensure_utc(row.respawn_end_at)
    eff_st = raw_st
    if raw_st == "killed":
        if rs_end and now >= rs_end:
            eff_st = "alive"
        elif rs_start and now >= rs_start:
            eff_st = "window"
        else:
            eff_st = "killed"
    return {
        "status": eff_st,
        "killedAt": killed_at.isoformat() if killed_at else None,
        "respawnStartAt": rs_start.isoformat() if rs_start else None,
        "respawnEndAt": rs_end.isoformat() if rs_end else None,
        "note": row.note or "",
        "updatedBy": row.updated_by or "",
        "updatedAt": _ensure_utc(row.updated_at).isoformat() if row.updated_at else None,
    }


def query_raidbosses(
    db: Session,
    q: str = "",
    status_filter: str = "all",
    min_lvl: int = 1,
    max_lvl: int = 90,
    epic_only: bool = False,
) -> Dict[str, Any]:
    raw = _load_json_cached("raidbosses.json", {})
    dungeons = _load_json_cached("dungeons.json", {})
    all_bosses: List[Dict[str, Any]] = raw.get("bosses") or []
    price_map = _get_live_price_map(db)

    status_rows = {r.boss_id: r for r in db.scalars(select(RaidBossStatus))}
    now = datetime.now(timezone.utc)

    q_low = q.strip().lower()
    st_low = status_filter.strip().lower()

    counts = {"total": 0, "alive": 0, "killed": 0, "window": 0, "unknown": 0}
    out_bosses: List[Dict[str, Any]] = []

    for rb in all_bosses:
        bid = int(rb.get("id") or 0)
        lvl = int(rb.get("level") or 0)
        is_epic = bool(rb.get("epic"))
        tracker = _compute_effective_rb_status(status_rows.get(bid), now)

        counts["total"] += 1
        counts[tracker["status"]] = counts.get(tracker["status"], 0) + 1

        if lvl < min_lvl or lvl > max_lvl:
            continue
        if epic_only and not is_epic:
            continue
        if st_low != "all" and tracker["status"] != st_low:
            continue
        route = teleport_service.compute_teleport_route(
            rb.get("gx"), rb.get("gy"), rb.get("locations")
        )
        if q_low:
            name_hit = q_low in str(rb.get("name") or "").lower()
            loc_hit = any(q_low in str(l.get("name") or "").lower() for l in (rb.get("locations") or []))
            drop_hit = any(q_low in str(d[0] if isinstance(d, list) else d.get("name") or "").lower() for d in (rb.get("drops") or []))
            route_hit = False
            if route:
                route_blob = " ".join([
                    str(route.get("townUk") or ""),
                    str(route.get("townEn") or ""),
                    str(route.get("tpNameEn") or ""),
                    str(route.get("tpNameUk") or ""),
                    str(route.get("summaryUk") or ""),
                ]).lower()
                route_hit = q_low in route_blob
            if not (name_hit or loc_hit or drop_hit or route_hit):
                continue

        # Normalize drops list (may be [name, chance, min, max, icon] or dict)
        norm_drops: List[Dict[str, Any]] = []
        for d in rb.get("drops") or []:
            if isinstance(d, list) and len(d) >= 4:
                d_name = str(d[0] or "")
                pinfo = _best_ref_price(price_map, d_name)
                norm_drops.append({
                    "name": d_name,
                    "chance": round(float(d[1] or 0.0), 4),
                    "min": int(d[2] or 1),
                    "max": int(d[3] or 1),
                    "icon": str(d[4] or "") if len(d) > 4 else "",
                    "refPrice": pinfo["refPrice"],
                })
            elif isinstance(d, dict):
                d_name = str(d.get("name") or "")
                pinfo = _best_ref_price(price_map, d_name)
                norm_drops.append({
                    "name": d_name,
                    "chance": round(float(d.get("chance") or 0.0), 4),
                    "min": int(d.get("min") or d.get("qmin") or 1),
                    "max": int(d.get("max") or d.get("qmax") or 1),
                    "icon": str(d.get("icon") or d.get("i") or ""),
                    "refPrice": pinfo["refPrice"],
                })

        out_bosses.append({
            **rb,
            "drops": norm_drops,
            "tracker": tracker,
            "route": route,
        })

    return {
        "mapWidth": int(raw.get("mapWidth") or 3072),
        "mapHeight": int(raw.get("mapHeight") or 4096),
        "mapImageUrl": str(raw.get("mapImageUrl") or "/maps/map-lu4.webp"),
        "dungeons": dungeons,
        "stats": counts,
        "totalMatched": len(out_bosses),
        "bosses": out_bosses,
    }


def update_raidboss_status(
    db: Session,
    boss_id: int,
    status_val: str,
    killed_at_iso: Optional[str] = None,
    note: str = "",
    actor: str = "user",
) -> Optional[Dict[str, Any]]:
    raw = _load_json_cached("raidbosses.json", {})
    boss_obj = next((b for b in (raw.get("bosses") or []) if int(b.get("id") or 0) == boss_id), None)
    if not boss_obj:
        return None

    now = datetime.now(timezone.utc)
    row = db.get(RaidBossStatus, boss_id)
    if row is None:
        row = RaidBossStatus(boss_id=boss_id, boss_name=str(boss_obj.get("name") or ""))
        db.add(row)

    row.boss_name = str(boss_obj.get("name") or "")
    row.status = status_val
    row.note = str(note or "").strip()[:300]
    row.updated_by = str(actor or "user")[:80]
    row.updated_at = now

    if status_val == "killed":
        killed_dt = now
        if killed_at_iso:
            try:
                parsed = datetime.fromisoformat(killed_at_iso.replace("Z", "+00:00"))
                killed_dt = _ensure_utc(parsed) or now
            except ValueError:
                killed_dt = now
        row.killed_at = killed_dt
        lo_h, hi_h = parse_respawn_window(
            boss_obj.get("respawnHours"),
            boss_obj.get("windowHours"),
            boss_obj.get("windowVariance"),
            str(boss_obj.get("respawn") or ""),
        )
        if lo_h is not None and hi_h is not None:
            row.respawn_start_at = killed_dt + timedelta(hours=lo_h)
            row.respawn_end_at = killed_dt + timedelta(hours=hi_h)
        else:
            row.respawn_start_at = None
            row.respawn_end_at = None
    elif status_val == "alive":
        row.killed_at = None
        row.respawn_start_at = None
        row.respawn_end_at = None
    else:
        row.killed_at = None
        row.respawn_start_at = None
        row.respawn_end_at = None

    db.commit()
    db.refresh(row)

    tracker = _compute_effective_rb_status(row, now)
    payload = {"bossId": boss_id, "bossName": row.boss_name, "tracker": tracker}
    broker.publish("market", "rb.status", payload)
    return {"ok": True, **payload}


# ==================== BOOKS & SKILLS ====================


def query_books(db: Session, q: str = "", class_slug: str = "all") -> Dict[str, Any]:
    raw = _load_json_cached("books.json", {})
    classes: List[Dict[str, Any]] = raw.get("classes") or []
    price_map = _get_live_price_map(db)

    # Precompute lightweight lowercase search corpus from active Tavern lots & items
    tavern_blobs_by_shop: Dict[int, List[str]] = {}
    for shop_id, skills_json in db.execute(
        select(TavernLot.shop_id, TavernLot.skills).where(TavernLot.status == "active")
    ):
        parts: List[str] = []
        if isinstance(skills_json, list):
            for sk in skills_json:
                if isinstance(sk, dict):
                    parts.append(str(sk.get("name") or "").lower())
        tavern_blobs_by_shop[int(shop_id)] = parts

    if tavern_blobs_by_shop:
        for shop_id, item_nm in db.execute(
            select(TavernLotItem.shop_id, TavernLotItem.item_name).where(
                TavernLotItem.shop_id.in_(list(tavern_blobs_by_shop.keys()))
            )
        ):
            tavern_blobs_by_shop[int(shop_id)].append(str(item_nm or "").lower())

    tavern_blobs = ["\n".join(parts) for parts in tavern_blobs_by_shop.values() if parts]

    q_low = q.strip().lower()
    cls_low = class_slug.strip().lower()

    books_out: List[Dict[str, Any]] = []
    if cls_low and cls_low != "all":
        cls_obj = next((c for c in classes if str(c.get("slug") or "").lower() == cls_low), None)
        entries = (cls_obj or {}).get("entries") or []
        grouped: Dict[str, Dict[str, Any]] = {}
        for ent in entries:
            bname = str(ent.get("bookName") or "")
            bkey = bname.lower()
            grp = grouped.setdefault(
                bkey,
                {
                    "name": bname,
                    "icon": str(ent.get("icon") or ""),
                    "minSkillLevel": int(ent.get("skillLevel") or 0),
                    "classes": [{"slug": cls_obj["slug"], "name": cls_obj["name"], "skillLevel": int(ent.get("skillLevel") or 0)}] if cls_obj else [],
                    "drops": [],
                },
            )
            grp["drops"].append({
                "mobId": ent.get("mobId") or 0,
                "mobName": ent.get("mobName") or "",
                "mobLevel": ent.get("mobLevel") or 0,
                "locations": ent.get("locations") or [],
                "chance": ent.get("chance") or "",
                "paChance": ent.get("paChance") or "",
            })
        candidates = list(grouped.values())
        candidates.sort(key=lambda b: (b["minSkillLevel"], b["name"]))
    else:
        candidates = raw.get("books") or []

    for b in candidates:
        bname = str(b.get("name") or "")
        bname_low = bname.lower()
        if q_low:
            name_hit = q_low in bname_low
            mob_hit = any(q_low in str(d.get("mobName") or "").lower() for d in (b.get("drops") or []))
            loc_hit = any(q_low in str(l.get("name") or "").lower() for d in (b.get("drops") or []) for l in (d.get("locations") or []))
            cls_hit = any(q_low in str(c.get("name") or "").lower() for c in (b.get("classes") or []))
            if not (name_hit or mob_hit or loc_hit or cls_hit):
                continue

        # Count Tavern lots mentioning book or skill
        tavern_hits = sum(1 for blob in tavern_blobs if bname_low in blob) if bname_low else 0
        pinfo = _best_ref_price(price_map, f"Spellbook: {bname}")
        if pinfo["refPrice"] == 0:
            pinfo = _best_ref_price(price_map, bname)

        books_out.append({
            **b,
            "tavernMatchesCount": tavern_hits,
            "market": pinfo,
        })

    return {
        "classes": [{"slug": c["slug"], "name": c["name"], "entriesCount": c.get("entriesCount") or 0} for c in classes],
        "totalMatched": len(books_out),
        "books": books_out[:250],
    }


# ==================== ALCHEMY ====================


def query_alchemy(
    db: Session,
    q: str = "",
    grade: str = "all",
    group: str = "all",
    only_recipes: bool = False,
) -> Dict[str, Any]:
    raw = _load_json_cached("alchemy.json", {})
    price_map = _get_live_price_map(db)

    q_low = q.strip().lower()
    grade_up = grade.strip().upper()
    group_low = group.strip().lower()

    def _enrich_tile(tile: Dict[str, Any]) -> Dict[str, Any]:
        name = str(tile.get("name") or "")
        # Normalize Ukrainian "Рецепт: X" to English catalog "Recipe: X" if needed
        pinfo = _best_ref_price(price_map, name)
        if pinfo["refPrice"] == 0 and name.lower().startswith("рецепт:"):
            en_name = "Recipe:" + name[len("рецепт:"):]
            pinfo = _best_ref_price(price_map, en_name)
        return {**tile, "market": pinfo}

    caches = [_enrich_tile(c) for c in (raw.get("caches") or [])]
    reagent_forks = []
    for fork in raw.get("reagentForks") or []:
        reagents = [_enrich_tile(r) for r in (fork.get("reagents") or [])]
        reagent_forks.append({**fork, "reagents": reagents})

    groups_out: List[Dict[str, Any]] = []
    all_group_names: List[str] = []
    matched_items_count = 0

    for g in raw.get("groups") or []:
        gname = str(g.get("name") or "")
        all_group_names.append(gname)
        if group_low and group_low != "all" and group_low != gname.lower():
            continue

        fams_out: List[Dict[str, Any]] = []
        for fam in g.get("families") or []:
            fam_name = str(fam.get("name") or "")
            fam_desc = str(fam.get("description") or "")
            items_out: List[Dict[str, Any]] = []
            for it in fam.get("items") or []:
                if grade_up and grade_up != "ALL" and str(it.get("grade") or "").upper() != grade_up:
                    continue
                if only_recipes and not bool(it.get("isRecipe")):
                    continue
                if q_low:
                    hay = f"{it.get('name', '')} {fam_name} {fam_desc} {it.get('searchText', '')}".lower()
                    if q_low not in hay:
                        continue
                items_out.append(_enrich_tile(it))
            if items_out:
                matched_items_count += len(items_out)
                fams_out.append({
                    "name": fam_name,
                    "description": fam_desc,
                    "items": items_out,
                })
        if fams_out:
            groups_out.append({
                "name": gname,
                "itemsCount": sum(len(f["items"]) for f in fams_out),
                "families": fams_out,
            })

    return {
        "caches": caches,
        "reagentForks": reagent_forks,
        "availableGroups": all_group_names,
        "matchedItemsCount": matched_items_count,
        "groups": groups_out,
    }


# ==================== GUIDES ====================


def query_guides(q: str = "", category: str = "all") -> Dict[str, Any]:
    raw: List[Dict[str, Any]] = _load_json_cached("guides_lu4_uk.json", [])
    q_low = q.strip().lower()
    cat_low = category.strip().lower()
    categories = sorted({str(g.get("category") or "") for g in raw if g.get("category")})

    out: List[Dict[str, Any]] = []
    for g in raw:
        if cat_low and cat_low != "all" and str(g.get("category") or "").lower() != cat_low:
            continue
        if q_low:
            text_parts = [
                str(g.get("title") or ""),
                str(g.get("summary") or ""),
                str(g.get("category") or ""),
                " ".join(g.get("tags") or []),
            ]
            for sec in g.get("sections") or []:
                text_parts.append(str(sec.get("heading") or ""))
                text_parts.extend([str(b) for b in (sec.get("bullets") or [])])
            if q_low not in " ".join(text_parts).lower():
                continue
        out.append(g)

    return {"categories": categories, "totalMatched": len(out), "guides": out}


# ==================== @GiranInfo_bot PARSER & IMPORT ====================


def _parse_spaced_int(num_text: str) -> int:
    digits = re.sub(r"[^\d]", "", str(num_text or ""))
    return int(digits) if digits else 0


def parse_giran_bot_messages(raw_text: str) -> List[Dict[str, Any]]:
    """Parse pasted Ukrainian Telegram @GiranInfo_bot price cards into structured dicts."""
    text = str(raw_text or "").replace("\r\n", "\n")
    lines = [ln.strip() for ln in text.split("\n")]

    records: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    header_re = re.compile(
        r"^(?:🏷️?|💎|📦|📜|⚔️?|🛡️?)?\s*(.+?)\s*:\s*(?:⚫|⚪|🔘|🩶|🟣|🔵|🟡|🟢)?\s*(Grey|Gray|Black|White|Classic)\b(?:\s*\(\s*на\s+([\d.]+)\s*\))?",
        re.I,
    )
    metric_re = re.compile(r"^([\d\s\u00a0.,]+)\s*аден\s*[—\-–]\s*(.+)$", re.I)

    def _flush() -> None:
        nonlocal current
        if current and (
            current.get("medianSell") or current.get("weightedMedianSell") or current.get("bestRealSell")
        ):
            records.append(current)
        current = None

    for ln in lines:
        if not ln:
            continue
        hm = header_re.match(ln)
        if hm:
            _flush()
            item_name = re.sub(r"^[^\w\(\[]+", "", hm.group(1)).strip()
            current = {
                "itemName": item_name,
                "server": hm.group(2).strip(),
                "dateStr": (hm.group(3) or "").strip(),
                "medianSell": 0,
                "weightedMedianSell": 0,
                "bestRealSell": 0,
                "outlierNote": "",
            }
            continue

        if current is None:
            continue

        mm = metric_re.match(ln)
        if mm:
            val = _parse_spaced_int(mm.group(1))
            label = mm.group(2).lower()
            if "найкращий" in label:
                current["bestRealSell"] = val
            elif "урахуванням" in label:
                current["weightedMedianSell"] = val
            elif "медіанна" in label:
                current["medianSell"] = val
            continue

        if "поодинокі" in ln.lower() or "поза смугою" in ln.lower():
            current["outlierNote"] = ln

    _flush()
    return records


def _candidate_catalog_names(raw_name: str) -> List[str]:
    base = _norm_name(raw_name)
    if not base:
        return []
    candidates = [base]
    replacements = [
        ("blessed enchant armor ", "blessed scroll: enchant armor "),
        ("blessed enchant weapon ", "blessed scroll: enchant weapon "),
        ("enchant armor ", "scroll: enchant armor "),
        ("enchant weapon ", "scroll: enchant weapon "),
    ]
    for src, dst in replacements:
        if src in base:
            candidates.append(base.replace(src, dst))
    return candidates


def import_giran_bot_prices(db: Session, raw_text: str) -> Dict[str, Any]:
    """Parse @GiranInfo_bot messages and save reference prices on CatalogItem only (never touches market_lots)."""
    parsed = parse_giran_bot_messages(raw_text)
    if not parsed:
        return {
            "ok": False,
            "parsedCount": 0,
            "matchedCount": 0,
            "updatedItems": [],
            "unmatchedItems": [],
        }

    updated_items: List[Dict[str, Any]] = []
    unmatched_items: List[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for rec in parsed:
        ref_price = int(rec.get("bestRealSell") or rec.get("medianSell") or rec.get("weightedMedianSell") or 0)
        if ref_price <= 0:
            unmatched_items.append(rec["itemName"])
            continue

        cands = _candidate_catalog_names(rec["itemName"])
        item_row: Optional[CatalogItem] = db.scalar(
            select(CatalogItem)
            .where(
                CatalogItem.is_variant_entry.is_(False),
                or_(CatalogItem.name_norm.in_(cands), CatalogItem.base_item_norm.in_(cands)),
            )
            .limit(1)
        )
        if item_row is None and cands:
            item_row = db.scalar(
                select(CatalogItem)
                .where(CatalogItem.is_variant_entry.is_(False), CatalogItem.base_item_norm.like(f"%{cands[0]}%"))
                .order_by(func.length(CatalogItem.base_item_norm).asc())
                .limit(1)
            )
        if item_row is None:
            unmatched_items.append(rec["itemName"])
            continue

        meta = {
            "source": "@GiranInfo_bot",
            "server": rec.get("server") or "Grey",
            "dateStr": rec.get("dateStr") or "",
            "medianSell": int(rec.get("medianSell") or 0),
            "weightedMedianSell": int(rec.get("weightedMedianSell") or 0),
            "bestRealSell": int(rec.get("bestRealSell") or 0),
            "outlierNote": str(rec.get("outlierNote") or ""),
            "importedAt": now_iso,
        }
        item_row.giran_info_price = ref_price
        item_row.giran_info_meta = meta
        updated_items.append({
            "itemId": item_row.item_id,
            "name": item_row.name,
            "botName": rec["itemName"],
            "giranInfoPrice": ref_price,
            "meta": meta,
        })

    if updated_items:
        db.commit()
        broker.publish("market", "catalog.giran_info", {"updatedCount": len(updated_items)})

    return {
        "ok": True,
        "parsedCount": len(parsed),
        "matchedCount": len(updated_items),
        "updatedItems": updated_items,
        "unmatchedItems": unmatched_items,
    }
