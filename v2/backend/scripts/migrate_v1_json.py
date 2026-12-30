"""Idempotent zero-downtime migration from legacy lu4_db*.json into v2 PostgreSQL/SQLite."""

import argparse
from datetime import datetime, timezone
import json
import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, select

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_HERE, ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import app.compat  # noqa: E402, F401
import db_split  # noqa: E402
from market_filters import deduplicate_catalog_items, is_broken_equipment_or_package_lot  # noqa: E402
from tavern_engine import detect_character_role, fix_catalog_item_category, is_equipment_category, parse_item_variant  # noqa: E402

from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.models import (  # noqa: E402
    ApiKey,
    Base,
    CatalogCraftIngredient,
    CatalogItem,
    GlobalResearchTask,
    Mob,
    MobDrop,
    MobSpawn,
    MarketLot,
    NpcShopPrice,
    PriceHistory,
    Promo,
    Quest,
    SyncMetadata,
    TavernLot,
    TavernLotItem,
    TradeSignal,
    User,
    UserClanBasket,
    UserFarmSession,
    UserPriceCorridor,
    UserQuestProgress,
    UserSetting,
    UserSignalHistory,
    UserTavernTaskPref,
    UserWatchlist,
)
from app.db.session import SessionLocal, configure_database, engine, ensure_v2_schema_upgrades  # noqa: E402


_CRYSTAL_NAMES = {
    "crystal: d-grade", "crystal (d-grade)",
    "crystal: c-grade", "crystal (c-grade)",
    "crystal: b-grade", "crystal (b-grade)",
    "crystal: a-grade", "crystal (a-grade)",
    "crystal: s-grade", "crystal (s-grade)",
}


def _ts_to_dt(raw_ts: Any) -> datetime:
    try:
        val = float(raw_ts or 0)
        if val > 10_000_000_000:
            val /= 1000.0
        if val > 1_000_000_000:
            return datetime.fromtimestamp(val, tz=timezone.utc)
    except (TypeError, ValueError):
        pass
    return datetime.now(timezone.utc)


def _iso_or_ts_to_dt(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, (int, float)):
        return _ts_to_dt(raw)
    s = str(raw).strip()
    if not s:
        return None
    if s.replace(".", "", 1).isdigit():
        return _ts_to_dt(float(s))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def load_legacy_bundle(db_path: str, spawns_path: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with open(db_path, "r", encoding="utf-8") as fh:
        db = json.load(fh)
    # Force-load split sidecars directly so lore/tavern are always hydrated read-only
    lore_p, tavern_p = db_split.get_sidecar_paths(db_path)
    if os.path.exists(lore_p):
        with open(lore_p, "r", encoding="utf-8") as lfh:
            lore_d = json.load(lfh)
        if isinstance(lore_d, dict):
            for k in db_split.LORE_KEYS:
                if lore_d.get(k):
                    db[k] = lore_d[k]
    if os.path.exists(tavern_p):
        with open(tavern_p, "r", encoding="utf-8") as tfh:
            tav_d = json.load(tfh)
        if isinstance(tav_d, dict) and tav_d.get("tavernLots"):
            db["tavernLots"] = tav_d["tavernLots"]

    spawns_data: Dict[str, Any] = {}
    if spawns_path is None:
        spawns_path = os.path.join(os.path.dirname(os.path.abspath(db_path)), "lu4_spawns.json")
    if spawns_path and os.path.exists(spawns_path):
        with open(spawns_path, "r", encoding="utf-8") as sfh:
            spawns_data = json.load(sfh)
    return db, spawns_data


def run_migration(
    db_path: str,
    target_db_url: Optional[str] = None,
    spawns_path: Optional[str] = None,
    create_keys: bool = False,
) -> Dict[str, Any]:
    if target_db_url:
        eng = configure_database(target_db_url)
    else:
        eng = engine

    Base.metadata.drop_all(bind=eng)
    Base.metadata.create_all(bind=eng)
    ensure_v2_schema_upgrades(eng)

    legacy, spawns_data = load_legacy_bundle(db_path, spawns_path=spawns_path)

    from app.db import session as sess_mod

    with sess_mod.SessionLocal() as db:
        # 1. Default Owner User (+ optional scoped API keys)
        admin = User(
            username="admin",
            display_name="LU4 Owner",
            role="admin",
            trust_score=1.0,
        )
        db.add(admin)
        db.flush()

        issued_keys: Dict[str, str] = {}
        if create_keys:
            hud_k = generate_api_key("lu4_hud")
            ext_k = generate_api_key("lu4_ext")
            db.add(
                ApiKey(
                    user_id=admin.id,
                    name="Owner Desktop HUD",
                    key_prefix=hud_k[:12],
                    key_hash=hash_api_key(hud_k),
                    scopes=["market:ingest", "settings:read"],
                    device_id="owner-hud",
                )
            )
            db.add(
                ApiKey(
                    user_id=admin.id,
                    name="Owner Tavern Extension",
                    key_prefix=ext_k[:12],
                    key_hash=hash_api_key(ext_k),
                    scopes=["tavern:ingest"],
                    device_id="owner-chrome",
                )
            )
            issued_keys = {"hud": hud_k, "extension": ext_k}

        # 2. Catalog + Craft Ingredients
        cat_raw = [dict(c) for c in (legacy.get("catalogItems") or []) if isinstance(c, dict) and c.get("name")]
        deduplicate_catalog_items(cat_raw)
        cat_by_low: Dict[str, CatalogItem] = {}
        craft_pairs: List[Tuple[CatalogItem, Dict[str, Any]]] = []

        for c in cat_raw:
            nm = str(c.get("name") or "").strip()
            nl = nm.lower()
            if not nm or nl in cat_by_low:
                continue
            eff_cat = fix_catalog_item_category(str(c.get("cat") or "Supplies"), nm)
            v_inf = parse_item_variant(
                str(c.get("baseItem") or nm),
                enchant=c.get("enchant", 0),
                sa=str(c.get("sa") or ""),
                augment=str(c.get("augment") or ""),
                rarity=str(c.get("rarity") or ""),
                cat=eff_cat,
            )
            ci_row = CatalogItem(
                external_l2_id=int(float(c.get("id") or 0) or 0),
                name=nm,
                name_norm=nl,
                base_item_norm=str(v_inf["baseItem"] or nm).strip().lower(),
                variant_key=str(v_inf["variantKey"] or "base").strip().lower(),
                is_variant_entry=bool(c.get("isVariantEntry")) or (
                    str(v_inf["variantKey"]) != "base" and is_equipment_category(eff_cat, str(v_inf["baseItem"]))
                ),
                enchant=int(v_inf["enchant"]),
                sa=str(v_inf["sa"]),
                augment=str(v_inf["augment"]),
                rarity=str(v_inf["rarity"]),
                rare_effect=str(c.get("rareEffect") or ""),
                category=eff_cat,
                is_equipment=is_equipment_category(eff_cat, str(v_inf["baseItem"])),
                grade=str(c.get("grade") or "NG"),
                icon_url=str(c.get("icon") or ""),
                npc_price=int(float(c.get("npcPrice") or 0) or 0),
                npc_price_verified=bool(c.get("npcPriceVerified")),
                crystals=int(float(c.get("crystals") or 0) or 0),
                lu4db_price=int(float(c.get("lu4dbPrice") or 0) or 0),
                ref_price=int(float(c.get("refPrice") or 0) or 0),
                ref_price_tier=str(c.get("refPriceTier") or ""),
                craft_chance=str(c.get("craftChance") or ""),
                craft_output_qty=max(1, int(float(c.get("craftOutputQty") or 1) or 1)),
                aliases=list(c.get("aliases") or []),
                armor_set_meta=c.get("setInfo") if isinstance(c.get("setInfo"), dict) else None,
            )
            db.add(ci_row)
            cat_by_low[nl] = ci_row
            for ing in (c.get("craftIngredients") or []):
                if isinstance(ing, dict) and ing.get("name"):
                    craft_pairs.append((ci_row, ing))

        db.flush()

        seen_ing: Set[Tuple[int, str]] = set()
        for ci_row, ing in craft_pairs:
            ing_nm = str(ing.get("name") or "").strip()
            ing_low = ing_nm.lower()
            k_ing = (ci_row.item_id, ing_low)
            if not ing_nm or k_ing in seen_ing:
                continue
            seen_ing.add(k_ing)
            db.add(
                CatalogCraftIngredient(
                    product_item_id=ci_row.item_id,
                    ingredient_name_norm=ing_low,
                    ingredient_name=ing_nm,
                    qty=max(1, int(float(ing.get("qty") or 1) or 1)),
                )
            )

        # 3. NPC Shop Prices
        seen_npc: Set[str] = set()
        for nm, rec in (legacy.get("npcShopPrices") or {}).items():
            if not isinstance(rec, dict):
                continue
            disp = str(rec.get("item") or nm or "").strip()
            nl = disp.lower()
            if not disp or nl in seen_npc:
                continue
            seen_npc.add(nl)
            ci_row = cat_by_low.get(nl)
            db.add(
                NpcShopPrice(
                    item_name_norm=nl,
                    display_name=disp,
                    item_id=ci_row.item_id if ci_row else None,
                    price=max(0, int(float(rec.get("price") or 0) or 0)),
                    mc_price=max(0, int(float(rec.get("mcPrice") or 0) or 0)),
                    currency=str(rec.get("currency") or "Adena")[:16],
                    untradeable=bool(rec.get("untradeable")),
                    crystals=max(0, int(float(rec.get("crystals") or 0) or 0)),
                    grade=str(rec.get("grade") or "NG")[:8],
                    category=str(rec.get("cat") or "Supplies")[:48],
                    source=str(rec.get("source") or "manual_npc")[:32],
                    derived_meta={k: rec[k] for k in ("sourceItem", "sourcePrice", "sourceCrystals", "derivedFrom") if k in rec} or None,
                )
            )

        # 4. Market Lots (strict 20-lot cap per item/variant/side, NO age deletion)
        grouped_lots: Dict[Tuple[str, str, str], Dict[str, Dict[str, Any]]] = {}
        seen_legacy_ids: Set[int] = set()
        for raw_lot in (legacy.get("marketData") or []):
            if not isinstance(raw_lot, dict):
                continue
            pr = int(float(raw_lot.get("price") or 0) or 0)
            if pr <= 0:
                continue
            nm = str(raw_lot.get("item") or "").strip()
            seller = str(raw_lot.get("seller") or "").strip()
            if not nm or not seller:
                continue
            base_low = str(raw_lot.get("baseItem") or nm).strip().lower()
            vkey = str(raw_lot.get("variantKey") or "base").strip().lower()
            side = "buy" if "buy" in str(raw_lot.get("type") or "sell").lower() else "sell"
            seller_low = seller.lower()
            ts_dt = _ts_to_dt(raw_lot.get("ts") or raw_lot.get("id"))
            bucket = grouped_lots.setdefault((base_low, vkey, side), {})
            prev = bucket.get(seller_low)
            if prev is None or ts_dt > prev["_dt"]:
                copy_l = dict(raw_lot)
                copy_l["_dt"] = ts_dt
                bucket[seller_low] = copy_l

        migrated_lots = 0
        for (base_low, vkey, side), seller_map in grouped_lots.items():
            ordered = sorted(seller_map.values(), key=lambda x: x["_dt"], reverse=True)[: settings.max_lots_per_item_side]
            for raw_lot in ordered:
                lid_raw = raw_lot.get("id")
                lid = int(lid_raw) if isinstance(lid_raw, int) or (isinstance(lid_raw, str) and lid_raw.isdigit()) else None
                if lid is not None:
                    if lid in seen_legacy_ids:
                        lid = None
                    else:
                        seen_legacy_ids.add(lid)
                ci_row = cat_by_low.get(base_low)
                flag = "outlier" if raw_lot.get("backendPriceFlag") == "outlier" else "ok"
                db.add(
                    MarketLot(
                        legacy_lot_id=lid,
                        item_id=ci_row.item_id if ci_row else None,
                        item_name=str(raw_lot.get("item") or "").strip()[:240],
                        base_item_norm=base_low[:220],
                        variant_key=vkey[:120],
                        enchant=max(0, min(25, int(float(raw_lot.get("enchant") or 0) or 0))),
                        sa=str(raw_lot.get("sa") or "")[:64],
                        augment=str(raw_lot.get("augment") or "")[:120],
                        rarity=str(raw_lot.get("rarity") or "")[:24],
                        rare_effect=str(raw_lot.get("rareEffect") or "")[:255],
                        category=str(raw_lot.get("cat") or (ci_row.category if ci_row else "Supplies"))[:48],
                        side=side,
                        price=max(1, int(float(raw_lot.get("price") or 1))),
                        qty=max(1, int(float(raw_lot.get("qty") or 1))),
                        seller=str(raw_lot.get("seller") or "")[:80],
                        seller_norm=str(raw_lot.get("seller") or "").strip().lower()[:80],
                        city=str(raw_lot.get("city") or "Глудіо")[:64],
                        note=str(raw_lot.get("note") or "")[:300],
                        source=str(raw_lot.get("source") or "tooltip")[:32],
                        is_direct_scan=str(raw_lot.get("source") or "").lower() in ("tooltip", "manual"),
                        crystals=max(0, int(float(raw_lot.get("crystals") or (ci_row.crystals if ci_row else 0) or 0))),
                        crystal_grade=str(raw_lot.get("crystalGrade") or (ci_row.grade if ci_row else ""))[:8],
                        npc_price=max(0, int(float(raw_lot.get("npcPrice") or (ci_row.npc_price if ci_row else 0) or 0))),
                        is_crystal_item=base_low in _CRYSTAL_NAMES,
                        backend_price_flag=flag,
                        is_broken=is_broken_equipment_or_package_lot(raw_lot),
                        observed_at=raw_lot["_dt"],
                        submitted_by_user_id=admin.id,
                    )
                )
                migrated_lots += 1

        # 5. Price History & Trade Signals
        for ph in (legacy.get("priceHistory") or []):
            if not isinstance(ph, dict) or not ph.get("item"):
                continue
            pr = int(float(ph.get("price") or 0) or 0)
            if pr <= 0:
                continue
            nm = str(ph.get("item")).strip()
            db.add(
                PriceHistory(
                    observed_at=_ts_to_dt(ph.get("ts")),
                    base_item_norm=str(ph.get("baseItem") or nm).strip().lower()[:220],
                    variant_key=str(ph.get("variantKey") or "base").strip().lower()[:120],
                    side="buy" if "buy" in str(ph.get("type") or "sell").lower() else "sell",
                    price=pr,
                    qty=max(1, int(float(ph.get("qty") or 1))),
                    seller_norm=str(ph.get("seller") or "?").strip().lower()[:80],
                    city=str(ph.get("city") or "Глудіо")[:64],
                    source=str(ph.get("source") or "tooltip")[:32],
                )
            )

        seen_sig_keys: Set[Tuple[str, str]] = set()
        for ts_row in (legacy.get("tradeSignals") or []):
            if not isinstance(ts_row, dict) or not ts_row.get("item"):
                continue
            nm = str(ts_row.get("item")).strip()
            v_inf = parse_item_variant(nm)
            k_sig = (str(v_inf["baseItem"] or nm).strip().lower(), str(v_inf["variantKey"] or "base").strip().lower())
            if k_sig in seen_sig_keys:
                continue
            seen_sig_keys.add(k_sig)
            db.add(
                TradeSignal(
                    base_item_norm=k_sig[0],
                    variant_key=k_sig[1],
                    item_name=nm[:240],
                    icon_url=str(ts_row.get("icon") or "")[:500],
                    signal_type=str(ts_row.get("signalType") or "BANK_BUYOUT")[:24],
                    interest_score=int(ts_row.get("interestScore") or 0),
                    interest_tier=str(ts_row.get("interestTier") or "")[:64],
                    fair_price=int(ts_row.get("fairPrice") or 0),
                    bank_buyout_price=int(ts_row.get("bankBuyoutPrice") or 0),
                    min_sell=int(ts_row.get("minSell") or 0),
                    max_buy=int(ts_row.get("maxBuy") or 0),
                    avg_sell=int(ts_row.get("avgSell") or 0),
                    buy_pool_qty=int(ts_row.get("buyPoolQty") or 0),
                    buy_pool_adena=int(ts_row.get("buyPoolAdena") or 0),
                    best_seller=ts_row.get("bestSeller"),
                    best_buyer=ts_row.get("bestBuyer"),
                    flip_profit=int(ts_row.get("flipProfit") or 0),
                    dump_discount_pct=int(ts_row.get("dumpDiscountPct") or 0),
                    action_text=str(ts_row.get("action") or "")[:400],
                    score=int(ts_row.get("score") or 0),
                )
            )

        # 6. Tavern Lots, Items & Research Tasks
        tavern_cnt = 0
        for tl in (legacy.get("tavernLots") or []):
            if not isinstance(tl, dict) or not tl.get("shopId"):
                continue
            sid = int(tl["shopId"])
            ev = dict(tl.get("evaluation")) if isinstance(tl.get("evaluation"), dict) else {}
            inv = list(tl.get("inventoryItems") or [])
            if "items" in ev:
                ev.pop("items", None)
            if inv and "itemsCount" not in ev:
                ev["itemsCount"] = len(inv)
            db.add(
                TavernLot(
                    shop_id=sid,
                    server_name=str(tl.get("server") or "Lu4 - Black")[:64],
                    race=str(tl.get("race") or "")[:48],
                    gender=str(tl.get("gender") or "")[:16],
                    chibi=str(tl.get("chibi") or "")[:64],
                    title=str(tl.get("title") or f"Lot {sid}")[:220],
                    main_class=str(tl.get("mainClass") or "")[:64],
                    role=str(tl.get("role") or detect_character_role(str(tl.get("title") or "")))[:64],
                    lvl=max(0, min(99, int(float(tl.get("lvl") or 0) or 0))),
                    subclasses=list(tl.get("subclasses") or []),
                    skills=list(tl.get("skills") or []),
                    mc_price=float(tl.get("mcPrice") or 0),
                    purchase_url=f"https://lu4.org/panel/market/purchase-character/{sid}",
                    status="sold" if str(tl.get("status") or "").lower() == "sold" else "active",
                    first_seen_at=_iso_or_ts_to_dt(tl.get("firstSeenAt")),
                    last_seen_at=_iso_or_ts_to_dt(tl.get("lastSeenAt")),
                    sold_at=_iso_or_ts_to_dt(tl.get("soldAt")),
                    note=str(tl.get("note") or "")[:300],
                    evaluation=ev or None,
                )
            )
            tavern_cnt += 1
            for it in inv:
                if not isinstance(it, dict) or not it.get("name"):
                    continue
                it_nm = str(it["name"]).strip()
                v_inf = parse_item_variant(
                    it_nm,
                    enchant=it.get("enchant", 0),
                    sa=str(it.get("sa") or ""),
                    augment=str(it.get("augment") or ""),
                    rarity=str(it.get("rarity") or ""),
                )
                db.add(
                    TavernLotItem(
                        shop_id=sid,
                        item_name=it_nm[:240],
                        base_item_norm=str(v_inf["baseItem"] or it_nm).strip().lower()[:220],
                        variant_key=str(v_inf["variantKey"] or "base")[:120],
                        enchant=max(0, min(25, int(v_inf["enchant"]))),
                        sa=str(v_inf["sa"])[:64],
                        augment=str(v_inf["augment"])[:120],
                        rarity=str(v_inf["rarity"])[:24],
                        grade=str(it.get("grade") or "NG")[:8],
                        tab=str(it.get("tab") or "other")[:32],
                        qty=max(1, int(float(it.get("qty") or 1) or 1)),
                        is_personal=bool(it.get("isPersonal")),
                        icon_file=str(it.get("iconFile") or "")[:255],
                    )
                )

        seen_tasks: Set[str] = set()
        for rt in (legacy.get("researchTasks") or []):
            if not isinstance(rt, dict) or not rt.get("item"):
                continue
            nm = str(rt["item"]).strip()
            nl = nm.lower()
            if nl in seen_tasks:
                continue
            seen_tasks.add(nl)
            db.add(
                GlobalResearchTask(
                    base_item_norm=nl,
                    item_name=nm[:240],
                    grade=str(rt.get("grade") or "NG")[:8],
                    category=str(rt.get("cat") or "Supplies")[:48],
                    tab=str(rt.get("tab") or "other")[:32],
                    priority_tier=int(rt.get("priorityTier") or 2),
                    consistent_count=int(rt.get("consistentCount") or 0),
                    needed_scans=int(rt.get("neededScans") or 3),
                    est_unit_price=int(rt.get("estUnitPrice") or 0),
                    tavern_count=int(rt.get("tavernCount") or 0),
                    sample_shop_ids=list(rt.get("shopIds") or []),
                )
            )

        # 7. Mobs, Drops & Spawns, Quests, Promos
        seen_mob_ids: Set[int] = set()
        mobs_cnt = 0
        for m in (legacy.get("mobs") or []):
            if not isinstance(m, dict) or not m.get("mob"):
                continue
            mid = int(m.get("id") or (900000 + mobs_cnt))
            if mid in seen_mob_ids:
                continue
            seen_mob_ids.add(mid)
            extra = {
                k: m[k]
                for k in ("locations", "route", "skills", "weakness", "huntSpots", "huntSpotsUk", "noPaTip", "saLevel", "questTitles")
                if k in m
            }
            db.add(
                Mob(
                    mob_id=mid,
                    name=str(m["mob"])[:160],
                    name_norm=str(m["mob"]).strip().lower()[:160],
                    lvl=max(1, min(99, int(float(m.get("lvl") or 1)))),
                    race=str(m.get("race") or "")[:64],
                    region=str(m.get("region") or "")[:80],
                    loc=str(m.get("loc") or "")[:160],
                    hp=max(0, int(float(m.get("hp") or 0) or 0)),
                    mp=max(0, int(float(m.get("mp") or 0) or 0)),
                    exp=max(0, int(float(m.get("exp") or 0) or 0)),
                    sp=max(0, int(float(m.get("sp") or 0) or 0)),
                    p_atk=max(0, int(float(m.get("pAtk") or 0) or 0)),
                    m_atk=max(0, int(float(m.get("mAtk") or 0) or 0)),
                    p_def=max(0, int(float(m.get("pDef") or 0) or 0)),
                    m_def=max(0, int(float(m.get("mDef") or 0) or 0)),
                    aggressive=bool(m.get("aggressive")),
                    respawn_sec=max(0, int(float(m.get("respawnSec") or 0) or 0)),
                    base_kills_per_hour=max(1, int(float(m.get("baseKillsPerHour") or 60) or 60)),
                    adena_drop=max(0, int(float(m.get("adenaDrop") or 0) or 0)),
                    icon_url=str(m.get("icon") or "")[:500],
                    image_url=str(m.get("image") or "")[:500],
                    wiki_url=str(m.get("wiki") or "")[:500],
                    extra_meta=extra,
                )
            )
            mobs_cnt += 1
            for kind_key in ("drop", "spoil"):
                for entry in (m.get(kind_key) or []):
                    if not isinstance(entry, dict) or not entry.get("item"):
                        continue
                    enm = str(entry["item"]).strip()
                    db.add(
                        MobDrop(
                            mob_id=mid,
                            kind=kind_key,
                            item_name=enm[:220],
                            item_name_norm=enm.lower()[:220],
                            grade=str(entry.get("grade") or "NG")[:8],
                            chance=float(entry.get("chance") or 0.0),
                            avg_qty=float(entry.get("avgQty") or 1.0),
                            icon_url=str(entry.get("icon") or "")[:500],
                        )
                    )

        db.flush()

        spawns_cnt = 0
        sp_map = spawns_data.get("map")
        if isinstance(sp_map, dict):
            db.add(SyncMetadata(key="spawns_map", value=sp_map))
        for raw_mid, pts in (spawns_data.get("spawns") or {}).items():
            if not str(raw_mid).isdigit() or not isinstance(pts, list):
                continue
            mid = int(raw_mid)
            if mid not in seen_mob_ids:
                continue
            for pt in pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    db.add(MobSpawn(mob_id=mid, x=float(pt[0]), y=float(pt[1])))
                    spawns_cnt += 1

        seen_qids: Set[int] = set()
        quests_cnt = 0
        for q in (legacy.get("quests") or []):
            if not isinstance(q, dict) or not q.get("name"):
                continue
            qid = int(q.get("id") or (800000 + quests_cnt))
            if qid in seen_qids:
                continue
            seen_qids.add(qid)
            extra_q = {k: q[k] for k in ("steps", "locations", "targetMobs", "recommended") if k in q}
            db.add(
                Quest(
                    quest_id=qid,
                    name=str(q["name"])[:220],
                    min_lvl=max(1, min(99, int(float(q.get("minLvl") or 1) or 1))),
                    max_lvl=max(1, min(99, int(float(q.get("maxLvl") or 85) or 85))),
                    lvl_range=str(q.get("lvl") or "")[:32],
                    town=str(q.get("town") or "")[:120],
                    start_npc=str(q.get("startNpc") or "")[:120],
                    is_repeatable=bool(q.get("isRepeatable")),
                    bounty_hunter_allowed=bool(q.get("bountyHunterAllowed", True)),
                    quest_type=str(q.get("type") or "")[:64],
                    reward=str(q.get("reward") or ""),
                    url=str(q.get("url") or "")[:500],
                    extra_meta=extra_q,
                )
            )
            quests_cnt += 1

        seen_codes: Set[str] = set()
        for p in (legacy.get("promos") or []):
            if not isinstance(p, dict) or not p.get("code"):
                continue
            code = str(p["code"]).strip()
            if code.lower() in seen_codes:
                continue
            seen_codes.add(code.lower())
            db.add(
                Promo(
                    streamer=str(p.get("streamer") or "")[:120],
                    code=code[:120],
                    reward=str(p.get("reward") or "")[:300],
                    status=str(p.get("status") or "active")[:48],
                )
            )

        # 8. Migrate Owner's Per-User Settings & Private Data (stripped of any raw tg_bot_token)
        raw_s = dict(legacy.get("settings") or {})
        tg_prefs = {k: v for k, v in raw_s.items() if k.startswith("tg_") and k not in ("tg_bot_token", "tg_chat_id", "tg_watchlist")}
        hud_prefs = {k: v for k, v in raw_s.items() if k.startswith(("hud_", "exp_", "spoil_", "capture_", "broker_", "chat_", "auto_", "show_"))}
        db.add(
            UserSetting(
                user_id=admin.id,
                market_city=str(raw_s.get("market_city") or "Глудіо")[:64],
                market_only_city=bool(raw_s.get("market_only_city", False)),
                market_max_age_hours=max(1, min(72, int(raw_s.get("market_max_age_hours") or 72))),
                new_seller_hours=max(1, min(72, int(raw_s.get("new_seller_hours") or 3))),
                min_signal_profit=max(0, int(raw_s.get("min_signal_profit") or 10000)),
                min_signal_pct=float(raw_s.get("min_signal_pct") or 8.0),
                craft_hints_enabled=bool(raw_s.get("craft_hints_enabled", True)),
                hud_prefs=hud_prefs,
                tg_enabled=bool(raw_s.get("tg_enabled", False)),
                tg_chat_linked=bool(raw_s.get("tg_chat_id")),
                tg_prefs=tg_prefs,
            )
        )

        for wl in (raw_s.get("tg_watchlist") or []):
            if isinstance(wl, dict) and wl.get("item"):
                inm = str(wl["item"]).strip()
                db.add(
                    UserWatchlist(
                        user_id=admin.id,
                        item_name_norm=inm.lower()[:220],
                        mode="Buy" if str(wl.get("mode") or "Sell").lower() == "buy" else "Sell",
                        item_name=inm[:220],
                        target_price=max(1, int(float(wl.get("targetPrice") or 1))),
                    )
                )

        for c_item, c_pair in (raw_s.get("price_corridors") or {}).items():
            if isinstance(c_pair, (list, tuple)) and len(c_pair) == 2:
                db.add(
                    UserPriceCorridor(
                        user_id=admin.id,
                        item_name_norm=str(c_item).strip().lower()[:220],
                        min_price=max(0, int(c_pair[0])),
                        max_price=max(int(c_pair[0]), int(c_pair[1])),
                    )
                )

        for qk, qv in (legacy.get("questProgress") or {}).items():
            db.add(UserQuestProgress(user_id=admin.id, quest_key=str(qk)[:120], payload={"value": qv}))

        for cb in (legacy.get("clanBasket") or []):
            if isinstance(cb, dict) and cb.get("item"):
                inm = str(cb["item"]).strip()
                db.add(
                    UserClanBasket(
                        user_id=admin.id,
                        item_name_norm=inm.lower()[:220],
                        item_name=inm[:220],
                        qty=max(1, int(float(cb.get("qty") or 1))),
                    )
                )

        sess_tr = legacy.get("sessionTracker")
        if isinstance(sess_tr, dict) and sess_tr:
            db.add(
                UserFarmSession(
                    user_id=admin.id,
                    mob_name=str(sess_tr.get("mobName") or "")[:160],
                    loc=str(sess_tr.get("loc") or "")[:160],
                    char_lvl=max(1, min(99, int(float(sess_tr.get("lvl") or 40) or 40))),
                    metrics=sess_tr,
                )
            )

        for sh in (legacy.get("signalHistory") or []):
            if not isinstance(sh, dict) or not sh.get("item"):
                continue
            db.add(
                UserSignalHistory(
                    user_id=admin.id,
                    recorded_at=_ts_to_dt(sh.get("ts")),
                    status="missed" if sh.get("status") == "missed" else "success",
                    kind="crystal" if sh.get("kind") == "crystal" else "flip",
                    item_name=str(sh["item"])[:240],
                    buy_price=max(0, int(float(sh.get("buyPrice") or 0) or 0)),
                    sell_price=max(0, int(float(sh.get("sellPrice") or 0) or 0)),
                    qty=max(1, int(float(sh.get("qty") or 1) or 1)),
                    profit_unit=int(float(sh.get("profitUnit") or 0) or 0),
                    total_profit=int(float(sh.get("totalProfit") or 0) or 0),
                    buy_seller=str(sh.get("buySeller") or "")[:80],
                    sell_buyer=str(sh.get("sellBuyer") or "")[:80],
                    note=str(sh.get("note") or "")[:300],
                )
            )

        for pref_k, pref_type in (
            ("tavernIgnoredItems", "ignored"),
            ("tavernDeferredItems", "deferred"),
        ):
            for it_nm in (legacy.get(pref_k) or []):
                s_nm = str(it_nm or "").strip().lower()
                if s_nm:
                    db.merge(UserTavernTaskPref(user_id=admin.id, base_item_norm=s_nm[:220], pref_type=pref_type))

        db.commit()

    return {
        "ok": True,
        "catalogItems": len(cat_by_low),
        "marketLots": migrated_lots,
        "tavernLots": tavern_cnt,
        "mobs": mobs_cnt,
        "spawns": spawns_cnt,
        "quests": quests_cnt,
        "issuedKeys": issued_keys,
    }


def sync_v1_tavern_into_v2(
    v1_tavern_path: str,
    target_db_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Idempotently merge missing/newer Tavern lots from v1 JSON (lu4_db_tavern.json) into v2 DB without deleting existing data."""
    if not os.path.exists(v1_tavern_path):
        raise FileNotFoundError(f"Source file not found: {v1_tavern_path}")
    with open(v1_tavern_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    src_lots = raw.get("tavernLots") if isinstance(raw, dict) else []
    if not isinstance(src_lots, list):
        src_lots = []

    from app.db import session as db_sess

    if target_db_url:
        try:
            db_sess.engine.dispose()
        except Exception:
            pass
        configure_database(target_db_url)
    Base.metadata.create_all(bind=db_sess.engine)
    ensure_v2_schema_upgrades(db_sess.engine)

    added = 0
    updated = 0
    skipped = 0

    with db_sess.SessionLocal() as db:
        existing_by_sid: Dict[int, TavernLot] = {
            int(r.shop_id): r for r in db.scalars(select(TavernLot))
        }
        for tl in src_lots:
            if not isinstance(tl, dict) or not tl.get("shopId"):
                continue
            sid = int(tl["shopId"])
            ev = dict(tl.get("evaluation")) if isinstance(tl.get("evaluation"), dict) else {}
            inv = list(tl.get("inventoryItems") or [])
            if "items" in ev:
                ev.pop("items", None)
            if inv and "itemsCount" not in ev:
                ev["itemsCount"] = len(inv)
            src_status = "sold" if str(tl.get("status") or "").lower() == "sold" else "active"
            src_skills = list(tl.get("skills") or [])
            src_gender = str(tl.get("gender") or "")[:16]
            src_chibi = str(tl.get("chibi") or "")[:64]

            ex = existing_by_sid.get(sid)
            if ex is None:
                lot_obj = TavernLot(
                    shop_id=sid,
                    server_name=str(tl.get("server") or "Lu4 - Black")[:64],
                    race=str(tl.get("race") or "")[:48],
                    gender=src_gender,
                    chibi=src_chibi,
                    title=str(tl.get("title") or f"Lot {sid}")[:220],
                    main_class=str(tl.get("mainClass") or "")[:64],
                    role=str(tl.get("role") or detect_character_role(str(tl.get("title") or "")))[:64],
                    lvl=max(0, min(99, int(float(tl.get("lvl") or 0) or 0))),
                    subclasses=list(tl.get("subclasses") or []),
                    skills=src_skills,
                    mc_price=float(tl.get("mcPrice") or 0),
                    purchase_url=f"https://lu4.org/panel/market/purchase-character/{sid}",
                    status=src_status,
                    first_seen_at=_iso_or_ts_to_dt(tl.get("firstSeenTs") or tl.get("firstSeenAt")),
                    last_seen_at=_iso_or_ts_to_dt(tl.get("lastSeenTs") or tl.get("lastSeenAt")),
                    sold_at=_iso_or_ts_to_dt(tl.get("soldTs") or tl.get("soldAt")),
                    note=str(tl.get("note") or "")[:300],
                    evaluation=ev or None,
                )
                db.add(lot_obj)
                existing_by_sid[sid] = lot_obj
                added += 1
                for it in inv:
                    if not isinstance(it, dict) or not it.get("name"):
                        continue
                    it_nm = str(it["name"]).strip()
                    v_inf = parse_item_variant(
                        it_nm,
                        enchant=it.get("enchant", 0),
                        sa=str(it.get("sa") or ""),
                        augment=str(it.get("augment") or ""),
                        rarity=str(it.get("rarity") or ""),
                    )
                    db.add(
                        TavernLotItem(
                            shop_id=sid,
                            item_name=it_nm[:240],
                            base_item_norm=str(v_inf["baseItem"] or it_nm).strip().lower()[:220],
                            variant_key=str(v_inf["variantKey"] or "base")[:120],
                            enchant=max(0, min(25, int(v_inf["enchant"]))),
                            sa=str(v_inf["sa"])[:64],
                            augment=str(v_inf["augment"])[:120],
                            rarity=str(v_inf["rarity"])[:24],
                            grade=str(it.get("grade") or "NG")[:8],
                            tab=str(it.get("tab") or "other")[:32],
                            qty=max(1, int(float(it.get("qty") or 1) or 1)),
                            is_personal=bool(it.get("isPersonal")),
                            icon_file=str(it.get("iconFile") or "")[:255],
                        )
                    )
            else:
                changed_ex = False
                if src_status == "sold" and ex.status != "sold":
                    ex.status = "sold"
                    if ex.sold_at is None:
                        ex.sold_at = _iso_or_ts_to_dt(tl.get("soldTs") or tl.get("soldAt"))
                    changed_ex = True
                if src_gender and not ex.gender:
                    ex.gender = src_gender
                    changed_ex = True
                if src_chibi and not ex.chibi:
                    ex.chibi = src_chibi
                    changed_ex = True
                if src_skills and not (isinstance(ex.skills, list) and len(ex.skills) > 0):
                    ex.skills = src_skills
                    changed_ex = True
                if ev and not ex.evaluation:
                    ex.evaluation = ev
                    changed_ex = True
                if changed_ex:
                    updated += 1
                else:
                    skipped += 1

        db.commit()
        total_v2 = int(db.scalar(select(func.count()).select_from(TavernLot)) or 0)

    return {
        "ok": True,
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "totalV2TavernLots": total_v2,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate legacy lu4_db.json to LU4 Black v2 SQL schema.")
    parser.add_argument(
        "--source",
        default=os.path.join(settings.legacy_app_dir, "lu4_db.json"),
        help="Path to source lu4_db.json",
    )
    parser.add_argument("--target", default=settings.database_url, help="SQLAlchemy target DATABASE_URL")
    parser.add_argument("--create-keys", action="store_true", help="Issue starter HUD and Extension API keys")
    args = parser.parse_args()

    res = run_migration(db_path=args.source, target_db_url=args.target, create_keys=bool(args.create_keys))
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
