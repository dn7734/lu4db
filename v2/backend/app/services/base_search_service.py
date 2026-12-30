"""Unified LU4 Black Base Search: items, resources, craft costs, Rare/Masterwork estimates, mobs, and spoil."""

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    CatalogCraftIngredient,
    CatalogItem,
    MarketLot,
    Mob,
    MobDrop,
    TradeSignal,
)
from app.services.knowledge_service import _enrich_loot_rows, _load_json_cached


_GRADE_RANK: Dict[str, int] = {"S": 6, "A": 5, "B": 4, "C": 3, "D": 2, "NG": 1}
_COMBAT_GRADES: Set[str] = {"D", "C", "B", "A", "S"}
_EQUIP_CATS: Set[str] = {"Weapon", "Armor", "Accessory"}
_RARE_QUERY_MARKERS: Tuple[str, ...] = ("rare", "рар", "рідк", "masterwork", "foundation", "мв")
_CHANCE_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _parse_chance_pct(raw: str) -> float:
    m = _CHANCE_RE.search(str(raw or ""))
    if not m:
        return 100.0
    try:
        val = float(m.group(1).replace(",", "."))
        return max(1.0, min(100.0, val))
    except ValueError:
        return 100.0


def _round_nice_adena(value: float) -> int:
    v = max(0, int(round(value)))
    if v >= 1_000_000:
        return int(round(v / 10_000.0) * 10_000)
    if v >= 100_000:
        return int(round(v / 1_000.0) * 1_000)
    if v >= 10_000:
        return int(round(v / 100.0) * 100)
    return v


def _build_price_maps(
    db: Session,
) -> Tuple[Dict[str, Dict[str, int]], Dict[str, Dict[str, int]], Dict[str, int]]:
    """
    Build:
      - base_prices: norm -> {minSell, maxBuy, giranInfoPrice}
      - rare_prices: norm -> {minSell, maxBuy}
      - fallback_prices: norm -> best catalog fallback (lu4db_price or npc_price)
    """
    base_prices: Dict[str, Dict[str, int]] = {}
    rare_prices: Dict[str, Dict[str, int]] = {}

    for base_norm, side, price, rarity, vkey in db.execute(
        select(
            MarketLot.base_item_norm,
            MarketLot.side,
            MarketLot.price,
            MarketLot.rarity,
            MarketLot.variant_key,
        ).where(
            MarketLot.deleted_at.is_(None),
            MarketLot.backend_price_flag == "ok",
        )
    ):
        bn = _norm(base_norm)
        p = int(price or 0)
        if not bn or p <= 0:
            continue
        is_rare = (
            str(rarity or "").strip().lower() in ("rare", "epic")
            or "rare" in str(vkey or "").lower()
        )
        if is_rare:
            rec_r = rare_prices.setdefault(bn, {"minSell": 0, "maxBuy": 0})
            if side == "sell" and (rec_r["minSell"] == 0 or p < rec_r["minSell"]):
                rec_r["minSell"] = p
            elif side == "buy" and p > rec_r["maxBuy"]:
                rec_r["maxBuy"] = p
        elif str(vkey or "base").lower() == "base":
            rec_b = base_prices.setdefault(bn, {"minSell": 0, "maxBuy": 0, "giranInfoPrice": 0})
            if side == "sell" and (rec_b["minSell"] == 0 or p < rec_b["minSell"]):
                rec_b["minSell"] = p
            elif side == "buy" and p > rec_b["maxBuy"]:
                rec_b["maxBuy"] = p

    fallback_prices: Dict[str, int] = {}
    for base_norm, g_price, l_price, n_price, vkey in db.execute(
        select(
            CatalogItem.base_item_norm,
            CatalogItem.giran_info_price,
            CatalogItem.lu4db_price,
            CatalogItem.npc_price,
            CatalogItem.variant_key,
        )
    ):
        bn = _norm(base_norm)
        if not bn:
            continue
        gp = int(g_price or 0)
        if gp > 0 and str(vkey or "base").lower() == "base":
            rec_b = base_prices.setdefault(bn, {"minSell": 0, "maxBuy": 0, "giranInfoPrice": 0})
            if rec_b["giranInfoPrice"] == 0:
                rec_b["giranInfoPrice"] = gp
        fb = int(l_price or 0) or int(n_price or 0)
        if fb > 0 and (bn not in fallback_prices or int(l_price or 0) > 0):
            fallback_prices[bn] = fb

    return base_prices, rare_prices, fallback_prices


def compute_craft_summary(
    ingredients: List[Dict[str, Any]],
    price_map: Dict[str, Dict[str, int]],
    fallback_prices: Dict[str, int],
    craft_chance: str = "",
    craft_output_qty: int = 1,
) -> Optional[Dict[str, Any]]:
    """Compute per-ingredient live/fallback craft cost and chance-adjusted expected craft cost."""
    if not ingredients:
        return None
    out_ings: List[Dict[str, Any]] = []
    raw_cost = 0
    priced_cnt = 0
    for ing in ingredients:
        nm = str(ing.get("name") or "").strip()
        nm_norm = _norm(ing.get("nameNorm") or nm)
        qty = max(1, int(ing.get("qty") or 1))
        bp = price_map.get(nm_norm) or {}
        unit_p = 0
        src = ""
        if bp.get("minSell", 0) > 0:
            unit_p = int(bp["minSell"])
            src = "ринок"
        elif bp.get("maxBuy", 0) > 0:
            unit_p = int(bp["maxBuy"])
            src = "скупка"
        elif bp.get("giranInfoPrice", 0) > 0:
            unit_p = int(bp["giranInfoPrice"])
            src = "бот"
        elif fallback_prices.get(nm_norm, 0) > 0:
            unit_p = int(fallback_prices[nm_norm])
            src = "база"
        subtotal = unit_p * qty
        if unit_p > 0:
            priced_cnt += 1
            raw_cost += subtotal
        out_ings.append(
            {
                "name": nm,
                "nameNorm": nm_norm,
                "qty": qty,
                "unitPrice": unit_p,
                "subtotal": subtotal,
                "priceSource": src,
            }
        )

    chance_pct = _parse_chance_pct(craft_chance)
    expected_cost = _round_nice_adena(raw_cost / (chance_pct / 100.0)) if raw_cost > 0 else 0
    return {
        "ingredients": out_ings,
        "craftCostAdena": raw_cost,
        "expectedCraftCostAdena": expected_cost,
        "pricedIngredients": priced_cnt,
        "totalIngredients": len(out_ings),
        "craftChance": str(craft_chance or "100%"),
        "craftChancePct": chance_pct,
        "craftOutputQty": max(1, int(craft_output_qty or 1)),
    }


def _rare_multiplier(category: str, grade: str, has_set_rare: bool) -> float:
    cat = str(category or "").strip()
    gr = str(grade or "").strip().upper()
    if cat == "Weapon":
        if gr in ("A", "S"):
            return 3.8
        if gr == "B":
            return 3.2
        return 2.8
    if cat == "Armor":
        if has_set_rare:
            if gr == "S":
                return 4.5
            if gr == "A":
                return 3.8
            return 3.0
        if gr in ("A", "S"):
            return 3.0
        if gr == "B":
            return 2.4
        return 2.2
    if cat == "Accessory":
        if gr in ("A", "S"):
            return 3.2
        return 2.6
    return 2.5


def estimate_rare_info(
    ci: CatalogItem,
    base_price: int,
    craft_cost: int,
    rare_live_sell: int,
    rare_live_buy: int,
) -> Dict[str, Any]:
    """Compute Rare/Masterwork metadata, bonus text, live price, and LU4 approximate Rare price."""
    set_meta = ci.armor_set_meta if isinstance(ci.armor_set_meta, dict) else {}
    has_set_rare = bool(set_meta.get("hasRare"))
    is_explicit_rare = str(ci.rarity or "").strip().lower() in ("rare", "epic")
    grade_up = str(ci.grade or "").strip().upper()
    is_craftable_gear = (
        ci.category in _EQUIP_CATS
        and grade_up in _COMBAT_GRADES
        and (craft_cost > 0 or grade_up in ("C", "B", "A", "S"))
    )
    has_rare_option = bool(is_explicit_rare or has_set_rare or is_craftable_gear or rare_live_sell > 0 or rare_live_buy > 0)

    rare_name = str(set_meta.get("rareItemName") or "").strip()
    if not rare_name and has_rare_option:
        rare_name = ci.name if "[rare]" in ci.name.lower() else f"{ci.name} [Rare]"
    rare_bonus = str(set_meta.get("rareBonus") or ci.rare_effect or "").strip()

    rare_approx = 0
    rare_source = ""
    if rare_live_sell > 0 or rare_live_buy > 0:
        rare_approx = int(rare_live_sell or rare_live_buy)
        rare_source = "💎 Жива ціна Rare"
    elif has_rare_option:
        if base_price > 0:
            ref_base = int(base_price)
            src_lbl = "ринку"
        elif craft_cost > 0:
            ref_base = int(craft_cost)
            src_lbl = "крафту"
        elif int(ci.lu4db_price or 0) > 0:
            ref_base = int(ci.lu4db_price)
            src_lbl = "lu4db"
        elif int(ci.npc_price or 0) > 0:
            ref_base = int(ci.npc_price)
            src_lbl = "бази"
        else:
            ref_base = 0
            src_lbl = ""
        if ref_base > 0:
            mult = _rare_multiplier(ci.category, grade_up, has_set_rare)
            rare_approx = _round_nice_adena(ref_base * mult)
            rare_source = f"~орієнтир Rare (×{mult:.1f} від {src_lbl})"

    return {
        "hasRareOption": has_rare_option,
        "hasSetRare": has_set_rare,
        "isExplicitRare": is_explicit_rare,
        "rareItemName": rare_name,
        "rareBonus": rare_bonus,
        "rareLiveSell": int(rare_live_sell or 0),
        "rareLiveBuy": int(rare_live_buy or 0),
        "rareApproxPrice": rare_approx,
        "rarePriceSource": rare_source,
    }


def _catalog_matches_query(ci: CatalogItem, q_low: str, q_is_rare: bool) -> bool:
    if not q_low:
        return True
    if q_low.isdigit() and int(ci.external_l2_id or 0) == int(q_low):
        return True
    if q_low in (ci.name_norm or "") or q_low in (ci.base_item_norm or ""):
        return True
    for al in (ci.aliases or []):
        if q_low in str(al).lower():
            return True
    meta = ci.armor_set_meta if isinstance(ci.armor_set_meta, dict) else {}
    if meta:
        hay = f"{meta.get('setName', '')} {meta.get('rareItemName', '')} {meta.get('rareBonus', '')} {meta.get('searchTags', '')}".lower()
        if q_low in hay:
            return True
    if q_is_rare:
        if str(ci.rarity or "").strip().lower() in ("rare", "epic"):
            return True
        if bool(meta.get("hasRare")):
            return True
    return False


def _search_mobs_unified(
    db: Session,
    q_low: str,
    min_lvl: int,
    max_lvl: int,
    price_map: Dict[str, Dict[str, int]],
    limit_mobs: int,
) -> Tuple[int, List[Dict[str, Any]]]:
    raw = _load_json_cached("mobmap.json", {})
    mobmap_list: List[Dict[str, Any]] = raw.get("mobs") or []
    hits: List[Dict[str, Any]] = []
    seen_names: Set[str] = set()

    for m in mobmap_list:
        lvl = int(m.get("level") or 0)
        if lvl < min_lvl or lvl > max_lvl:
            continue
        nm = str(m.get("name") or "")
        nm_low = nm.lower()
        locs = m.get("locations") or []
        loc_txt = " ".join(str(lc.get("name") or "") for lc in locs if isinstance(lc, dict)).lower()
        spoils_raw = m.get("spoils") or []
        drops_raw = m.get("drops") or []

        if q_low:
            name_hit = q_low in nm_low or q_low in loc_txt
            spoil_hit = any(q_low in str(x.get("name") or "").lower() for x in spoils_raw)
            drop_hit = any(q_low in str(x.get("name") or "").lower() for x in drops_raw)
            if not (name_hit or spoil_hit or drop_hit):
                continue
        else:
            if not spoils_raw:
                continue

        spoils_enr = _enrich_loot_rows(spoils_raw, price_map)
        drops_enr = _enrich_loot_rows(drops_raw, price_map)
        exp_spoil = round(sum(float(x.get("expectedAdena") or 0.0) for x in spoils_enr), 1)
        matching_spoils = [x for x in spoils_enr if q_low and q_low in str(x.get("name") or "").lower()]
        matching_drops = [x for x in drops_enr if q_low and q_low in str(x.get("name") or "").lower()]
        match_score = 0
        if q_low:
            if q_low == nm_low:
                match_score = 300
            elif q_low in nm_low:
                match_score = 200
            elif matching_spoils:
                match_score = 150 + int(max(float(x.get("chance") or 0) for x in matching_spoils))
            elif matching_drops:
                match_score = 80
            else:
                match_score = 40

        seen_names.add(nm_low)
        hits.append(
            {
                "id": int(m.get("id") or 0),
                "name": nm,
                "level": lvl,
                "locations": locs,
                "dungeonSlugs": m.get("dungeonSlugs") or [],
                "pointsCount": len(m.get("points") or []),
                "spoils": (matching_spoils + [x for x in spoils_enr if x not in matching_spoils])[:12],
                "drops": (matching_drops + [x for x in drops_enr if x not in matching_drops])[:8],
                "expectedSpoilAdena": exp_spoil,
                "matchedInSpoil": bool(matching_spoils),
                "matchedInDrop": bool(matching_drops),
                "_score": match_score,
            }
        )

    # Supplement from SQL Mob/MobDrop for rare/high-level mobs absent from mobmap.json
    if len(hits) < limit_mobs:
        sql_stmt = select(Mob).where(Mob.lvl >= min_lvl, Mob.lvl <= max_lvl)
        if q_low:
            item_mob_ids = select(MobDrop.mob_id).where(MobDrop.item_name_norm.like(f"%{q_low}%"))
            sql_stmt = sql_stmt.where(
                or_(
                    Mob.name_norm.like(f"%{q_low}%"),
                    func.lower(Mob.loc).like(f"%{q_low}%"),
                    Mob.mob_id.in_(item_mob_ids),
                )
            )
        sql_mobs = list(db.scalars(sql_stmt.order_by(Mob.lvl.asc()).limit(120)))
        missing_mobs = [sm for sm in sql_mobs if sm.name.lower() not in seen_names]
        if missing_mobs:
            mids = [sm.mob_id for sm in missing_mobs]
            drops_by_mob: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
            for md in db.scalars(select(MobDrop).where(MobDrop.mob_id.in_(mids))):
                ent = drops_by_mob.setdefault(md.mob_id, {"spoil": [], "drop": []})
                ent["spoil" if md.kind == "spoil" else "drop"].append(
                    {
                        "name": md.item_name,
                        "chance": float(md.chance),
                        "min": float(md.avg_qty),
                        "max": float(md.avg_qty),
                        "icon": md.icon_url,
                    }
                )
            for sm in missing_mobs:
                dl = drops_by_mob.get(sm.mob_id, {"spoil": [], "drop": []})
                if not q_low and not dl["spoil"]:
                    continue
                sp_enr = _enrich_loot_rows(dl["spoil"], price_map)
                dr_enr = _enrich_loot_rows(dl["drop"], price_map)
                exp_sp = round(sum(float(x.get("expectedAdena") or 0.0) for x in sp_enr), 1)
                m_sp = [x for x in sp_enr if q_low and q_low in str(x.get("name") or "").lower()]
                m_dr = [x for x in dr_enr if q_low and q_low in str(x.get("name") or "").lower()]
                hits.append(
                    {
                        "id": int(sm.mob_id),
                        "name": sm.name,
                        "level": int(sm.lvl),
                        "locations": [{"slug": "", "name": sm.loc}] if sm.loc else [],
                        "dungeonSlugs": [],
                        "pointsCount": 0,
                        "spoils": (m_sp + [x for x in sp_enr if x not in m_sp])[:12],
                        "drops": (m_dr + [x for x in dr_enr if x not in m_dr])[:8],
                        "expectedSpoilAdena": exp_sp,
                        "matchedInSpoil": bool(m_sp),
                        "matchedInDrop": bool(m_dr),
                        "_score": 160 if m_sp else (120 if q_low and q_low in sm.name.lower() else 50),
                    }
                )

    hits.sort(
        key=lambda x: (
            -int(x.get("_score") or 0),
            -float(x.get("expectedSpoilAdena") or 0.0),
            int(x.get("level") or 0),
        )
    )
    total = len(hits)
    trimmed = []
    for h in hits[:limit_mobs]:
        h_clean = {k: v for k, v in h.items() if k != "_score"}
        trimmed.append(h_clean)
    return total, trimmed


def search_unified_base(
    db: Session,
    q: str = "",
    mode: str = "all",
    grade: str = "all",
    min_lvl: int = 1,
    max_lvl: int = 85,
    only_priced: bool = False,
    limit_items: int = 60,
    limit_mobs: int = 40,
) -> Dict[str, Any]:
    """Unified search endpoint covering Items, Resources, Craft, Rare/Masterwork, Mobs, and Spoil."""
    mode_norm = str(mode or "all").strip().lower()
    if mode_norm not in ("all", "items", "rare", "craft", "mobs"):
        mode_norm = "all"
    q_clean = str(q or "").strip()
    q_low = _norm(q_clean)
    q_is_rare = any(mk in q_low for mk in _RARE_QUERY_MARKERS) if q_low else False
    grade_up = str(grade or "all").strip().upper()
    if grade_up not in ("ALL", "NG", "D", "C", "B", "A", "S"):
        grade_up = "ALL"

    base_prices, rare_prices, fallback_prices = _build_price_maps(db)

    items_out: List[Dict[str, Any]] = []
    total_items = 0

    if mode_norm in ("all", "items", "rare", "craft"):
        all_craft_rows = list(db.scalars(select(CatalogCraftIngredient)))
        craft_by_item: Dict[int, List[Dict[str, Any]]] = {}
        for g in all_craft_rows:
            craft_by_item.setdefault(int(g.product_item_id), []).append(
                {"name": g.ingredient_name, "nameNorm": g.ingredient_name_norm, "qty": int(g.qty)}
            )

        all_items = list(db.scalars(select(CatalogItem).order_by(CatalogItem.is_variant_entry.asc(), CatalogItem.name.asc())))
        # Pre-count spoil & drop mobs per base_item_norm
        spoil_counts: Dict[str, int] = {}
        drop_counts: Dict[str, int] = {}
        for item_norm, kind, cnt in db.execute(
            select(MobDrop.item_name_norm, MobDrop.kind, func.count(func.distinct(MobDrop.mob_id))).group_by(
                MobDrop.item_name_norm, MobDrop.kind
            )
        ):
            inm = _norm(item_norm)
            if kind == "spoil":
                spoil_counts[inm] = int(cnt or 0)
            else:
                drop_counts[inm] = int(cnt or 0)

        sigs_by_key: Dict[Tuple[str, str], TradeSignal] = {
            (s.base_item_norm, s.variant_key): s for s in db.scalars(select(TradeSignal))
        }

        candidates: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
        for ci in all_items:
            if grade_up != "ALL" and str(ci.grade or "").upper() != grade_up:
                continue
            if mode_norm == "craft" and int(ci.item_id) not in craft_by_item:
                continue
            if not _catalog_matches_query(ci, q_low, q_is_rare):
                continue

            bn = _norm(ci.base_item_norm)
            bp = base_prices.get(bn) or {}
            rp = rare_prices.get(bn) or {}
            min_sell = int(bp.get("minSell") or 0)
            max_buy = int(bp.get("maxBuy") or 0)
            giran_p = int(bp.get("giranInfoPrice") or ci.giran_info_price or 0)
            if only_priced and not (min_sell > 0 or max_buy > 0 or giran_p > 0 or rp.get("minSell", 0) > 0):
                continue

            craft_sum = compute_craft_summary(
                craft_by_item.get(int(ci.item_id)) or [],
                base_prices,
                fallback_prices,
                craft_chance=ci.craft_chance,
                craft_output_qty=int(ci.craft_output_qty or 1),
            )
            craft_cost = int(craft_sum["expectedCraftCostAdena"] or craft_sum["craftCostAdena"]) if craft_sum else 0
            base_ref = min_sell or max_buy or giran_p
            rare_info = estimate_rare_info(
                ci,
                base_price=base_ref,
                craft_cost=craft_cost,
                rare_live_sell=int(rp.get("minSell") or 0),
                rare_live_buy=int(rp.get("maxBuy") or 0),
            )
            if mode_norm == "rare" and not rare_info["hasRareOption"]:
                continue

            sp_cnt = spoil_counts.get(bn, 0)
            dr_cnt = drop_counts.get(bn, 0)
            sig = sigs_by_key.get((ci.base_item_norm, ci.variant_key))

            exact_hit = 0 if (q_low and ci.name_norm == q_low) else (1 if (q_low and ci.name_norm.startswith(q_low)) else 2)
            has_live = 0 if (min_sell > 0 or max_buy > 0 or rp.get("minSell", 0) > 0) else 1
            if mode_norm == "rare":
                sort_key: Tuple[Any, ...] = (
                    0 if (rp.get("minSell", 0) > 0 or rp.get("maxBuy", 0) > 0) else 1,
                    0 if rare_info["hasSetRare"] else 1,
                    0 if rare_info["isExplicitRare"] else 1,
                    exact_hit,
                    -_GRADE_RANK.get(str(ci.grade or "NG").upper(), 0),
                    0 if rare_info["rareApproxPrice"] > 0 else 1,
                    ci.name.lower(),
                )
            elif mode_norm == "craft":
                sort_key = (
                    exact_hit,
                    has_live,
                    0 if craft_cost > 0 else 1,
                    -_GRADE_RANK.get(str(ci.grade or "NG").upper(), 0),
                    ci.name.lower(),
                )
            else:
                sort_key = (
                    exact_hit,
                    has_live,
                    0 if (craft_sum is not None) else 1,
                    0 if sp_cnt > 0 else 1,
                    -_GRADE_RANK.get(str(ci.grade or "NG").upper(), 0),
                    ci.name.lower(),
                )

            candidates.append(
                (
                    sort_key,
                    {
                        "id": int(ci.external_l2_id or 0),
                        "itemId": int(ci.item_id),
                        "name": ci.name,
                        "baseItem": ci.base_item_norm,
                        "variantKey": ci.variant_key,
                        "cat": ci.category,
                        "grade": ci.grade,
                        "icon": ci.icon_url,
                        "npcPrice": int(ci.npc_price or 0),
                        "lu4dbPrice": int(ci.lu4db_price or 0),
                        "giranInfoPrice": giran_p,
                        "crystals": int(ci.crystals or 0),
                        "minSell": min_sell,
                        "maxBuy": max_buy,
                        "spoilMobsCount": sp_cnt,
                        "dropMobsCount": dr_cnt,
                        "armorSetMeta": ci.armor_set_meta,
                        "craftSummary": craft_sum,
                        "rareInfo": rare_info,
                        "hasSignal": bool(sig and sig.signal_type in ("INSTANT_FLIP", "CRYSTAL_FLIP")),
                    },
                )
            )

        candidates.sort(key=lambda pair: pair[0])
        total_items = len(candidates)
        items_out = [pair[1] for pair in candidates[:limit_items]]

    mobs_out: List[Dict[str, Any]] = []
    total_mobs = 0
    if mode_norm in ("all", "mobs"):
        total_mobs, mobs_out = _search_mobs_unified(
            db,
            q_low=q_low,
            min_lvl=min_lvl,
            max_lvl=max_lvl,
            price_map=base_prices,
            limit_mobs=limit_mobs,
        )

    return {
        "ok": True,
        "query": q_clean,
        "mode": mode_norm,
        "totalItems": total_items,
        "totalMobs": total_mobs,
        "items": items_out,
        "mobs": mobs_out,
    }
