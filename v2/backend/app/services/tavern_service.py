"""Multi-user Tavern coordination (distributed claim lock), inventory sync, and research tasks."""

from datetime import datetime, timezone
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.compat  # noqa: F401
from tavern_engine import (  # noqa: E402
    build_catalog_lookup,
    build_market_index,
    compute_research_tasks,
    detect_character_role,
    evaluate_tavern_lot,
    get_live_mc_rate,
    normalize_tavern_skills,
    parse_gender_from_chibi,
    parse_item_variant,
    resolve_tavern_chibi,
    search_tavern_lots,
)

from app.config import settings
from app.db.models import (
    CatalogItem,
    GlobalResearchTask,
    MarketLot,
    NpcShopPrice,
    SyncMetadata,
    TavernLot,
    TavernLotItem,
    User,
)
from app.realtime import broker
from app.schemas import TavernSyncRequest


_CLAIM_LOCK = threading.Lock()
_IN_MEM_CLAIMS: Dict[int, Tuple[str, float]] = {}
_REDIS_CLIENT: Optional[Any] = None


def _get_redis_client() -> Optional[Any]:
    global _REDIS_CLIENT
    if not settings.redis_url:
        return None
    if _REDIS_CLIENT is not None:
        return _REDIS_CLIENT
    try:
        import redis

        _REDIS_CLIENT = redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=1.0)
        return _REDIS_CLIENT
    except Exception:
        return None


def clear_in_memory_claims() -> None:
    """Test helper to reset local claim leases."""
    with _CLAIM_LOCK:
        _IN_MEM_CLAIMS.clear()


def claim_shop_ids(shop_ids: List[int], user_id: str, max_claim: int = 4, ttl_sec: int = 30) -> Dict[str, Any]:
    """Distributed lease (`SET NX EX`) so concurrent browser extensions do not re-scan the same shopId.

    Allows the same `user_id` to re-claim/renew its own lease so a transient failure or manual
    rescan never self-locks for 30 seconds.
    """
    rcli = _get_redis_client()
    claimed: List[int] = []
    skipped: List[int] = []
    now = time.time()

    if rcli is not None:
        try:
            for raw_sid in shop_ids:
                sid = int(raw_sid)
                if len(claimed) >= max_claim:
                    skipped.append(sid)
                    continue
                rkey = f"lu4:tavern:claim:{sid}"
                ok = rcli.set(rkey, user_id, nx=True, ex=ttl_sec)
                if ok:
                    claimed.append(sid)
                elif rcli.get(rkey) == user_id:
                    rcli.set(rkey, user_id, ex=ttl_sec)
                    claimed.append(sid)
                else:
                    skipped.append(sid)
            return {"claimed": claimed, "skipped": skipped, "ttlSec": ttl_sec}
        except Exception:
            pass

    with _CLAIM_LOCK:
        # Prune expired leases
        expired = [sid for sid, (_uid, exp) in _IN_MEM_CLAIMS.items() if exp <= now]
        for sid in expired:
            del _IN_MEM_CLAIMS[sid]

        for raw_sid in shop_ids:
            sid = int(raw_sid)
            if len(claimed) >= max_claim:
                skipped.append(sid)
                continue
            holder = _IN_MEM_CLAIMS.get(sid)
            if holder is None or holder[0] == user_id:
                _IN_MEM_CLAIMS[sid] = (user_id, now + ttl_sec)
                claimed.append(sid)
            else:
                skipped.append(sid)

    return {"claimed": claimed, "skipped": skipped, "ttlSec": ttl_sec}


def release_shop_claims(shop_ids: List[int]) -> None:
    """Release completed/sold shopId leases immediately so other workers are not blocked."""
    clean_ids = [int(x) for x in (shop_ids or []) if int(x or 0) > 0]
    if not clean_ids:
        return
    rcli = _get_redis_client()
    if rcli is not None:
        try:
            rcli.delete(*[f"lu4:tavern:claim:{sid}" for sid in clean_ids])
        except Exception:
            pass
    with _CLAIM_LOCK:
        for sid in clean_ids:
            _IN_MEM_CLAIMS.pop(sid, None)


def _build_legacy_eval_db(db: Session) -> Dict[str, Any]:
    cats = [
        {
            "id": c.external_l2_id,
            "name": c.name,
            "baseItem": c.base_item_norm,
            "variantKey": c.variant_key,
            "cat": c.category,
            "grade": c.grade,
            "npcPrice": int(c.npc_price),
            "npcPriceVerified": bool(c.npc_price_verified),
            "lu4dbPrice": int(c.lu4db_price),
        }
        for c in db.scalars(select(CatalogItem))
    ]
    lots = [
        {
            "id": l.id,
            "item": l.item_name,
            "baseItem": l.base_item_norm,
            "variantKey": l.variant_key,
            "type": "Buy" if l.side == "buy" else "Sell",
            "price": int(l.price),
            "qty": int(l.qty),
            "seller": l.seller,
            "backendPriceFlag": l.backend_price_flag,
        }
        for l in db.scalars(select(MarketLot).where(MarketLot.deleted_at.is_(None)))
    ]
    npc = {
        n.display_name: {
            "item": n.display_name,
            "price": int(n.price),
            "mcPrice": int(n.mc_price),
            "currency": n.currency,
            "untradeable": bool(n.untradeable),
        }
        for n in db.scalars(select(NpcShopPrice))
    }
    return {"catalogItems": cats, "marketData": lots, "npcShopPrices": npc, "tavernLots": []}


def serialize_tavern_lot_summary(
    lot: TavernLot,
    items_count: int = 0,
    matched_items: Optional[List[Dict[str, Any]]] = None,
    matched_skills: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    skills_list = lot.skills if isinstance(lot.skills, list) else []
    chibi_val = getattr(lot, "chibi", "") or ""
    gender_val = getattr(lot, "gender", "") or ""
    avatar_url = resolve_tavern_chibi(
        chibi=chibi_val,
        race=lot.race or "",
        main_class=lot.main_class or "",
        title=lot.title or "",
        gender=gender_val,
    )
    out: Dict[str, Any] = {
        "shopId": int(lot.shop_id),
        "server": lot.server_name,
        "race": lot.race,
        "gender": gender_val,
        "chibi": chibi_val,
        "avatarUrl": avatar_url,
        "title": lot.title,
        "mainClass": lot.main_class,
        "role": lot.role,
        "lvl": int(lot.lvl),
        "subclasses": lot.subclasses or [],
        "mcPrice": float(lot.mc_price),
        "purchaseUrl": lot.purchase_url,
        "status": lot.status,
        "evaluation": lot.evaluation,
        "itemsCount": items_count,
        "skillsCount": len(skills_list),
    }
    if matched_items is not None:
        out["matchedItems"] = matched_items
    if matched_skills is not None:
        out["matchedSkills"] = matched_skills
    return out


def sync_tavern_lots(db: Session, _user: User, req: TavernSyncRequest) -> Dict[str, Any]:
    now_dt = datetime.now(timezone.utc)
    eval_db = _build_legacy_eval_db(db)
    cat_lookup = build_catalog_lookup(eval_db["catalogItems"])
    mkt_index = build_market_index(eval_db["marketData"])
    mc_rate = get_live_mc_rate(eval_db["marketData"])

    added = 0
    updated = 0
    changed_summaries: List[Dict[str, Any]] = []

    for lot_in in req.lots:
        sid = int(lot_in.shopId)
        # SECURITY: Always construct purchaseUrl strictly on the server!
        canonical_url = f"https://lu4.org/panel/market/purchase-character/{sid}"

        lot = db.scalar(select(TavernLot).where(TavernLot.shop_id == sid))
        if lot is None:
            lot = TavernLot(
                shop_id=sid,
                first_seen_at=now_dt,
                purchase_url=canonical_url,
            )
            db.add(lot)
            added += 1
        else:
            updated += 1

        lot.server_name = lot_in.server
        lot.race = lot_in.race
        chibi_raw = str(getattr(lot_in, "chibi", "") or "").strip()[:64]
        gender_raw = str(getattr(lot_in, "gender", "") or "").strip().lower()
        if gender_raw not in ("male", "female") and chibi_raw:
            gender_raw, parsed_chibi = parse_gender_from_chibi(chibi_raw)
            if not chibi_raw and parsed_chibi:
                chibi_raw = parsed_chibi
        if gender_raw in ("male", "female"):
            lot.gender = gender_raw
        elif not getattr(lot, "gender", ""):
            lot.gender = ""
        if chibi_raw:
            lot.chibi = chibi_raw
        lot.title = lot_in.title
        lot.main_class = lot_in.mainClass
        lot.role = detect_character_role(lot_in.title)
        lot.lvl = lot_in.lvl
        lot.subclasses = lot_in.subclasses
        incoming_skills = normalize_tavern_skills([s.model_dump() for s in (lot_in.skills or [])])
        if incoming_skills or not (isinstance(lot.skills, list) and lot.skills):
            lot.skills = incoming_skills
        lot.mc_price = lot_in.mcPrice
        lot.purchase_url = canonical_url
        lot.status = lot_in.status
        lot.last_seen_at = now_dt
        if lot_in.status == "sold" and lot.sold_at is None:
            lot.sold_at = now_dt

        inv_dicts: List[Dict[str, Any]] = []
        if lot_in.inventoryItems:
            db.query(TavernLotItem).filter(TavernLotItem.shop_id == sid).delete()
            for it in lot_in.inventoryItems:
                v_inf = parse_item_variant(
                    it.name,
                    enchant=it.enchant,
                    sa=it.sa,
                    augment=it.augment,
                    rarity=it.rarity,
                )
                row_item = TavernLotItem(
                    shop_id=sid,
                    item_name=it.name,
                    base_item_norm=str(v_inf["baseItem"] or it.name).strip().lower(),
                    variant_key=str(v_inf["variantKey"] or "base"),
                    enchant=int(v_inf["enchant"]),
                    sa=str(v_inf["sa"]),
                    augment=str(v_inf["augment"]),
                    rarity=str(v_inf["rarity"]),
                    grade=it.grade,
                    tab=it.tab,
                    qty=it.qty,
                    is_personal=bool(it.isPersonal),
                    icon_file=it.iconFile,
                )
                db.add(row_item)
                inv_dicts.append(
                    {
                        "name": it.name,
                        "qty": it.qty,
                        "grade": it.grade,
                        "tab": it.tab,
                        "enchant": int(v_inf["enchant"]),
                        "sa": str(v_inf["sa"]),
                        "augment": str(v_inf["augment"]),
                        "rarity": str(v_inf["rarity"]),
                        "isPersonal": bool(it.isPersonal),
                    }
                )
        else:
            existing_items = list(db.scalars(select(TavernLotItem).where(TavernLotItem.shop_id == sid)))
            for ex in existing_items:
                inv_dicts.append(
                    {
                        "name": ex.item_name,
                        "qty": int(ex.qty),
                        "grade": ex.grade,
                        "tab": ex.tab,
                        "enchant": int(ex.enchant),
                        "sa": ex.sa,
                        "augment": ex.augment,
                        "rarity": ex.rarity,
                        "isPersonal": bool(ex.is_personal),
                    }
                )

        lot_dict = {
            "shopId": sid,
            "title": lot.title,
            "lvl": lot.lvl,
            "mcPrice": float(lot.mc_price),
            "status": lot.status,
            "inventoryItems": inv_dicts,
            "skills": lot.skills if isinstance(lot.skills, list) else [],
        }
        ev = evaluate_tavern_lot(
            lot_dict,
            eval_db,
            _catalog_map=cat_lookup,
            _market_index=mkt_index,
            _mc_rate=mc_rate,
        )
        if isinstance(ev, dict):
            ev.pop("items", None)
            ev["itemsCount"] = len(inv_dicts)
        lot.evaluation = ev
        changed_summaries.append(serialize_tavern_lot_summary(lot, items_count=len(inv_dicts)))

    db.flush()

    # Backfill gender/chibi for already-stored lots visible on the Tavern list page
    for vm in (req.visible_meta or []):
        if not isinstance(vm, dict):
            continue
        try:
            vsid = int(vm.get("shopId") or 0)
        except (TypeError, ValueError):
            vsid = 0
        if vsid <= 0:
            continue
        existing_lot = db.scalar(select(TavernLot).where(TavernLot.shop_id == vsid))
        if existing_lot is None:
            continue
        v_chibi = str(vm.get("chibi") or "").strip()[:64]
        v_gender = str(vm.get("gender") or "").strip().lower()
        if v_gender not in ("male", "female") and v_chibi:
            v_gender, parsed_vc = parse_gender_from_chibi(v_chibi)
            if not v_chibi and parsed_vc:
                v_chibi = parsed_vc
        if v_gender in ("male", "female") and not existing_lot.gender:
            existing_lot.gender = v_gender
        if v_chibi and not existing_lot.chibi:
            existing_lot.chibi = v_chibi

    # Mark explicit 404 / sold IDs AND disappeared IDs within unfiltered page window as sold
    sold_count = 0
    changed_sids = {int(c["shopId"]) for c in changed_summaries if isinstance(c, dict) and c.get("shopId")}
    explicit_sold = {int(x) for x in (getattr(req, "sold_ids", None) or []) if int(x or 0) > 0}
    if explicit_sold:
        for s_lot in db.scalars(select(TavernLot).where(TavernLot.shop_id.in_(list(explicit_sold)))):
            if s_lot.status != "sold":
                s_lot.status = "sold"
                if s_lot.sold_at is None:
                    s_lot.sold_at = now_dt
                sold_count += 1
                if int(s_lot.shop_id) not in changed_sids:
                    cnt = int(db.scalar(select(func.count()).select_from(TavernLotItem).where(TavernLotItem.shop_id == s_lot.shop_id)) or 0)
                    changed_summaries.append(serialize_tavern_lot_summary(s_lot, items_count=cnt))
                    changed_sids.add(int(s_lot.shop_id))

    vis_list = sorted({int(x) for x in (req.visible_ids or []) if int(x or 0) > 0})
    if len(vis_list) >= 5:
        vis_set = set(vis_list)
        min_vis = vis_list[0]
        max_vis = vis_list[-1]
        # Refresh last_seen_at for visible active lots
        for v_lot in db.scalars(select(TavernLot).where(TavernLot.shop_id.in_(list(vis_set)))):
            v_lot.last_seen_at = now_dt
            if v_lot.status != "active":
                v_lot.status = "active"
                v_lot.sold_at = None
        if req.is_default_page1 or getattr(req, "is_unfiltered_list", False):
            cand_stmt = select(TavernLot).where(TavernLot.status == "active", TavernLot.shop_id > min_vis)
            if not req.is_default_page1:
                cand_stmt = cand_stmt.where(TavernLot.shop_id < max_vis)
            for gone_lot in db.scalars(cand_stmt):
                if int(gone_lot.shop_id) not in vis_set:
                    gone_lot.status = "sold"
                    if gone_lot.sold_at is None:
                        gone_lot.sold_at = now_dt
                    sold_count += 1
                    if int(gone_lot.shop_id) not in changed_sids:
                        cnt = int(db.scalar(select(func.count()).select_from(TavernLotItem).where(TavernLotItem.shop_id == gone_lot.shop_id)) or 0)
                        changed_summaries.append(serialize_tavern_lot_summary(gone_lot, items_count=cnt))
                        changed_sids.add(int(gone_lot.shop_id))

    # Recompute global research tasks across active Tavern lots
    active_lots_raw: List[Dict[str, Any]] = []
    for tl in db.scalars(select(TavernLot).where(TavernLot.status == "active")):
        tl_items = [
            {
                "name": x.item_name,
                "qty": int(x.qty),
                "grade": x.grade,
                "tab": x.tab,
                "enchant": int(x.enchant),
                "sa": x.sa,
                "augment": x.augment,
                "rarity": x.rarity,
                "isPersonal": bool(x.is_personal),
            }
            for x in db.scalars(
                select(TavernLotItem).where(
                    TavernLotItem.shop_id == tl.shop_id,
                    TavernLotItem.is_personal.is_(False),
                    TavernLotItem.enchant == 0,
                    TavernLotItem.sa == "",
                    TavernLotItem.augment == "",
                )
            )
        ]
        active_lots_raw.append(
            {
                "shopId": int(tl.shop_id),
                "title": tl.title,
                "lvl": int(tl.lvl),
                "mcPrice": float(tl.mc_price),
                "status": "active",
                "inventoryItems": tl_items,
            }
        )

    eval_db["tavernLots"] = active_lots_raw
    tasks = compute_research_tasks(eval_db)
    db.query(GlobalResearchTask).delete()
    for t in tasks:
        nm = str(t.get("item") or "").strip()
        if not nm:
            continue
        db.add(
            GlobalResearchTask(
                base_item_norm=nm.lower(),
                item_name=nm,
                grade=str(t.get("grade") or "NG"),
                category=str(t.get("cat") or "Supplies"),
                tab=str(t.get("tab") or "other"),
                priority_tier=int(t.get("priorityTier") or 2),
                consistent_count=int(t.get("consistentCount") or 0),
                needed_scans=int(t.get("neededScans") or 3),
                est_unit_price=int(t.get("estUnitPrice") or 0),
                tavern_count=int(t.get("tavernCount") or 0),
                sample_shop_ids=list(t.get("shopIds") or []),
                updated_at=now_dt,
            )
        )

    db.commit()
    release_shop_claims([int(l.shopId) for l in req.lots] + [int(x) for x in explicit_sold])

    seq = broker.current_seq
    if changed_summaries:
        pub = broker.publish("tavern:live", "tavern.sync", {"lots": changed_summaries, "tasksCount": len(tasks)})
        seq = pub["seq"]

    return {"ok": True, "added": added, "updated": updated, "sold": sold_count, "tasks": len(tasks), "seq": seq}


def _split_csv_filter(raw_val: str) -> List[str]:
    return [x.strip() for x in raw_val.replace(";", ",").replace("|", ",").split(",") if x.strip()]


def re_evaluate_all_tavern_lots(db: Session) -> Dict[str, int]:
    """Recompute `lot.evaluation` across all stored Tavern lots using current engine rules."""
    eval_db = _build_legacy_eval_db(db)
    cat_lookup = build_catalog_lookup(eval_db["catalogItems"])
    mkt_index = build_market_index(eval_db["marketData"])
    mc_rate = get_live_mc_rate(eval_db["marketData"])
    conf_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    lots = list(db.scalars(select(TavernLot)))
    inv_by_sid: Dict[int, List[Dict[str, Any]]] = {}
    for item_row in db.scalars(select(TavernLotItem)):
        inv_by_sid.setdefault(int(item_row.shop_id), []).append({
            "name": item_row.item_name,
            "qty": int(item_row.qty),
            "grade": item_row.grade,
            "tab": item_row.tab,
            "enchant": int(item_row.enchant),
            "sa": item_row.sa,
            "augment": item_row.augment,
            "rarity": item_row.rarity,
            "isPersonal": bool(item_row.is_personal),
        })

    active_cnt = 0
    jackpot_cnt = 0
    rare_cnt = 0
    will_cnt = 0
    for lot in lots:
        sid = int(lot.shop_id)
        inv_dicts = inv_by_sid.get(sid) or []
        lot_dict = {
            "shopId": sid,
            "title": lot.title,
            "lvl": lot.lvl,
            "mcPrice": float(lot.mc_price),
            "status": lot.status,
            "inventoryItems": inv_dicts,
            "skills": lot.skills if isinstance(lot.skills, list) else [],
        }
        ev = evaluate_tavern_lot(
            lot_dict,
            eval_db,
            _catalog_map=cat_lookup,
            _market_index=mkt_index,
            _conf_cache=conf_cache,
            _mc_rate=mc_rate,
        )
        if isinstance(ev, dict):
            ev.pop("items", None)
            ev["itemsCount"] = len(inv_dicts)
        lot.evaluation = ev
        if str(lot.status or "active") != "sold":
            active_cnt += 1
            if isinstance(ev, dict):
                if ev.get("verdictCode") == "jackpot":
                    jackpot_cnt += 1
                if ev.get("hasRareGear"):
                    rare_cnt += 1
                if ev.get("hasWillSkillOrBook"):
                    will_cnt += 1

    db.commit()
    return {
        "total": len(lots),
        "active": active_cnt,
        "jackpots": jackpot_cnt,
        "rares": rare_cnt,
        "wills": will_cnt,
    }


def query_tavern_lots(
    db: Session,
    status: str = "all",
    q: str = "",
    scope: str = "all",
    has_skills: bool = False,
    races: str = "",
    classes: str = "",
    genders: str = "",
    has_subclass: bool = False,
    has_enchanted: bool = False,
    has_rare: bool = False,
    only_deals: bool = False,
    min_lvl: int = 0,
    max_lvl: int = 0,
    max_mc: float = 0.0,
    sort_by: str = "",
    equip_tabs: str = "",
    equip_grades: str = "",
    min_enchant: int = 0,
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    stmt = select(TavernLot)
    if status in ("active", "sold"):
        stmt = stmt.where(TavernLot.status == status)

    q_clean = str(q or "").strip()
    race_list = _split_csv_filter(races)
    class_list = _split_csv_filter(classes)
    gender_list = _split_csv_filter(genders)
    equip_tab_list = _split_csv_filter(equip_tabs)
    equip_grade_list = _split_csv_filter(equip_grades)
    min_enchant_v = max(0, int(min_enchant or 0))
    has_equip_filter = bool(equip_tab_list or equip_grade_list or min_enchant_v > 0)
    sort_clean = str(sort_by or "").strip().lower()
    has_any_filter = bool(
        q_clean
        or has_skills
        or race_list
        or class_list
        or gender_list
        or has_subclass
        or has_enchanted
        or has_rare
        or only_deals
        or has_equip_filter
        or min_lvl > 0
        or max_lvl > 0
        or max_mc > 0
        or sort_clean
    )

    all_lots_meta = list(db.execute(select(TavernLot.skills, TavernLot.gender, TavernLot.race, TavernLot.main_class, TavernLot.subclasses)).all())
    with_skills_cnt = sum(1 for row in all_lots_meta if isinstance(row[0], list) and len(row[0]) > 0)
    with_gender_cnt = sum(1 for row in all_lots_meta if row[1] in ("male", "female"))
    class_set: set = set()
    for row in all_lots_meta:
        if row[3]:
            class_set.add(str(row[3]).strip())
        if isinstance(row[4], list):
            for s in row[4]:
                cn = str(s.get("cls") if isinstance(s, dict) else s or "").strip()
                if cn:
                    class_set.add(cn)

    if not has_any_filter:
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = list(
            db.scalars(
                stmt.order_by(TavernLot.last_seen_at.desc(), TavernLot.shop_id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        items: List[Dict[str, Any]] = []
        for r in rows:
            cnt = int((r.evaluation or {}).get("itemsCount") or 0) if isinstance(r.evaluation, dict) else 0
            items.append(serialize_tavern_lot_summary(r, items_count=cnt))
        return {
            "total": total,
            "withSkillsCount": with_skills_cnt,
            "withGenderCount": with_gender_cnt,
            "availableClasses": sorted(class_set),
            "page": page,
            "pageSize": page_size,
            "items": items,
        }

    candidate_lots = list(
        db.scalars(stmt.order_by(TavernLot.last_seen_at.desc(), TavernLot.shop_id.desc()))
    )
    if not candidate_lots:
        return {
            "total": 0,
            "withSkillsCount": with_skills_cnt,
            "withGenderCount": with_gender_cnt,
            "availableClasses": sorted(class_set),
            "page": page,
            "pageSize": page_size,
            "items": [],
        }

    lot_by_sid: Dict[int, TavernLot] = {int(r.shop_id): r for r in candidate_lots}
    inv_by_sid: Dict[int, List[Dict[str, Any]]] = {}
    if (q_clean and scope in ("all", "inventory")) or has_enchanted or has_rare or has_equip_filter:
        sids = list(lot_by_sid.keys())
        for item_row in db.scalars(select(TavernLotItem).where(TavernLotItem.shop_id.in_(sids))):
            inv_by_sid.setdefault(int(item_row.shop_id), []).append({
                "name": item_row.item_name,
                "qty": int(item_row.qty),
                "grade": item_row.grade,
                "tab": item_row.tab,
                "enchant": int(item_row.enchant),
                "sa": item_row.sa,
                "augment": item_row.augment,
                "rarity": item_row.rarity,
                "isPersonal": bool(item_row.is_personal),
            })

    search_dicts: List[Dict[str, Any]] = []
    for r in candidate_lots:
        sid = int(r.shop_id)
        cnt = int((r.evaluation or {}).get("itemsCount") or 0) if isinstance(r.evaluation, dict) else 0
        search_dicts.append({
            "shopId": sid,
            "title": r.title,
            "race": r.race,
            "gender": r.gender or "",
            "chibi": r.chibi or "",
            "mainClass": r.main_class,
            "role": r.role,
            "lvl": int(r.lvl),
            "mcPrice": float(r.mc_price),
            "subclasses": r.subclasses or [],
            "evaluation": r.evaluation,
            "status": r.status,
            "inventoryItems": inv_by_sid.get(sid) or ([] if cnt == 0 else []),
            "skills": r.skills if isinstance(r.skills, list) else [],
        })

    hits = search_tavern_lots(
        search_dicts,
        query=q_clean,
        scope=scope,
        status=status,
        has_skills=has_skills,
        races=race_list,
        classes=class_list,
        genders=gender_list,
        has_subclass=has_subclass,
        has_enchanted=has_enchanted,
        has_rare=has_rare,
        only_deals=only_deals,
        min_lvl=min_lvl,
        max_lvl=max_lvl,
        max_mc=max_mc,
        sort_by=sort_clean,
        equip_tabs=equip_tab_list,
        equip_grades=equip_grade_list,
        min_enchant=min_enchant_v,
    )
    total = len(hits)
    start = (page - 1) * page_size
    page_hits = hits[start:start + page_size]
    out_items: List[Dict[str, Any]] = []
    for h in page_hits:
        sid = int(h["lot"]["shopId"])
        lot_row = lot_by_sid[sid]
        cnt = int((lot_row.evaluation or {}).get("itemsCount") or len(inv_by_sid.get(sid) or [])) if isinstance(lot_row.evaluation, dict) else len(inv_by_sid.get(sid) or [])
        out_items.append(
            serialize_tavern_lot_summary(
                lot_row,
                items_count=cnt,
                matched_items=h.get("matchedItems") or [],
                matched_skills=h.get("matchedSkills") or [],
            )
        )
    return {
        "total": total,
        "withSkillsCount": with_skills_cnt,
        "withGenderCount": with_gender_cnt,
        "availableClasses": sorted(class_set),
        "page": page,
        "pageSize": page_size,
        "items": out_items,
    }


def get_tavern_lot_detail(db: Session, shop_id: int) -> Optional[Dict[str, Any]]:
    lot = db.scalar(select(TavernLot).where(TavernLot.shop_id == shop_id))
    if lot is None:
        return None
    inv = [
        {
            "name": x.item_name,
            "qty": int(x.qty),
            "grade": x.grade,
            "tab": x.tab,
            "enchant": int(x.enchant),
            "sa": x.sa,
            "augment": x.augment,
            "rarity": x.rarity,
            "isPersonal": bool(x.is_personal),
            "iconFile": x.icon_file,
        }
        for x in db.scalars(select(TavernLotItem).where(TavernLotItem.shop_id == shop_id))
    ]
    out = serialize_tavern_lot_summary(lot, items_count=len(inv))
    out["inventoryItems"] = inv
    out["skills"] = normalize_tavern_skills(lot.skills if isinstance(lot.skills, list) else [])
    return out


def mark_tavern_lot_sold(db: Session, shop_id: int, reason: str = "404") -> Optional[Dict[str, Any]]:
    """Mark a Tavern character lot as sold/unavailable (e.g. HTTP 404 on lu4.org)."""
    lot = db.scalar(select(TavernLot).where(TavernLot.shop_id == shop_id))
    if lot is None:
        return None
    now_dt = datetime.now(timezone.utc)
    lot.status = "sold"
    if lot.sold_at is None:
        lot.sold_at = now_dt
    if reason and not lot.note:
        lot.note = f"Позначено як продане ({reason})"
    db.commit()
    release_shop_claims([shop_id])
    cnt = int(db.scalar(select(func.count()).select_from(TavernLotItem).where(TavernLotItem.shop_id == shop_id)) or 0)
    summary = serialize_tavern_lot_summary(lot, items_count=cnt)
    pub = broker.publish("tavern:live", "tavern.sync", {"lots": [summary], "soldId": shop_id})
    return {"ok": True, "shopId": int(shop_id), "status": lot.status, "seq": pub["seq"]}


_WIDGET_CONFIG_META_KEY = "site_widget_config"
_DEFAULT_WIDGET_CONFIG: Dict[str, Any] = {
    "tavernWidgetEnabled": True,
    "enabledModules": {
        "tavern": True,
        "maps_spoil": True,
        "market_signals": True,
        "raidbosses": True,
        "guides_extra": False,
    },
}


def get_tavern_known_ids(db: Session) -> Dict[str, Any]:
    """Return known shop IDs, missing-skills IDs, cached evaluations, and task counts for the Chrome widget."""
    rows = list(db.scalars(select(TavernLot)))
    known_ids: List[int] = []
    missing_skills_ids: List[int] = []
    evaluations: Dict[str, Any] = {}
    for row in rows:
        sid = int(row.shop_id)
        known_ids.append(sid)
        if not (isinstance(row.skills, list) and len(row.skills) > 0):
            missing_skills_ids.append(sid)
        if isinstance(row.evaluation, dict):
            evaluations[str(sid)] = row.evaluation
    tasks_cnt = int(db.scalar(select(func.count()).select_from(GlobalResearchTask)) or 0)
    return {
        "ok": True,
        "knownIds": known_ids,
        "missingSkillsIds": missing_skills_ids,
        "evaluations": evaluations,
        "tasksCount": tasks_cnt,
        "totalTracked": len(known_ids),
        "tavernSoundEnabled": True,
    }


def get_widget_config(db: Session) -> Dict[str, Any]:
    """Return persisted Chrome widget toggle & default module flags (ON by default; can be turned OFF in Settings)."""
    row = db.scalar(select(SyncMetadata).where(SyncMetadata.key == _WIDGET_CONFIG_META_KEY))
    val = row.value if (row and isinstance(row.value, dict)) else {}
    raw_mods = val.get("enabledModules") if isinstance(val.get("enabledModules"), dict) else {}
    mods = {k: bool(raw_mods.get(k, v)) for k, v in _DEFAULT_WIDGET_CONFIG["enabledModules"].items()}
    return {
        "ok": True,
        "tavernWidgetEnabled": bool(val.get("tavernWidgetEnabled", True)),
        "enabledModules": mods,
    }


def update_widget_config(
    db: Session,
    tavern_widget_enabled: Optional[bool] = None,
    enabled_modules: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    """Persist opt-in Chrome widget toggle and module defaults."""
    current = get_widget_config(db)
    next_tav = current["tavernWidgetEnabled"] if tavern_widget_enabled is None else bool(tavern_widget_enabled)
    next_mods = dict(current["enabledModules"])
    if isinstance(enabled_modules, dict):
        for k in next_mods:
            if k in enabled_modules:
                next_mods[k] = bool(enabled_modules[k])
    payload = {
        "tavernWidgetEnabled": next_tav,
        "enabledModules": next_mods,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }
    row = db.scalar(select(SyncMetadata).where(SyncMetadata.key == _WIDGET_CONFIG_META_KEY))
    if row is None:
        row = SyncMetadata(key=_WIDGET_CONFIG_META_KEY, value=payload)
        db.add(row)
    else:
        row.value = payload
    db.commit()
    broker.publish("tavern:live", "widget.config", {"tavernWidgetEnabled": next_tav, "enabledModules": next_mods})
    return {
        "ok": True,
        "tavernWidgetEnabled": next_tav,
        "enabledModules": next_mods,
    }
