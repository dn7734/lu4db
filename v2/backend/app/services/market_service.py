"""Multi-user market ingestion, 20-lot cap enforcement, seat-holder filtering, and incremental 72h signal engine."""

from datetime import datetime, timedelta, timezone
import math
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import app.compat  # noqa: F401
from market_filters import (  # noqa: E402
    MAX_LOTS_PER_ITEM_SIDE,
    check_ocr_price_vs_7d_market,
    compute_instant_crystal_exit,
    filter_statistical_outliers,
    is_broken_equipment_or_package_lot,
    is_plausible_item_name,
    is_seat_holder_outlier_lot,
    is_valid_market_seller,
)
from tavern_engine import (  # noqa: E402
    fix_catalog_item_category,
    is_equipment_category,
    parse_item_variant,
)

from app.config import settings
from app.db.models import (
    CatalogCraftIngredient,
    CatalogItem,
    LotGoneVote,
    MarketLot,
    MarketObservation,
    Mob,
    MobDrop,
    PriceHistory,
    Quest,
    TavernLot,
    TradeSignal,
    User,
    UserPriceCorridor,
)
from app.realtime import broker
from app.schemas import MarketLotIngestEvent


_CRYSTAL_ITEM_BY_GRADE: Dict[str, str] = {
    "D": "crystal: d-grade",
    "C": "crystal: c-grade",
    "B": "crystal: b-grade",
    "A": "crystal: a-grade",
    "S": "crystal: s-grade",
}
_CRYSTAL_ALIASES_BY_GRADE: Dict[str, Tuple[str, ...]] = {
    "D": ("crystal: d-grade", "crystal (d-grade)"),
    "C": ("crystal: c-grade", "crystal (c-grade)"),
    "B": ("crystal: b-grade", "crystal (b-grade)"),
    "A": ("crystal: a-grade", "crystal (a-grade)"),
    "S": ("crystal: s-grade", "crystal (s-grade)"),
}
_CRYSTAL_NAME_SET = {nm for aliases in _CRYSTAL_ALIASES_BY_GRADE.values() for nm in aliases}


def as_utc(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _lot_to_filter_dict(lot: MarketLot, item_name_override: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": lot.id,
        "item": item_name_override or lot.item_name,
        "baseItem": lot.base_item_norm,
        "variantKey": lot.variant_key,
        "enchant": lot.enchant,
        "sa": lot.sa,
        "augment": lot.augment,
        "rarity": lot.rarity,
        "cat": lot.category,
        "type": "Buy" if lot.side == "buy" else "Sell",
        "price": int(lot.price),
        "qty": int(lot.qty),
        "seller": lot.seller,
        "city": lot.city,
        "source": lot.source,
        "crystals": int(lot.crystals),
        "crystalGrade": lot.crystal_grade,
        "npcPrice": int(lot.npc_price),
        "ts": int(as_utc(lot.observed_at).timestamp()),
        "backendPriceFlag": lot.backend_price_flag,
    }


def _catalog_to_meta(ci: Optional[CatalogItem]) -> Optional[Dict[str, Any]]:
    if ci is None:
        return None
    return {
        "id": ci.external_l2_id,
        "name": ci.name,
        "cat": ci.category,
        "grade": ci.grade,
        "npcPrice": int(ci.npc_price),
        "lu4dbPrice": int(ci.lu4db_price),
        "refPrice": int(ci.ref_price),
        "crystals": int(ci.crystals),
    }


def _enforce_20_lot_cap(
    db: Session,
    base_item_norm: str,
    variant_key: str,
    side: str,
    cap: int = MAX_LOTS_PER_ITEM_SIDE,
) -> int:
    """
    Preserve up to 20 newest active lots per (item, variant, side) WITHOUT deleting by age.
    If low-trust users (<0.5) flood >3 lots in one bucket alongside other scanners, evict their excess first.
    """
    rows = list(
        db.scalars(
            select(MarketLot)
            .where(
                MarketLot.base_item_norm == base_item_norm,
                MarketLot.variant_key == variant_key,
                MarketLot.side == side,
                MarketLot.deleted_at.is_(None),
            )
            .order_by(MarketLot.observed_at.desc(), MarketLot.id.desc())
        )
    )
    if len(rows) <= cap:
        return 0

    uid_set = {r.submitted_by_user_id for r in rows if r.submitted_by_user_id}
    trust_by_uid: Dict[str, float] = {}
    if uid_set:
        for u in db.scalars(select(User).where(User.id.in_(uid_set))):
            trust_by_uid[u.id] = float(u.trust_score)

    to_delete_ids: Set[int] = set()
    # Anti-spam check: cap single low-trust scanner to max 3 lots when other submitters exist
    if len(uid_set) >= 2:
        by_low_uid: Dict[str, List[MarketLot]] = {}
        for r in rows:
            uid = r.submitted_by_user_id or ""
            if uid and trust_by_uid.get(uid, 0.5) < 0.5:
                by_low_uid.setdefault(uid, []).append(r)
        for _uid, u_rows in by_low_uid.items():
            if len(u_rows) > 3:
                for extra in u_rows[3:]:
                    to_delete_ids.add(extra.id)

    remaining = [r for r in rows if r.id not in to_delete_ids]
    if len(remaining) > cap:
        for old_lot in remaining[cap:]:
            to_delete_ids.add(old_lot.id)

    if not to_delete_ids:
        return 0

    for r in rows:
        if r.id in to_delete_ids:
            db.delete(r)
    db.flush()
    return len(to_delete_ids)


def _retag_bucket_outliers(db: Session, base_item_norm: str, ci: Optional[CatalogItem]) -> None:
    """Re-evaluate +0 base price outliers (seat-holder & IQR) for a touched base item without deleting lots."""
    lots = list(
        db.scalars(
            select(MarketLot).where(
                MarketLot.base_item_norm == base_item_norm,
                MarketLot.variant_key == "base",
                MarketLot.deleted_at.is_(None),
            )
        )
    )
    if not lots:
        return
    cat_meta = _catalog_to_meta(ci)
    sane_buys: List[Dict[str, Any]] = []
    sane_sells: List[Dict[str, Any]] = []
    lot_by_id: Dict[int, MarketLot] = {}

    for lot in lots:
        lot_by_id[lot.id] = lot
        if lot.enchant != 0 or lot.sa or lot.augment or lot.rarity:
            lot.backend_price_flag = "ok"
            continue
        fdict = _lot_to_filter_dict(lot)
        bad, _reason = is_seat_holder_outlier_lot(fdict, catalog_meta=cat_meta)
        if bad:
            lot.backend_price_flag = "outlier"
        else:
            if lot.side == "buy":
                sane_buys.append(fdict)
            else:
                sane_sells.append(fdict)

    sane_all = sane_buys + sane_sells
    if len(sane_all) < 3:
        for fd in sane_all:
            lot_by_id[fd["id"]].backend_price_flag = "ok"
        return

    clean_b, clean_s = filter_statistical_outliers(sane_buys, sane_sells)
    kept_ids = {d["id"] for d in clean_b} | {d["id"] for d in clean_s}
    for fd in sane_all:
        lot_by_id[fd["id"]].backend_price_flag = "ok" if fd["id"] in kept_ids else "outlier"


def recompute_signals_for_items(db: Session, touched_base_norms: Iterable[str]) -> Dict[str, Any]:
    """
    Incremental signal recomputation (<10ms) strictly enforcing:
    - <= 72h freshness window
    - backend_price_flag == 'ok' & is_broken == False
    - Live Buy orders ONLY for flip & crystallization arbitrage.
    """
    base_norms = {str(x or "").strip().lower() for x in touched_base_norms if str(x or "").strip()}
    if not base_norms:
        return {"upserted": 0, "removed": 0, "signals": [], "removedKeys": []}

    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.signal_max_age_hours)

    # If a Crystal item changed, also re-evaluate fresh equipment with crystals > 0
    if base_norms & _CRYSTAL_NAME_SET:
        eq_bases = db.scalars(
            select(MarketLot.base_item_norm)
            .where(
                MarketLot.deleted_at.is_(None),
                MarketLot.crystals > 0,
                MarketLot.observed_at >= cutoff,
                MarketLot.backend_price_flag == "ok",
            )
            .distinct()
        )
        base_norms.update(eq_bases)

    fresh_lots = list(
        db.scalars(
            select(MarketLot).where(
                MarketLot.base_item_norm.in_(base_norms),
                MarketLot.deleted_at.is_(None),
                MarketLot.backend_price_flag == "ok",
                MarketLot.is_broken.is_(False),
                MarketLot.observed_at >= cutoff,
            )
        )
    )

    # Load all live Crystal Buy orders within 72h for crystallization exits
    crystal_buys_by_grade: Dict[str, List[Dict[str, Any]]] = {}
    cry_rows = list(
        db.scalars(
            select(MarketLot).where(
                MarketLot.is_crystal_item.is_(True),
                MarketLot.side == "buy",
                MarketLot.variant_key == "base",
                MarketLot.deleted_at.is_(None),
                MarketLot.backend_price_flag == "ok",
                MarketLot.observed_at >= cutoff,
            )
        )
    )
    for cr_lot in cry_rows:
        bn = cr_lot.base_item_norm
        for gr, aliases in _CRYSTAL_ALIASES_BY_GRADE.items():
            if bn in aliases:
                crystal_buys_by_grade.setdefault(gr, []).append(
                    {"price": int(cr_lot.price), "qty": int(cr_lot.qty), "seller": cr_lot.seller}
                )
    for gr, rows_g in list(crystal_buys_by_grade.items()):
        cb, _ = filter_statistical_outliers(rows_g, [])
        crystal_buys_by_grade[gr] = cb

    cat_by_low: Dict[str, CatalogItem] = {
        ci.name_norm: ci
        for ci in db.scalars(select(CatalogItem).where(CatalogItem.base_item_norm.in_(base_norms)))
    }

    buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for lot in fresh_lots:
        key = (lot.base_item_norm, lot.variant_key)
        b = buckets.setdefault(
            key,
            {"item": lot.item_name, "buys": [], "sells": [], "sell_lots": []},
        )
        rec = {"price": int(lot.price), "qty": int(lot.qty), "seller": lot.seller}
        if lot.side == "buy":
            b["buys"].append(rec)
        else:
            b["sells"].append(rec)
            b["sell_lots"].append(lot)

    # Clear stale TradeSignal rows for touched base items whose keys are no longer active
    existing_sigs = list(
        db.scalars(select(TradeSignal).where(TradeSignal.base_item_norm.in_(base_norms)))
    )
    existing_by_key = {(s.base_item_norm, s.variant_key): s for s in existing_sigs}

    removed_keys: List[Dict[str, str]] = []
    for k, sig_row in existing_by_key.items():
        if k not in buckets:
            db.delete(sig_row)
            removed_keys.append({"baseItem": k[0], "variantKey": k[1]})

    upserted_payloads: List[Dict[str, Any]] = []
    now_dt = datetime.now(timezone.utc)
    fmt = lambda n: f"{int(n):,}".replace(",", " ")

    for (base_low, vkey), b in buckets.items():
        valid_buys, valid_sells = filter_statistical_outliers(b["buys"], b["sells"])
        max_buy = valid_buys[0]["price"] if valid_buys else 0
        best_buyer = valid_buys[0]["seller"] if valid_buys else None
        buy_pool_qty = sum(r["qty"] for r in valid_buys)
        buy_pool_adena = sum(r["price"] * r["qty"] for r in valid_buys)

        min_sell = valid_sells[0]["price"] if valid_sells else 0
        best_seller = valid_sells[0]["seller"] if valid_sells else None
        if min_sell > 0:
            ci_sig = cat_by_low.get(base_low)
            cry_gr_sig = str(getattr(ci_sig, "grade", "") or "").upper()
            cry_buy_sig = (
                int(crystal_buys_by_grade[cry_gr_sig][0]["price"])
                if cry_gr_sig in crystal_buys_by_grade and crystal_buys_by_grade[cry_gr_sig]
                else 0
            )
            ok_7d_sig, _c_sig, _m_sig, _r_sig = check_ocr_price_vs_7d_market(
                item_name=b["item"],
                price=min_sell,
                side="Sell",
                market_lots=[_lot_to_filter_dict(x) for x in b["sell_lots"]]
                + [
                    {"item": b["item"], "baseItem": base_low, "variantKey": vkey, "type": "Buy", "price": r["price"], "seller": r["seller"]}
                    for r in valid_buys
                ],
                catalog_meta=_catalog_to_meta(ci_sig),
                crystal_buy_price=0,
                base_item=base_low,
                variant_key=vkey,
                seller=best_seller or "",
            )
            if not ok_7d_sig:
                min_sell = 0
                best_seller = None
        sell_prices = [r["price"] for r in valid_sells] if min_sell > 0 else []
        avg_sell = int(round(sum(sell_prices) / len(sell_prices))) if sell_prices else 0

        fair_price = max_buy or min_sell
        if fair_price <= 0:
            if (base_low, vkey) in existing_by_key:
                db.delete(existing_by_key[(base_low, vkey)])
                removed_keys.append({"baseItem": base_low, "variantKey": vkey})
            continue

        bank_buyout = max(1, int(round(fair_price * 0.80)))
        flip_profit = (max_buy - min_sell) if (min_sell > 0 and max_buy > min_sell) else 0
        dump_discount_pct = int(round((1.0 - (min_sell / avg_sell)) * 100)) if (min_sell > 0 and avg_sell > min_sell) else 0

        liq_score = min(40.0, math.log10(max(1, buy_pool_adena)) * 5.0) if buy_pool_adena > 0 else 0.0
        buyer_cnt_score = min(20.0, len(valid_buys) * 3.0)
        unit_val_score = min(25.0, math.log10(max(1, fair_price)) * 5.0)
        arb_bonus = 15.0 if flip_profit > 0 else 0.0
        interest_score = min(100, int(round(liq_score + buyer_cnt_score + unit_val_score + arb_bonus)))
        if max_buy == 0 and min_sell == 0:
            interest_tier = "🗑️ НЕ ЦІКАВО"
        elif flip_profit > 0:
            interest_tier = "⚡ АРБІТРАЖ (BUY > SELL)"
        elif interest_score >= 70:
            interest_tier = "🔥 ТОП ІНТЕРЕС"
        elif interest_score >= 45:
            interest_tier = "⭐ ВИСОКИЙ ПОПИТ"
        else:
            interest_tier = "👍 РОБОЧИЙ"

        best_c_deal: Optional[Dict[str, Any]] = None
        for s_lot in b["sell_lots"]:
            c_cnt = int(s_lot.crystals or 0)
            c_gr = str(s_lot.crystal_grade or "").strip().upper()
            s_pr = int(s_lot.price or 0)
            if c_cnt > 0 and s_pr > 0 and c_gr in crystal_buys_by_grade:
                cry_buy_unit = int(crystal_buys_by_grade[c_gr][0]["price"]) if crystal_buys_by_grade[c_gr] else 0
                ok_cry_sane, _c_code, _c_msg, _c_ref = check_ocr_price_vs_7d_market(
                    item_name=b["item"],
                    price=s_pr,
                    side="Sell",
                    market_lots=[_lot_to_filter_dict(x) for x in b["sell_lots"]],
                    catalog_meta=_catalog_to_meta(cat_by_low.get(base_low)),
                    crystal_buy_price=0,
                    base_item=base_low,
                    variant_key=vkey,
                    seller=s_lot.seller,
                )
                if not ok_cry_sane:
                    continue
                c_exit = compute_instant_crystal_exit(c_cnt, crystal_buys_by_grade[c_gr])
                if not c_exit:
                    continue
                cry_rev = int(c_exit["revenue"])
                c_prof = cry_rev - s_pr
                if c_prof > 0 and (best_c_deal is None or c_prof > best_c_deal["profit"]):
                    best_c_deal = {
                        "crystals": c_cnt,
                        "grade": c_gr,
                        "price": s_pr,
                        "seller": s_lot.seller,
                        "buyer": str(c_exit["top_buyer"].get("seller", "?")),
                        "cryUnit": int(c_exit["unit_price"]),
                        "revenue": cry_rev,
                        "profit": c_prof,
                        "costPerCry": int(round(s_pr / c_cnt)),
                    }

        if best_c_deal and best_c_deal["profit"] > flip_profit:
            signal_type = "CRYSTAL_FLIP"
            flip_profit = best_c_deal["profit"]
            interest_score = max(interest_score, 85)
            interest_tier = f"💎 КРИСТ. +{fmt(best_c_deal['profit'])}a"
            action_text = (
                f"Купити {best_c_deal['seller']} по {fmt(best_c_deal['price'])} a → "
                f"{best_c_deal['crystals']} Cry {best_c_deal['grade']} → "
                f"{fmt(best_c_deal['revenue'])} a (+{fmt(best_c_deal['profit'])} a)"
            )
            score = best_c_deal["profit"] * 100 + best_c_deal["revenue"]
        elif flip_profit > 0:
            signal_type = "INSTANT_FLIP"
            action_text = f"Купити у {best_seller} по {fmt(min_sell)} a → здати {best_buyer} по {fmt(max_buy)} a (+{fmt(flip_profit)} a/шт.)"
            score = flip_profit * 100 + buy_pool_adena
        elif dump_discount_pct >= 15:
            signal_type = "DUMP_ALERT"
            action_text = f"Демпінг -{dump_discount_pct}%! По ринку ~{fmt(avg_sell)} a, є лот {fmt(min_sell)} a у {best_seller}"
            score = (avg_sell - min_sell) * 50 + fair_price
        elif max_buy > 0:
            signal_type = "HIGH_DEMAND"
            action_text = f"Здати {best_buyer} по {fmt(max_buy)} a | Попит: {fmt(buy_pool_adena)} a | Банк (-20%): {fmt(bank_buyout)} a"
            score = interest_score * 100000 + buy_pool_adena
        else:
            signal_type = "BANK_BUYOUT"
            action_text = f"Продають від {fmt(min_sell)} a | Викуп у Банк (-20%): {fmt(bank_buyout)} a"
            score = interest_score * 1000 + fair_price

        ci = cat_by_low.get(base_low)
        sig_obj = existing_by_key.get((base_low, vkey))
        if sig_obj is None:
            sig_obj = TradeSignal(base_item_norm=base_low, variant_key=vkey)
            db.add(sig_obj)

        sig_obj.item_name = b["item"]
        sig_obj.icon_url = ci.icon_url if ci else ""
        sig_obj.signal_type = signal_type
        sig_obj.interest_score = interest_score
        sig_obj.interest_tier = interest_tier
        sig_obj.fair_price = fair_price
        sig_obj.bank_buyout_price = bank_buyout
        sig_obj.min_sell = min_sell
        sig_obj.max_buy = max_buy
        sig_obj.avg_sell = avg_sell
        sig_obj.buy_pool_qty = buy_pool_qty
        sig_obj.buy_pool_adena = buy_pool_adena
        sig_obj.best_seller = best_seller
        sig_obj.best_buyer = best_buyer
        sig_obj.flip_profit = flip_profit
        sig_obj.dump_discount_pct = dump_discount_pct
        sig_obj.action_text = action_text
        sig_obj.score = score
        sig_obj.crystal_meta = best_c_deal
        sig_obj.computed_at = now_dt

        upserted_payloads.append(serialize_trade_signal(sig_obj))

    db.flush()
    return {
        "upserted": len(upserted_payloads),
        "removed": len(removed_keys),
        "signals": upserted_payloads,
        "removedKeys": removed_keys,
    }


def serialize_market_lot(lot: MarketLot) -> Dict[str, Any]:
    return {
        "id": lot.id,
        "legacyLotId": lot.legacy_lot_id,
        "item": lot.item_name,
        "baseItem": lot.base_item_norm,
        "variantKey": lot.variant_key,
        "enchant": int(lot.enchant),
        "sa": lot.sa,
        "augment": lot.augment,
        "rarity": lot.rarity,
        "rareEffect": lot.rare_effect,
        "cat": lot.category,
        "type": "Buy" if lot.side == "buy" else "Sell",
        "price": int(lot.price),
        "qty": int(lot.qty),
        "seller": lot.seller,
        "city": lot.city,
        "note": lot.note,
        "source": lot.source,
        "crystals": int(lot.crystals),
        "crystalGrade": lot.crystal_grade,
        "npcPrice": int(lot.npc_price),
        "backendPriceFlag": lot.backend_price_flag,
        "isBroken": bool(lot.is_broken),
        "ts": int(as_utc(lot.observed_at).timestamp()),
    }


def serialize_trade_signal(sig: TradeSignal) -> Dict[str, Any]:
    return {
        "baseItem": sig.base_item_norm,
        "variantKey": sig.variant_key,
        "item": sig.item_name,
        "icon": sig.icon_url,
        "signalType": sig.signal_type,
        "interestScore": int(sig.interest_score),
        "interestTier": sig.interest_tier,
        "fairPrice": int(sig.fair_price),
        "bankBuyoutPrice": int(sig.bank_buyout_price),
        "minSell": int(sig.min_sell),
        "maxBuy": int(sig.max_buy),
        "avgSell": int(sig.avg_sell),
        "buyPoolQty": int(sig.buy_pool_qty),
        "buyPoolAdena": int(sig.buy_pool_adena),
        "bestSeller": sig.best_seller,
        "bestBuyer": sig.best_buyer,
        "flipProfit": int(sig.flip_profit),
        "dumpDiscountPct": int(sig.dump_discount_pct),
        "action": sig.action_text,
        "score": int(sig.score),
        "crystalMeta": sig.crystal_meta,
        "computedAt": int(as_utc(sig.computed_at).timestamp()),
    }


def ingest_market_batch(
    db: Session,
    user: User,
    device_id: str,
    events: List[MarketLotIngestEvent],
    server_name: str = "Lu4 - Grey",
) -> Dict[str, Any]:
    """
    Ingest batched HUD/scanner market events with:
    - idempotency by `event_id`
    - non-equipment base-only sanitization
    - seat-holder & IQR outlier tagging (NEVER deletes scanned lots!)
    - atomic 20-lot cap per (item, variant, side) WITHOUT age auto-deletion
    - incremental 72h signal recomputation + instant real-time delta publish
    """
    accepted = 0
    duplicates = 0
    rejected = 0
    rescan_required: List[Dict[str, Any]] = []
    touched_bases: Set[str] = set()
    delta_lots: List[Dict[str, Any]] = []
    now_dt = datetime.now(timezone.utc)
    cutoff_7d = now_dt - timedelta(days=7)

    event_ids = [ev.event_id for ev in events]
    existing_obs_ids = set(
        db.scalars(select(MarketObservation.event_id).where(MarketObservation.event_id.in_(event_ids)))
    )

    for ev in events:
        if ev.event_id in existing_obs_ids:
            duplicates += 1
            continue

        raw_name = ev.item.strip()
        if not is_plausible_item_name(raw_name) or not is_valid_market_seller(ev.seller):
            rejected += 1
            continue

        src_base = (ev.base_item or raw_name).strip()
        ci = db.scalar(select(CatalogItem).where(CatalogItem.name_norm == src_base.lower()))
        eff_cat = fix_catalog_item_category(ev.cat or (ci.category if ci else "Supplies"), src_base)

        v_info = parse_item_variant(
            src_base,
            enchant=ev.enchant,
            sa=ev.sa,
            augment=ev.augment,
            rarity=ev.rarity,
            cat=eff_cat,
        )
        base_name = str(v_info["baseItem"] or src_base).strip()
        base_low = base_name.lower()
        vkey = str(v_info["variantKey"] or "base").strip().lower()
        if vkey != "base" and not is_equipment_category(eff_cat, base_name):
            vkey = "base"
            ench, sa_val, aug_val, rar_val = 0, "", "", ""
        else:
            ench = int(v_info["enchant"])
            sa_val = str(v_info["sa"])
            aug_val = str(v_info["augment"])
            rar_val = str(v_info["rarity"])

        side = "buy" if "buy" in ev.type.lower() else "sell"
        seller = ev.seller.strip()
        seller_norm = seller.lower()

        obs_dt = now_dt
        if ev.observed_ts:
            # Clamp client timestamps slightly in future back to server time
            clamped_ts = min(int(now_dt.timestamp()) + 300, int(ev.observed_ts))
            obs_dt = datetime.fromtimestamp(clamped_ts, tz=timezone.utc)

        if ci is None:
            ci = db.scalar(select(CatalogItem).where(CatalogItem.name_norm == base_low))

        lots_7d = [
            _lot_to_filter_dict(x)
            for x in db.scalars(
                select(MarketLot).where(
                    MarketLot.base_item_norm == base_low,
                    MarketLot.variant_key == vkey,
                    MarketLot.deleted_at.is_(None),
                    MarketLot.observed_at >= cutoff_7d,
                )
            )
        ]
        hist_7d = [
            {"item": ph.base_item_norm, "baseItem": ph.base_item_norm, "price": int(ph.price), "ts": int(as_utc(ph.observed_at).timestamp())}
            for ph in db.scalars(
                select(PriceHistory).where(
                    PriceHistory.base_item_norm == base_low,
                    PriceHistory.variant_key == vkey,
                    PriceHistory.observed_at >= cutoff_7d,
                ).limit(40)
            )
        ]
        ok_7d, code_7d, msg_7d, ref_p_7d = check_ocr_price_vs_7d_market(
            item_name=raw_name,
            price=ev.price,
            side=ev.type,
            market_lots=lots_7d,
            price_history=hist_7d,
            catalog_meta=_catalog_to_meta(ci),
            base_item=base_name,
            variant_key=vkey,
            seller=seller,
        )
        if not ok_7d and code_7d == 1:
            rejected += 1
            rescan_required.append({
                "item": raw_name,
                "price": int(ev.price),
                "refPrice": int(ref_p_7d),
                "code": 1,
                "message": msg_7d,
            })
            continue

        is_broken = is_broken_equipment_or_package_lot(
            {
                "item": raw_name,
                "baseItem": base_name,
                "variantKey": vkey,
                "enchant": ench,
                "sa": sa_val,
                "augment": aug_val,
                "rarity": rar_val,
                "cat": eff_cat,
                "price": ev.price,
                "type": "Buy" if side == "buy" else "Sell",
            }
        )
        is_crystal = base_low in _CRYSTAL_NAME_SET

        db.add(
            MarketObservation(
                event_id=ev.event_id,
                user_id=user.id,
                device_id=device_id,
                base_item_norm=base_low,
                variant_key=vkey,
                side=side,
                seller_norm=seller_norm,
                price=ev.price,
                qty=ev.qty,
                source=ev.source,
                trust_weight=float(user.trust_score),
                observed_at=obs_dt,
            )
        )
        existing_obs_ids.add(ev.event_id)

        lot = db.scalar(
            select(MarketLot).where(
                MarketLot.base_item_norm == base_low,
                MarketLot.variant_key == vkey,
                MarketLot.side == side,
                MarketLot.seller_norm == seller_norm,
                MarketLot.deleted_at.is_(None),
            )
        )
        if lot is None:
            lot = MarketLot(
                item_id=ci.item_id if ci else None,
                item_name=raw_name if vkey == "base" else (raw_name if raw_name.lower() != base_low else base_name),
                base_item_norm=base_low,
                variant_key=vkey,
                enchant=ench,
                sa=sa_val,
                augment=aug_val,
                rarity=rar_val,
                rare_effect=ev.rare_effect,
                category=eff_cat,
                side=side,
                price=ev.price,
                qty=ev.qty,
                seller=seller,
                seller_norm=seller_norm,
                city=ev.city,
                note=ev.note,
                source=ev.source,
                is_direct_scan=True,
                crystals=ev.crystals or (ci.crystals if ci else 0),
                crystal_grade=ev.crystal_grade or (ci.grade if ci else ""),
                npc_price=ev.npc_price or (ci.npc_price if ci else 0),
                is_crystal_item=is_crystal,
                is_broken=is_broken,
                observed_at=obs_dt,
                submitted_by_user_id=user.id,
            )
            db.add(lot)
        else:
            if as_utc(obs_dt) >= as_utc(lot.observed_at):
                lot.price = ev.price
                lot.qty = ev.qty
                lot.city = ev.city
                lot.note = ev.note or lot.note
                lot.source = ev.source
                lot.observed_at = obs_dt
                lot.submitted_by_user_id = user.id
                if ev.crystals > 0:
                    lot.crystals = ev.crystals
                lot.is_broken = is_broken

        db.flush()
        _enforce_20_lot_cap(db, base_low, vkey, side, cap=settings.max_lots_per_item_side)
        _retag_bucket_outliers(db, base_low, ci)

        db.add(
            PriceHistory(
                observed_at=obs_dt,
                base_item_norm=base_low,
                variant_key=vkey,
                side=side,
                price=ev.price,
                qty=ev.qty,
                seller_norm=seller_norm,
                city=ev.city,
                source=ev.source,
            )
        )
        touched_bases.add(base_low)
        accepted += 1

    sig_res = recompute_signals_for_items(db, touched_bases)

    # Fetch fresh serialized lots for delta push
    if touched_bases:
        recent_lots = list(
            db.scalars(
                select(MarketLot)
                .where(MarketLot.base_item_norm.in_(touched_bases), MarketLot.deleted_at.is_(None))
                .order_by(MarketLot.observed_at.desc())
                .limit(len(touched_bases) * 5)
            )
        )
        delta_lots = [serialize_market_lot(l) for l in recent_lots]

    db.commit()

    seq = broker.current_seq
    if delta_lots:
        pub = broker.publish("market:live", "lot.batch_upsert", {"lots": delta_lots, "server": server_name})
        seq = pub["seq"]
    if sig_res["signals"] or sig_res["removedKeys"]:
        pub2 = broker.publish(
            "signals:live",
            "signal.delta",
            {"upserted": sig_res["signals"], "removed": sig_res["removedKeys"]},
        )
        seq = pub2["seq"]

    return {
        "ok": True,
        "code": 1 if rescan_required else 0,
        "rescanRequired": rescan_required,
        "accepted": accepted,
        "duplicates": duplicates,
        "rejected": rejected,
        "signalsUpdated": sig_res["upserted"],
        "seq": seq,
    }


def vote_lot_gone(db: Session, user: User, lot_id: int) -> Dict[str, Any]:
    lot = db.scalar(select(MarketLot).where(MarketLot.id == lot_id))
    if lot is None:
        return {"ok": False, "notFound": True}

    existing = db.scalar(select(LotGoneVote).where(LotGoneVote.user_id == user.id, LotGoneVote.lot_id == lot_id))
    if existing is None:
        weight = 1.5 if user.role in ("trusted_scanner", "moderator", "admin") else max(0.5, float(user.trust_score))
        db.add(LotGoneVote(user_id=user.id, lot_id=lot_id, weight=weight))
        db.flush()

    votes = list(db.scalars(select(LotGoneVote).where(LotGoneVote.lot_id == lot_id)))
    total_weight = sum(float(v.weight) for v in votes)
    global_deleted = False

    if lot.deleted_at is None and (user.role in ("trusted_scanner", "moderator", "admin") or total_weight >= 1.5 or len(votes) >= 2):
        lot.deleted_at = datetime.now(timezone.utc)
        lot.deleted_by_user_id = user.id
        global_deleted = True

    base_low = lot.base_item_norm
    db.flush()
    if global_deleted:
        sig_res = recompute_signals_for_items(db, [base_low])
    else:
        sig_res = {"signals": [], "removedKeys": []}

    db.commit()

    if global_deleted:
        broker.publish("market:live", "lot.delete", {"lotId": lot_id, "baseItem": base_low})
        if sig_res["signals"] or sig_res["removedKeys"]:
            broker.publish("signals:live", "signal.delta", {"upserted": sig_res["signals"], "removed": sig_res["removedKeys"]})

    return {
        "ok": True,
        "lotId": lot_id,
        "globalDeleted": global_deleted,
        "hiddenForMe": True,
        "votes": len(votes),
        "weight": round(total_weight, 2),
    }


def query_catalog_page(
    db: Session,
    q: str = "",
    cat: str = "",
    grade: str = "",
    only_priced: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    stmt = select(CatalogItem)
    q_low = q.strip().lower()
    if q_low:
        like_expr = f"%{q_low}%"
        if q_low.isdigit():
            stmt = stmt.where(or_(CatalogItem.external_l2_id == int(q_low), CatalogItem.name_norm.like(like_expr)))
        else:
            stmt = stmt.where(or_(CatalogItem.name_norm.like(like_expr), CatalogItem.base_item_norm.like(like_expr)))
    if cat and cat.lower() != "all":
        stmt = stmt.where(CatalogItem.category == cat)
    if grade and grade.lower() != "all":
        stmt = stmt.where(CatalogItem.grade == grade.upper())
    if only_priced:
        priced_bases = select(MarketLot.base_item_norm).where(MarketLot.deleted_at.is_(None)).distinct()
        stmt = stmt.where(CatalogItem.base_item_norm.in_(priced_bases))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(CatalogItem.is_variant_entry.asc(), CatalogItem.name.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )

    bases = {r.base_item_norm for r in rows}
    lots_by_base: Dict[str, List[MarketLot]] = {}
    if bases:
        for l in db.scalars(
            select(MarketLot)
            .where(
                MarketLot.base_item_norm.in_(bases),
                MarketLot.deleted_at.is_(None),
                MarketLot.backend_price_flag == "ok",
            )
            .order_by(MarketLot.observed_at.desc())
        ):
            lots_by_base.setdefault(l.base_item_norm, []).append(l)

    sigs_by_key: Dict[Tuple[str, str], TradeSignal] = {}
    if bases:
        for s in db.scalars(select(TradeSignal).where(TradeSignal.base_item_norm.in_(bases))):
            sigs_by_key[(s.base_item_norm, s.variant_key)] = s

    items_out: List[Dict[str, Any]] = []
    for r in rows:
        item_lots = [l for l in lots_by_base.get(r.base_item_norm, []) if l.variant_key == r.variant_key]
        buys = sorted([l for l in item_lots if l.side == "buy"], key=lambda x: -x.price)
        sells = sorted([l for l in item_lots if l.side == "sell"], key=lambda x: x.price)
        sig = sigs_by_key.get((r.base_item_norm, r.variant_key))
        items_out.append(
            {
                "id": r.external_l2_id,
                "itemId": r.item_id,
                "name": r.name,
                "baseItem": r.base_item_norm,
                "variantKey": r.variant_key,
                "cat": r.category,
                "grade": r.grade,
                "icon": r.icon_url,
                "npcPrice": int(r.npc_price),
                "npcPriceVerified": bool(r.npc_price_verified),
                "lu4dbPrice": int(r.lu4db_price),
                "giranInfoPrice": int(r.giran_info_price or 0),
                "giranInfoMeta": r.giran_info_meta or None,
                "crystals": int(r.crystals),
                "minSell": int(sells[0].price) if sells else 0,
                "maxBuy": int(buys[0].price) if buys else 0,
                "lotsCount": len(item_lots),
                "signal": serialize_trade_signal(sig) if sig else None,
            }
        )

    return {"total": total, "page": page, "pageSize": page_size, "items": items_out}


def query_market_lots(
    db: Session,
    q: str = "",
    side: str = "all",
    include_outliers: bool = False,
    viewer_user_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    stmt = select(MarketLot).where(MarketLot.deleted_at.is_(None))
    if not include_outliers:
        stmt = stmt.where(MarketLot.backend_price_flag == "ok")
    if side in ("buy", "sell"):
        stmt = stmt.where(MarketLot.side == side)
    q_low = q.strip().lower()
    if q_low:
        like_expr = f"%{q_low}%"
        stmt = stmt.where(or_(MarketLot.base_item_norm.like(like_expr), MarketLot.seller_norm.like(like_expr)))
    if viewer_user_id:
        hidden_lot_ids = select(LotGoneVote.lot_id).where(LotGoneVote.user_id == viewer_user_id)
        stmt = stmt.where(MarketLot.id.notin_(hidden_lot_ids))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(MarketLot.observed_at.desc(), MarketLot.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "items": [serialize_market_lot(r) for r in rows],
    }


def query_signals(db: Session, limit: int = 100) -> Dict[str, Any]:
    rows = list(
        db.scalars(
            select(TradeSignal)
            .order_by(TradeSignal.interest_score.desc(), TradeSignal.flip_profit.desc(), TradeSignal.buy_pool_adena.desc())
            .limit(limit)
        )
    )
    return {"total": len(rows), "items": [serialize_trade_signal(r) for r in rows]}


def get_dashboard_stats(db: Session) -> Dict[str, Any]:
    catalog_cnt = int(db.scalar(select(func.count()).select_from(CatalogItem)) or 0)
    lots_cnt = int(
        db.scalar(
            select(func.count()).select_from(MarketLot).where(MarketLot.deleted_at.is_(None))
        )
        or 0
    )
    outlier_cnt = int(
        db.scalar(
            select(func.count())
            .select_from(MarketLot)
            .where(MarketLot.deleted_at.is_(None), MarketLot.backend_price_flag == "outlier")
        )
        or 0
    )
    priced_cnt = int(
        db.scalar(
            select(func.count(func.distinct(MarketLot.base_item_norm)))
            .where(MarketLot.deleted_at.is_(None), MarketLot.backend_price_flag == "ok")
        )
        or 0
    )
    active_sigs_cnt = int(
        db.scalar(
            select(func.count())
            .select_from(TradeSignal)
            .where(TradeSignal.signal_type.in_(("INSTANT_FLIP", "CRYSTAL_FLIP")))
        )
        or 0
    )
    mc_lots = list(
        db.scalars(
            select(MarketLot)
            .where(
                MarketLot.base_item_norm.in_(("mc (master coin)", "master coin", "mc")),
                MarketLot.deleted_at.is_(None),
                MarketLot.backend_price_flag == "ok",
                MarketLot.price >= 15_000,
                MarketLot.price <= 60_000,
            )
            .order_by(MarketLot.observed_at.desc())
            .limit(40)
        )
    )
    mc_sells = sorted([int(l.price) for l in mc_lots if l.side == "sell"])[:3]
    mc_buys = [int(l.price) for l in mc_lots if l.side == "buy"]
    if mc_sells:
        mc_rate = int(round(sum(mc_sells) / len(mc_sells)))
    elif mc_buys:
        mc_rate = max(mc_buys)
    else:
        mc_rate = 0

    tavern_total = int(db.scalar(select(func.count()).select_from(TavernLot)) or 0)
    tavern_active = int(
        db.scalar(select(func.count()).select_from(TavernLot).where(TavernLot.status == "active")) or 0
    )
    mobs_cnt = int(db.scalar(select(func.count()).select_from(Mob)) or 0)
    quests_cnt = int(db.scalar(select(func.count()).select_from(Quest)) or 0)
    return {
        "catalogCount": catalog_cnt,
        "lotsCount": lots_cnt,
        "outlierLotsCount": outlier_cnt,
        "pricedItemsCount": priced_cnt,
        "activeSignalsCount": active_sigs_cnt,
        "mcRate": mc_rate,
        "tavernActiveCount": tavern_active,
        "tavernTotalCount": tavern_total,
        "mobsCount": mobs_cnt,
        "questsCount": quests_cnt,
        "seq": broker.current_seq,
    }


def get_catalog_item_detail(db: Session, item_id: int) -> Optional[Dict[str, Any]]:
    ci = db.scalar(select(CatalogItem).where(CatalogItem.item_id == item_id))
    if ci is None:
        return None

    ings = [
        {"name": g.ingredient_name, "nameNorm": g.ingredient_name_norm, "qty": int(g.qty)}
        for g in db.scalars(
            select(CatalogCraftIngredient).where(CatalogCraftIngredient.product_item_id == ci.item_id)
        )
    ]
    lots = [
        serialize_market_lot(l)
        for l in db.scalars(
            select(MarketLot)
            .where(MarketLot.base_item_norm == ci.base_item_norm, MarketLot.deleted_at.is_(None))
            .order_by(MarketLot.observed_at.desc(), MarketLot.id.desc())
            .limit(80)
        )
    ]

    drop_rows = list(
        db.execute(
            select(MobDrop, Mob)
            .join(Mob, Mob.mob_id == MobDrop.mob_id)
            .where(MobDrop.item_name_norm == ci.base_item_norm)
            .order_by(MobDrop.chance.desc())
            .limit(60)
        )
    )
    spoil_mobs: List[Dict[str, Any]] = []
    drop_mobs: List[Dict[str, Any]] = []
    for md, mob in drop_rows:
        entry = {
            "mobId": mob.mob_id,
            "mob": mob.name,
            "lvl": int(mob.lvl),
            "loc": mob.loc,
            "hp": int(mob.hp),
            "chance": float(md.chance),
            "avgQty": float(md.avg_qty),
            "icon": mob.icon_url,
        }
        if md.kind == "spoil" and len(spoil_mobs) < 30:
            spoil_mobs.append(entry)
        elif md.kind == "drop" and len(drop_mobs) < 30:
            drop_mobs.append(entry)

    sig = db.scalar(
        select(TradeSignal).where(
            TradeSignal.base_item_norm == ci.base_item_norm,
            TradeSignal.variant_key == ci.variant_key,
        )
    )
    from app.services.base_search_service import (
        _build_price_maps,
        compute_craft_summary,
        estimate_rare_info,
    )

    base_prices, rare_prices, fallback_prices = _build_price_maps(db)
    craft_sum = compute_craft_summary(
        ings,
        base_prices,
        fallback_prices,
        craft_chance=ci.craft_chance,
        craft_output_qty=int(ci.craft_output_qty or 1),
    )
    bp = base_prices.get(ci.base_item_norm) or {}
    rp = rare_prices.get(ci.base_item_norm) or {}
    base_ref = int(bp.get("minSell") or bp.get("maxBuy") or bp.get("giranInfoPrice") or 0)
    craft_cost = int(craft_sum["expectedCraftCostAdena"] or craft_sum["craftCostAdena"]) if craft_sum else 0
    rare_info = estimate_rare_info(
        ci,
        base_price=base_ref,
        craft_cost=craft_cost,
        rare_live_sell=int(rp.get("minSell") or 0),
        rare_live_buy=int(rp.get("maxBuy") or 0),
    )
    return {
        "id": ci.external_l2_id,
        "itemId": ci.item_id,
        "name": ci.name,
        "baseItem": ci.base_item_norm,
        "variantKey": ci.variant_key,
        "cat": ci.category,
        "grade": ci.grade,
        "icon": ci.icon_url,
        "npcPrice": int(ci.npc_price),
        "npcPriceVerified": bool(ci.npc_price_verified),
        "lu4dbPrice": int(ci.lu4db_price),
        "crystals": int(ci.crystals),
        "craftChance": ci.craft_chance,
        "craftOutputQty": int(ci.craft_output_qty),
        "armorSetMeta": ci.armor_set_meta,
        "craftIngredients": ings,
        "craftSummary": craft_sum,
        "rareInfo": rare_info,
        "lots": lots,
        "spoilMobs": spoil_mobs,
        "dropMobs": drop_mobs,
        "signal": serialize_trade_signal(sig) if sig else None,
    }
