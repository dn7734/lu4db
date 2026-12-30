"""
LU4 Black — Variant-Aware Pricing Engine, 3-Price Confidence Validator,
HUD Market Research Task Generator, and Tavern Character Strip-Arbitrage Evaluator.

Design invariants:
  1. Base items (+0, no SA, no augment) are NEVER mixed with enchanted (+N), SA, or augmented variants.
  2. A base item price is considered CONFIRMED only when >= 3 distinct sellers agree within a
     consistent price cluster (spread <= 2.5x, filtering out 1a / 99B troll outliers).
  3. Unconfirmed (<3 consistent prices) tradeable base items seen in Tavern inventories
     automatically become HUD Research Tasks ('Завдання') — NEVER enchanted (+N) or Personal/Quest items.
  4. When the user scans >= 3 consistent prices in-game, the task auto-completes and Tavern
     valuations recalculate automatically.
"""

import json
import os
import re
import statistics
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from market_filters import (
    compute_instant_crystal_exit,
    filter_statistical_outliers,
    get_reference_price_band,
    is_direct_store_scan,
    is_sane_market_price,
    is_valid_market_seller,
)
from wiki_scraper import match_catalog_item

_MC_SHOP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mc_shop_catalog.json")
_MC_SHOP_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_MC_SHOP_MTIME: float = 0.0
_MC_SHOP_LAST_CHECK: float = 0.0


def load_mc_shop_catalog() -> Dict[str, Dict[str, Any]]:
    """Lazily load verified LU4 Master Coin ('коли' / MC) store items with O(1) cached lookup."""
    global _MC_SHOP_CACHE, _MC_SHOP_MTIME, _MC_SHOP_LAST_CHECK
    now_mono = time.monotonic()
    if _MC_SHOP_CACHE is not None and (now_mono - _MC_SHOP_LAST_CHECK) < 5.0:
        return _MC_SHOP_CACHE
    _MC_SHOP_LAST_CHECK = now_mono
    try:
        if not os.path.exists(_MC_SHOP_PATH):
            return {}
        mt = os.path.getmtime(_MC_SHOP_PATH)
        if _MC_SHOP_CACHE is not None and mt == _MC_SHOP_MTIME:
            return _MC_SHOP_CACHE
        with open(_MC_SHOP_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        items_dict = raw.get("items") if isinstance(raw, dict) else {}
        parsed: Dict[str, Dict[str, Any]] = {}
        if isinstance(items_dict, dict):
            for k, v in items_dict.items():
                if isinstance(v, dict):
                    parsed[str(k).strip().lower()] = v
        _MC_SHOP_CACHE = parsed
        _MC_SHOP_MTIME = mt
        return parsed
    except Exception:
        return _MC_SHOP_CACHE or {}


def lookup_mc_shop_item(
    name: str,
    npc_shop_prices: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Match an item against user-scanned MC Exchange store records or the built-in LU4 MC catalog."""
    low = str(name or "").strip().lower()
    if not low:
        return None
    # 1. User-scanned MC Exchange store entry in npcShopPrices takes highest priority
    if isinstance(npc_shop_prices, dict):
        rec = npc_shop_prices.get(name) or npc_shop_prices.get(low)
        if isinstance(rec, dict) and (
            str(rec.get("currency") or "").upper() == "MC" or int(float(rec.get("mcPrice") or 0)) > 0
        ):
            return {
                "name": str(rec.get("item") or name),
                "mcPrice": int(float(rec.get("mcPrice") or 0)),
                "tradeable": not bool(rec.get("untradeable", True)),
                "category": str(rec.get("cat") or "MC Store"),
            }
    # 2. Built-in official LU4 MC Store catalog (exact or longest prefix match for duration variants)
    cat = load_mc_shop_catalog()
    if low in cat:
        return cat[low]
    for k, v in cat.items():
        if len(k) >= 12 and (low.startswith(k) or k.startswith(low)):
            return v
    return None


# Known Lineage 2 Special Abilities (SA) & weapon augment/variant suffixes
KNOWN_SA_LIST: Tuple[str, ...] = (
    "Magic Mental Shield",
    "Magic Regeneration",
    "Magic Paralyze",
    "Magic Silence",
    "Magic Poison",
    "Magic Hold",
    "Quick Recovery",
    "Miser",
    "Cheap Shot",
    "Might Mortal",
    "Crt. Damage",
    "Crt. Bleed",
    "Crt. Stun",
    "Crt. Drain",
    "Crt. Anger",
    "Crt. Poison",
    "Crt. Slow",
    "Rsk. Focus",
    "Rsk. Haste",
    "Rsk. Evasion",
    "Wide Blow",
    "Long Blow",
    "Towering Blow",
    "Back Blow",
    "Mana Up",
    "Conversion",
    "Empower",
    "Acumen",
    "Focus",
    "Health",
    "Haste",
    "Guidance",
    "Evasion",
    "Anger",
    "Updown",
    "Light",
    "Earth",
    "Fire",
    "Wind",
    "Water",
    "Lifebane",
    "PvP",
)

_SA_PATTERN = re.compile(
    r"(?:^|\s*[-–|]\s*|\s+)("
    + "|".join(re.escape(sa) for sa in sorted(KNOWN_SA_LIST, key=len, reverse=True))
    + r")\s*$",
    re.IGNORECASE,
)

# Non-tradeable / bound / starter / quest items that have 0 Adena liquidation value
NON_TRADEABLE_SUBSTRS: Tuple[str, ...] = (
    "personal ",
    "scepter of a thousand curses",
    "squire's ",
    "apprentice's ",
    "alchemist's handbook",
    "traveler's campfire",
    "shadow item",
    "common item",
    "newbie ",
    "event - ",
    "black lion mark",
    "blood of mitraell",
    "coin collector membership",
    "mark of ",
    "emergency dressing",
    "waking scroll",
    "scroll: recovery",
    "dimensional ",
    "novice ",
    "coupon",
    "for beginners",
    "shine pixel hat",
    "pixel hat",
    "adventurer's ",
    "penitent's manacles",
)

# Tiny low-value consumables that should not clutter HUD Research Tasks
TRIVIAL_TASK_SUBSTRS: Tuple[str, ...] = (
    "healing potion",
    "antidote",
    "scroll of escape",
    "scroll of resurrection",
    "wooden arrow",
    "bone arrow",
    "steel arrow",
    "silver arrow",
    "mithril arrow",
    "soul ore",
    "spirit ore",
    "energy stone",
    "summoning crystal",
    "echo crystal",
    "campfire",
    "fish ",
    "bait",
    "lure",
    "seed:",
    "harvester",
)

# Approximate risk-adjusted enchant value multipliers above +4 (after safe cap, risk of crystallizing!)
# Strictly used as TRANSPARENT ESTIMATES when exact (+N) variant lacks 3+ live market prices.
ENCHANT_MULTIPLIERS: Dict[int, float] = {
    0: 1.0,
    1: 1.08,
    2: 1.18,
    3: 1.32,
    4: 1.50,
    5: 2.00,
    6: 3.10,
    7: 4.80,
    8: 7.50,
    9: 11.50,
    10: 17.00,
}

# Approximate enchant scroll costs by grade for low-enchant (+1..+4) estimates when base is known
_EST_ENCHANT_SCROLL_COST: Dict[str, Tuple[int, int]] = {
    # grade: (weapon_scroll_adena, armor_scroll_adena)
    "D": (180_000, 55_000),
    "C": (650_000, 160_000),
    "B": (1_800_000, 450_000),
    "A": (4_500_000, 1_100_000),
    "S": (12_000_000, 3_000_000),
}

# Role multipliers & baseline hours/MC for character "body" valuation (LU4 Black x1 curve)
_ROLE_KEYWORDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("spoiler", ("мисливець за винагородою", "bounty hunter", "шукач фортуни", "fortune seeker", "спойл")),
    ("crafter", ("коваль", "warsmith", "маестро", "maestro", "крафт")),
    (
        "support",
        (
            "старійшина шилен", "shillien elder", "жрець шилен",
            "старійшина єви", "elven elder", "жрець єви",
            "пророк", "prophet", "ієрофант",
            "єпископ", "bishop", "кардинал",
            "танцюрист з лезами", "bladedancer", "танцюрист тіней",
            "співець меча", "swordsinger", "віртуоз",
            "вісник війни", "warcryer", "вісник загибелі",
            "верховний шаман", "overlord", "домінатор",
        ),
    ),
    (
        "tank",
        (
            "лицар шилен", "shillien knight", "храмовник шилен",
            "паладин", "paladin", "лицар фенікса",
            "темний месник", "dark avenger", "лицар пекла",
            "лицар храму", "temple knight", "храмовник єви",
        ),
    ),
]


def _entry_ts(entry: Dict[str, Any]) -> float:
    try:
        ts = float(entry.get("ts") or 0)
        if ts > 1_000_000_000_000:
            return ts / 1000.0
        if ts > 1_000_000_000:
            return ts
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


def _normalize_rarity(rarity: Any) -> str:
    low = re.sub(r"\s+", " ", str(rarity or "").strip()).lower()
    if low in ("rare", "rar", "masterwork", "foundation", "рар", "рарный", "рарний"):
        return "Rare"
    if low in ("epic", "епік", "эпик"):
        return "Epic"
    return ""


def make_variant_key(enchant: int = 0, sa: str = "", augment: str = "", rarity: str = "") -> str:
    """Build canonical variant key ('base', 'Rare', 'Epic', '+6', 'Rare · +4', 'SA: Conversion', etc.)."""
    e = max(0, min(25, int(enchant or 0)))
    rar_clean = _normalize_rarity(rarity)
    sa_clean = re.sub(r"\s+", " ", str(sa or "").strip())
    aug_clean = re.sub(r"\s+", " ", str(augment or "").strip())
    parts: List[str] = []
    if rar_clean:
        parts.append(rar_clean)
    if e > 0:
        parts.append(f"+{e}")
    if sa_clean:
        parts.append(f"SA: {sa_clean}")
    if aug_clean:
        parts.append("Аугм.")
    return " · ".join(parts) if parts else "base"


# Non-SA qualifiers that lu4.org places inside `.l2-add` (armor set type, seal state, etc.)
_NON_SA_ADD_LABELS: Set[str] = {
    "robe",
    "light",
    "light armor",
    "heavy",
    "heavy armor",
    "sealed",
    "unsealed",
    "rare",
    "masterwork",
    "foundation",
}

_TIER_ADD_RE = re.compile(r"^tier\s+[a-z0-9]+$", re.IGNORECASE)
_LVL_RANGE_ADD_RE = re.compile(r"^\d+\s*[-–]\s*\d+$")
_DURATION_ADD_RE = re.compile(r"^\d+\s*days?$", re.IGNORECASE)


_NON_GEAR_RARE_NAME_MARKERS: Tuple[str, ...] = (
    "scroll of experience",
    "scroll: of experience",
    "key imprint",
    "masterwork crystal",
    "recipe:",
    "piece",
    "fragment",
    "gemstone",
    "beads",
    "shaft",
    "blade",
    "edge",
    "head",
    "lining",
    "pattern",
)

EQUIPMENT_CATEGORIES: Set[str] = {"Weapon", "Armor", "Accessory"}
_EQUIP_TABS: Set[str] = {
    "weapon",
    "armor",
    "accessory",
    "зброя",
    "обладунки",
    "біжутерія",
    "type-2",
    "type-3",
    "type-4",
    "type-5",
    "type-6",
    "character-inventory-2",
    "character-inventory-3",
    "character-inventory-4",
    "character-inventory-5",
    "character-inventory-6",
}
_NON_EQUIP_TABS: Set[str] = {
    "coins",
    "quest",
    "other",
    "resource",
    "etc",
    "квестовий",
    "ресурс",
    "інше",
    "type-1",
    "type-7",
    "type-8",
    "type-9",
    "type-10",
    "character-inventory-1",
    "character-inventory-7",
    "character-inventory-8",
    "character-inventory-9",
    "character-inventory-10",
}
_NON_EQUIP_PREFIXES: Tuple[str, ...] = (
    "recipe:",
    "spellbook:",
    "scroll:",
    "soulshot",
    "spiritshot",
    "blessed spiritshot",
    "blessed soulshot",
    "fishing shot",
    "fish shot",
    "crystal (",
    "crystal:",
    "gemstone ",
    "greater dye ",
    "dye of ",
    "elixir of ",
    "potion of ",
    "charm of ",
    "box with ",
)
_NON_EQUIP_CONTAINS: Tuple[str, ...] = (
    "life stone",
    "penitent's manacles",
    "mc (master coin)",
    "key imprint",
    "adamantite necklace chain",
)
_NON_EQUIP_SUFFIXES: Tuple[str, ...] = (
    " gemstone",
    " beads",
    " texture",
    " pattern",
    " lining",
    " design",
    " fragment",
    " piece",
    " frame",
)
_NON_EQUIP_EXACT_NAMES: Set[str] = {
    "varnish",
    "varnish of purity",
    "asofe",
    "enria",
    "cokes",
    "synthetic cokes",
    "stem",
    "thread",
    "animal bone",
    "coarse bone powder",
    "compound braid",
    "leather",
    "crafted leather",
    "suede",
    "high grade suede",
    "iron ore",
    "coal",
    "charcoal",
    "mithril ore",
    "adamantite nugget",
    "oriharukon ore",
    "metallic fiber",
    "metallic thread",
    "braided hemp",
    "silver nugget",
    "mold glue",
    "mold lubricant",
    "mold hardener",
    "stone of purity",
    "steel mold",
    "silver mold",
    "warsmith's mold",
    "maestro mold",
    "artisan's frame",
    "blacksmith's frame",
    "master coin",
    "adena",
}

_MISCLASSIFIED_WEAPON_NAMES: Set[str] = {
    "berserker blade",
    "goat head staff",
    "ice storm hammer lightning",
    "damascus*damascus",
    "bonebreaker",
    "dark screamer",
    "gastraphetes",
    "great pata",
    "scythe",
    "staff of magic",
    "bone dagger",
    "long sword",
}


def looks_non_equip_item_name(name: str = "") -> bool:
    """Return True if an item name clearly identifies a resource, spellbook, recipe, shot, stone, or key part."""
    low = re.sub(r"\s+", " ", str(name or "").strip()).lower()
    if not low:
        return False
    low_clean = re.sub(r"^\+\s*\d{1,2}\s+", "", low)
    low_clean = re.sub(r"\s*\(аугм\.?\)\s*$", "", low_clean)
    low_clean = re.sub(r"\s*\[\s*(?:rare|epic|masterwork|foundation)\s*\]\s*$", "", low_clean).strip()
    if low_clean in _NON_EQUIP_EXACT_NAMES:
        return True
    if any(low_clean.startswith(pfx) for pfx in _NON_EQUIP_PREFIXES):
        return True
    if any(sub in low_clean for sub in _NON_EQUIP_CONTAINS):
        return True
    if any(low_clean.endswith(sfx) for sfx in _NON_EQUIP_SUFFIXES):
        return True
    return False


def is_equipment_category(cat: Any = "", name: str = "", tab: str = "") -> bool:
    """
    Return True only for actual equippable gear (`Weapon`, `Armor`, `Accessory`).
    Resources (`Crafting`), `Supplies`, `Keys`, `Recipe`, `Spellbook`, `Enchant`, `Currency`, `Alchemy`,
    Life Stones, Shots, and `other`/`quest` items must NEVER acquire enchant (+N), SA, Rare/Epic, or Augmentation tags.
    """
    tab_low = str(tab or "").strip().lower()
    if tab_low in _NON_EQUIP_TABS:
        return False
    if looks_non_equip_item_name(name):
        return False
    cat_clean = str(cat or "").strip()
    cat_low = cat_clean.lower()
    if cat_clean:
        return cat_low in ("weapon", "armor", "accessory", "equipment")
    if tab_low in _EQUIP_TABS:
        return True
    return True


_ELITE_WILL_KEYWORDS: Tuple[str, ...] = ("archer's will", "fighter's will", "magician's will")
_ELITE_WILL_SKILL_IDS: Set[int] = {758, 759, 945}
_COMBAT_GRADES: Set[str] = {"D", "C", "B", "A", "S"}


def is_elite_will_name(name: str = "", skill_id: Any = 0) -> bool:
    """Return True if item or skill corresponds to Archer's Will, Fighter's Will, or Magician's Will."""
    try:
        if int(skill_id or 0) in _ELITE_WILL_SKILL_IDS:
            return True
    except (TypeError, ValueError):
        pass
    low = str(name or "").strip().lower()
    if not low:
        return False
    return any(kw in low for kw in _ELITE_WILL_KEYWORDS)


def is_arrow_or_bolt(name: str = "") -> bool:
    """Return True for arrows and bolts (sometimes scraped under armor tab with B/A grade)."""
    low = re.sub(r"\s+", " ", str(name or "").strip()).lower()
    if not low:
        return False
    return low in ("arrow", "bolt") or low.endswith((" arrow", " arrows", " bolt", " bolts"))


def is_combat_equipment_item(
    cat: Any = "",
    name: str = "",
    tab: str = "",
    grade: str = "",
    is_tradeable: bool = True,
) -> bool:
    """
    Return True only for tradeable combat Weapon / Armor / Accessory of grade D/C/B/A/S
    (excludes NG cosmetic hats, arrows/bolts, quests, consumables, and materials).
    """
    if not is_tradeable:
        return False
    if str(grade or "").strip().upper() not in _COMBAT_GRADES:
        return False
    if is_arrow_or_bolt(name):
        return False
    return is_equipment_category(cat, name, tab=tab)


def is_combat_rare_item(
    cat: Any = "",
    name: str = "",
    tab: str = "",
    grade: str = "",
    rarity: Any = "",
    is_tradeable: bool = True,
) -> bool:
    """Return True only for tradeable D/C/B/A/S Rare or Epic Weapon / Armor / Accessory."""
    if not is_combat_equipment_item(cat, name, tab=tab, grade=grade, is_tradeable=is_tradeable):
        return False
    return _normalize_rarity(rarity) in ("Rare", "Epic")


def fix_catalog_item_category(cat: Any, name: str = "") -> str:
    """Normalize known misclassified catalog categories while preserving genuine equipment and materials."""
    cat_clean = str(cat or "").strip()
    low = re.sub(r"\s+", " ", str(name or "").strip()).lower()
    if not low:
        return cat_clean
    if low in _MISCLASSIFIED_WEAPON_NAMES:
        return "Weapon"
    if low.startswith("recipe:"):
        return "Recipe"
    if low.startswith("spellbook:"):
        return "Spellbook"
    if "life stone" in low:
        return "Supplies"
    if low in ("artisan's frame", "blacksmith's frame", "silver mold", "steel mold"):
        return "Crafting"
    if any(low.endswith(sfx) for sfx in (" gemstone", " beads", " texture")):
        return "Keys"
    return cat_clean


def parse_item_variant(
    raw_name: str,
    enchant: Any = 0,
    sa: str = "",
    augment: str = "",
    tab: str = "",
    rarity: str = "",
    cat: str = "",
) -> Dict[str, Any]:
    """
    Decompose an item title into `(baseItem, enchant, sa, augment, rarity, variantKey)` so Rare/Epic,
    enchanted, SA, and augmented weapons/armor/jewelry are cleanly separated as distinct items without mixing prices.
    """
    text = re.sub(r"\s+", " ", str(raw_name or "").strip())
    ench_val = 0
    try:
        ench_val = max(0, min(25, int(re.sub(r"[^0-9]", "", str(enchant or "0")) or "0")))
    except ValueError:
        ench_val = 0

    rarity_val = _normalize_rarity(rarity)
    text_low_init = text.lower()
    tab_low = str(tab or "").strip().lower()
    is_non_gear_named_rare = any(mk in text_low_init for mk in _NON_GEAR_RARE_NAME_MARKERS)
    is_non_equip = not is_equipment_category(cat, text, tab=tab)

    # Extract explicit '(Аугм.)' suffix before parsing brackets/SA
    if re.search(r"\(аугм\.?\)\s*$", text, re.IGNORECASE):
        text = re.sub(r"\s*\(аугм\.?\)\s*$", "", text, flags=re.IGNORECASE).strip()

    # Extract explicit '[Rare]' / '[Epic]' bracket tags anywhere at the end (e.g. 'Earring of Black Ore [Rare]')
    if not is_non_gear_named_rare and not is_non_equip:
        m_rar_br = re.search(r"\s*\[\s*(rare|epic|masterwork|foundation)\s*\]", text, re.IGNORECASE)
        if m_rar_br:
            if not rarity_val:
                rarity_val = _normalize_rarity(m_rar_br.group(1))
            text = (text[: m_rar_br.start()] + text[m_rar_br.end() :]).strip()
            text = re.sub(r"\s+", " ", text)
        elif not rarity_val:
            m_rar_par = re.search(r"\s+\(\s*(rare|epic|masterwork|foundation)\s*\)\s*$", text, re.IGNORECASE)
            if m_rar_par:
                rarity_val = _normalize_rarity(m_rar_par.group(1))
                text = text[: m_rar_par.start()].strip()
    elif is_non_equip:
        # Clean stray corrupt '[Rare]' / '[Epic]' brackets without promoting rarity on non-equipment
        text = re.sub(r"\s*\[\s*(?:rare|epic|masterwork|foundation)\s*\]\s*$", "", text, flags=re.IGNORECASE).strip()

    # Leading '+6 Crimson Sword*Elven Long Sword' or OCR-spaced '+ 4 Guardian Sword'
    m_lead = re.match(r"^\+\s*(\d{1,2})\s+(.+)$", text)
    if m_lead:
        if ench_val == 0 and not is_non_equip:
            ench_val = min(25, int(m_lead.group(1)))
        text = m_lead.group(2).strip()

    # Trailing 'Full Plate Set +6', 'Guardian Sword+4', 'Guardian Sword + 4', or 'Bronze Helmet (+4)'
    if not is_non_equip:
        m_trail = re.search(r"(?:\s+\(\+\s*(\d{1,2})\)|\s*\+\s*(\d{1,2}))\s*$", text)
        if m_trail and m_trail.start() >= 2:
            if ench_val == 0:
                ench_val = min(25, int(m_trail.group(1) or m_trail.group(2)))
            text = text[: m_trail.start()].strip()

    # Clean trailing level hints baked into base name (e.g. 'Elixir of CP (C-Grade) 40-51')
    text = re.sub(r"\s+\d{1,2}\s*[-–]\s*\d{1,2}\s*$", "", text).strip()

    sa_val = re.sub(r"\s+", " ", str(sa or "").strip())
    sa_low = sa_val.lower()

    if sa_val:
        if _LVL_RANGE_ADD_RE.fullmatch(sa_val):
            sa_val = ""
        elif _TIER_ADD_RE.fullmatch(sa_val) or _DURATION_ADD_RE.fullmatch(sa_val):
            # e.g. 'Ash of Reckoning' + 'Tier B' -> 'Ash of Reckoning Tier B'; 'Expand Inventory' + '100 days' -> 'Expand Inventory 100 days'
            if sa_low not in text.lower():
                text = f"{text} {sa_val}"
            sa_val = ""
        elif sa_low in ("robe", "light", "light armor", "heavy", "heavy armor", "sealed", "unsealed"):
            # lu4.org marks armor set types in `.l2-add` (e.g. 'Blue Wolf Gloves' + 'Robe') — NOT a weapon SA!
            if tab_low in ("armor", "обладунки", "type-3", "character-inventory-3", "") and any(
                w in text.lower()
                for w in ("gloves", "boots", "helmet", "tunic", "stockings", "breastplate", "gaiters", "armor", "leather", "hose", "shirt", "shield")
            ):
                sa_val = ""
        elif sa_low in ("rare", "masterwork", "foundation", "epic", "рідкий", "рідкісний", "епік"):
            # Promote Rare/Epic into dedicated `rarity` field for gear instead of SA!
            if not is_non_gear_named_rare and not is_non_equip and tab_low in (
                "", "weapon", "armor", "accessory", "зброя", "обладунки", "біжутерія",
                "type-2", "type-3", "type-4", "type-5", "type-6",
                "character-inventory-2", "character-inventory-3", "character-inventory-4", "character-inventory-5", "character-inventory-6",
            ):
                if not rarity_val:
                    rarity_val = _normalize_rarity("Rare" if sa_low in ("рідкий", "рідкісний") else sa_low)
            sa_val = ""

    is_non_equip = is_non_equip or (not is_equipment_category(cat, text, tab=tab))
    if not sa_val and not is_non_equip:
        m_sa = _SA_PATTERN.search(text)
        if m_sa:
            cand_base = text[: m_sa.start()].strip(" -–|")
            cand_sa = m_sa.group(1).strip()
            # Avoid stripping 'Light' from armor names like 'Light Crossbow' or 'Mithril Light Armor'
            if len(cand_base) >= 4 and not (
                cand_sa.lower() == "light" and any(w in text.lower() for w in ("armor", "leather", "tunic", "crossbow"))
            ):
                sa_val = cand_sa
                text = cand_base

    aug_val = re.sub(r"\s+", " ", str(augment or "").strip())[:120]
    if is_non_equip:
        ench_val = 0
        sa_val = ""
        aug_val = ""
        rarity_val = ""

    vkey = make_variant_key(ench_val, sa_val, aug_val, rarity=rarity_val)
    return {
        "baseItem": text,
        "enchant": ench_val,
        "sa": sa_val,
        "augment": aug_val,
        "rarity": rarity_val,
        "variantKey": vkey,
    }


def is_non_tradeable_item(
    name: str,
    tab: str = "",
    is_personal: bool = False,
    ignored_items: Optional[Set[str]] = None,
) -> bool:
    """Return True if an item is Personal / Quest / Starter / Bound (0a liquidation value)."""
    if is_personal:
        return True
    tab_low = str(tab or "").strip().lower()
    if tab_low in ("quest", "квестовий", "type-10"):
        return True
    low = str(name or "").strip().lower()
    if not low:
        return True
    if ignored_items and low in ignored_items:
        return True
    return any(tok in low for tok in NON_TRADEABLE_SUBSTRS)


def _find_consistent_price_cluster(prices: List[int]) -> List[int]:
    """
    Find the largest contiguous cluster of prices where prices agree reasonably closely
    (`hi <= lo * 2.5`, or `hi - lo <= 200` for cheap items).
    Eliminates extreme outliers like 1 Adena vs 99,000,000,000 Adena!
    """
    if not prices:
        return []
    arr = sorted(int(p) for p in prices if int(p) > 0)
    if len(arr) <= 1:
        return arr

    best_cluster: List[int] = [arr[0]]
    left = 0
    for right in range(len(arr)):
        while left < right:
            lo = arr[left]
            hi = arr[right]
            max_allowed = max(lo * 2.5, lo + 200) if lo < 500 else (lo * 2.5)
            if hi <= max_allowed:
                break
            left += 1
        cur_len = right - left + 1
        if cur_len > len(best_cluster):
            best_cluster = arr[left : right + 1]
        elif cur_len == len(best_cluster) and cur_len > 1:
            # Prefer tighter spread ratio on tie
            cur_ratio = arr[right] / max(1, arr[left])
            best_ratio = best_cluster[-1] / max(1, best_cluster[0])
            if cur_ratio < best_ratio:
                best_cluster = arr[left : right + 1]
    return best_cluster


def _norm_lookup_key(name: str) -> str:
    """Fast O(1) normalized lookup key (lowercased, collapsed whitespace, normalized quotes/colons)."""
    return re.sub(r"\s+", " ", re.sub(r"['’`:]", "", str(name or "").strip().lower())).strip()


def build_catalog_lookup(catalog_items: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build O(1) lookup dict covering exact lowercase names, normalized keys, and aliases."""
    cmap: Dict[str, Dict[str, Any]] = {}
    for c in (catalog_items or []):
        if not isinstance(c, dict):
            continue
        nm = str(c.get("name") or "").strip()
        if not nm:
            continue
        low = nm.lower()
        cmap[low] = c
        nk = _norm_lookup_key(nm)
        if nk and nk not in cmap:
            cmap[nk] = c
        for al in (c.get("aliases") or []):
            al_s = str(al or "").strip().lower()
            if al_s and al_s not in cmap:
                cmap[al_s] = c
    return cmap


def build_market_index(market_data: List[Dict[str, Any]]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """Pre-group marketData once by `(baseItem.lower(), variantKey.lower())` for O(1) confidence lookups."""
    idx: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for lot in (market_data or []):
        if not isinstance(lot, dict):
            continue
        lot_base = str(lot.get("baseItem") or "").strip()
        if lot_base:
            lot_b_low = lot_base.lower()
            lot_vkey = str(lot.get("variantKey") or make_variant_key(
                lot.get("enchant", 0), lot.get("sa", ""), lot.get("augment", "")
            )).lower()
        else:
            parsed = parse_item_variant(str(lot.get("item") or ""))
            lot_b_low = parsed["baseItem"].lower()
            lot_vkey = parsed["variantKey"].lower()
        if not lot_b_low:
            continue
        idx.setdefault((lot_b_low, lot_vkey), []).append(lot)
    return idx


def evaluate_item_price_confidence(
    base_item: str,
    market_data: List[Dict[str, Any]],
    enchant: int = 0,
    sa: str = "",
    augment: str = "",
    catalog_map: Optional[Dict[str, Dict[str, Any]]] = None,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
    max_age_days: float = 14.0,
    market_index: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
    conf_cache: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Evaluate whether we have a CONFIRMED live LU4 Black price (>= 3 distinct sellers with
    consistent prices, spread <= 2.5x) for `(base_item, enchant, sa, augment)`.
    """
    b_low = str(base_item or "").strip().lower()
    if b_low == "adena":
        return {
            "status": "confirmed",
            "confirmed": True,
            "consistentCount": 99,
            "totalSellers": 99,
            "neededScans": 0,
            "price": 1,
            "minPrice": 1,
            "maxPrice": 1,
            "spreadRatio": 1.0,
            "source": "adena_direct",
        }

    want_vkey = make_variant_key(enchant, sa, augment).lower()
    cache_key = (b_low, want_vkey)
    if conf_cache is not None and cache_key in conf_cache:
        return conf_cache[cache_key]

    now_ts = time.time()
    cutoff = now_ts - max_age_days * 86400.0
    cat_info = (catalog_map or {}).get(b_low, {})

    # O(1) bucket scan when market_index is provided; fallback linear scan otherwise
    if market_index is not None:
        candidate_lots = market_index.get(cache_key) or []
    else:
        candidate_lots = market_data or []

    # Collect latest valid price per distinct seller for this exact variant
    per_seller: Dict[str, Tuple[float, int, str]] = {}
    for lot in candidate_lots:
        if market_index is None:
            lot_base = str(lot.get("baseItem") or "").strip()
            if lot_base:
                lot_b_low = lot_base.lower()
                lot_vkey = str(lot.get("variantKey") or make_variant_key(
                    lot.get("enchant", 0), lot.get("sa", ""), lot.get("augment", "")
                )).lower()
            else:
                parsed = parse_item_variant(str(lot.get("item") or ""))
                lot_b_low = parsed["baseItem"].lower()
                lot_vkey = parsed["variantKey"].lower()

            if lot_b_low != b_low or lot_vkey != want_vkey:
                continue

        seller = str(lot.get("seller") or "").strip()
        if not is_valid_market_seller(seller):
            continue
        ts = _entry_ts(lot)
        eid = int(lot.get("id") or 0)
        if eid <= 40 or (ts > 0 and ts < cutoff):
            continue
        pr = int(float(lot.get("price") or 0))
        if pr <= 0:
            continue
        # Only apply strict corridor filter to non-direct lots (over-enchanted and direct store scans enter DB directly!)
        if enchant == 0 and not sa:
            sane, _ = is_sane_market_price(
                base_item,
                pr,
                qty=lot.get("qty", 1),
                cat=str(lot.get("cat") or cat_info.get("cat") or ""),
                grade=str(cat_info.get("grade") or ""),
                npc_price=lot.get("npcPrice") or cat_info.get("npcPrice") or 0,
                custom_corridors=custom_corridors,
                is_direct_scan=is_direct_store_scan(lot),
            )
            if not sane:
                continue

        sk = seller.lower()
        ltype = "Buy" if "buy" in str(lot.get("type") or "").lower() else "Sell"
        prev = per_seller.get(sk)
        if prev is None or ts >= prev[0]:
            per_seller[sk] = (ts, pr, ltype)

    prices = [v[1] for v in per_seller.values()]
    cluster = _find_consistent_price_cluster(prices)
    c_cnt = len(cluster)

    if c_cnt >= 3:
        med = int(round(statistics.median(cluster)))
        res = {
            "status": "confirmed",
            "confirmed": True,
            "consistentCount": c_cnt,
            "totalSellers": len(prices),
            "neededScans": 0,
            "price": med,
            "minPrice": cluster[0],
            "maxPrice": cluster[-1],
            "spreadRatio": round(cluster[-1] / max(1, cluster[0]), 2),
            "source": f"ринок ({c_cnt} узг. цін)",
        }
    elif c_cnt > 0:
        med = int(round(statistics.median(cluster)))
        res = {
            "status": "low_confidence",
            "confirmed": False,
            "consistentCount": c_cnt,
            "totalSellers": len(prices),
            "neededScans": max(0, 3 - c_cnt),
            "price": med,
            "minPrice": cluster[0],
            "maxPrice": cluster[-1],
            "spreadRatio": round(cluster[-1] / max(1, cluster[0]), 2),
            "source": f"мало даних ({c_cnt}/3 цін)",
        }
    else:
        res = {
            "status": "unknown",
            "confirmed": False,
            "consistentCount": 0,
            "totalSellers": 0,
            "neededScans": 3,
            "price": 0,
            "minPrice": 0,
            "maxPrice": 0,
            "spreadRatio": 0.0,
            "source": "немає цін у базі (0/3)",
        }
    if conf_cache is not None:
        conf_cache[cache_key] = res
    return res


def estimate_item_value(
    item: Dict[str, Any],
    market_data: List[Dict[str, Any]],
    catalog_items: List[Dict[str, Any]],
    catalog_map: Dict[str, Dict[str, Any]],
    ignored_items: Optional[Set[str]] = None,
    custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
    npc_shop_prices: Optional[Dict[str, Any]] = None,
    market_index: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
    conf_cache: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Evaluate a single Tavern inventory item cleanly:
      - Non-tradeable (Personal / Quest / Bound) -> 0a, no task.
      - Adena -> 1a * qty, 100% confirmed cash.
      - NPC consumables (Antidote, Scroll of Escape, Healing Potion, Arrows, Ore) -> capped cleanly
        using NPC price (never inflated by noisy ref_price_bands!).
      - Base item (+0, no SA): confirmed ONLY if >= 3 consistent live prices; else estimate + HUD task flag.
      - Enchanted (+N) or SA item: exact variant check first; if unconfirmed, transparent estimate
        (and NEVER generates a HUD task for enchanted items!).
    """
    raw_name = str(item.get("name") or "").strip()
    qty = max(1, int(float(item.get("qty") or 1)))
    tab = str(item.get("tab") or "").strip().lower()
    is_pers = bool(item.get("isPersonal", False))

    parsed = parse_item_variant(
        raw_name,
        enchant=item.get("enchant", 0),
        sa=str(item.get("sa") or ""),
        augment=str(item.get("augment") or ""),
        tab=tab,
        rarity=str(item.get("rarity") or ""),
    )
    base_raw = parsed["baseItem"]
    enchant = parsed["enchant"]
    sa = parsed["sa"]
    augment = parsed["augment"]
    rarity_val = parsed["rarity"]
    vkey = parsed["variantKey"]

    if base_raw.lower() == "adena":
        return {
            "name": "Adena",
            "baseItem": "Adena",
            "enchant": 0,
            "sa": "",
            "augment": "",
            "rarity": "",
            "variantKey": "base",
            "grade": "NG",
            "cat": "Currency",
            "tab": tab or "coins",
            "qty": qty,
            "isTradeable": True,
            "confirmed": True,
            "isRefOnly": False,
            "haircut": 1.0,
            "unitPrice": 1,
            "confirmedAdena": qty,
            "estimatedAdena": 0,
            "liquidAdena": qty,
            "consistentCount": 99,
            "neededScans": 0,
            "needsTask": False,
            "priceSource": "готівка Adena",
        }

    # Check LU4 Master Coin ('коли' / MC) & NPC Exchange Store items (both official catalog + user-scanned stores)
    mc_rec = lookup_mc_shop_item(base_raw, npc_shop_prices=npc_shop_prices)
    if mc_rec is not None and not bool(mc_rec.get("tradeable", False)):
        mc_p = int(mc_rec.get("mcPrice") or 0)
        adena_p = int(mc_rec.get("adenaPrice") or 0)
        if mc_p > 0:
            mc_lbl = f"🪙 Маг. MC: {mc_p} MC (🔒 не перекл.)"
        elif adena_p > 0:
            mc_lbl = f"🏪 NPC Обмін: {adena_p:,}a (🔒 не перекл.)"
        else:
            mc_lbl = "🔒 Маг. MC / Івент (не перекл.)"
        return {
            "name": raw_name,
            "baseItem": base_raw,
            "enchant": enchant,
            "sa": sa,
            "augment": augment,
            "rarity": rarity_val,
            "variantKey": vkey,
            "grade": str(item.get("grade") or "NG").upper(),
            "cat": str(mc_rec.get("category") or "MC Store"),
            "tab": tab,
            "qty": qty,
            "isTradeable": False,
            "confirmed": False,
            "isRefOnly": False,
            "unpriced": False,
            "mcStorePrice": mc_p,
            "haircut": 0.0,
            "unitPrice": 0,
            "confirmedAdena": 0,
            "estimatedAdena": 0,
            "liquidAdena": 0,
            "consistentCount": 0,
            "neededScans": 0,
            "needsTask": False,
            "priceSource": mc_lbl,
        }

    if is_non_tradeable_item(raw_name, tab=tab, is_personal=is_pers, ignored_items=ignored_items):
        return {
            "name": raw_name,
            "baseItem": base_raw,
            "enchant": enchant,
            "sa": sa,
            "augment": augment,
            "rarity": rarity_val,
            "variantKey": vkey,
            "grade": str(item.get("grade") or "NG").upper(),
            "cat": "",
            "tab": tab,
            "qty": qty,
            "isTradeable": False,
            "confirmed": False,
            "isRefOnly": False,
            "haircut": 0.0,
            "unitPrice": 0,
            "confirmedAdena": 0,
            "estimatedAdena": 0,
            "liquidAdena": 0,
            "consistentCount": 0,
            "neededScans": 0,
            "needsTask": False,
            "priceSource": "🔒 не передається",
        }

    # Fast O(1) exact / alias / normalized catalog lookup (NEVER run 3,591-item difflib fuzzy loop here!)
    b_low_raw = base_raw.lower()
    cat_hit = catalog_map.get(b_low_raw) or catalog_map.get(_norm_lookup_key(base_raw))
    canon_base = str(cat_hit["name"]) if cat_hit else base_raw
    grade = str(item.get("grade") or (cat_hit.get("grade") if cat_hit else "") or "NG").upper() or "NG"
    cat_type = str((cat_hit.get("cat") if cat_hit else "") or "").strip()
    if cat_type:
        cat_type = fix_catalog_item_category(cat_type, canon_base)
    if not is_equipment_category(cat_type, canon_base, tab=tab):
        enchant = 0
        sa = ""
        augment = ""
        rarity_val = ""
        vkey = "base"

    npc_rec = (npc_shop_prices or {}).get(canon_base) or (npc_shop_prices or {}).get(canon_base.lower())
    npc_shop_p = int(float(npc_rec.get("price") or 0)) if isinstance(npc_rec, dict) else 0
    npc_crystals = int(float(npc_rec.get("crystals") or 0)) if isinstance(npc_rec, dict) else 0
    if npc_crystals <= 0 and cat_hit:
        npc_crystals = int(float(cat_hit.get("crystals") or 0))
    cat_npc_p = int(float(cat_hit.get("npcPrice") or 0)) if cat_hit else 0
    npc_verified = bool(npc_shop_p > 0 or (cat_hit and cat_hit.get("npcPriceVerified") and cat_npc_p > 0))
    npc_p = npc_shop_p or cat_npc_p
    low_base = canon_base.lower()
    # Exclude Soulshots / Spiritshots / Blessed Spiritshots / Fishing Shots from Tavern character valuation
    # (players consume them rather than reselling them, and inflated shot prices distort character value).
    if (
        ("soulshot" in low_base or "spiritshot" in low_base or "fishing shot" in low_base or "fish shot" in low_base)
        and not low_base.startswith("recipe:")
    ):
        return {
            "name": raw_name,
            "baseItem": canon_base,
            "enchant": 0,
            "sa": "",
            "augment": "",
            "rarity": "",
            "variantKey": "base",
            "grade": grade,
            "cat": cat_type or "Supplies",
            "tab": tab,
            "qty": qty,
            "isTradeable": True,
            "confirmed": False,
            "isRefOnly": False,
            "unpriced": False,
            "haircut": 0.0,
            "unitPrice": 0,
            "confirmedAdena": 0,
            "estimatedAdena": 0,
            "liquidAdena": 0,
            "consistentCount": 0,
            "neededScans": 0,
            "needsTask": False,
            "priceSource": "🔋 соски (не врахов.)",
        }

    is_trivial_consumable = any(t in low_base for t in TRIVIAL_TASK_SUBSTRS)

    # Guard against noisy ref_price_bands inflating trivial NPC consumables (Antidotes, SoE, Potions)
    if is_trivial_consumable and enchant == 0 and not sa:
        conf_c = evaluate_item_price_confidence(
            canon_base,
            market_data,
            enchant=0,
            sa="",
            augment="",
            catalog_map=catalog_map,
            custom_corridors=custom_corridors,
            market_index=market_index,
            conf_cache=conf_cache,
        )
        max_cap = max(2500, npc_p * 2) if npc_p > 0 else 2500
        if conf_c["confirmed"] and conf_c["price"] <= max_cap:
            unit_c = conf_c["price"]
            total_c = unit_c * qty
            return {
                "name": raw_name,
                "baseItem": canon_base,
                "enchant": 0,
                "sa": "",
                "augment": "",
                "rarity": "",
                "variantKey": "base",
                "grade": grade,
                "cat": cat_type or "Supplies",
                "tab": tab,
                "qty": qty,
                "isTradeable": True,
                "confirmed": True,
                "isRefOnly": False,
                "haircut": 0.90,
                "unitPrice": unit_c,
                "confirmedAdena": total_c,
                "estimatedAdena": 0,
                "liquidAdena": int(round(total_c * 0.90)),
                "consistentCount": conf_c["consistentCount"],
                "neededScans": 0,
                "needsTask": False,
                "priceSource": conf_c["source"],
            }
        # Fallback cleanly to NPC resale value (50% of NPC shop price, capped)
        unit_npc = min(max_cap, int(round(npc_p * 0.5))) if npc_p > 0 else 0
        total_npc = unit_npc * qty
        return {
            "name": raw_name,
            "baseItem": canon_base,
            "enchant": 0,
            "sa": "",
            "augment": "",
            "rarity": "",
            "variantKey": "base",
            "grade": grade,
            "cat": cat_type or "Supplies",
            "tab": tab,
            "qty": qty,
            "isTradeable": True,
            "confirmed": bool(unit_npc > 0),
            "isRefOnly": False,
            "haircut": 1.0 if unit_npc > 0 else 0.0,
            "unitPrice": unit_npc,
            "confirmedAdena": total_npc,
            "estimatedAdena": 0,
            "liquidAdena": total_npc,
            "consistentCount": 0,
            "neededScans": 0,
            "needsTask": False,
            "priceSource": "🏪 NPC здача (витратник)" if unit_npc > 0 else "витратник",
        }

    # Check exact variant confidence in live marketData
    conf = evaluate_item_price_confidence(
        canon_base,
        market_data,
        enchant=enchant,
        sa=sa,
        augment=augment,
        catalog_map=catalog_map,
        custom_corridors=custom_corridors,
        market_index=market_index,
        conf_cache=conf_cache,
    )

    is_fast_liquid = (
        cat_type in ("Crafting", "Supplies", "Enchant", "Alchemy", "Currency")
        or tab in ("resource", "coins", "ресурс", "монети", "type-9", "type-1")
        or "soulshot" in low_base
        or "spiritshot" in low_base
        or "crystal (" in low_base
    )

    if conf["confirmed"]:
        total = conf["price"] * qty
        haircut = 0.92 if is_fast_liquid else (0.68 if (enchant >= 5 or augment) else 0.78)
        return {
            "name": raw_name,
            "baseItem": canon_base,
            "enchant": enchant,
            "sa": sa,
            "augment": augment,
            "rarity": rarity_val,
            "variantKey": vkey,
            "grade": grade,
            "cat": cat_type,
            "tab": tab,
            "qty": qty,
            "isTradeable": True,
            "confirmed": True,
            "isRefOnly": False,
            "haircut": haircut,
            "unitPrice": conf["price"],
            "confirmedAdena": total,
            "estimatedAdena": 0,
            "liquidAdena": int(round(total * haircut)),
            "consistentCount": conf["consistentCount"],
            "neededScans": 0,
            "needsTask": False,
            "priceSource": conf["source"],
        }

    # Tradeable MC-store box (e.g. 'Box with Rune of EXP & SP +15% for 60 minutes' = 3 MC):
    # If < 3 live market scans exist yet, value conservatively at 70% of MC store ceiling & skip cluttering HUD tasks!
    if mc_rec is not None and bool(mc_rec.get("tradeable", False)) and int(mc_rec.get("mcPrice") or 0) > 0:
        mc_p = int(mc_rec["mcPrice"])
        live_mc = get_live_mc_rate(market_data)
        est_mc_unit = int(round(mc_p * live_mc * 0.70))
        est_mc_total = est_mc_unit * qty
        return {
            "name": raw_name,
            "baseItem": canon_base,
            "enchant": 0,
            "sa": "",
            "augment": "",
            "rarity": "",
            "variantKey": "base",
            "grade": grade,
            "cat": str(mc_rec.get("category") or "MC Store"),
            "tab": tab,
            "qty": qty,
            "isTradeable": True,
            "confirmed": False,
            "isRefOnly": False,
            "unpriced": False,
            "mcStorePrice": mc_p,
            "haircut": 0.80,
            "unitPrice": est_mc_unit,
            "confirmedAdena": 0,
            "estimatedAdena": est_mc_total,
            "liquidAdena": int(round(est_mc_total * 0.80)),
            "consistentCount": conf["consistentCount"],
            "neededScans": 0,
            "needsTask": False,
            "priceSource": f"🪙 Маг. MC ({mc_p} MC)",
        }

    # Verified Aden / Starter NPC-shop item (0% tax baseline scanned via 🏪 NPC mode!):
    # Guaranteed instant NPC sell-back floor (50% of shop price) -> auto-completes HUD task!
    if npc_verified and npc_p > 0 and enchant == 0 and not sa and not augment:
        buyback_unit = max(1, int(round(npc_p * 0.50)))
        cry_floor = 0
        if npc_crystals > 0 and grade in ("D", "C", "B", "A", "S"):
            cry_item_name = f"Crystal ({grade}-Grade)"
            cry_key = (cry_item_name.lower(), "base")
            cry_lots = (
                (market_index.get(cry_key) or [])
                if market_index is not None
                else [
                    m for m in (market_data or [])
                    if str(m.get("baseItem") or m.get("item") or "").strip().lower() == cry_item_name.lower()
                ]
            )
            cry_raw_buys = [
                m for m in cry_lots
                if "buy" in str(m.get("type") or "").lower()
                and int(m.get("id") or 0) > 40
                and is_valid_market_seller(str(m.get("seller") or ""))
            ]
            cry_buys, _ = filter_statistical_outliers(cry_raw_buys, [])
            cry_exit = compute_instant_crystal_exit(npc_crystals, cry_buys)
            if cry_exit and cry_exit.get("fully_covered"):
                cry_floor = min(npc_p, int(round(int(cry_exit["revenue"]) * 0.90)))
        unit_floor = max(buyback_unit, cry_floor)
        total_floor = unit_floor * qty
        src_lbl = (
            f"💎 NPC+Крист. ({npc_p:,}a)"
            if cry_floor > buyback_unit
            else f"🏪 NPC ({npc_p:,}a · здача 50%)"
        )
        return {
            "name": raw_name,
            "baseItem": canon_base,
            "enchant": 0,
            "sa": "",
            "augment": "",
            "rarity": rarity_val,
            "variantKey": "base",
            "grade": grade,
            "cat": cat_type,
            "tab": tab,
            "qty": qty,
            "isTradeable": True,
            "confirmed": True,
            "isRefOnly": False,
            "unpriced": False,
            "haircut": 1.0,
            "unitPrice": unit_floor,
            "confirmedAdena": total_floor,
            "estimatedAdena": 0,
            "liquidAdena": total_floor,
            "consistentCount": conf["consistentCount"],
            "neededScans": 0,
            "needsTask": False,
            "priceSource": src_lbl,
        }

    # Not yet 3+ consistent prices for exact variant -> build strictly LIVE-DATA estimate.
    # NEVER sum unverified internet `ref_price_bands.json` into Adena totals (avoids phantom 359M valuations!).
    est_unit = 0
    ref_hint = 0
    price_source = conf["source"]
    is_unpriced = False
    haircut = 0.68 if (enchant > 0 or sa or augment) else 0.72

    rb_hint = get_reference_price_band(canon_base)
    if rb_hint:
        ref_hint = int(rb_hint[2])
    elif cat_hit and int(cat_hit.get("refPrice") or 0) > 0:
        ref_hint = int(cat_hit["refPrice"])
    elif npc_p > 0:
        ref_hint = npc_p

    if enchant > 0 or sa or augment:
        # 1. If we have 1-2 live scans of this exact variant in Lu4 Black, use them!
        if conf["price"] > 0:
            est_unit = conf["price"]
            price_source = f"~{conf['consistentCount']}/3 живих ({vkey})"
        else:
            # 2. Otherwise derive ONLY from a LIVE Lu4 Black base (+0) price (or live dual sword components)
            base_conf = evaluate_item_price_confidence(
                canon_base,
                market_data,
                enchant=0,
                sa="",
                augment="",
                catalog_map=catalog_map,
                custom_corridors=custom_corridors,
                market_index=market_index,
                conf_cache=conf_cache,
            )
            base_p = base_conf["price"]
            if base_p <= 0 and "*" in canon_base:
                dual_sum = 0
                parts_w = [p.strip() for p in canon_base.split("*") if p.strip()]
                all_live = True
                for part_w in parts_w:
                    p_conf = evaluate_item_price_confidence(
                        part_w, market_data, enchant=0, sa="", augment="",
                        catalog_map=catalog_map, custom_corridors=custom_corridors,
                        market_index=market_index, conf_cache=conf_cache,
                    )
                    if p_conf["price"] > 0:
                        dual_sum += p_conf["price"]
                    else:
                        all_live = False
                        break
                if all_live and dual_sum > 0:
                    base_p = dual_sum

            if base_p > 0:
                mult = ENCHANT_MULTIPLIERS.get(enchant, 1.0 + enchant * 1.8 if enchant > 10 else 1.0)
                if 1 <= enchant <= 4 and grade in _EST_ENCHANT_SCROLL_COST:
                    sc_w, sc_a = _EST_ENCHANT_SCROLL_COST[grade]
                    sc = sc_w if (tab in ("weapon", "зброя", "type-2") or cat_type == "Weapon") else sc_a
                    est_unit = int(round(max(base_p * mult, base_p + enchant * sc * 0.65)))
                else:
                    est_unit = int(round(base_p * mult))
                if sa:
                    est_unit = int(round(est_unit * 1.25))
                if augment:
                    est_unit = int(round(est_unit * 1.15))
                price_source = f"~від живої бази ({vkey})"
            else:
                is_unpriced = True
                price_source = f"❓ немає ціни бази ({vkey})"
    else:
        # Base unenchanted item with < 3 consistent prices
        if conf["price"] > 0:
            est_unit = conf["price"]
            price_source = f"~мало цін ({conf['consistentCount']}/3)"
        else:
            is_unpriced = True
            price_source = "❓ немає ціни в базі (0/3)"

    # Decide whether to create a HUD Research Task:
    # NEVER for enchanted (+N) items (per user requirement!) or trivial low-value consumables.
    needs_task = (
        enchant == 0
        and not sa
        and not augment
        and not is_trivial_consumable
        and not conf["confirmed"]
        and (
            tab in ("weapon", "armor", "accessory", "зброя", "обладунки", "біжутерія", "type-2", "type-3", "type-4")
            or cat_type in ("Weapon", "Armor", "Accessory", "Enchant", "Spellbook", "Crafting", "Alchemy", "Keys", "Recipe")
            or "soulshot" in low_base
            or "spiritshot" in low_base
            or (est_unit * qty >= 50_000)
            or (is_unpriced and len(canon_base) >= 4)
        )
    )

    est_total = est_unit * qty
    return {
        "name": raw_name,
        "baseItem": canon_base,
        "enchant": enchant,
        "sa": sa,
        "augment": augment,
        "rarity": rarity_val,
        "variantKey": vkey,
        "grade": grade,
        "cat": cat_type,
        "tab": tab,
        "qty": qty,
        "isTradeable": True,
        "confirmed": False,
        "isRefOnly": is_unpriced,
        "unpriced": is_unpriced,
        "refHintPrice": ref_hint,
        "haircut": haircut,
        "unitPrice": est_unit,
        "confirmedAdena": 0,
        "estimatedAdena": est_total,
        "liquidAdena": int(round(est_total * haircut)),
        "consistentCount": conf["consistentCount"],
        "neededScans": conf["neededScans"] if needs_task else 0,
        "needsTask": needs_task,
        "priceSource": price_source,
    }


def detect_character_role(classes_text: str) -> str:
    low = str(classes_text or "").lower()
    for role, kws in _ROLE_KEYWORDS:
        if any(k in low for k in kws):
            return role
    return "dd"


def get_live_mc_rate(market_data: List[Dict[str, Any]]) -> int:
    """Read live conservative Master Coin Sell rate from marketData (median of top-3 Sell lots, fallback 28,450a)."""
    buys: List[int] = []
    sells: List[int] = []
    now_ts = time.time()
    for lot in (market_data or []):
        it = str(lot.get("item") or "").strip().lower()
        if it not in ("mc (master coin)", "master coin", "mc"):
            continue
        ts = _entry_ts(lot)
        if ts > 0 and (now_ts - ts) > 72 * 3600:
            continue
        pr = int(float(lot.get("price") or 0))
        if 15_000 <= pr <= 60_000:
            if "buy" in str(lot.get("type") or "").lower():
                buys.append(pr)
            else:
                sells.append(pr)
    if sells:
        top_sells = sorted(sells)[:3]
        return int(round(statistics.median(top_sells)))
    if buys:
        return max(buys)
    return 28_450


def _estimate_body_floor_mc(lvl: int, role: str, subclasses: Any) -> int:
    """
    Calibrated LU4 Black gross floor price for a bare character ('тушка') based on live 559-lot audit.
    Remember: selling a character on Tavern deducts 15% commission (net = gross * 0.85).
    """
    if lvl <= 56:
        table = {"dd": 500, "tank": 500, "spoiler": 575, "crafter": 575, "support": 700}
    elif lvl <= 60:
        table = {"dd": 550, "tank": 550, "spoiler": 725, "crafter": 725, "support": 725}
    elif lvl <= 64:
        table = {"dd": 650, "tank": 650, "spoiler": 950, "crafter": 950, "support": 1125}
    else:
        extra = max(0, lvl - 65) * 140
        table = {
            "dd": 1450 + extra,
            "tank": 1400 + extra,
            "spoiler": 1475 + extra,
            "crafter": 1475 + extra,
            "support": 1750 + extra,
        }
    gross = int(table.get(role, 550))

    # Subclass premium depends on actual subclass level + high-demand farm/party class
    if isinstance(subclasses, list):
        for sub in subclasses:
            if isinstance(sub, dict):
                s_lvl = int(sub.get("lvl") or 20)
                s_cls = str(sub.get("cls") or "").lower()
            else:
                s_lvl = 40
                s_cls = str(sub).lower()
            if s_lvl >= 60:
                gross += 525
            elif s_lvl >= 52:
                gross += 315
            elif s_lvl >= 40:
                gross += 175
            else:
                gross += 65
            if any(k in s_cls for k in ("bounty", "мисливець", "warlord", "воєвода", "destroyer", "руйнівник", "bladedancer", "танцюрист", "swordsinger", "співець", "bishop", "єпископ", "шилен", "shillien", "overlord", "верховний")):
                gross += 100
    return gross


def evaluate_tavern_lot(
    lot: Dict[str, Any],
    db: Dict[str, Any],
    _catalog_map: Optional[Dict[str, Dict[str, Any]]] = None,
    _market_index: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
    _conf_cache: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
    _custom_corridors: Optional[Dict[str, Tuple[int, int]]] = None,
    _mc_rate: Optional[int] = None,
    _ignored_items: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """
    Full Tavern Character valuation splitting guaranteed cash/confirmed inventory (3+ prices)
    from estimated inventory (+N/SA/<3 prices) and non-tradeable (Personal/Quest) items,
    calibrated for Lu4 - Black (15% Tavern seller commission + liquidity haircuts).
    """
    market_data = db.get("marketData") or []
    catalog_items = db.get("catalogItems") or []
    raw_npc = db.get("npcShopPrices") or {}
    npc_shop_prices = {}
    if isinstance(raw_npc, dict):
        for nk, nv in raw_npc.items():
            if isinstance(nv, dict) and (
                int(float(nv.get("price") or 0)) > 0
                or int(float(nv.get("mcPrice") or 0)) > 0
                or str(nv.get("currency") or "").upper() == "MC"
            ):
                npc_shop_prices[nk] = nv
                npc_shop_prices[str(nk).strip().lower()] = nv
    catalog_map = _catalog_map if _catalog_map is not None else build_catalog_lookup(catalog_items)
    market_index = _market_index if _market_index is not None else build_market_index(market_data)
    conf_cache = _conf_cache if _conf_cache is not None else {}
    ignored_items = (
        _ignored_items
        if _ignored_items is not None
        else {str(x).strip().lower() for x in (db.get("tavernIgnoredItems") or []) if str(x).strip()}
    )
    custom_corridors = _custom_corridors
    if custom_corridors is None and isinstance(db.get("settings"), dict):
        from app_settings import get_effective_corridors
        custom_corridors = get_effective_corridors(db["settings"])

    mc_rate = _mc_rate if _mc_rate is not None else get_live_mc_rate(market_data)
    mc_price = max(1.0, float(lot.get("mcPrice") or 1000))
    adena_equiv = int(round(mc_price * mc_rate))

    # Parse structured inventoryItems OR legacy comma-separated `inventory` string
    raw_items: List[Dict[str, Any]] = []
    if isinstance(lot.get("inventoryItems"), list) and lot["inventoryItems"]:
        raw_items = [x for x in lot["inventoryItems"] if isinstance(x, dict)]
    elif isinstance(lot.get("inventory"), str) and lot["inventory"].strip():
        for chunk in re.split(r"[,;\n]+", lot["inventory"]):
            part = chunk.strip()
            if not part:
                continue
            qty = 1
            m_q = re.search(r"(?:\(\s*[x×]\s*(\d+)\s*\)|(?:^|\s)[x×]\s*(\d+))\s*$", part, re.IGNORECASE)
            if m_q:
                qty = max(1, int(m_q.group(1) or m_q.group(2) or 1))
                part = part[: m_q.start()].strip()
            raw_items.append({"name": part, "qty": qty, "tab": ""})

    evaluated_items: List[Dict[str, Any]] = []
    adena_direct = 0
    confirmed_adena = 0
    estimated_adena = 0
    confirmed_liquid_adena = 0
    total_liquid_adena = 0
    unpriced_count = 0
    non_tradeable_count = 0
    enchanted_count = 0
    enchanted_gear_list: List[str] = []
    rare_gear_list: List[str] = []
    will_list: List[str] = []
    max_gear_enchant = 0
    max_weapon_enchant = 0
    equip_plus6_count = 0
    equip_plus4_count = 0
    needs_task_items: List[Dict[str, Any]] = []

    for it in raw_items:
        ev = estimate_item_value(
            it,
            market_data=market_data,
            catalog_items=catalog_items,
            catalog_map=catalog_map,
            ignored_items=ignored_items,
            custom_corridors=custom_corridors,
            npc_shop_prices=npc_shop_prices,
            market_index=market_index,
            conf_cache=conf_cache,
        )
        is_tr = bool(ev.get("isTradeable"))
        base_nm = str(ev.get("baseItem") or ev.get("name") or "")
        cat_v = str(ev.get("cat") or "")
        tab_v = str(ev.get("tab") or "")
        grd_v = str(ev.get("grade") or "")
        rar_v = _normalize_rarity(ev.get("rarity") or (it.get("rarity") if isinstance(it, dict) else ""))
        is_cash = is_tr and base_nm == "Adena"
        is_combat_eq = is_combat_equipment_item(cat_v, base_nm, tab=tab_v, grade=grd_v, is_tradeable=is_tr)
        is_will_book = is_tr and is_elite_will_name(base_nm)
        is_rare_eq = is_combat_rare_item(cat_v, base_nm, tab=tab_v, grade=grd_v, rarity=rar_v, is_tradeable=is_tr)
        counts_in_val = is_combat_eq or is_will_book or is_cash
        ev["countsInValuation"] = counts_in_val
        ev["isCombatEquip"] = is_combat_eq
        ev["isCombatRare"] = is_rare_eq
        ev["isEliteWill"] = is_will_book
        if not rar_v and is_rare_eq:
            rar_v = _normalize_rarity(it.get("rarity") if isinstance(it, dict) else "")
        if rar_v and not ev.get("rarity"):
            ev["rarity"] = rar_v
        evaluated_items.append(ev)

        if not is_tr:
            non_tradeable_count += 1
        elif is_cash:
            adena_direct += ev["confirmedAdena"]
            confirmed_liquid_adena += ev["liquidAdena"]
            total_liquid_adena += ev["liquidAdena"]
        elif counts_in_val:
            confirmed_adena += ev["confirmedAdena"]
            estimated_adena += ev["estimatedAdena"]
            if ev["confirmed"]:
                confirmed_liquid_adena += ev["liquidAdena"]
            if ev.get("unpriced"):
                unpriced_count += 1
            total_liquid_adena += ev["liquidAdena"]
            if ev["needsTask"]:
                needs_task_items.append(ev)

        if is_rare_eq:
            pref = f"+{ev['enchant']} " if int(ev.get("enchant") or 0) > 0 else ""
            rare_gear_list.append(f"{pref}{base_nm} [{rar_v or 'Rare'}]")
        if is_will_book and base_nm not in will_list:
            will_list.append(base_nm)

        if is_combat_eq:
            ench_n = int(ev.get("enchant") or 0)
            if ench_n >= 4 or ev.get("sa"):
                enchanted_count += 1
            if ench_n > 0:
                enchanted_gear_list.append(f"+{ench_n} {base_nm}")
                if ench_n > max_gear_enchant:
                    max_gear_enchant = ench_n
                if ench_n >= 6:
                    equip_plus6_count += 1
                if ench_n >= 4:
                    equip_plus4_count += 1
                if str(tab_v).lower() in ("weapon", "зброя", "type-2") or cat_v.lower() == "weapon":
                    if ench_n > max_weapon_enchant:
                        max_weapon_enchant = ench_n

    # Detect learned elite Will skills on character
    skills_raw = lot.get("skills") if isinstance(lot.get("skills"), list) else []
    for sk in skills_raw:
        if not isinstance(sk, dict):
            continue
        snm = str(sk.get("name") or "").strip()
        sid_num = int(sk.get("skillId") or 0)
        if is_elite_will_name(snm, sid_num):
            lbl = f"{snm} (Skill Lv.{int(sk.get('lvl') or 1)})"
            if lbl not in will_list:
                will_list.append(lbl)

    confirmed_total_adena = adena_direct + confirmed_adena
    total_est_adena = confirmed_total_adena + estimated_adena

    confirmed_mc = round(confirmed_total_adena / mc_rate, 1)
    confirmed_liquid_mc = round(confirmed_liquid_adena / mc_rate, 1)
    total_est_mc = round(total_est_adena / mc_rate, 1)
    total_liquid_mc = round(total_liquid_adena / mc_rate, 1)
    net_body_mc_confirmed = round(max(0.0, mc_price - confirmed_liquid_mc), 1)
    net_body_mc_est = round(max(0.0, mc_price - total_liquid_mc), 1)

    confirmed_recovery_pct = round((confirmed_liquid_adena / max(1, adena_equiv)) * 100.0, 1)
    total_recovery_pct = round((total_liquid_adena / max(1, adena_equiv)) * 100.0, 1)

    lvl = max(1, min(85, int(lot.get("lvl") or 52)))
    subclasses = lot.get("subclasses") or []
    sub_count = len(subclasses) if isinstance(subclasses, list) else 0
    role = str(lot.get("role") or detect_character_role(str(lot.get("title") or "")))

    # Informational bare character metrics only — never added to equipment liquidation profit
    fair_body_mc = _estimate_body_floor_mc(lvl, role, subclasses)
    body_resale_net_mc = round(fair_body_mc * 0.85, 1)
    net_profit_confirmed_mc = round(confirmed_liquid_mc - mc_price, 1)
    net_profit_est_mc = round(total_liquid_mc - mc_price, 1)
    net_roi_confirmed_pct = round((net_profit_confirmed_mc / mc_price) * 100.0, 1)
    net_roi_est_pct = round((net_profit_est_mc / mc_price) * 100.0, 1)

    has_rare_gear = bool(rare_gear_list)
    has_will = bool(will_list)
    has_enchanted_set_6 = (equip_plus6_count >= 3) or (max_weapon_enchant >= 7)

    # Commercial verdict: Equipment (Weapon/Armor/Jewelry) + Rare Gear + Elite Will Books/Skills ONLY
    if has_rare_gear:
        verdict = "💎 ДЖЕКПОТ (RARE!)"
        verdict_code = "jackpot"
    elif has_will:
        verdict = "⚡ ДЖЕКПОТ (WILL!)"
        verdict_code = "jackpot"
    elif has_enchanted_set_6:
        verdict = (
            f"✨ ДЖЕКПОТ (СЕТ +{max_gear_enchant}!)"
            if equip_plus6_count >= 3
            else f"✨ ДЖЕКПОТ (ЗБРОЯ +{max_weapon_enchant}!)"
        )
        verdict_code = "jackpot"
    elif confirmed_recovery_pct >= 100.0:
        verdict = "🔥 ДЖЕКПОТ (Еквіп в +!)"
        verdict_code = "jackpot"
    elif (
        confirmed_recovery_pct >= 75.0
        or (total_recovery_pct >= 85.0 and unpriced_count <= 2)
        or max_gear_enchant >= 5
        or equip_plus4_count >= 3
    ):
        verdict = "💰 ВИГІДНИЙ ЕКВІП"
        verdict_code = "profit"
    elif needs_task_items:
        verdict = f"🎯 ДОСКАНУЙ {len(needs_task_items)} ЕКВІПУ"
        verdict_code = "needs_scan"
    elif total_recovery_pct < 50.0:
        verdict = "⚠️ Дорого / слабкий еквіп"
        verdict_code = "expensive"
    else:
        verdict = "⚖️ Ринкова"
        verdict_code = "fair"

    return {
        "mcRate": mc_rate,
        "mcPrice": mc_price,
        "adenaEquiv": adena_equiv,
        "adenaDirect": adena_direct,
        "confirmedAdena": confirmed_total_adena,
        "confirmedLiquidAdena": confirmed_liquid_adena,
        "estimatedAdena": estimated_adena,
        "totalEstAdena": total_est_adena,
        "totalLiquidAdena": total_liquid_adena,
        "confirmedMc": confirmed_mc,
        "confirmedLiquidMc": confirmed_liquid_mc,
        "totalEstMc": total_est_mc,
        "totalLiquidMc": total_liquid_mc,
        "netBodyMc": net_body_mc_est,
        "netBodyMcConfirmed": net_body_mc_confirmed,
        "netBodyMcEst": net_body_mc_est,
        "confirmedRecoveryPct": confirmed_recovery_pct,
        "totalRecoveryPct": total_recovery_pct,
        "fairBodyMc": fair_body_mc,
        "bodyResaleNetMc": body_resale_net_mc,
        "netProfitConfirmedMc": net_profit_confirmed_mc,
        "netProfitEstMc": net_profit_est_mc,
        "netRoiConfirmedPct": net_roi_confirmed_pct,
        "netRoiEstPct": net_roi_est_pct,
        "role": role,
        "lvl": lvl,
        "subCount": sub_count,
        "enchantedCount": enchanted_count,
        "hasEnchantedGear": bool(enchanted_gear_list),
        "enchantedGearCount": len(enchanted_gear_list),
        "enchantedGearPreview": ", ".join(enchanted_gear_list[:6]),
        "maxGearEnchant": max_gear_enchant,
        "equipPlus6Count": equip_plus6_count,
        "hasRareGear": has_rare_gear,
        "rareGearCount": len(rare_gear_list),
        "rareGearPreview": ", ".join(rare_gear_list[:6]),
        "hasWillSkillOrBook": has_will,
        "willCount": len(will_list),
        "willPreview": ", ".join(will_list[:4]),
        "nonTradeableCount": non_tradeable_count,
        "unpricedCount": unpriced_count,
        "needsScanCount": len(needs_task_items),
        "verdict": verdict,
        "verdictLabel": verdict,
        "verdictCode": verdict_code,
        "items": evaluated_items,
    }


_CRAFT_PART_SUFFIXES: Tuple[str, ...] = (
    " part",
    " piece",
    " fragment",
    " teardrop",
    " lining",
    " pattern",
    " design",
    " fabric",
    " head",
    " blade",
    " shaft",
    " edge",
    " gem",
    " jewel",
    " chain",
    " frame",
)


def _task_priority_tier(tab: str, cat: str, item_name: str) -> int:
    """Rank Finished Gear/Enchants/Shots (0) above Craft Parts/Materials/Books (1) above minor misc (2)."""
    t = str(tab or "").lower()
    c = str(cat or "")
    low = str(item_name or "").lower()
    if (
        "mana crystal" in low
        or t in ("resource", "ресурс", "type-9")
        or any(low.endswith(sfx) for sfx in _CRAFT_PART_SUFFIXES)
        or "recipe:" in low
    ):
        return 1
    if (
        t in ("weapon", "armor", "accessory", "зброя", "обладунки", "біжутерія", "type-2", "type-3", "type-4")
        or c in ("Weapon", "Armor", "Accessory", "Enchant")
        or "soulshot" in low
        or "spiritshot" in low
    ):
        return 0
    if c in ("Crafting", "Recipe", "Spellbook", "Keys", "Alchemy") or "spellbook" in low:
        return 1
    return 2


def compute_research_tasks(db: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Build prioritized HUD Research Tasks ('Завдання') for base (+0, non-SA, tradeable)
    items appearing in active Tavern characters that have < 3 consistent live market prices
    AND are not yet covered by verified NPC Shop prices (Aden / starter towns).
    Items deferred by the user ('⏳ Нема на ринку') remain at the bottom until sellers appear!
    """
    tavern_lots = db.get("tavernLots") or []
    if not tavern_lots:
        return []
    market_data = db.get("marketData") or []
    catalog_items = db.get("catalogItems") or []
    catalog_map = build_catalog_lookup(catalog_items)
    market_index = build_market_index(market_data)
    conf_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    raw_npc = db.get("npcShopPrices") or {}
    npc_shop_prices: Dict[str, Any] = {}
    if isinstance(raw_npc, dict):
        for nk, nv in raw_npc.items():
            if isinstance(nv, dict) and (
                int(float(nv.get("price") or 0)) > 0
                or int(float(nv.get("mcPrice") or 0)) > 0
                or str(nv.get("currency") or "").upper() == "MC"
            ):
                npc_shop_prices[nk] = nv
                npc_shop_prices[str(nk).strip().lower()] = nv

    custom_corridors = None
    if isinstance(db.get("settings"), dict):
        from app_settings import get_effective_corridors
        custom_corridors = get_effective_corridors(db["settings"])
    ignored_items = {str(x).strip().lower() for x in (db.get("tavernIgnoredItems") or []) if str(x).strip()}
    deferred_items = {str(x).strip().lower() for x in (db.get("tavernDeferredItems") or []) if str(x).strip()}
    by_item: Dict[str, Dict[str, Any]] = {}

    # Cache unit evaluation per unique (raw_name, sa, augment, rarity, tab, grade) so 27,000 duplicate
    # inventory rows across 350 characters evaluate ~250 unique base items ONCE (~10ms vs 520ms!).
    unit_eval_cache: Dict[Tuple[str, str, str, str, str, str], Tuple[bool, int, Dict[str, Any]]] = {}
    raw_fast_cache: Dict[Tuple[Any, ...], Optional[Tuple[bool, int, Dict[str, Any]]]] = {}

    for lot in tavern_lots:
        if not isinstance(lot, dict):
            continue
        if str(lot.get("status") or "active") == "sold":
            continue
        shop_id = lot.get("shopId") or lot.get("id")

        inv_list = lot.get("inventoryItems")
        if isinstance(inv_list, list) and inv_list:
            raw_items = inv_list
        elif isinstance(lot.get("inventory"), str) and lot["inventory"].strip():
            raw_items = []
            for chunk in re.split(r"[,;\n]+", lot["inventory"]):
                part = chunk.strip()
                if not part:
                    continue
                qty_p = 1
                m_q = re.search(r"(?:\(\s*[x×]\s*(\d+)\s*\)|(?:^|\s)[x×]\s*(\d+))\s*$", part, re.IGNORECASE)
                if m_q:
                    qty_p = max(1, int(m_q.group(1) or m_q.group(2) or 1))
                    part = part[: m_q.start()].strip()
                raw_items.append({"name": part, "qty": qty_p, "tab": ""})
        else:
            continue

        for raw_it in raw_items:
            if not isinstance(raw_it, dict) or raw_it.get("isPersonal"):
                continue
            ench_v = raw_it.get("enchant")
            if ench_v:
                try:
                    if int(ench_v) > 0:
                        continue
                except (TypeError, ValueError):
                    pass
            aug_raw = raw_it.get("augment")
            if aug_raw and str(aug_raw).strip():
                continue
            name_raw = raw_it.get("name")
            if not name_raw or name_raw == "Adena":
                continue
            tab_raw = raw_it.get("tab")
            if tab_raw == "quest":
                continue
            fast_key = (name_raw, tab_raw, raw_it.get("grade"), raw_it.get("sa"), raw_it.get("rarity"))
            cached_u = raw_fast_cache.get(fast_key)
            if cached_u is not None:
                if not cached_u[0]:
                    continue
                q_raw = raw_it.get("qty")
                qty_val = q_raw if (isinstance(q_raw, int) and q_raw >= 1) else (max(1, int(q_raw or 1)) if str(q_raw or "").isdigit() else 1)
                if qty_val < cached_u[1]:
                    continue
                can_task, min_qty_req, it = cached_u
                b_name = str(it.get("baseItem") or "").strip()
                b_low = b_name.lower()
                if not b_name or b_low in ignored_items:
                    continue
                hint_val = int(it.get("unitPrice") or 0) or int(it.get("refHintPrice") or 0)
                prio = _task_priority_tier(it.get("tab") or "", it.get("cat") or "", b_name)
                cc_val = int(it.get("consistentCount") or 0)
                needed_val = int(it.get("neededScans") or max(0, 3 - cc_val) or 3)
                is_deferred = (b_low in deferred_items) and (cc_val == 0)
                rec = by_item.get(b_low)
                if rec is None:
                    by_item[b_low] = {
                        "item": b_name,
                        "grade": it.get("grade") or "NG",
                        "cat": it.get("cat") or "",
                        "tab": it.get("tab") or "",
                        "priorityTier": prio,
                        "deferred": is_deferred,
                        "consistentCount": cc_val,
                        "neededScans": needed_val,
                        "estUnitPrice": hint_val,
                        "tavernCount": 1,
                        "sampleShopIds": [shop_id] if shop_id else [],
                        "reason": (
                            "⏳ Немає на ринку (очікує)"
                            if is_deferred
                            else (f"Є {cc_val}/3 узг. цін (Таверна)" if cc_val > 0 else "Немає ціни (0/3 · Таверна)")
                        ),
                    }
                else:
                    rec["tavernCount"] += 1
                    rec["priorityTier"] = min(rec["priorityTier"], prio)
                    if shop_id and shop_id not in rec["sampleShopIds"] and len(rec["sampleShopIds"]) < 5:
                        rec["sampleShopIds"].append(shop_id)
                    if hint_val > rec["estUnitPrice"]:
                        rec["estUnitPrice"] = hint_val
                continue
            tab_raw = tab_raw or ""
            tab_low = tab_raw.strip().lower() if isinstance(tab_raw, str) else str(tab_raw).strip().lower()
            if tab_low == "quest":
                continue
            r_name = name_raw.strip() if isinstance(name_raw, str) else str(name_raw).strip()
            if not r_name:
                continue
            r_low = r_name.lower()
            if r_low == "adena":
                continue
            sa_raw = raw_it.get("sa") or ""
            sa_str = sa_raw.strip() if isinstance(sa_raw, str) else str(sa_raw).strip()
            rar_raw = raw_it.get("rarity") or ""
            rar_str = rar_raw.strip() if isinstance(rar_raw, str) else str(rar_raw).strip()
            grd_raw = raw_it.get("grade") or ""
            grd_str = grd_raw.strip().upper() if isinstance(grd_raw, str) else str(grd_raw).strip().upper()
            q_raw = raw_it.get("qty")
            if isinstance(q_raw, int) and q_raw >= 1:
                qty_val = q_raw
            else:
                try:
                    qty_val = max(1, int(q_raw or 1))
                except (TypeError, ValueError):
                    qty_val = 1

            ukey = (r_low, sa_str.lower(), "", rar_str.lower(), tab_low, grd_str)
            tab_str = tab_low
            cached_u = unit_eval_cache.get(ukey)
            if cached_u is None:
                ev_u = estimate_item_value(
                    {
                        "name": r_name,
                        "enchant": 0,
                        "sa": sa_str,
                        "augment": "",
                        "rarity": rar_str,
                        "tab": tab_str,
                        "grade": grd_str,
                        "qty": 1,
                        "isPersonal": False,
                    },
                    market_data=market_data,
                    catalog_items=catalog_items,
                    catalog_map=catalog_map,
                    ignored_items=ignored_items,
                    custom_corridors=custom_corridors,
                    npc_shop_prices=npc_shop_prices,
                    market_index=market_index,
                    conf_cache=conf_cache,
                )
                if (
                    not ev_u.get("isTradeable")
                    or ev_u.get("confirmed")
                    or int(ev_u.get("mcStorePrice") or 0) > 0
                    or int(ev_u.get("enchant") or 0) > 0
                    or ev_u.get("sa")
                    or ev_u.get("augment")
                ):
                    cached_u = (False, 0, ev_u)
                elif ev_u.get("needsTask"):
                    cached_u = (True, 1, ev_u)
                else:
                    up = int(ev_u.get("unitPrice") or 0)
                    # Handle `est_unit * qty >= 50_000` rule for non-trivial unconfirmed consumables
                    b_low_chk = str(ev_u.get("baseItem") or "").lower()
                    is_triv = any(t in b_low_chk for t in TRIVIAL_TASK_SUBSTRS)
                    if up > 0 and not is_triv:
                        min_q = (50_000 + up - 1) // up
                        cached_u = (True, min_q, ev_u)
                    else:
                        cached_u = (False, 0, ev_u)
                unit_eval_cache[ukey] = cached_u
            raw_fast_cache[fast_key] = cached_u

            can_task, min_qty_req, it = cached_u
            if not can_task or qty_val < min_qty_req:
                continue

            b_name = str(it.get("baseItem") or "").strip()
            b_low = b_name.lower()
            if not b_name or b_low in ignored_items:
                continue
            hint_val = int(it.get("unitPrice") or 0) or int(it.get("refHintPrice") or 0)
            prio = _task_priority_tier(it.get("tab") or "", it.get("cat") or "", b_name)
            cc_val = int(it.get("consistentCount") or 0)
            needed_val = int(it.get("neededScans") or max(0, 3 - cc_val) or 3)
            # Auto un-defer if a live seller has now appeared on the market!
            is_deferred = (b_low in deferred_items) and (cc_val == 0)
            rec = by_item.get(b_low)
            if rec is None:
                by_item[b_low] = {
                    "item": b_name,
                    "grade": it.get("grade") or "NG",
                    "cat": it.get("cat") or "",
                    "tab": it.get("tab") or "",
                    "priorityTier": prio,
                    "deferred": is_deferred,
                    "consistentCount": cc_val,
                    "neededScans": needed_val,
                    "estUnitPrice": hint_val,
                    "tavernCount": 1,
                    "sampleShopIds": [shop_id] if shop_id else [],
                    "reason": (
                        "⏳ Немає на ринку (очікує)"
                        if is_deferred
                        else (
                            f"Є {cc_val}/3 узг. цін (Таверна)"
                            if cc_val > 0
                            else "Немає ціни (0/3 · Таверна)"
                        )
                    ),
                }
            else:
                rec["tavernCount"] += 1
                rec["priorityTier"] = min(rec["priorityTier"], prio)
                if shop_id and shop_id not in rec["sampleShopIds"] and len(rec["sampleShopIds"]) < 5:
                    rec["sampleShopIds"].append(shop_id)
                if hint_val > rec["estUnitPrice"]:
                    rec["estUnitPrice"] = hint_val

    # Active tasks on top (1-2/3 sellers & finished gear first); deferred '⏳ Нема на ринку' cleanly at bottom
    tasks = list(by_item.values())
    tasks.sort(
        key=lambda t: (
            1 if t.get("deferred") else 0,
            int(t["priorityTier"]),
            0 if int(t["consistentCount"]) > 0 else 1,
            -int(t["tavernCount"]),
            -int(t["estUnitPrice"]),
            t["item"].lower(),
        )
    )
    return tasks[:40]


_TAVERN_TAB_SUFFIX_MAP: Dict[str, str] = {
    "1": "coins",
    "2": "weapon",
    "3": "armor",
    "4": "accessory",
    "5": "accessory",
    "6": "accessory",
    "7": "other",
    "8": "other",
    "9": "resource",
    "10": "quest",
}


def _strip_html_tags(raw: str) -> str:
    import html as _html
    cleaned = re.sub(r"<[^>]+>", " ", str(raw or ""))
    return re.sub(r"\s+", " ", _html.unescape(cleaned)).strip()


def _parse_classes_text_py(raw_text: str) -> Dict[str, Any]:
    clean = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    segments = [s.strip() for s in clean.split("·") if s.strip()]
    parsed: List[Dict[str, Any]] = []
    for seg in segments:
        m = re.match(r"^(.+?)(?:,?\s*\(?Lv\.?\s*(\d+)\)?)\s*$", seg, re.IGNORECASE)
        if m:
            cls_name = re.sub(r"[,\s]+$", "", m.group(1)).strip()
            lvl_num = int(m.group(2) or 52)
            parsed.append({"cls": cls_name, "lvl": lvl_num})
        else:
            parsed.append({"cls": seg, "lvl": 52})
    main = parsed[0] if parsed else {"cls": clean or "Персонаж", "lvl": 52}
    subs = parsed[1:]
    max_lvl = max((int(p.get("lvl") or 0) for p in parsed), default=int(main.get("lvl") or 52))
    return {
        "mainClass": str(main.get("cls") or "Персонаж"),
        "mainLvl": int(main.get("lvl") or 52),
        "maxLvl": max(1, max_lvl),
        "subclasses": subs,
        "raw": clean,
    }


def _parse_mc_price_py(raw_text: str) -> float:
    cleaned = re.sub(r"\s+", "", str(raw_text or "")).replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    return float(m.group(1)) if m else 0.0


def parse_gender_from_chibi(raw_str: str) -> Tuple[str, str]:
    """Decode `(gender, chibi_filename)` from lu4.org `/chibi/R_M_S.jpg` portrait path (`0=male`, `1=female`)."""
    txt = str(raw_str or "").strip()
    if not txt:
        return ("", "")
    m = re.search(r"(?:^|[/\\(\s\"'])(\d+)_(\d+)_(\d+)\.(?:jpg|jpeg|png|webp)", txt, re.IGNORECASE)
    if not m:
        return ("", "")
    r_idx, m_idx, s_idx = m.group(1), m.group(2), m.group(3)
    gender = "male" if s_idx == "0" else ("female" if s_idx == "1" else "")
    return (gender, f"{r_idx}_{m_idx}_{s_idx}.jpg")


_RACE_TO_CHIBI_ID = {
    "людина": "0",
    "human": "0",
    "ельф": "1",
    "світлий ельф": "1",
    "elf": "1",
    "light elf": "1",
    "темний ельф": "2",
    "dark elf": "2",
    "орк": "3",
    "orc": "3",
    "гном": "4",
    "dwarf": "4",
}

_MAGE_CLASS_KEYWORDS = (
    "маг", "чарод", "некромант", "чорнокниж", "єпископ", "пророк", "півець",
    "оракул", "старійшина", "заклинач", "мудрец", "шаман", "верховн", "віщун",
    "призивач", "елементаль", "повелитель", "духівник", "послушник",
    "mage", "wizard", "sorcerer", "necromancer", "warlock", "bishop",
    "prophet", "cleric", "oracle", "elder", "spellsinger", "spellhowler",
    "overlord", "warcryer", "shaman", "mystic", "summoner",
)


def resolve_tavern_chibi(
    chibi: str = "",
    race: str = "",
    main_class: str = "",
    title: str = "",
    gender: str = "",
) -> str:
    """Return `/assets/chibi/<R>_<M>_<S>.jpg` for a Tavern character using stored chibi or race/class/gender."""
    raw_c = str(chibi or "").strip()
    if raw_c:
        m = re.search(r"(\d+_\d+_\d+\.(?:jpg|jpeg|png|webp))$", raw_c, re.IGNORECASE)
        if m:
            return f"/assets/chibi/{m.group(1)}"

    r_low = str(race or "").strip().lower()
    r_code = _RACE_TO_CHIBI_ID.get(r_low, "")
    if not r_code:
        t_low = str(title or "").strip().lower()
        for k, val in _RACE_TO_CHIBI_ID.items():
            if k in t_low:
                r_code = val
                break
    if not r_code:
        return ""

    cls_blob = f"{main_class} {title}".lower()
    is_mage = any(kw in cls_blob for kw in _MAGE_CLASS_KEYWORDS)
    m_code = "1" if is_mage else "0"
    g_low = str(gender or "").strip().lower()
    s_code = "1" if g_low == "female" else "0"
    return f"/assets/chibi/{r_code}_{m_code}_{s_code}.jpg"


def parse_tavern_list_html(raw_html: str, default_server: str = "Lu4 - Grey") -> List[Dict[str, Any]]:
    """
    Parse a saved or fetched Tavern character list page (`https://lu4.org/panel/market/8` or `Таверна.html`).
    Supports both the new 3-column layout (`[Персонаж, Ціна MC, Купити]`) and legacy 4-column layout (`[Персонаж, Інвентар, Ціна MC, Купити]`).
    """
    text = str(raw_html or "")
    if not text.strip():
        return []

    srv_match = re.search(
        r'id=["\']dropdown-default-primary["\'][^>]*>(.*?)</button>',
        text,
        re.IGNORECASE | re.DOTALL,
    )
    server = _strip_html_tags(srv_match.group(1)) if srv_match else default_server
    if not server:
        server = default_server

    tbody_match = re.search(
        r'<table[^>]*class=["\'][^"\']*table-striped[^"\']*["\'][^>]*>.*?<tbody[^>]*>(.*?)</tbody>',
        text,
        re.IGNORECASE | re.DOTALL,
    )
    tbody_html = tbody_match.group(1) if tbody_match else text
    rows_out: List[Dict[str, Any]] = []

    for tr_m in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", tbody_html, re.IGNORECASE | re.DOTALL):
        tr_html = tr_m.group(1)
        id_m = re.search(r"(?:shop_id=|purchase-character/)(\d+)", tr_html, re.IGNORECASE)
        if not id_m:
            continue
        shop_id = int(id_m.group(1))
        tds = [m.group(1) for m in re.finditer(r"<td\b[^>]*>(.*?)</td>", tr_html, re.IGNORECASE | re.DOTALL)]
        if not tds:
            continue

        td0 = tds[0]
        ps = [m.group(1) for m in re.finditer(r"<p\b[^>]*>(.*?)</p>", td0, re.IGNORECASE | re.DOTALL)]
        race = _strip_html_tags(ps[0]) if ps else ""
        cls_raw = _strip_html_tags(ps[1]) if len(ps) > 1 else _strip_html_tags(td0)
        cls_info = _parse_classes_text_py(cls_raw)

        # New 3-column layout puts MC price in tds[1]; legacy 4-column layout puts it in tds[2]
        mc_price = 0.0
        for td_cell in tds[1:]:
            if "purchase-character/" in td_cell or "get-inventory" in td_cell:
                continue
            cand = _parse_mc_price_py(_strip_html_tags(td_cell))
            if cand > 0:
                mc_price = cand
                break

        inv_link_m = re.search(r'href=["\']([^"\']*get-inventory\?shop_id=\d+[^"\']*)["\']', tr_html, re.IGNORECASE)
        purchase_url = f"https://lu4.org/panel/market/purchase-character/{shop_id}"
        inventory_url = inv_link_m.group(1).strip() if inv_link_m else purchase_url
        title = f"{race} — {cls_info['raw']}" if race else cls_info["raw"]
        gender, chibi = parse_gender_from_chibi(td0)

        rows_out.append({
            "shopId": shop_id,
            "server": server,
            "race": race,
            "gender": gender,
            "chibi": chibi,
            "title": title,
            "mainClass": cls_info["mainClass"],
            "lvl": cls_info["maxLvl"],
            "subclasses": cls_info["subclasses"],
            "mcPrice": mc_price,
            "purchaseUrl": purchase_url,
            "inventoryUrl": inventory_url,
        })

    return rows_out


def _parse_inventory_rows_from_pane(pane_html: str, pane_id: str) -> List[Dict[str, Any]]:
    sfx_m = re.search(r"-(\d+)$", str(pane_id or "").strip())
    sfx = sfx_m.group(1) if sfx_m else ""
    tab = _TAVERN_TAB_SUFFIX_MAP.get(sfx, "")
    items: List[Dict[str, Any]] = []

    for tr_m in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", pane_html, re.IGNORECASE | re.DOTALL):
        tr_html = tr_m.group(1)
        if "l2-item" not in tr_html or "l2-name" not in tr_html:
            continue

        name_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bl2-name\b[^"\']*["\'][^>]*>(.*?)</span>\s*(?:<span\b|</p>)',
            tr_html,
            re.IGNORECASE | re.DOTALL,
        )
        if not name_m:
            # Handle nested <span class="l2-add"> inside <span class="l2-name">
            name_m = re.search(
                r'<span\b[^>]*class=["\'][^"\']*\bl2-name\b[^"\']*["\'][^>]*>(.*?)</p>',
                tr_html,
                re.IGNORECASE | re.DOTALL,
            )
        if not name_m:
            continue

        # Isolate the inner HTML of `.l2-name` up to its closing `</span>` (accounting for optional child `.l2-add` span)
        l2_block = name_m.group(0)
        add_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bl2-add\b[^"\']*["\'][^>]*>(.*?)</span>',
            l2_block,
            re.IGNORECASE | re.DOTALL,
        )
        sa = _strip_html_tags(add_m.group(1)) if add_m else ""

        # Extract base item text before any sibling badge/quantity spans
        l2_name_open = re.search(r'<span\b[^>]*class=["\'][^"\']*\bl2-name\b[^"\']*["\'][^>]*>', l2_block, re.IGNORECASE)
        after_open = l2_block[l2_name_open.end() :] if l2_name_open else l2_block
        if add_m:
            after_without_add = re.sub(
                r'<span\b[^>]*class=["\'][^"\']*\bl2-add\b[^"\']*["\'][^>]*>.*?</span>',
                "",
                after_open,
                count=1,
                flags=re.IGNORECASE | re.DOTALL,
            )
        else:
            after_without_add = after_open
        base_raw = after_without_add.split("</span>", 1)[0]
        base_name = _strip_html_tags(base_raw)
        if not base_name:
            continue

        grade_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bbg-black\b[^"\']*["\'][^>]*>(.*?)</span>',
            tr_html,
            re.IGNORECASE | re.DOTALL,
        )
        grade = (_strip_html_tags(grade_m.group(1)).upper() if grade_m else "") or "NG"

        ench_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bbg-success\b[^"\']*["\'][^>]*>\s*\+(\d+)\s*</span>',
            tr_html,
            re.IGNORECASE,
        )
        enchant = int(ench_m.group(1)) if ench_m else 0
        if not is_equipment_category("", base_name, tab=tab):
            enchant = 0

        # Quantity from right `<td class="text-end">` or `(x123)` span
        qty = 1
        td_end_m = re.search(
            r'<td\b[^>]*class=["\'][^"\']*\btext-end\b[^"\']*["\'][^>]*>(.*?)</td>',
            tr_html,
            re.IGNORECASE | re.DOTALL,
        )
        if td_end_m:
            digits = re.sub(r"[^\d]", "", _strip_html_tags(td_end_m.group(1)))
            if digits:
                qty = max(1, int(digits))
        if qty == 1:
            span_q_m = re.search(r"\(\s*x\s*(\d+)\s*\)", tr_html, re.IGNORECASE)
            if span_q_m:
                qty = max(1, int(span_q_m.group(1)))

        attr_m = re.search(
            r'<div\b[^>]*class=["\'][^"\']*\bitem-attribute-list\b[^"\']*["\'][^>]*>(.*?)</div>',
            tr_html,
            re.IGNORECASE | re.DOTALL,
        )
        augment = _strip_html_tags(attr_m.group(1)) if attr_m else ""

        icon_m = re.search(r'<span\b[^>]*class=["\'][^"\']*\bl2-icon\b[^"\']*["\'][^>]*>.*?<img\b[^>]*src=["\']([^"\']+)["\']', tr_html, re.IGNORECASE | re.DOTALL)
        icon_file = icon_m.group(1).strip().split("/")[-1] if icon_m else ""

        is_personal = base_name.lower().startswith("personal ") or tab == "quest"

        # Detect Rare/Masterwork badge (`badge bg-warning` -> 'Рідкий' / 'Rare' / 'Foundation') on real D..S equipment
        warn_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bbg-warning\b[^"\']*["\'][^>]*>(.*?)</span>',
            tr_html,
            re.IGNORECASE | re.DOTALL,
        )
        warn_lbl = _strip_html_tags(warn_m.group(1)).lower() if warn_m else ""
        rarity = ""
        if (
            warn_lbl in ("рідкий", "рідкісний", "rare", "masterwork", "foundation")
            and tab in ("weapon", "armor", "accessory")
            and sfx != "6"
            and not is_personal
            and grade in ("D", "C", "B", "A", "S")
            and not _DURATION_ADD_RE.fullmatch(sa)
            and not _TIER_ADD_RE.fullmatch(sa)
        ):
            rarity = "Rare"

        items.append({
            "name": base_name,
            "sa": sa,
            "grade": grade,
            "enchant": enchant,
            "qty": qty,
            "tab": tab,
            "isPersonal": is_personal,
            "augment": augment,
            "rarity": rarity,
            "iconFile": icon_file,
        })

    return items


def parse_tavern_purchase_html(
    raw_html: str,
    shop_id: Optional[int] = None,
    default_server: str = "Lu4 - Grey",
) -> Dict[str, Any]:
    """
    Parse a saved or fetched Tavern character purchase/inventory page
    (`https://lu4.org/panel/market/purchase-character/<shopId>` or `Покупка персонажа.html`).
    Supports both the new `#character-summary-title` + `#character-inventory-1..10` layout and legacy `#type-1..10` markup.
    """
    text = str(raw_html or "")
    if not text.strip():
        return {}

    sid = int(shop_id or 0)
    if sid <= 0:
        m_act = re.search(r"purchase-character(?:-action\?shop_id=|/)(\d+)", text, re.IGNORECASE)
        if m_act:
            sid = int(m_act.group(1))

    srv_match = re.search(
        r'id=["\']dropdown-default-primary["\'][^>]*>(.*?)</button>',
        text,
        re.IGNORECASE | re.DOTALL,
    )
    server = _strip_html_tags(srv_match.group(1)) if srv_match else default_server
    if not server:
        server = default_server

    # 1. Character header: new `#character-summary-title` + subtitle (`Людина · Lv. 67`) + subjob tabs
    title_m = re.search(
        r'id=["\']character-summary-title["\'][^>]*>(.*?)</h\d>',
        text,
        re.IGNORECASE | re.DOTALL,
    )
    main_class = _strip_html_tags(title_m.group(1)) if title_m else ""
    race = ""
    main_lvl = 52
    if title_m:
        after_hdr = text[title_m.end() : title_m.end() + 450]
        sub_p_m = re.search(r"<p\b[^>]*>(.*?)</p>", after_hdr, re.IGNORECASE | re.DOTALL)
        if sub_p_m:
            sub_txt = _strip_html_tags(sub_p_m.group(1))
            parts = [p.strip() for p in sub_txt.split("·") if p.strip()]
            if parts:
                race = parts[0]
            lvl_m = re.search(r"Lv\.?\s*(\d+)", sub_txt, re.IGNORECASE)
            if lvl_m:
                main_lvl = int(lvl_m.group(1))

    # Extract Main + Subjob buttons (`data-bs-target="#character-subjob-0..N"`)
    subjob_entries: List[Dict[str, Any]] = []
    for sj_m in re.finditer(
        r'data-bs-target=["\']#character-subjob-(\d+)["\'][^>]*>(.*?)</button>',
        text,
        re.IGNORECASE | re.DOTALL,
    ):
        idx = int(sj_m.group(1))
        sj_inner = sj_m.group(2)
        cls_m = re.search(r'<span\b[^>]*class=["\'][^"\']*fw-semibold[^"\']*["\'][^>]*>(.*?)</span>', sj_inner, re.IGNORECASE | re.DOTALL)
        cls_name = _strip_html_tags(cls_m.group(1)) if cls_m else _strip_html_tags(sj_inner)
        lvl_m = re.search(r"Lv\.?\s*(\d+)", _strip_html_tags(sj_inner), re.IGNORECASE)
        lvl_val = int(lvl_m.group(1)) if lvl_m else main_lvl
        subjob_entries.append({"idx": idx, "cls": cls_name, "lvl": lvl_val})

    subjob_entries.sort(key=lambda x: x["idx"])
    if subjob_entries:
        if not main_class:
            main_class = str(subjob_entries[0]["cls"])
        main_lvl = int(subjob_entries[0]["lvl"] or main_lvl)
        subclasses = [{"cls": e["cls"], "lvl": int(e["lvl"])} for e in subjob_entries[1:]]
        max_lvl = max((int(e["lvl"]) for e in subjob_entries), default=main_lvl)
        classes_chain = " · ".join(f"{e['cls']} (Lv. {e['lvl']})" for e in subjob_entries)
    else:
        # Legacy fallback
        legacy_race_m = re.search(r'<div[^>]*class=["\'][^"\']*block-content[^"\']*["\'][^>]*>.*?<p[^>]*class=["\'][^"\']*fw-semibold[^"\']*["\'][^>]*>(.*?)</p>\s*<p[^>]*>(.*?)</p>', text, re.IGNORECASE | re.DOTALL)
        if legacy_race_m and not main_class:
            race = _strip_html_tags(legacy_race_m.group(1))
            cls_info = _parse_classes_text_py(_strip_html_tags(legacy_race_m.group(2)))
            main_class = cls_info["mainClass"]
            main_lvl = cls_info["mainLvl"]
            max_lvl = cls_info["maxLvl"]
            subclasses = cls_info["subclasses"]
            classes_chain = cls_info["raw"]
        else:
            max_lvl = main_lvl
            subclasses = []
            classes_chain = f"{main_class} (Lv. {main_lvl})" if main_class else f"Персонаж #{sid}"

    full_title = f"{race} — {classes_chain}" if race else classes_chain

    # 2. Price in MC: new `#purchase-form .item-price` or submit button (`Purchase for 1700 MC`), fallback `#total-price`
    mc_price = 0.0
    price_m = re.search(
        r'class=["\'][^"\']*\bitem-price\b[^"\']*["\'][^>]*>(.*?)</p>',
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if price_m:
        mc_price = _parse_mc_price_py(_strip_html_tags(price_m.group(1)))
    if mc_price <= 0:
        btn_m = re.search(r"Purchase\s+for\s+([\d\s.,]+)\s*MC", text, re.IGNORECASE)
        if btn_m:
            mc_price = _parse_mc_price_py(btn_m.group(1))
    if mc_price <= 0:
        tot_m = re.search(r'id=["\']total-price["\'][^>]*>(.*?)</', text, re.IGNORECASE | re.DOTALL)
        if tot_m:
            mc_price = _parse_mc_price_py(_strip_html_tags(tot_m.group(1)))

    # 3. Extract leaf inventory panes (`id="character-inventory-1..10"` or legacy `id="type-1..10"`)
    # Crucial: match only numbered leaf panes (`character-inventory-\d+` or `type-\d+`) so outer `#character-inventory` is never double-counted!
    pane_starts = list(
        re.finditer(
            r'<div\b[^>]*\bid=["\']((?:character-inventory|type)-\d+)["\'][^>]*>',
            text,
            re.IGNORECASE,
        )
    )
    inventory_items: List[Dict[str, Any]] = []
    if pane_starts:
        for idx, pm in enumerate(pane_starts):
            pane_id = pm.group(1)
            start_pos = pm.end()
            end_pos = pane_starts[idx + 1].start() if idx + 1 < len(pane_starts) else len(text)
            chunk = text[start_pos:end_pos]
            # Stop before footer/modal/purchase-form if on last pane
            form_cut = chunk.find('id="purchase-form"')
            if form_cut > 0:
                chunk = chunk[:form_cut]
            inventory_items.extend(_parse_inventory_rows_from_pane(chunk, pane_id))
    else:
        inventory_items.extend(_parse_inventory_rows_from_pane(text, "type-8"))

    skills = parse_tavern_skills_html(text)
    pic_m = re.search(r'<img\b[^>]*class=["\'][^"\']*\bitem-picture\b[^"\']*["\'][^>]*>', text, re.IGNORECASE)
    gender, chibi = parse_gender_from_chibi(pic_m.group(0) if pic_m else "")
    if not gender:
        gender, chibi = parse_gender_from_chibi(text[:8000])

    return {
        "shopId": sid,
        "server": server,
        "race": race,
        "gender": gender,
        "chibi": chibi,
        "title": full_title,
        "mainClass": main_class,
        "lvl": max_lvl,
        "subclasses": subclasses,
        "mcPrice": mc_price if mc_price > 0 else 1000.0,
        "purchaseUrl": f"https://lu4.org/panel/market/purchase-character/{sid}" if sid > 0 else "",
        "inventoryItems": inventory_items,
        "skills": skills,
    }


_OCR_GARBAGE_BASE_NAMES: Set[str] = {"dwa", "gustaffo", "apon re", "offer only 1 dont", "spellbook:"}


def sanitize_non_equip_variants_in_db(db: Dict[str, Any]) -> Dict[str, int]:
    """
    Normalize misclassified catalog categories, strip erroneous `(Аугм.)`/`[SA]` tags from genuine
    non-equipment scans (Life Stones & intact Spellbooks), and delete bogus `+N`/variant lots on
    resources, consumables, scrolls, spellbooks, recipes, and OCR junk (while recording IDs in deletedLotIds).
    """
    if not isinstance(db, dict):
        return {"catalogFixed": 0, "catalogRemoved": 0, "lotsRemoved": 0, "lotsNormalized": 0, "historyCleaned": 0, "tavernUpdated": 0}

    stats = {
        "catalogFixed": 0,
        "catalogRemoved": 0,
        "lotsRemoved": 0,
        "lotsNormalized": 0,
        "historyCleaned": 0,
        "tavernUpdated": 0,
    }

    catalog = db.get("catalogItems")
    cat_by_low: Dict[str, str] = {}
    if isinstance(catalog, list):
        clean_catalog: List[Dict[str, Any]] = []
        seen_names: Set[str] = set()
        for c in catalog:
            if not isinstance(c, dict):
                continue
            cname = re.sub(r"\s+", " ", str(c.get("name") or "").strip())
            if not cname:
                continue
            clow = cname.lower()
            is_var_entry = bool(c.get("isVariantEntry"))
            if clow in _OCR_GARBAGE_BASE_NAMES or (str(c.get("baseItem") or "").strip().lower() in _OCR_GARBAGE_BASE_NAMES):
                stats["catalogRemoved"] += 1
                continue
            if clow == "+6 damascus* damascus":
                cname = "+6 Damascus*Damascus"
                c["name"] = cname
                c["baseItem"] = "Damascus*Damascus"
                c["cat"] = "Weapon"
                clow = cname.lower()

            base_ref = str(c.get("baseItem") or cname).strip()
            fixed_cat = fix_catalog_item_category(c.get("cat") or "", base_ref)
            if fixed_cat != str(c.get("cat") or "").strip():
                c["cat"] = fixed_cat
                stats["catalogFixed"] += 1

            # Drop erroneous isVariantEntry rows attached to Crafting/Supplies/Recipe/Spellbook/Enchant/Currency/Keys
            if is_var_entry and not is_equipment_category(c.get("cat") or "", base_ref):
                stats["catalogRemoved"] += 1
                continue
            # Also drop bogus trailing '(Аугм.)' / '+N' non-equip entries lacking isVariantEntry flag
            if not is_equipment_category(c.get("cat") or "", base_ref) and (
                re.search(r"\(аугм\.?\)\s*$", clow) or re.match(r"^\+\s*\d{1,2}\s+", clow)
            ):
                stats["catalogRemoved"] += 1
                continue
            if clow in seen_names:
                stats["catalogRemoved"] += 1
                continue
            seen_names.add(clow)
            if not is_var_entry:
                cat_by_low[clow] = str(c.get("cat") or "")
            clean_catalog.append(c)
        db["catalogItems"] = clean_catalog

    market = db.get("marketData")
    del_ids_raw = db.setdefault("deletedLotIds", [])
    del_id_set: Set[int] = set()
    if isinstance(del_ids_raw, list):
        for x in del_ids_raw:
            try:
                xi = int(x)
                if xi > 0:
                    del_id_set.add(xi)
            except (TypeError, ValueError):
                pass

    if isinstance(market, list):
        kept_lots: List[Dict[str, Any]] = []
        removed_variant_display_names: Set[str] = set()
        seen_base_key_idx: Dict[Tuple[str, str, str, str], int] = {}

        for m in market:
            if not isinstance(m, dict):
                continue
            raw_item = str(m.get("item") or "").strip()
            base_item = str(m.get("baseItem") or raw_item).strip()
            low_item = raw_item.lower()
            low_base = base_item.lower()
            m_id = 0
            try:
                m_id = int(m.get("id") or 0)
            except (TypeError, ValueError):
                m_id = 0

            # Normalize Damascus*Damascus spacing glitch -> genuine Weapon lot
            if "damascus* damascus" in low_item or "damascus* damascus" in low_base:
                m["item"] = raw_item.replace("Damascus* Damascus", "Damascus*Damascus")
                m["baseItem"] = "Damascus*Damascus"
                m["cat"] = "Weapon"
                raw_item = m["item"]
                base_item = m["baseItem"]
                low_item = raw_item.lower()
                low_base = base_item.lower()

            if low_base in _OCR_GARBAGE_BASE_NAMES or low_item in _OCR_GARBAGE_BASE_NAMES:
                stats["lotsRemoved"] += 1
                if raw_item:
                    removed_variant_display_names.add(low_item)
                if m_id > 0:
                    del_id_set.add(m_id)
                continue

            eff_cat = fix_catalog_item_category(cat_by_low.get(low_base) or m.get("cat") or "", base_item)
            if eff_cat != str(m.get("cat") or "").strip():
                m["cat"] = eff_cat

            ench = int(m.get("enchant") or 0)
            sa = str(m.get("sa") or "").strip()
            aug = str(m.get("augment") or "").strip()
            rar = str(m.get("rarity") or "").strip()
            vk = str(m.get("variantKey") or "base").strip() or "base"
            has_variant = ench > 0 or bool(sa) or bool(aug) or bool(rar) or vk.lower() != "base"

            if not is_equipment_category(eff_cat, base_item) and has_variant:
                # 1) Life Stone only suffered spurious '(Аугм.)' text -> recover valid prices back to 'base'
                if "life stone" in low_base and ench == 0 and not sa and not rar:
                    try:
                        pr_val = int(float(m.get("price") or 0))
                    except (TypeError, ValueError):
                        pr_val = 0
                    if pr_val >= 100_000:
                        m["item"] = base_item
                        m["baseItem"] = base_item
                        m["enchant"] = 0
                        m["sa"] = ""
                        m["augment"] = ""
                        m["rarity"] = ""
                        m["variantKey"] = "base"
                        m["cat"] = eff_cat or "Supplies"
                        removed_variant_display_names.add(low_item)
                        stats["lotsNormalized"] += 1
                    else:
                        removed_variant_display_names.add(low_item)
                        stats["lotsRemoved"] += 1
                        if m_id > 0:
                            del_id_set.add(m_id)
                        continue
                # 2) Intact Spellbook whose final name word matched an SA keyword ('Spellbook: Resist Wind')
                elif (
                    low_base.startswith("spellbook:")
                    and ench == 0
                    and not aug
                    and not rar
                    and "[" not in raw_item
                    and sa
                    and low_item.endswith(sa.lower())
                    and len(low_base) > len("spellbook:")
                ):
                    m["item"] = raw_item
                    m["baseItem"] = raw_item
                    m["enchant"] = 0
                    m["sa"] = ""
                    m["augment"] = ""
                    m["rarity"] = ""
                    m["variantKey"] = "base"
                    m["cat"] = "Spellbook"
                    stats["lotsNormalized"] += 1
                else:
                    # 3) All bogus +N / SA / Rare lots on non-equipment (e.g. +7 Varnish, +10 Asofe, +6 Enria, +4 MC...)
                    removed_variant_display_names.add(low_item)
                    stats["lotsRemoved"] += 1
                    if m_id > 0:
                        del_id_set.add(m_id)
                    continue

            lk = (
                str(m.get("baseItem") or m.get("item") or "").strip().lower(),
                str(m.get("variantKey") or "base").strip().lower(),
                str(m.get("seller") or "").strip().lower(),
                str(m.get("type") or "Sell").strip().lower(),
            )
            if lk in seen_base_key_idx:
                prev_idx = seen_base_key_idx[lk]
                if _entry_ts(m) > _entry_ts(kept_lots[prev_idx]):
                    old_id = int(kept_lots[prev_idx].get("id") or 0)
                    if old_id > 0:
                        del_id_set.add(old_id)
                    kept_lots[prev_idx] = m
                elif m_id > 0:
                    del_id_set.add(m_id)
                continue
            seen_base_key_idx[lk] = len(kept_lots)
            kept_lots.append(m)

        db["marketData"] = kept_lots
        if del_id_set:
            db["deletedLotIds"] = sorted(del_id_set)[-500:]

        hist = db.get("priceHistory")
        if isinstance(hist, list):
            clean_hist: List[Dict[str, Any]] = []
            for h in hist:
                if not isinstance(h, dict):
                    continue
                hit_name = str(h.get("item") or "").strip()
                hit_low = hit_name.lower()
                if "life stone" in hit_low and "(аугм" in hit_low:
                    h["item"] = re.sub(r"\s*\(аугм\.?\)\s*$", "", hit_name, flags=re.IGNORECASE).strip()
                    stats["historyCleaned"] += 1
                elif hit_low in removed_variant_display_names or (
                    not is_equipment_category(cat_by_low.get(re.sub(r"^\+\s*\d{1,2}\s+", "", hit_low), ""), hit_name)
                    and (re.match(r"^\+\s*\d{1,2}\s+", hit_low) or hit_low in _OCR_GARBAGE_BASE_NAMES)
                ):
                    stats["historyCleaned"] += 1
                    continue
                clean_hist.append(h)
            db["priceHistory"] = clean_hist

    # Refresh stale Tavern character evaluations (e.g. Penitent's Manacles no longer triggers hasEnchantedGear)
    tavern_lots = db.get("tavernLots")
    if isinstance(tavern_lots, list) and tavern_lots:
        market_data_now = db.get("marketData") or []
        catalog_items_now = db.get("catalogItems") or []
        catalog_map_now = build_catalog_lookup(catalog_items_now)
        market_index_now = build_market_index(market_data_now)
        conf_cache_now: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for tlot in tavern_lots:
            if not isinstance(tlot, dict):
                continue
            inv = tlot.get("inventoryItems") or []
            changed_inv = False
            for it in inv:
                if isinstance(it, dict) and int(it.get("enchant") or 0) > 0:
                    if not is_equipment_category("", str(it.get("name") or ""), tab=str(it.get("tab") or "")):
                        it["enchant"] = 0
                        changed_inv = True
            ev_old = tlot.get("evaluation")
            has_manacles = any("penitent" in str(it.get("name") or "").lower() for it in inv if isinstance(it, dict))
            if changed_inv or has_manacles or (isinstance(ev_old, dict) and ev_old.get("hasEnchantedGear")):
                new_ev = evaluate_tavern_lot(
                    tlot,
                    db,
                    _catalog_map=catalog_map_now,
                    _market_index=market_index_now,
                    _conf_cache=conf_cache_now,
                )
                tlot["evaluation"] = new_ev
                stats["tavernUpdated"] += 1

    return stats


def normalize_tavern_skills(raw_skills: Any) -> List[Dict[str, Any]]:
    """Normalize and deduplicate scanned character skills into compact uniform dicts."""
    if not isinstance(raw_skills, list):
        return []
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, str]] = set()
    for sk in raw_skills:
        if not isinstance(sk, dict):
            continue
        name = re.sub(r"\s+", " ", str(sk.get("name") or "")).strip()[:160]
        if not name:
            continue
        try:
            lvl = max(1, min(999, int(float(sk.get("lvl") or 1) or 1)))
        except (TypeError, ValueError):
            lvl = 1
        try:
            enchant = max(0, min(99, int(float(sk.get("enchant") or 0) or 0)))
        except (TypeError, ValueError):
            enchant = 0
        kind_raw = str(sk.get("kind") or "active").strip().lower()
        kind = "passive" if kind_raw == "passive" else "active"
        subjob = re.sub(r"\s+", " ", str(sk.get("subjob") or "")).strip()[:80]
        is_main = bool(sk.get("isMain", True))
        icon_file = os.path.basename(str(sk.get("iconFile") or "").strip())[:120]
        try:
            skill_id = max(0, int(float(sk.get("skillId") or 0) or 0))
        except (TypeError, ValueError):
            skill_id = 0
        if skill_id <= 0 and icon_file:
            sid_m = re.search(r"skill0*(\d+)", icon_file, re.IGNORECASE)
            if sid_m:
                skill_id = int(sid_m.group(1))
        dedup_key = (subjob.lower(), kind, f"id:{skill_id}" if skill_id > 0 else f"nm:{name.lower()}")
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        out.append({
            "name": name,
            "lvl": lvl,
            "enchant": enchant,
            "kind": kind,
            "subjob": subjob,
            "isMain": is_main,
            "skillId": skill_id,
            "iconFile": icon_file,
        })
    return out


def _extract_skill_items_from_chunk(
    chunk: str,
    kind: str,
    subjob: str,
    is_main: bool,
) -> List[Dict[str, Any]]:
    skills: List[Dict[str, Any]] = []
    for li_m in re.finditer(
        r'<li\b[^>]*class=["\'][^"\']*\bl2-item\b[^"\']*["\'][^>]*>(.*?)</li>',
        chunk,
        re.IGNORECASE | re.DOTALL,
    ):
        li_html = li_m.group(1)
        icon_m = re.search(r'<img\b[^>]*src=["\']([^"\']+)["\']', li_html, re.IGNORECASE)
        icon_file = os.path.basename(icon_m.group(1).strip()) if icon_m else ""
        skill_id = 0
        if icon_file:
            sid_m = re.search(r"skill0*(\d+)", icon_file, re.IGNORECASE)
            if sid_m:
                skill_id = int(sid_m.group(1))

        name_block_m = re.search(
            r'<span\b[^>]*class=["\'][^"\']*\bl2-name\b[^"\']*["\'][^>]*>(.*?)</li>|(<span\b[^>]*class=["\'][^"\']*\bl2-name\b[^"\']*["\'][^>]*>.*)',
            li_html,
            re.IGNORECASE | re.DOTALL,
        )
        inner_html = name_block_m.group(0) if name_block_m else li_html
        spans = [
            _strip_html_tags(sp.group(1))
            for sp in re.finditer(r"<span\b[^>]*>(.*?)</span>", inner_html, re.IGNORECASE | re.DOTALL)
        ]
        spans = [s for s in spans if s]
        name = ""
        meta_txt = ""
        if spans:
            for sp_txt in spans:
                if re.match(r"^Lv\.?\s*\d+", sp_txt, re.IGNORECASE):
                    meta_txt = f"{meta_txt} {sp_txt}".strip()
                elif not name:
                    name = sp_txt
                else:
                    meta_txt = f"{meta_txt} {sp_txt}".strip()
        if not name:
            name = _strip_html_tags(inner_html)
        if not name:
            continue

        lvl = 1
        lvl_m = re.search(r"Lv\.?\s*(\d+)", meta_txt, re.IGNORECASE)
        if lvl_m:
            lvl = max(1, min(999, int(lvl_m.group(1))))
        enchant = 0
        ench_m = re.search(r"\+(\d{1,2})\b", f"{name} {meta_txt}")
        if ench_m:
            enchant = max(0, min(99, int(ench_m.group(1))))
        clean_name = re.sub(r"\s*\+\d{1,2}\b", "", name).strip() or name

        skills.append({
            "name": clean_name,
            "lvl": lvl,
            "enchant": enchant,
            "kind": kind,
            "subjob": subjob,
            "isMain": is_main,
            "skillId": skill_id,
            "iconFile": icon_file,
        })
    return skills


def parse_tavern_skills_html(raw_html: str) -> List[Dict[str, Any]]:
    """Parse Active & Passive skills per Main/Subjob from a lu4.org purchase-character HTML page."""
    text = str(raw_html or "")
    if not text.strip():
        return []

    subjob_meta: Dict[str, Tuple[str, bool]] = {}
    for btn_m in re.finditer(
        r'<button\b[^>]*data-bs-target=["\']#(character-subjob-\d+)["\'][^>]*>(.*?)</button>',
        text,
        re.IGNORECASE | re.DOTALL,
    ):
        pane_id = btn_m.group(1)
        btn_txt = _strip_html_tags(btn_m.group(2))
        cls_nm = re.split(r"\b(?:Main|Subjob)\s*[·•]", btn_txt, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        is_main = "subjob" not in btn_txt.lower()
        subjob_meta[pane_id] = (cls_nm, is_main)

    skill_pane_matches = list(
        re.finditer(
            r'<div\b[^>]*\bid=["\'](character-skills-(\d+)-(\d+))["\'][^>]*>',
            text,
            re.IGNORECASE,
        )
    )
    if not skill_pane_matches:
        return []

    # Map each skill pane position to its enclosing character-subjob-N (if present)
    subjob_starts = [
        (m.start(), m.group(1))
        for m in re.finditer(r'<div\b[^>]*\bid=["\'](character-subjob-\d+)["\'][^>]*>', text, re.IGNORECASE)
    ]

    inv_boundary_m = re.search(r'<div\b[^>]*\bid=["\'](?:character-inventory|type-\d+)["\']', text, re.IGNORECASE)
    end_limit = inv_boundary_m.start() if inv_boundary_m else len(text)

    collected: List[Dict[str, Any]] = []
    for idx, sm in enumerate(skill_pane_matches):
        pos = sm.end()
        next_pos = skill_pane_matches[idx + 1].start() if idx + 1 < len(skill_pane_matches) else end_limit
        chunk = text[pos:min(next_pos, end_limit)]
        kind = "passive" if str(sm.group(3)) == "1" else "active"

        enclosing_id = ""
        for sb_pos, sb_id in subjob_starts:
            if sb_pos <= sm.start():
                enclosing_id = sb_id
        subjob_name, is_main = subjob_meta.get(enclosing_id, ("Main", enclosing_id.endswith("-0") or not enclosing_id))
        collected.extend(_extract_skill_items_from_chunk(chunk, kind=kind, subjob=subjob_name, is_main=is_main))

    return normalize_tavern_skills(collected)


def _split_search_branches(query: str) -> List[List[str]]:
    raw = str(query or "").strip().lower()
    if not raw:
        return []
    branches: List[List[str]] = []
    for part in re.split(r"[|,;]+", raw):
        tokens = [t.strip() for t in re.split(r"\s+", part.strip()) if t.strip()]
        if tokens:
            branches.append(tokens)
    return branches


def _matches_any_branch(haystack_low: str, branches: List[List[str]]) -> bool:
    for tokens in branches:
        if all(tok in haystack_low for tok in tokens):
            return True
    return False


def _format_matched_item(it: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": str(it.get("name") or "").strip(),
        "qty": int(it.get("qty") or 1),
        "enchant": int(it.get("enchant") or 0),
        "sa": str(it.get("sa") or "").strip(),
        "rarity": str(it.get("rarity") or "").strip(),
        "grade": str(it.get("grade") or "").strip(),
        "tab": str(it.get("tab") or "").strip(),
        "isPersonal": bool(it.get("isPersonal")),
    }


def _format_matched_skill(sk: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": str(sk.get("name") or "").strip(),
        "lvl": int(sk.get("lvl") or 1),
        "enchant": int(sk.get("enchant") or 0),
        "kind": str(sk.get("kind") or "active"),
        "subjob": str(sk.get("subjob") or "").strip(),
        "isMain": bool(sk.get("isMain", True)),
        "skillId": int(sk.get("skillId") or 0),
    }


def _lot_has_enchanted_gear(lot: Dict[str, Any]) -> bool:
    ev = lot.get("evaluation")
    if isinstance(ev, dict) and (ev.get("hasEnchantedGear") or int(ev.get("enchantedGearCount") or 0) > 0):
        return True
    for it in (lot.get("inventoryItems") or []):
        if not isinstance(it, dict):
            continue
        if int(it.get("enchant") or 0) > 0 and is_combat_equipment_item(
            "",
            str(it.get("name") or ""),
            tab=str(it.get("tab") or ""),
            grade=str(it.get("grade") or ""),
            is_tradeable=not bool(it.get("isPersonal")),
        ):
            return True
    return False


def _collect_rare_equipment(inv_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return formatted non-personal combat Rare/Epic D/C/B/A/S equipment items."""
    matched: List[Dict[str, Any]] = []
    seen_keys: Set[Tuple[str, int, str, str]] = set()
    for it in inv_items:
        if not isinstance(it, dict) or bool(it.get("isPersonal")):
            continue
        nm = str(it.get("name") or "").strip()
        if not nm:
            continue
        tab_v = str(it.get("tab") or "").strip().lower()
        grade_v = str(it.get("grade") or "NG").strip().upper() or "NG"
        rar_v = str(it.get("rarity") or "").strip()
        if not is_combat_rare_item("", nm, tab=tab_v, grade=grade_v, rarity=rar_v, is_tradeable=True):
            continue
        ench_v = int(it.get("enchant") or 0)
        sa_v = str(it.get("sa") or "").strip()
        dk = (nm.lower(), ench_v, sa_v.lower(), _normalize_rarity(rar_v).lower())
        if dk in seen_keys:
            continue
        seen_keys.add(dk)
        matched.append(_format_matched_item(it))
    matched.sort(
        key=lambda x: (
            -int(x.get("enchant") or 0),
            -_GRADE_RANK.get(str(x.get("grade") or "NG").upper(), 0),
            str(x.get("name") or "").lower(),
        )
    )
    return matched


def _lot_has_combat_rare(lot: Dict[str, Any]) -> bool:
    ev = lot.get("evaluation")
    if isinstance(ev, dict) and (ev.get("hasRareGear") or int(ev.get("rareGearCount") or 0) > 0):
        return True
    return bool(_collect_rare_equipment(lot.get("inventoryItems") or []))


def _sort_tavern_search_results(results: List[Dict[str, Any]], sort_by: str) -> List[Dict[str, Any]]:
    mode = str(sort_by or "").strip().lower()
    if not mode:
        return results
    verdict_rank = {"jackpot": 0, "profit": 1, "cheap_body": 2, "needs_scan": 3, "fair": 4, "expensive": 5}

    def _key(entry: Dict[str, Any]) -> Tuple[Any, ...]:
        lot = entry["lot"]
        is_sold = 1 if str(lot.get("status") or "").lower() == "sold" else 0
        mc = float(lot.get("mcPrice") or 0.0)
        lvl = int(lot.get("lvl") or 0)
        sid = int(lot.get("shopId") or lot.get("id") or 0)
        ev = lot.get("evaluation") if isinstance(lot.get("evaluation"), dict) else {}
        vc = str(ev.get("verdictCode") or "")
        body_est = float(ev.get("netBodyMcEst") if ev.get("netBodyMcEst") is not None else ev.get("netBodyMc") or mc)
        prof_est = float(ev.get("netProfitEstMc") if ev.get("netProfitEstMc") is not None else -999999.0)

        if mode == "price_asc":
            return (is_sold, mc if mc > 0 else 1e9, -lvl, -sid)
        if mode == "price_desc":
            return (is_sold, -mc, -lvl, -sid)
        if mode == "body_asc":
            return (is_sold, body_est, mc, -sid)
        if mode == "body_desc":
            return (is_sold, -body_est, mc, -sid)
        if mode == "profit_desc":
            return (is_sold, -prof_est, mc, -sid)
        if mode == "profit_asc":
            return (is_sold, prof_est, mc, -sid)
        if mode == "lvl_desc":
            return (is_sold, -lvl, mc, -sid)
        if mode == "lvl_asc":
            return (is_sold, lvl, mc, -sid)
        if mode == "newest":
            return (is_sold, -sid)
        if mode == "oldest":
            return (is_sold, sid)
        # Default "verdict"
        return (is_sold, verdict_rank.get(vc, 4), -sid)

    return sorted(results, key=_key)


_EQUIP_TABS_ALL = frozenset({"weapon", "armor", "accessory"})
_GRADE_RANK = {"S": 6, "A": 5, "B": 4, "C": 3, "D": 2, "NG": 1}


def _collect_matching_equipment(
    inv_items: List[Dict[str, Any]],
    equip_tab_set: Set[str],
    equip_grade_set: Set[str],
    min_ench_v: int,
) -> List[Dict[str, Any]]:
    """Return formatted non-personal equipment items matching tab/grade/enchant filters."""
    allowed_tabs = equip_tab_set & _EQUIP_TABS_ALL if equip_tab_set else _EQUIP_TABS_ALL
    if not allowed_tabs:
        return []
    matched: List[Dict[str, Any]] = []
    seen_keys: Set[Tuple[str, int, str, str]] = set()
    for it in inv_items:
        if not isinstance(it, dict) or bool(it.get("isPersonal")):
            continue
        tab_v = str(it.get("tab") or "").strip().lower()
        if tab_v not in allowed_tabs:
            continue
        nm = str(it.get("name") or "").strip()
        if not nm or is_arrow_or_bolt(nm):
            continue
        grade_v = str(it.get("grade") or "NG").strip().upper() or "NG"
        if equip_grade_set and grade_v not in equip_grade_set:
            continue
        ench_v = int(it.get("enchant") or 0)
        if min_ench_v > 0 and ench_v < min_ench_v:
            continue
        sa_v = str(it.get("sa") or "").strip()
        rar_v = str(it.get("rarity") or "").strip()
        dk = (nm.lower(), ench_v, sa_v.lower(), rar_v.lower())
        if dk in seen_keys:
            continue
        seen_keys.add(dk)
        matched.append(_format_matched_item(it))
    matched.sort(
        key=lambda x: (
            0 if _normalize_rarity(x.get("rarity")) in ("Rare", "Epic") else 1,
            -int(x.get("enchant") or 0),
            -_GRADE_RANK.get(str(x.get("grade") or "NG").upper(), 0),
            str(x.get("name") or "").lower(),
        )
    )
    return matched


def search_tavern_lots(
    lots: List[Dict[str, Any]],
    query: str = "",
    scope: str = "all",
    status: str = "all",
    has_skills: bool = False,
    races: Optional[List[str]] = None,
    classes: Optional[List[str]] = None,
    roles: Optional[List[str]] = None,
    genders: Optional[List[str]] = None,
    has_subclass: bool = False,
    has_enchanted: bool = False,
    has_rare: bool = False,
    only_deals: bool = False,
    min_lvl: int = 0,
    max_lvl: int = 0,
    max_mc: float = 0.0,
    sort_by: str = "",
    equip_tabs: Optional[List[str]] = None,
    equip_grades: Optional[List[str]] = None,
    min_enchant: int = 0,
) -> List[Dict[str, Any]]:
    """
    Search & multifilter scanned Tavern characters by inventory items, equipment
    (weapon/armor/accessory, D/C/B/A/S, +enchant, Rare/Epic), skills, gender, race, class,
    subclass, enchanted gear, deal verdict, level, MC price, and sort mode.
    """
    norm_scope = scope if scope in ("all", "inventory", "skills") else "all"
    norm_status = status if status in ("all", "active", "sold") else "all"
    race_set = {str(x).strip().lower() for x in (races or []) if str(x).strip()}
    class_set = {str(x).strip().lower() for x in (classes or []) if str(x).strip()}
    role_set = {str(x).strip().lower() for x in (roles or []) if str(x).strip()}
    gender_set = {str(x).strip().lower() for x in (genders or []) if str(x).strip()}
    equip_tab_set = {str(x).strip().lower() for x in (equip_tabs or []) if str(x).strip()}
    equip_grade_set = {str(x).strip().upper() for x in (equip_grades or []) if str(x).strip()}
    min_ench_v = max(0, int(min_enchant or 0))
    has_equip_filter = bool(equip_tab_set or equip_grade_set or min_ench_v > 0)
    min_lvl_v = max(0, int(min_lvl or 0))
    max_lvl_v = max(0, int(max_lvl or 0))
    max_mc_v = max(0.0, float(max_mc or 0.0))

    branches = _split_search_branches(query)
    results: List[Dict[str, Any]] = []

    for lot in lots or []:
        if not isinstance(lot, dict):
            continue
        lot_status = "sold" if str(lot.get("status") or "").lower() == "sold" else "active"
        if norm_status != "all" and lot_status != norm_status:
            continue

        if race_set and str(lot.get("race") or "").strip().lower() not in race_set:
            continue

        if gender_set and str(lot.get("gender") or "").strip().lower() not in gender_set:
            continue

        subs = lot.get("subclasses") if isinstance(lot.get("subclasses"), list) else []
        if has_subclass and not subs:
            continue

        if class_set:
            lot_cls_set: Set[str] = set()
            mc_cls = str(lot.get("mainClass") or "").strip().lower()
            if mc_cls:
                lot_cls_set.add(mc_cls)
            for s in subs:
                sc_cls = str(s.get("cls") if isinstance(s, dict) else s or "").strip().lower()
                if sc_cls:
                    lot_cls_set.add(sc_cls)
            if not (lot_cls_set & class_set):
                continue

        ev_obj = lot.get("evaluation") if isinstance(lot.get("evaluation"), dict) else {}
        if role_set:
            lot_role = str(lot.get("role") or ev_obj.get("role") or "").strip().lower()
            if lot_role not in role_set:
                continue

        if only_deals and str(ev_obj.get("verdictCode") or "") not in ("jackpot", "profit", "cheap_body"):
            continue

        if has_enchanted and not _lot_has_enchanted_gear(lot):
            continue

        lvl_v = int(lot.get("lvl") or 0)
        if min_lvl_v > 0 and lvl_v < min_lvl_v:
            continue
        if max_lvl_v > 0 and lvl_v > max_lvl_v:
            continue

        mc_v = float(lot.get("mcPrice") or 0.0)
        if max_mc_v > 0 and mc_v > max_mc_v:
            continue

        skills_raw = lot.get("skills") if isinstance(lot.get("skills"), list) else []
        if has_skills and not skills_raw:
            continue

        inv_items = lot.get("inventoryItems") if isinstance(lot.get("inventoryItems"), list) else []
        matched_rare: List[Dict[str, Any]] = []
        if has_rare:
            matched_rare = _collect_rare_equipment(inv_items)
            if not matched_rare and not _lot_has_combat_rare(lot):
                continue

        matched_equip: List[Dict[str, Any]] = []
        if has_equip_filter:
            matched_equip = _collect_matching_equipment(
                inv_items, equip_tab_set, equip_grade_set, min_ench_v
            )
            if not matched_equip:
                continue

        # Merge Rare + Equipment highlights so matched pills show immediately even when query is empty
        preset_matched: List[Dict[str, Any]] = []
        preset_keys: Set[Tuple[str, int, str, str]] = set()
        for p_it in (matched_rare + matched_equip):
            pk = (
                str(p_it.get("name") or "").lower(),
                int(p_it.get("enchant") or 0),
                str(p_it.get("sa") or "").lower(),
                str(p_it.get("rarity") or "").lower(),
            )
            if pk not in preset_keys and len(preset_matched) < 25:
                preset_keys.add(pk)
                preset_matched.append(p_it)

        matched_items: List[Dict[str, Any]] = []
        matched_skills: List[Dict[str, Any]] = []
        meta_hit = False

        if not branches:
            results.append({
                "lot": lot,
                "matchedItems": preset_matched[:25],
                "matchedSkills": [],
                "skillsCount": len(skills_raw),
            })
            continue

        if norm_scope in ("all", "inventory"):
            seen_item_keys: Set[Tuple[str, int, str, str]] = set()
            for it in inv_items:
                if not isinstance(it, dict):
                    continue
                nm = str(it.get("name") or "").strip()
                if not nm:
                    continue
                ench = int(it.get("enchant") or 0)
                sa = str(it.get("sa") or "").strip()
                aug = str(it.get("augment") or "").strip()
                rar = str(it.get("rarity") or "").strip()
                grd = str(it.get("grade") or "").strip()
                hay = f"{nm} {sa} {aug} {rar} {grd} {f'+{ench}' if ench > 0 else ''}".lower()
                if _matches_any_branch(hay, branches):
                    dk = (nm.lower(), ench, sa.lower(), rar.lower())
                    if dk not in seen_item_keys:
                        seen_item_keys.add(dk)
                        matched_items.append(_format_matched_item(it))
                        if len(matched_items) >= 25:
                            break
            if not inv_items and lot.get("inventory"):
                legacy_inv = str(lot.get("inventory") or "")
                if _matches_any_branch(legacy_inv.lower(), branches):
                    matched_items.append({"name": legacy_inv[:120], "qty": 1, "enchant": 0, "sa": "", "rarity": "", "grade": "", "tab": "other", "isPersonal": False})

        if norm_scope in ("all", "skills"):
            seen_sk_keys: Set[Tuple[str, str, int, str]] = set()
            for sk in skills_raw:
                if not isinstance(sk, dict):
                    continue
                snm = str(sk.get("name") or "").strip()
                if not snm:
                    continue
                slvl = int(sk.get("lvl") or 1)
                sench = int(sk.get("enchant") or 0)
                skind = str(sk.get("kind") or "active")
                ssub = str(sk.get("subjob") or "").strip()
                sid_num = int(sk.get("skillId") or 0)
                hay = f"{snm} {ssub} {skind} lv.{slvl} {f'+{sench}' if sench > 0 else ''} {f'{sid_num} #{sid_num}' if sid_num > 0 else ''}".lower()
                if _matches_any_branch(hay, branches):
                    dk = (snm.lower(), ssub.lower(), slvl, skind)
                    if dk not in seen_sk_keys:
                        seen_sk_keys.add(dk)
                        matched_skills.append(_format_matched_skill(sk))
                        if len(matched_skills) >= 25:
                            break

        if norm_scope == "all" and not matched_items and not matched_skills:
            sub_txt = " ".join(
                f"{s.get('cls', '')} lv.{s.get('lvl', '')}" if isinstance(s, dict) else str(s)
                for s in subs
            )
            meta_hay = (
                f"{lot.get('shopId', '')} #{lot.get('shopId', '')} "
                f"{lot.get('title', '')} {lot.get('race', '')} {lot.get('mainClass', '')} "
                f"{lot.get('gender', '')} lv.{lot.get('lvl', '')} {sub_txt}"
            ).lower()
            meta_hit = _matches_any_branch(meta_hay, branches)

        if matched_items or matched_skills or meta_hit:
            if preset_matched:
                existing_keys = {
                    (
                        str(x.get("name") or "").lower(),
                        int(x.get("enchant") or 0),
                        str(x.get("sa") or "").lower(),
                        str(x.get("rarity") or "").lower(),
                    )
                    for x in matched_items
                }
                for eq_it in preset_matched:
                    ek = (
                        str(eq_it.get("name") or "").lower(),
                        int(eq_it.get("enchant") or 0),
                        str(eq_it.get("sa") or "").lower(),
                        str(eq_it.get("rarity") or "").lower(),
                    )
                    if ek not in existing_keys and len(matched_items) < 25:
                        existing_keys.add(ek)
                        matched_items.append(eq_it)
            results.append({
                "lot": lot,
                "matchedItems": matched_items,
                "matchedSkills": matched_skills,
                "skillsCount": len(skills_raw),
            })

    return _sort_tavern_search_results(results, sort_by)



