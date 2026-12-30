"""
Shared Smart Price Sanity & Seller Filters for LU4 Black Market Intelligence.

Used identically by `lu4_hud_overlay.py`, `enrich_images_and_uk.py`, and `server.py`
to reject placeholder troll prices (e.g. 9,999,999a), OCR digit-shift errors, and
UI noise trader names before saving or computing arbitrage signals.
"""

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

_REF_BANDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ref_price_bands.json")
_REF_BANDS_CACHE: Optional[Dict[str, Tuple[int, int, int, str]]] = None
_REF_BANDS_MTIME: float = 0.0
_REF_BANDS_LAST_CHECK: float = 0.0


def _load_ref_price_bands() -> Dict[str, Tuple[int, int, int, str]]:
    """
    Lazily load wide reference price brackets (`ref_price_bands.json`) synced from public LU4 catalogs.
    Used STRICTLY for OCR glitch/order-of-magnitude sanity protection — NEVER for trading advice or signals.
    """
    global _REF_BANDS_CACHE, _REF_BANDS_MTIME, _REF_BANDS_LAST_CHECK
    now_mono = time.monotonic()
    if _REF_BANDS_CACHE is not None and (now_mono - _REF_BANDS_LAST_CHECK) < 5.0:
        return _REF_BANDS_CACHE
    _REF_BANDS_LAST_CHECK = now_mono
    try:
        if not os.path.exists(_REF_BANDS_PATH):
            return {}
        mt = os.path.getmtime(_REF_BANDS_PATH)
        if _REF_BANDS_CACHE is not None and mt == _REF_BANDS_MTIME:
            return _REF_BANDS_CACHE
        with open(_REF_BANDS_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        parsed: Dict[str, Tuple[int, int, int, str]] = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, (list, tuple)) and len(v) >= 3:
                    try:
                        lo = max(1, int(v[0]))
                        hi = max(lo, int(v[1]))
                        med = max(0, int(v[2]))
                        tier = str(v[3]) if len(v) >= 4 else ""
                        parsed[str(k).strip().lower()] = (lo, hi, med, tier)
                    except (TypeError, ValueError):
                        continue
        _REF_BANDS_CACHE = parsed
        _REF_BANDS_MTIME = mt
        return parsed
    except Exception:
        return _REF_BANDS_CACHE or {}


def get_reference_price_band(item_name: str) -> Optional[Tuple[int, int, int, str]]:
    """Return `(safe_lo, safe_hi, ref_median, tier_label)` for an item if known, else None."""
    low = str(item_name or "").strip().lower()
    if not low:
        return None
    return _load_ref_price_bands().get(low)


ITEM_PRICE_CORRIDORS: Dict[str, Tuple[int, int]] = {
    "proof of loyalty": (15_000, 300_000),
    "mc (master coin)": (10_000, 150_000),
    "varnish": (50, 5_000),
    "animal skin": (30, 3_500),
    "animal bone": (80, 6_000),
    "iron ore": (30, 3_500),
    "coal": (50, 5_000),
    "charcoal": (50, 5_000),
    "stem": (30, 3_500),
    "suede": (50, 5_000),
    "thread": (30, 3_500),
    "cord": (50, 4_000),
    "leather": (200, 12_000),
    "steel": (400, 25_000),
    "cokes": (300, 18_000),
    "coarse bone powder": (1_000, 45_000),
    "stone of purity": (1_000, 55_000),
    "oriharukon ore": (800, 35_000),
    "mithril ore": (100, 8_000),
    "adamantite nugget": (500, 30_000),
    "high-grade suede": (500, 60_000),
    "crafted leather": (1_500, 60_000),
    "varnish of purity": (5_000, 250_000),
    "synthetic cokes": (2_000, 90_000),
    "compound braid": (300, 30_000),
    "durable metal plate": (1_000, 60_000),
    "mithril alloy": (10_000, 350_000),
    "asofe": (1_500, 85_000),
    "thons": (800, 55_000),
    "enria": (3_000, 130_000),
    "mold glue": (300, 18_000),
    "mold lubricant": (500, 35_000),
    "mold hardener": (15_000, 500_000),
    "silver nugget": (40, 6_000),
    "metallic fiber": (80, 8_000),
    "metallic thread": (100, 15_000),
    "metal hardener": (1_500, 70_000),
    "silver mold": (5_000, 200_000),
    "steel mold": (500, 30_000),
    "blacksmith's frame": (5_000, 350_000),
    "crystal (d-grade)": (50, 2_500),
    "crystal (c-grade)": (300, 10_000),
    "crystal (b-grade)": (1_000, 35_000),
    "crystal (a-grade)": (2_000, 80_000),
    "crystal (s-grade)": (5_000, 150_000),
    "soulshot: d-grade": (2, 40),
    "soulshot: c-grade": (5, 70),
    "greater healing potion": (100, 8_000),
    "greater antidote": (20, 6_000),
}

BAD_SELLER_SUBSTRS: Tuple[str, ...] = (
    "gludioshop",
    "gludiotrader",
    "priceadena",
    "vatestore",
    "privat",
    "store-sell",
    "store-buy",
    "itemsonsale",
    "npc_",
    "npc ",
)

BARE_INVALID_ITEM_NAMES = {
    "__",
    "pee",
    "wei",
    "weig",
    "buy",
    "sell",
    "store",
    "price",
    "adena",
    "weight",
    "necklace",
    "earring",
    "earrirg",
    "ea rring",
    "ring",
    "helmet",
    "shield",
    "armor",
    "weapon",
    "accessory",
    "spellbook",
    "spellbook:",
    "recipe",
    "recipe:",
    "scroll",
    "scroll:",
    "blessed scroll: enchant",
    "blessed scroll",
    "enter to chat",
    "assist manager",
    "detailed info",
    "sell refund",
    "decline",
    "refund",
    "headgear",
    "humans",
    "please",
    "woodroi",
    "broad5vord",
}

_VALID_COLON_ITEM_PREFIXES: Tuple[str, ...] = (
    "recipe",
    "spellbook",
    "amulet",
    "scroll",
    "blessed scroll",
    "soulshot",
    "spiritshot",
    "blessed spiritshot",
    "compressed package of soulshots",
    "compressed package of spiritshots",
    "compressed package of blessed spiritshots",
    "blueprint",
    "crystal",
    "dye",
    "greater dye",
    "talisman",
)

_GARBAGE_ITEM_SUBSTRS: Tuple[str, ...] = (
    "if you let",
    "adena if",
    "enter to chat",
    "assist manager",
    "detailed info",
    "sell refund",
    "you obtained",
    "clan member",
    "can someone",
    "of nightm ",
    "of nightn",
    " wts ",
    " wtb ",
    " wtt ",
)


def is_plausible_item_name(name: str) -> bool:
    """
    Validate that an extracted tooltip/store string is a real Lineage 2 item name,
    rejecting chat bleed ('TobinFrost: WTT...'), description/chat fragments ('n adena if you let me'),
    UI buttons ('Assist Manager', 'Enter to Chat'), and truncated column clips ('Sealed Helm of Nightm').
    """
    raw = str(name or "").strip()
    if not raw:
        return False
    core = re.sub(r"^\+\s*\d{1,2}\s+", "", raw).strip()
    core_no_rar = re.sub(r"\s*\[[^\]]+\]\s*$", "", core).strip()
    low = core_no_rar.lower()
    if len(core_no_rar) < 3 or len(core_no_rar) > 85:
        return False
    if low in BARE_INVALID_ITEM_NAMES or core_no_rar.endswith(":"):
        return False
    # Every valid L2 item (English or Ukrainian) begins with an uppercase letter (or digit for rare event boxes)
    first_ch = core_no_rar[0]
    if first_ch.isalpha() and first_ch.islower():
        return False
    # Reject clipped 'Nightm' at end of string (from truncated 'Nightmare' in Broker column)
    if low.endswith("of nightm") or low.endswith("of nightn"):
        return False
    padded = f" {low} "
    if any(bad in padded for bad in _GARBAGE_ITEM_SUBSTRS):
        return False
    if ":" in core_no_rar:
        before_colon = core_no_rar.split(":", 1)[0].strip().lower()
        if not any(before_colon == p or before_colon.endswith(p) for p in _VALID_COLON_ITEM_PREFIXES):
            return False
    return True


def is_broken_equipment_or_package_lot(lot: Optional[Dict[str, Any]]) -> bool:
    """
    Detect Package-Sale dummy placeholders ('3a Gloves of Seal', '1a +3 Majestic Circlet'),
    OCR digit-dropped gear prices ('602a Glaive' with 2561 crystals), bare truncated item names
    ('Spellbook:', 'Necklace'), chat/UI garbage ('n adena if you let me'), or impossible stacked quantities.
    """
    if not isinstance(lot, dict):
        return True
    nm = str(lot.get("item") or lot.get("baseItem") or "").strip()
    low = nm.lower()
    if ("item" in lot or "baseItem" in lot) and (not low or not is_plausible_item_name(nm)):
        return True
    try:
        pr = int(float(lot.get("price") or 0))
    except (TypeError, ValueError):
        return True
    if pr <= 0:
        return True
    try:
        cry = int(float(lot.get("crystals") or 0))
    except (TypeError, ValueError):
        cry = 0
    try:
        npc_p = int(float(lot.get("npcPrice") or 0))
    except (TypeError, ValueError):
        npc_p = 0
    try:
        qty = max(1, int(float(lot.get("qty") or 1)))
    except (TypeError, ValueError):
        qty = 1

    if cry > 0:
        # Non-stackable crystallizable equipment cannot stack >20 in a store slot or sell below 50a/crystal
        if qty > 20:
            return True
        if pr < max(1000, cry * 50):
            return True
    if npc_p >= 10_000 and pr < max(1000, int(npc_p * 0.05)):
        return True
    return False

_RESERVED_SELLER_WORDS = {
    "unknown",
    "private",
    "store",
    "adena",
    "price",
    "buy",
    "sell",
    "items",
    "sale",
    "purchase",
    "list",
    "weight",
    "quantity",
    "total",
    "unit",
    "all",
    "for",
    "on",
    "ok",
    "cancel",
    "broker",
    "results",
    "currency",
    "none",
    "null",
    "for_sale",
    "items_on_sale",
}

_TROLL_PRICES = {999_999, 9_999_999, 99_999_999, 999_999_999}


def is_valid_market_seller(seller: str) -> bool:
    """Return True if trader nickname looks like a real player and not UI/store noise."""
    cleaned = str(seller or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 22:
        return False
    low = cleaned.lower()
    if cleaned.isdigit() or low in _RESERVED_SELLER_WORDS:
        return False
    if any(bad in low for bad in BAD_SELLER_SUBSTRS):
        return False
    return bool(re.fullmatch(r"[A-Za-zА-Яа-яІіЇїЄєҐґ0-9_.\-]+", cleaned))


def is_direct_store_scan(lot: Optional[Dict[str, Any]]) -> bool:
    """Return True if a marketData entry was captured directly from an in-game Private Store tooltip or manual entry."""
    if not isinstance(lot, dict):
        return False
    src = str(lot.get("source") or "").strip().lower()
    if src in ("tooltip", "manual"):
        return True
    if lot.get("is_tooltip"):
        return True
    note_low = str(lot.get("note") or "").lower()
    return ("тултіп" in note_low) or ("f8" in note_low) or ("ручне" in note_low)


def is_sane_market_price(
    item_name: str,
    price: Any,
    qty: Any = 1,
    cat: str = "",
    grade: str = "",
    npc_price: Any = 0,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
    is_direct_scan: bool = False,
) -> Tuple[bool, str]:
    """
    Validate that an observed price falls within realistic economic bounds for LU4 Black.
    Direct in-game Private Store tooltip scans (`is_direct_scan=True`) are ALWAYS accepted into
    the database as long as price > 0 and item name is valid — outlier analysis happens AFTER
    storage via `filter_statistical_outliers` and 3-price confidence clustering.
    Returns (is_sane, reason_if_rejected).
    """
    try:
        pr = int(float(price or 0))
    except (TypeError, ValueError):
        return (False, "некоректне число")
    if pr <= 0:
        return (False, "ціна <= 0")

    item_low = str(item_name or "").strip().lower()
    if not item_low or item_low.startswith("(") or "million adena" in item_low or "for each" in item_low:
        return (False, "службовий рядок")

    if is_direct_scan:
        return (True, "")

    try:
        q = max(1, int(float(qty or 1)))
    except (TypeError, ValueError):
        q = 1
    try:
        npc_p = max(0, int(float(npc_price or 0)))
    except (TypeError, ValueError):
        npc_p = 0

    cat_norm = str(cat or "").strip()
    grade_norm = str(grade or "").strip().upper()

    corridor_pair: Optional[Tuple[int, int]] = None
    if custom_corridors:
        raw_c = custom_corridors.get(item_low)
        if raw_c is None:
            for ck, cv in custom_corridors.items():
                if str(ck).strip().lower() == item_low:
                    raw_c = cv
                    break
        if isinstance(raw_c, (list, tuple)) and len(raw_c) == 2:
            corridor_pair = (int(raw_c[0]), int(raw_c[1]))
    if corridor_pair is None and item_low in ITEM_PRICE_CORRIDORS:
        corridor_pair = ITEM_PRICE_CORRIDORS[item_low]
    if corridor_pair is not None:
        lo, hi = corridor_pair
        if not (lo <= pr <= hi):
            return (False, f"поза коридором {lo:,}-{hi:,}a")
        return (True, "")

    # Tiny starter glitches on stackable basics
    if item_low == "varnish" and pr <= 100 and q <= 1:
        return (False, "сміттєва ціна <= 100a")
    if item_low == "cord" and pr <= 20 and q <= 2:
        return (False, "сміттєва ціна <= 20a")

    # Universal placeholder / meme price guard (e.g. 9,999,999a showcase stores)
    if pr in _TROLL_PRICES:
        return (False, f"заглушка {pr:,}a")

    # Synced LU4 catalog reference order-of-magnitude band (e.g., Superior-Grade Life Stone 1.6M-540M!)
    # Checked BEFORE generic category/9.999M ceilings so legitimately expensive items pass straight to main DB.
    ref_band = _load_ref_price_bands().get(item_low)
    if ref_band is not None:
        r_lo, r_hi, _r_med, _r_tier = ref_band
        if r_lo <= pr <= r_hi:
            return (True, "")
        return (False, f"поза орієнтовним діапазоном {r_lo:,}-{r_hi:,}a")

    high_value_kw = (
        "life stone", "chest", "box", "sealed", "rare", "epic", "core", "orfen",
        "ant queen", "zaken", "baium", "antharas", "valakas", "frintezza",
        "enchant", "scroll", "recipe", "spellbook", "certificate", "blueprint",
    )
    is_high_value = (
        (grade_norm in ("B", "A", "S") and cat_norm in ("Accessory", "Weapon", "Armor"))
        or any(kw in item_low for kw in high_value_kw)
    )
    if pr >= 9_999_000 and not is_high_value:
        return (False, f"нереалістична ціна >= 9.999M ({pr:,}a)")
    if pr >= 2_000_000_000:
        return (False, f"перевищує 2B ({pr:,}a)")

    # Category & grade ceilings (for items without a synced ref_band)
    if cat_norm in ("Crafting", "Supplies", "Alchemy") and not any(
        kw in item_low for kw in ("chest", "life stone", "box", "enchant", "scroll", "certificate")
    ):
        if pr > 1_500_000:
            return (False, f"стеля категорії {cat_norm} > 1.5M")
        if npc_p > 0 and pr >= 500_000 and pr > max(300_000, npc_p * 250):
            return (False, f"перевищує x250 від NPC-ціни ({npc_p:,}a)")

    if (
        grade_norm == "NG"
        and cat_norm in ("Armor", "Weapon", "Accessory")
        and not any(kw in item_low for kw in ("chest", "life stone", "gemstone", "box", "sealed"))
        and pr > 250_000
    ):
        return (False, f"стеля NG спорядження > 250k ({pr:,}a)")

    if grade_norm == "D" and cat_norm in ("Armor", "Weapon", "Accessory") and pr > 2_500_000:
        return (False, f"стеля D спорядження > 2.5M ({pr:,}a)")

    if grade_norm in ("C", "B", "A", "S") and cat_norm in ("Weapon", "Armor") and pr < 15_000:
        return (False, f"підозріло низька ціна для {grade_norm}-грейду ({pr:,}a)")

    return (True, "")


def filter_statistical_outliers(
    buys: List[Dict[str, Any]],
    sells: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Symmetric statistical outlier guard for a single item's Buy and Sell lists.
    Rejects both starter/glitch lowballs and 3x+ sky-high typo/showcase spikes.
    Returns (clean_buys_desc, clean_sells_asc).
    """
    b_sorted = sorted(
        buys,
        key=lambda r: (int(float(r.get("price") or 0)), int(float(r.get("qty") or 1))),
        reverse=True,
    )
    s_sorted = sorted(
        sells,
        key=lambda r: (int(float(r.get("price") or 0)), -int(float(r.get("qty") or 1))),
    )

    med_buy = (
        int(float(b_sorted[len(b_sorted) // 2].get("price") or 0))
        if len(b_sorted) >= 2
        else (int(float(b_sorted[0].get("price") or 0)) if b_sorted else 0)
    )
    med_sell = (
        int(float(s_sorted[len(s_sorted) // 2].get("price") or 0))
        if len(s_sorted) >= 2
        else (int(float(s_sorted[0].get("price") or 0)) if s_sorted else 0)
    )

    # First strip absurdly high Buy spikes / meme placeholders / broken package lots
    pre_buys: List[Dict[str, Any]] = []
    for b in b_sorted:
        if is_broken_equipment_or_package_lot(b):
            continue
        bp = int(float(b.get("price") or 0))
        if len(b_sorted) >= 2 and bp in _TROLL_PRICES and med_buy > 0 and bp > med_buy * 3.0:
            continue
        if len(b_sorted) >= 3 and med_buy > 0 and bp > med_buy * 3.0:
            continue
        if len(s_sorted) >= 2 and med_sell > 0 and bp > med_sell * 2.5:
            continue
        pre_buys.append(b)

    top_buy_p = int(float(pre_buys[0].get("price") or 0)) if pre_buys else 0
    clean_buys = [
        b for b in pre_buys
        if top_buy_p == 0 or int(float(b.get("price") or 0)) >= int(top_buy_p * 0.45)
    ]

    ref_b = int(float(clean_buys[0].get("price") or 0)) if clean_buys else 0
    s_valid = [s for s in s_sorted if not is_broken_equipment_or_package_lot(s)]
    med_sell = (
        int(float(s_valid[len(s_valid) // 2].get("price") or 0))
        if len(s_valid) >= 2
        else (int(float(s_valid[0].get("price") or 0)) if s_valid else 0)
    )
    clean_sells: List[Dict[str, Any]] = []
    for s in s_valid:
        sp = int(float(s.get("price") or 0))
        sq = int(float(s.get("qty") or 1))
        if len(s_valid) >= 2 and sp in _TROLL_PRICES and med_sell > 0 and sp > med_sell * 3.0:
            continue
        if ref_b > 0 and sp < int(ref_b * 0.45):
            continue
        if len(s_valid) > 1 and med_sell > 0 and sp < int(med_sell * 0.25) and sq <= 2:
            continue
        if ref_b > 0 and sp > max(int(ref_b * 3.5), ref_b + 100_000):
            continue
        if len(s_sorted) >= 2 and med_sell > 0 and sp > int(med_sell * 3.5):
            continue
        clean_sells.append(s)

    return (clean_buys, clean_sells)


def compute_instant_crystal_exit(
    crystals: int,
    buy_lots: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Calculate guaranteed HERE-AND-NOW instant buyout revenue for `crystals` against live `Buy` orders ONLY.
    NEVER uses hardcoded fallback prices or Sell listings (which may sit unsold for days).
    Walks live Buy orders from highest price down, respecting each buyer's `qty` cap so a tiny
    1-crystal bait Buy order can never inflate revenue for a 200+ crystal armor piece.
    Returns None if no valid live Buy order exists.
    """
    cry_cnt = int(crystals or 0)
    if cry_cnt <= 0 or not buy_lots:
        return None
    ordered_buys = sorted(
        (
            b for b in buy_lots
            if isinstance(b, dict) and int(float(b.get("price") or 0)) > 0
        ),
        key=lambda r: (int(float(r.get("price") or 0)), int(float(r.get("qty") or 1))),
        reverse=True,
    )
    if not ordered_buys:
        return None

    remaining = cry_cnt
    instant_revenue = 0
    dump_qty = 0
    total_buy_pool = 0
    for b in ordered_buys:
        bp = int(float(b.get("price") or 0))
        bq = max(1, int(float(b.get("qty") or 1)))
        total_buy_pool += bq
        if remaining > 0:
            take = min(remaining, bq)
            instant_revenue += take * bp
            dump_qty += take
            remaining -= take

    if dump_qty <= 0 or instant_revenue <= 0:
        return None

    top_buyer = ordered_buys[0]
    eff_unit = int(round(instant_revenue / float(dump_qty)))
    return {
        "revenue": instant_revenue,
        "unit_price": eff_unit,
        "top_buy_price": int(float(top_buyer.get("price") or 0)),
        "top_buyer": top_buyer,
        "dump_qty": dump_qty,
        "buy_pool_qty": total_buy_pool,
        "fully_covered": dump_qty >= cry_cnt,
    }


MAX_LOTS_PER_ITEM_SIDE = 20
SIGNAL_MAX_AGE_HOURS = 72.0

_CRYSTAL_ITEM_META_BY_GRADE: Dict[str, Tuple[str, int]] = {
    "D": ("Crystal (D-Grade)", 1458),
    "C": ("Crystal (C-Grade)", 1459),
    "B": ("Crystal (B-Grade)", 1460),
    "A": ("Crystal (A-Grade)", 1461),
    "S": ("Crystal (S-Grade)", 1462),
}


def _lot_timestamp_sec(lot: Dict[str, Any]) -> float:
    try:
        ts = float(lot.get("ts") or 0)
        if ts > 0:
            return ts
    except (TypeError, ValueError):
        pass
    try:
        eid = int(float(lot.get("id") or 0))
        if eid > 1_000_000_000_000:
            return eid / 1000.0
    except (TypeError, ValueError):
        pass
    return 0.0


def prune_excess_lots_per_item(
    market_data: List[Dict[str, Any]],
    max_per_item_side: int = MAX_LOTS_PER_ITEM_SIDE,
) -> int:
    """
    Never delete scanned lots by age!
    Only when a single `(baseItem, variantKey, Buy/Sell)` group exceeds `max_per_item_side` (default 20),
    evict ONLY the oldest excess lot(s) in-place so the newest 20 remain.
    Returns number of evicted excess lots.
    """
    if not isinstance(market_data, list) or max_per_item_side <= 0:
        return 0
    groups: Dict[Tuple[str, str, str], List[Tuple[float, int]]] = {}
    for idx, lot in enumerate(market_data):
        if not isinstance(lot, dict):
            continue
        base_low = str(lot.get("baseItem") or lot.get("item") or "").strip().lower()
        if not base_low:
            continue
        vkey = str(lot.get("variantKey") or "base").strip().lower()
        ltype = "buy" if "buy" in str(lot.get("type") or "").strip().lower() else "sell"
        groups.setdefault((base_low, vkey, ltype), []).append((_lot_timestamp_sec(lot), idx))

    drop_indices: set = set()
    for rows in groups.values():
        if len(rows) <= max_per_item_side:
            continue
        # Sort newest first (ts desc, lower list index first for tie-break), evict oldest beyond cap
        rows.sort(key=lambda pair: (-pair[0], pair[1]))
        for _ts, drop_idx in rows[max_per_item_side:]:
            drop_indices.add(drop_idx)

    if not drop_indices:
        return 0
    kept = [lot for idx, lot in enumerate(market_data) if idx not in drop_indices]
    market_data[:] = kept
    return len(drop_indices)


def compute_cheapest_npc_crystal_prices(db: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """
    Calculate the cheapest NPC-store crystallization cost per crystal for each grade (D/C/B/A/S)
    from verified `npcShopPrices` gear (ignoring obvious OCR price glitches via median band).
    Informational NPC shop price ONLY — crystallization arbitrage signals STILL require live `Buy` orders!
    """
    import math

    npc_map = db.get("npcShopPrices") if isinstance(db.get("npcShopPrices"), dict) else {}
    cats = db.get("catalogItems") if isinstance(db.get("catalogItems"), list) else []
    cat_by_low: Dict[str, Dict[str, Any]] = {
        str(c.get("name") or "").strip().lower(): c
        for c in cats
        if isinstance(c, dict) and c.get("name")
    }

    by_grade: Dict[str, List[Tuple[float, int, int, str]]] = {}
    for name, rec in npc_map.items():
        if not isinstance(rec, dict):
            continue
        if str(rec.get("source") or "") == "npc_crystal_calc":
            continue
        if str(rec.get("currency") or "Adena").upper() == "MC":
            continue
        pr = int(float(rec.get("price") or 0))
        ci = cat_by_low.get(str(name).strip().lower(), {})
        cr = int(float(rec.get("crystals") or ci.get("crystals") or 0))
        gr = str(rec.get("grade") or ci.get("grade") or "").strip().upper()
        if pr > 0 and cr > 0 and gr in _CRYSTAL_ITEM_META_BY_GRADE:
            by_grade.setdefault(gr, []).append((pr / float(cr), pr, cr, str(name)))

    out: Dict[str, Dict[str, Any]] = {}
    for gr, rows in by_grade.items():
        if not rows:
            continue
        rows.sort(key=lambda r: r[0])
        if len(rows) >= 3:
            med = rows[len(rows) // 2][0]
            clean = [r for r in rows if med * 0.65 <= r[0] <= med * 2.0]
            if clean:
                rows = clean
        best_ratio, best_pr, best_cr, best_name = rows[0]
        unit_price = int(math.ceil(best_ratio))
        if unit_price <= 0:
            continue
        cry_name, cry_id = _CRYSTAL_ITEM_META_BY_GRADE[gr]
        out[cry_name] = {
            "item": cry_name,
            "id": cry_id,
            "price": unit_price,
            "mcPrice": 0,
            "currency": "Adena",
            "untradeable": False,
            "crystals": 0,
            "cat": "Crafting",
            "grade": gr,
            "source": "npc_crystal_calc",
            "sourceItem": best_name,
            "sourcePrice": best_pr,
            "sourceCrystals": best_cr,
            "derivedFrom": f"з NPC: {best_name} ({best_pr:,}a / {best_cr} Cry {gr})",
        }
    return out


def is_seat_holder_outlier_lot(
    lot: Dict[str, Any],
    catalog_meta: Optional[Dict[str, Any]] = None,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
) -> Tuple[bool, str]:
    """
    Detect seat-holder / placeholder Private Store prices on +0 base items
    (e.g. players setting absurdly high Sell or tiny Buy prices just to hold a spot on the square),
    even when fewer than 3 lots exist for an item.
    Never deletes lots — used solely to tag `backendPriceFlag='outlier'`.
    """
    if not isinstance(lot, dict):
        return (True, "некоректний запис")
    vkey = str(lot.get("variantKey") or "base").strip().lower()
    enchant = int(float(lot.get("enchant") or 0) or 0)
    sa = str(lot.get("sa") or "").strip()
    augment = str(lot.get("augment") or "").strip()
    rarity = str(lot.get("rarity") or "").strip()
    if vkey not in ("", "base") or enchant != 0 or sa or augment or rarity:
        return (False, "")

    if is_broken_equipment_or_package_lot(lot):
        return (True, "пакетний або пошкоджений лот")

    try:
        pr = int(float(lot.get("price") or 0))
    except (TypeError, ValueError):
        pr = 0
    if pr <= 0:
        return (True, "ціна <= 0")

    cat_meta = catalog_meta if isinstance(catalog_meta, dict) else {}
    base_name = str(lot.get("baseItem") or lot.get("item") or "").strip()
    base_low = base_name.lower()
    qty = int(float(lot.get("qty") or 1) or 1)
    cat = str(lot.get("cat") or cat_meta.get("cat") or "").strip()
    grade = str(lot.get("crystalGrade") or cat_meta.get("grade") or "").strip().upper()
    npc_p = int(float(lot.get("npcPrice") or cat_meta.get("npcPrice") or 0) or 0)
    side_is_buy = "buy" in str(lot.get("type") or "").strip().lower()

    sane, sane_reason = is_sane_market_price(
        base_name,
        pr,
        qty=qty,
        cat=cat,
        grade=grade,
        npc_price=npc_p,
        custom_corridors=custom_corridors,
        is_direct_scan=False,
    )
    if not sane:
        return (True, sane_reason or "поза межами адекватних цін")

    if not side_is_buy and cat in ("Crafting", "Supplies", "Consumable", "Material") and pr >= 5_000_000:
        return (True, "заглушка ресурсу >=5kk")

    band = _load_ref_price_bands().get(base_low)
    band_med = int(band[2]) if band and len(band) >= 3 else 0
    ref_p = int(float(cat_meta.get("lu4dbPrice") or cat_meta.get("refPrice") or band_med or 0) or 0)
    if ref_p >= 20:
        if not side_is_buy and pr > max(ref_p * 6, ref_p + 100_000):
            return (True, "завищена ціна-заглушка (місце на площі)")
        if side_is_buy and pr < max(5, int(ref_p * 0.08)):
            return (True, "занижена скуп-заглушка")

    return (False, "")


def deduplicate_catalog_items(catalog_items: List[Dict[str, Any]]) -> int:
    """Merge duplicate catalogItems entries sharing the same lowercase name, keeping the richest record."""
    if not isinstance(catalog_items, list) or len(catalog_items) <= 1:
        return 0

    def _richness(ci: Dict[str, Any]) -> Tuple[int, int, int, int, int]:
        return (
            1 if int(float(ci.get("id") or 0)) > 0 else 0,
            1 if ci.get("npcPriceVerified") else 0,
            1 if int(float(ci.get("lu4dbPrice") or 0)) > 0 else 0,
            1 if ci.get("icon") else 0,
            len(ci.get("craftIngredients") or []),
        )

    merged: List[Dict[str, Any]] = []
    by_low: Dict[str, Dict[str, Any]] = {}
    removed = 0
    for ci in catalog_items:
        if not isinstance(ci, dict):
            continue
        name = str(ci.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        existing = by_low.get(low)
        if existing is None:
            by_low[low] = ci
            merged.append(ci)
            continue
        removed += 1
        winner, loser = (ci, existing) if _richness(ci) > _richness(existing) else (existing, ci)
        aliases: List[str] = []
        seen_al: set = set()
        for al in list(winner.get("aliases") or []) + list(loser.get("aliases") or []):
            s_al = str(al or "").strip()
            if s_al and s_al.lower() not in seen_al and s_al.lower() != low:
                seen_al.add(s_al.lower())
                aliases.append(s_al)
        winner["aliases"] = aliases
        for copy_k in ("id", "icon", "lu4dbPrice", "refPrice", "refPriceTier", "crystals", "npcPrice"):
            if not winner.get(copy_k) and loser.get(copy_k):
                winner[copy_k] = loser[copy_k]
        if winner is ci:
            idx = merged.index(existing)
            merged[idx] = winner
            by_low[low] = winner

    if removed > 0:
        catalog_items[:] = merged
    return removed


def _extract_item_match_keys(lot: Dict[str, Any]) -> Tuple[str, str]:
    nm = str(lot.get("baseItem") or lot.get("item") or "").strip().lower()
    vk = str(lot.get("variantKey") or "base").strip().lower() or "base"
    return (nm, vk)


def check_ocr_price_vs_7d_market(
    item_name: str,
    price: Any,
    side: str = "Sell",
    market_lots: Optional[List[Dict[str, Any]]] = None,
    price_history: Optional[List[Dict[str, Any]]] = None,
    catalog_meta: Optional[Dict[str, Any]] = None,
    crystal_buy_price: Any = 0,
    now_ts: Optional[float] = None,
    base_item: str = "",
    variant_key: str = "base",
    seller: str = "",
) -> Tuple[bool, int, str, int]:
    """
    Validate a scanned price against 7-day market history and catalog/crystal floors
    to catch WinRT OCR dropped leading-digit errors (e.g. '4,900,000' read as '900,000').

    Returns `(is_valid, code, reason_uk, ref_price)` where `code == 1` signals an OCR
    price-deviation error requiring the user to re-scan the item.
    """
    try:
        pr = int(float(price or 0))
    except (TypeError, ValueError):
        return (False, 1, "некоректна ціна", 0)
    if pr <= 0:
        return (False, 1, "ціна <= 0", 0)

    ts_now = float(now_ts) if now_ts is not None else time.time()
    cutoff_7d = ts_now - 7.0 * 86400.0
    target_name = str(item_name or "").strip()
    target_low = target_name.lower()
    target_base = str(base_item or target_name).strip().lower()
    target_vkey = str(variant_key or "base").strip().lower() or "base"
    seller_low = str(seller or "").strip().lower()
    is_sell_side = "buy" not in str(side or "Sell").strip().lower()

    same_side_7d: List[Tuple[int, str]] = []
    any_side_7d: List[Tuple[int, str]] = []
    history_7d: List[int] = []

    for lot in market_lots or []:
        if not isinstance(lot, dict):
            continue
        if lot.get("backendPriceFlag") == "outlier" or lot.get("isBroken"):
            continue
        lot_low = str(lot.get("item") or "").strip().lower()
        l_base, l_vkey = _extract_item_match_keys(lot)
        if not ((l_base == target_base and l_vkey == target_vkey) or (target_low and lot_low == target_low)):
            continue
        l_ts = _lot_timestamp_sec(lot)
        if l_ts > 0 and l_ts < cutoff_7d:
            continue
        try:
            l_pr = int(float(lot.get("price") or 0))
        except (TypeError, ValueError):
            continue
        if l_pr <= 0:
            continue
        l_seller = str(lot.get("seller") or "").strip().lower()
        if seller_low and l_seller == seller_low:
            continue
        l_is_sell = "buy" not in str(lot.get("type") or "Sell").strip().lower()
        any_side_7d.append((l_pr, l_seller))
        if l_is_sell == is_sell_side:
            same_side_7d.append((l_pr, l_seller))

    for h in price_history or []:
        if not isinstance(h, dict):
            continue
        h_name = str(h.get("item") or h.get("baseItem") or "").strip().lower()
        if h_name not in (target_low, target_base):
            continue
        h_ts = _lot_timestamp_sec(h)
        if h_ts > 0 and h_ts < cutoff_7d:
            continue
        try:
            h_pr = int(float(h.get("price") or 0))
        except (TypeError, ValueError):
            continue
        if h_pr > 0:
            history_7d.append(h_pr)

    pool_pairs = same_side_7d if same_side_7d else any_side_7d
    real_7d_prices: List[int] = [p for p, _s in pool_pairs] + history_7d

    c_meta = catalog_meta if isinstance(catalog_meta, dict) else {}
    try:
        ext_ref = int(float(c_meta.get("lu4dbPrice") or c_meta.get("refPrice") or 0) or 0)
    except (TypeError, ValueError):
        ext_ref = 0

    try:
        crystals_cnt = int(float(c_meta.get("crystals") or 0) or 0)
    except (TypeError, ValueError):
        crystals_cnt = 0
    try:
        cry_buy = int(float(crystal_buy_price or 0) or 0)
    except (TypeError, ValueError):
        cry_buy = 0
    crystal_floor = crystals_cnt * cry_buy if (crystals_cnt > 0 and cry_buy > 0) else 0

    cand_prices: List[int] = list(real_7d_prices)
    has_real_7d = len(real_7d_prices) > 0
    has_crystal_floor = (not has_real_7d) and crystal_floor >= 100_000
    if has_crystal_floor:
        cand_prices.append(crystal_floor)

    ext_digits_cands: List[int] = []
    if ext_ref >= 10_000 and target_vkey == "base":
        ext_digits_cands.append(ext_ref)

    if not cand_prices and not ext_digits_cands:
        return (True, 0, "", 0)

    cand_sorted = sorted(cand_prices) if cand_prices else []
    ref_price = cand_sorted[len(cand_sorted) // 2] if cand_sorted else ext_ref
    if ref_price < 10_000:
        return (True, 0, "", ref_price)

    # Corroboration check: if at least 2 distinct sellers within 7 days (including current independent seller
    # when >=1 other 7d seller already matched near `pr`) support this price band, treat it as real market move
    close_sellers = {
        s for p, s in any_side_7d if s and 0 < p <= max(int(pr * 1.45), pr + 5000)
    }
    if close_sellers and seller_low:
        close_sellers = close_sellers | {seller_low}
    if len(close_sellers) >= 2:
        return (True, 0, "", ref_price)

    pr_str = str(pr)
    dropped_leading_match = False
    if len(pr_str) >= 4 and pr < int(ref_price * 0.48):
        for ref_cand in cand_sorted + ext_digits_cands:
            rc_str = str(ref_cand)
            if len(rc_str) > len(pr_str) and rc_str.endswith(pr_str):
                dropped_leading_match = True
                break

    extreme_sell_crash = bool(
        is_sell_side
        and (has_real_7d or has_crystal_floor)
        and ref_price >= 100_000
        and pr < int(ref_price * 0.35)
    )

    if dropped_leading_match or extreme_sell_crash:
        msg = (
            f"Помилка OCR (код 1): підозріла ціна {pr:,}a "
            f"(ринок 7д ~{ref_price:,}a). Повторіть сканування: {target_name}"
        )
        return (False, 1, msg, ref_price)

    return (True, 0, "", ref_price)
