"""
LU4 Full Tradeable Item Catalog & Reference Price-Band Synchronizer.

Syncs the complete list of tradeable Lineage 2 LU4 items (exact Game IDs, canonical
names, grades, categories, icons, and wide reference price brackets strictly for
OCR sanity & price-category awareness — NEVER for trading signals or advice) from
public `lu4.store` feeds while 100% preserving user marketData, npcShopPrices,
mobs, quests, locations, and settings in `lu4_db.json`.
"""

import json
import os
import re
import statistics
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from app_settings import ensure_settings_in_db
from armor_sets import enrich_catalog_with_armor_sets
from wiki_scraper import CATALOG_ITEMS, DB_PATH

REF_BANDS_PATH = os.path.join(APP_DIR, "ref_price_bands.json")
LU4_STORE_BASE = "https://lu4.store"
SERVERS: Tuple[str, ...] = ("black", "white", "carmine", "gamma")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

# Legacy broken Reagent Cache stub IDs that caused Tier D / Tier C / Tier A cross-matching
LEGACY_BAD_CATALOG_IDS = {6001, 6002, 6003, 6004, 6005, 6006}
LEGACY_BAD_REAGENT_NAMES = {
    "argent reagent cache tier a",
    "argent reagent cache tier b",
    "lunar reagent cache tier a",
    "gilded reagent cache tier b",
}

_CRAFT_PART_SUFFIXES = (
    "shaft", "blade", "edge", "head", "piece", "part", "pattern", "lining",
    "fabric", "fragment", "gem", "core", "design", "material", "shell",
    "inlay", "beads", "temper", "stone", "buckle",
)

_SLUG_MINOR_WORDS = {"of", "the", "to", "in", "for", "and", "with", "on", "at", "a", "an"}


def decode_sveltekit_data(node_data: List[Any]) -> Any:
    """Decode SvelteKit devalue indexed array payload into plain Python dicts/lists."""
    memo: Dict[int, Any] = {}

    def resolve(idx: Any) -> Any:
        if not isinstance(idx, int) or idx < 0 or idx >= len(node_data):
            return idx
        if idx in memo:
            return memo[idx]
        raw = node_data[idx]
        if isinstance(raw, list):
            out: List[Any] = []
            memo[idx] = out
            for x in raw:
                out.append(resolve(x) if isinstance(x, int) else x)
            return out
        if isinstance(raw, dict):
            out_d: Dict[str, Any] = {}
            memo[idx] = out_d
            for k, v in raw.items():
                out_d[k] = resolve(v) if isinstance(v, int) else v
            return out_d
        return raw

    return resolve(0)


def format_price_tier(ref_price: int) -> str:
    """Return an approximate human-readable price bracket label (strictly informational)."""
    p = int(ref_price or 0)
    if p <= 0:
        return ""
    if p < 1_000:
        return "< 1k"
    if p < 10_000:
        return "1k–10k"
    if p < 100_000:
        return "10k–100k"
    if p < 1_000_000:
        return "100k–1M"
    if p < 10_000_000:
        return "1M–10M"
    return "10M+"


def compute_safe_ref_band(prices: List[int]) -> Optional[Tuple[int, int, int, str]]:
    """
    Compute a wide, volatility-tolerant sanity validation bracket `(safe_lo, safe_hi, ref_median, tier)`
    from observed multi-server LU4 reference prices.
    Strictly used ONLY for OCR typo/digit-shift protection and category awareness — NEVER for trading advice.
    """
    clean = sorted(int(p) for p in prices if isinstance(p, (int, float)) and int(p) > 0)
    if not clean:
        return None
    med = int(round(statistics.median(clean)))
    lo_obs = clean[0]
    hi_obs = clean[-1]

    # Generous volatility margin (0.10x below lowest up to 10x above highest) so real market swings pass
    if med <= 50:
        safe_lo = 1
        safe_hi = max(500, int(hi_obs * 12))
    elif med < 2_000:
        safe_lo = max(1, int(min(lo_obs, med) * 0.08))
        safe_hi = max(15_000, int(max(hi_obs, med) * 12))
    elif med < 50_000:
        safe_lo = max(10, int(min(lo_obs, med) * 0.10))
        safe_hi = max(250_000, int(max(hi_obs, med) * 10))
    elif med < 1_000_000:
        safe_lo = max(200, int(min(lo_obs, med) * 0.10))
        safe_hi = max(5_000_000, int(max(hi_obs, med) * 8))
    else:
        safe_lo = max(5_000, int(min(lo_obs, med) * 0.08))
        safe_hi = min(2_000_000_000, max(30_000_000, int(max(hi_obs, med) * 6)))

    return (safe_lo, safe_hi, med, format_price_tier(med))


def map_lu4_category(type_l1: str, type_l2: str, is_resource: int, name: str) -> str:
    """Map lu4.store metadata (`type_l1`, `type_l2`, `is_resource`, `name`) to canonical LU4 Black categories."""
    t1 = str(type_l1 or "").strip().lower()
    t2 = str(type_l2 or "").strip().lower()
    low = str(name or "").strip().lower()

    if "master coin" in low or low == "mc (master coin)":
        return "Currency"
    if t1 == "alchemy" or "reagent cache" in low or re.search(r"\btier\s+[dcbas]\b", low):
        return "Alchemy"
    if t1 == "weapon":
        return "Weapon"
    if t1 == "armor":
        return "Armor"
    if t1 == "accessory":
        return "Accessory"
    if t2 == "recipe" or low.startswith("recipe:") or low.startswith("recipe "):
        return "Recipe"
    if "enchant scroll" in t2 or "scroll: enchant" in low or "blessed scroll: enchant" in low:
        return "Enchant"
    if t2 == "spellbook" or low.startswith("spellbook:") or low.startswith("amulet:"):
        return "Spellbook"
    if "chest key" in low or "key" in low and ("grade" in low or "common" in low or "rare" in low):
        return "Keys"
    if int(is_resource or 0) == 1:
        return "Crafting"
    if t2 == "material":
        # Distinguish craft parts/keys vs general crafting materials
        if any(low.endswith(f" {suf}") for suf in _CRAFT_PART_SUFFIXES) and not any(
            w in low for w in ("bone powder", "stone of purity", "gemstone", "life stone")
        ):
            return "Keys"
        return "Crafting"
    if t2 in ("potion", "elixir", "arrow", "dyes", "scroll", "castle guard"):
        return "Supplies"
    if any(
        w in low
        for w in (
            "soulshot", "spiritshot", "crystal (", "crystal:", "gemstone", "life stone",
            "soul ore", "spirit ore", "potion", "elixir", "scroll of", "dye <", "greater dye",
            "proof of loyalty", "chest with", "arrow", "bolt",
        )
    ):
        if "crystal (" in low or "crystal:" in low:
            return "Crafting"
        return "Supplies"
    if any(low.endswith(f" {suf}") for suf in _CRAFT_PART_SUFFIXES):
        return "Keys"
    return "Supplies"


def slug_to_canonical_name(slug: str) -> str:
    """Convert a lu4.store URL slug (e.g. 'ashen-reagent-cache-tier-d') to clean L2 title case."""
    s = str(slug or "").strip().lower()
    if not s:
        return ""
    # Handle common L2 prefixes cleanly
    prefix = ""
    if s.startswith("recipe-"):
        prefix = "Recipe: "
        s = s[len("recipe-"):]
    elif s.startswith("spellbook-"):
        prefix = "Spellbook: "
        s = s[len("spellbook-"):]
    elif s.startswith("amulet-"):
        prefix = "Amulet: "
        s = s[len("amulet-"):]
    elif s.startswith("blessed-scroll-enchant-"):
        prefix = "Blessed Scroll: Enchant "
        s = s[len("blessed-scroll-enchant-"):]
    elif s.startswith("scroll-enchant-"):
        prefix = "Scroll: Enchant "
        s = s[len("scroll-enchant-"):]
    elif s.startswith("scroll-"):
        prefix = "Scroll: "
        s = s[len("scroll-"):]

    parts = [p for p in s.split("-") if p]
    out: List[str] = []
    for idx, tok in enumerate(parts):
        if tok in ("ng", "d", "c", "b", "a", "s") and idx > 0 and parts[idx - 1] in ("tier", "grade"):
            out.append(tok.upper())
        elif tok == "grade" and idx > 0 and parts[idx - 1] in ("d", "c", "b", "a", "s", "ng"):
            out[-1] = f"({out[-1].upper()}-Grade)"
        elif idx > 0 and tok in _SLUG_MINOR_WORDS:
            out.append(tok)
        elif tok in ("hp", "mp", "cp", "sp", "pvp", "mc", "ng"):
            out.append(tok.upper())
        elif re.fullmatch(r"lv\d+", tok):
            out.append("Lv." + tok[2:])
        else:
            out.append(tok.capitalize())
    return (prefix + " ".join(out)).strip()


def infer_grade_from_name(name: str) -> str:
    """Infer D/C/B/A/S/NG grade from item name when explicit grade is absent."""
    low = str(name or "").lower()
    m = re.search(r"(?:\b([dcbas])\s*-\s*grade\b|\(\s*([dcbas])\s*(?:-\s*grade)?\s*\))", low)
    if m:
        return (m.group(1) or m.group(2) or "NG").upper()
    return "NG"


def fetch_lu4_store_catalog(timeout: int = 18) -> Tuple[Dict[int, Dict[str, Any]], Dict[int, List[int]]]:
    """
    Fetch all tradeable LU4 items from `lu4.store` (`__data.json` across 4 servers + sitemaps).
    Returns `(items_by_id, ref_prices_by_id)`.
    """
    sess = requests.Session()
    sess.headers.update(HEADERS)

    items_by_id: Dict[int, Dict[str, Any]] = {}
    ref_prices_by_id: Dict[int, List[int]] = {}

    # 1. Fetch full structured metadata + reference prices from __data.json (8 tiny requests)
    for srv in SERVERS:
        for side in ("", "?side=buy"):
            url = f"{LU4_STORE_BASE}/{srv}/__data.json{side}"
            try:
                r = sess.get(url, timeout=timeout)
                if r.status_code != 200:
                    continue
                payload = r.json()
                nodes = payload.get("nodes") or []
                if len(nodes) < 2 or not isinstance(nodes[1], dict):
                    continue
                root = decode_sveltekit_data(nodes[1].get("data") or [])
                for row in (root.get("items") or []):
                    if not isinstance(row, dict):
                        continue
                    iid = int(row.get("item_id") or 0)
                    name = str(row.get("name") or "").strip()
                    if iid <= 0 or not name:
                        continue
                    grade = str(row.get("grade") or "NG").strip().upper() or "NG"
                    t1 = str(row.get("type_l1") or "").strip()
                    t2 = str(row.get("type_l2") or "").strip()
                    is_res = int(row.get("is_resource") or 0)
                    img = str(row.get("image_file") or f"{iid}.png").strip()
                    cat = map_lu4_category(t1, t2, is_res, name)
                    if iid not in items_by_id:
                        items_by_id[iid] = {
                            "id": iid,
                            "name": name,
                            "cat": cat,
                            "grade": grade if grade != "NG" else infer_grade_from_name(name),
                            "npcPrice": 0,
                            "aliases": [],
                            "icon": f"{LU4_STORE_BASE}/icon/{img}",
                            "source": "lu4.store",
                        }
                    bp = int(row.get("best_price") or 0)
                    if bp > 0:
                        # Weight Black server observations 2x for median calculation
                        weight = 2 if srv == "black" else 1
                        ref_prices_by_id.setdefault(iid, []).extend([bp] * weight)
            except Exception:
                continue

    # 2. Fetch all 4 sitemaps to add remaining tradeable LU4 item IDs not currently listed on page 1
    for srv in SERVERS:
        sm_url = f"{LU4_STORE_BASE}/sitemap-{srv}-1.xml"
        try:
            r = sess.get(sm_url, timeout=timeout)
            if r.status_code != 200:
                continue
            for loc in re.findall(r"<loc>([^<]+)</loc>", r.text):
                m = re.search(r"/item/(\d+)-([a-z0-9\-]+)$", loc.strip())
                if not m:
                    continue
                iid = int(m.group(1))
                slug = m.group(2)
                if iid <= 0 or iid in items_by_id:
                    continue
                name = slug_to_canonical_name(slug)
                if len(name) < 2:
                    continue
                items_by_id[iid] = {
                    "id": iid,
                    "name": name,
                    "cat": map_lu4_category("", "", 0, name),
                    "grade": infer_grade_from_name(name),
                    "npcPrice": 0,
                    "aliases": [],
                    "icon": f"{LU4_STORE_BASE}/icon/{iid}.png",
                    "source": "lu4.store_sitemap",
                }
        except Exception:
            continue

    return (items_by_id, ref_prices_by_id)


def merge_catalog_and_ref_bands(
    db: Dict[str, Any],
    fetched_items: Dict[int, Dict[str, Any]],
    ref_prices_by_id: Dict[int, List[int]],
    clean_corrupted_reagents: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, List[Any]], Dict[str, int]]:
    """
    Merge fetched tradeable LU4 items into `db['catalogItems']` cleanly:
      - Removes broken legacy stub IDs 6001..6006 & toxic 'Argent Reagent Cache Tie' alias
      - Preserves ALL existing user `npcPrice`, `npcPriceVerified`, `crystals`, `lu4Click`, `icon`, `aliases`
      - Attaches informational `refPrice` / `refPriceTier` metadata (NEVER creates fake market lots!)
      - Builds `ref_bands` dict for `ref_price_bands.json` (used ONLY for wide OCR sanity protection)
      - Optionally purges misclassified legacy Reagent Cache Tier A lots from `marketData`
    """
    existing_catalog = [dict(c) for c in (db.get("catalogItems") or []) if isinstance(c, dict)]
    by_name: Dict[str, Dict[str, Any]] = {}
    by_id: Dict[int, Dict[str, Any]] = {}

    # Seed from curated CATALOG_ITEMS first (clean canonical names & aliases)
    for ci in CATALOG_ITEMS:
        rec = dict(ci)
        rec["aliases"] = list(rec.get("aliases") or [])
        nl = rec["name"].strip().lower()
        by_name[nl] = rec
        if int(rec.get("id") or 0) > 0:
            by_id[int(rec["id"])] = rec

    # Merge existing DB catalogItems (preserving verified npcPrice, lu4Click icons, etc.)
    removed_bad_stubs = 0
    for ci in existing_catalog:
        cid = int(ci.get("id") or 0)
        cname = str(ci.get("name") or "").strip()
        clow = cname.lower()
        if not cname or cid in LEGACY_BAD_CATALOG_IDS or clow in LEGACY_BAD_REAGENT_NAMES:
            removed_bad_stubs += 1
            continue
        # Strip toxic partial alias if lingering
        clean_aliases = [
            str(a).strip()
            for a in (ci.get("aliases") or [])
            if str(a).strip() and str(a).strip().lower() != "argent reagent cache tie"
        ]
        ci["aliases"] = clean_aliases

        target = by_id.get(cid) if cid > 0 else None
        if target is None:
            target = by_name.get(clow)
        if target is None:
            by_name[clow] = ci
            if cid > 0:
                by_id[cid] = ci
        else:
            # Preserve existing verified NPC prices, crystals, icons, and lu4Click links
            if ci.get("npcPriceVerified") and int(ci.get("npcPrice") or 0) > 0:
                target["npcPrice"] = int(ci["npcPrice"])
                target["npcPriceVerified"] = True
            elif int(ci.get("npcPrice") or 0) > 0 and int(target.get("npcPrice") or 0) <= 0:
                target["npcPrice"] = int(ci["npcPrice"])
            if int(ci.get("crystals") or 0) > 0 and int(target.get("crystals") or 0) <= 0:
                target["crystals"] = int(ci["crystals"])
            if ci.get("icon") and not target.get("icon"):
                target["icon"] = ci["icon"]
            if ci.get("lu4Click") and not target.get("lu4Click"):
                target["lu4Click"] = ci["lu4Click"]
            existing_al_low = {a.lower() for a in (target.get("aliases") or [])}
            for al in clean_aliases:
                if al.lower() not in existing_al_low and al.lower() != target["name"].lower():
                    target.setdefault("aliases", []).append(al)
                    existing_al_low.add(al.lower())

    # Merge fetched lu4.store tradeable items
    added_new = 0
    ids_linked = 0
    ref_bands: Dict[str, List[Any]] = {}

    for iid, f_item in sorted(fetched_items.items()):
        fname = str(f_item.get("name") or "").strip()
        flow = fname.lower()
        if not fname:
            continue

        target = by_id.get(iid) or by_name.get(flow)
        if target is None:
            # Check if an existing catalog entry has this exact name as an alias (e.g. 'Master Coin', 'Soulshot (D-Grade)')
            for cand in by_name.values():
                if any(str(a).strip().lower() == flow for a in (cand.get("aliases") or [])):
                    target = cand
                    break

        if target is None:
            rec = dict(f_item)
            by_name[flow] = rec
            by_id[iid] = rec
            target = rec
            added_new += 1
        else:
            if int(target.get("id") or 0) <= 0 and iid > 0:
                target["id"] = iid
                by_id[iid] = target
                ids_linked += 1
            if f_item.get("grade") and f_item["grade"] != "NG" and str(target.get("grade") or "NG") == "NG":
                target["grade"] = f_item["grade"]
            if f_item.get("icon") and not target.get("icon"):
                target["icon"] = f_item["icon"]
            # Upgrade misclassified Alchemy items
            if f_item.get("cat") == "Alchemy":
                target["cat"] = "Alchemy"
            # Add lu4.store canonical spelling as alias if slightly different (e.g. Soulshot (D-Grade) vs Soulshot: D-grade)
            if flow != str(target.get("name") or "").strip().lower():
                existing_al = {str(a).strip().lower() for a in (target.get("aliases") or [])}
                if flow not in existing_al:
                    target.setdefault("aliases", []).append(fname)

        # Compute informational reference price bracket (NEVER creates marketData lots!)
        band = compute_safe_ref_band(ref_prices_by_id.get(iid) or [])
        if band is not None:
            safe_lo, safe_hi, ref_med, tier_lbl = band
            target["refPrice"] = ref_med
            target["refPriceTier"] = tier_lbl
            t_low = str(target["name"]).strip().lower()
            ref_bands[t_low] = [safe_lo, safe_hi, ref_med, tier_lbl]
            if flow != t_low:
                ref_bands[flow] = [safe_lo, safe_hi, ref_med, tier_lbl]

    # Sort catalog cleanly (known IDs & categories grouped nicely)
    merged_list = list(by_name.values())
    enrich_catalog_with_armor_sets(merged_list, add_missing_uppers=True)
    merged_catalog = sorted(
        merged_list,
        key=lambda c: (str(c.get("cat") or "Z"), str(c.get("name") or "").lower()),
    )
    db["catalogItems"] = merged_catalog

    # Ensure dedicated npcShopPrices dict exists
    if not isinstance(db.get("npcShopPrices"), dict):
        db["npcShopPrices"] = {}

    # Clean corrupted misattributed Reagent Cache Tier A lots from marketData
    purged_lots = 0
    if clean_corrupted_reagents and isinstance(db.get("marketData"), list):
        kept_lots: List[Dict[str, Any]] = []
        for lot in db["marketData"]:
            it_low = str(lot.get("item") or "").strip().lower()
            price = int(float(lot.get("price") or 0))
            if it_low in LEGACY_BAD_REAGENT_NAMES:
                purged_lots += 1
                continue
            # Also drop misattributed Gilded Reagent Cache Tier A lots priced <= 2,000a that came from old Tier-stripping bug
            if it_low == "gilded reagent cache tier a" and price <= 2_000:
                purged_lots += 1
                continue
            kept_lots.append(lot)
        db["marketData"] = kept_lots

    ensure_settings_in_db(db)
    stats = {
        "total_catalog": len(merged_catalog),
        "added_new": added_new,
        "ids_linked": ids_linked,
        "removed_bad_stubs": removed_bad_stubs,
        "purged_corrupted_lots": purged_lots,
        "ref_bands_count": len(ref_bands),
    }
    return (db, ref_bands, stats)


def run_catalog_sync(save_to_disk: bool = True) -> Dict[str, int]:
    """Fetch full LU4 tradeable catalog + reference price bands and update `lu4_db.json` atomically."""
    t0 = time.time()
    print("[1/3] Fetching full LU4 tradeable catalog from lu4.store...")
    fetched_items, ref_prices_by_id = fetch_lu4_store_catalog()
    print(
        f"      Fetched {len(fetched_items)} unique tradeable items "
        f"({len(ref_prices_by_id)} with reference price brackets)."
    )
    if not fetched_items:
        raise RuntimeError("No items fetched from lu4.store — check internet connection.")

    print("[2/3] Merging into lu4_db.json (preserving all marketData, mobs, quests, settings)...")
    with open(DB_PATH, "r", encoding="utf-8") as fh:
        db = json.load(fh)

    db, ref_bands, stats = merge_catalog_and_ref_bands(
        db, fetched_items, ref_prices_by_id, clean_corrupted_reagents=True
    )
    db["lastCatalogSync"] = time.strftime("%Y-%m-%d %H:%M:%S")

    try:
        from enrich_images_and_uk import compute_trade_signals
        db["tradeSignals"] = compute_trade_signals(db)
    except Exception as exc:
        print(f"      Warning: compute_trade_signals skipped: {exc}")

    if save_to_disk:
        print("[3/3] Writing lu4_db.json and ref_price_bands.json atomically...")
        tmp_bands = REF_BANDS_PATH + ".tmp"
        with open(tmp_bands, "w", encoding="utf-8") as bf:
            json.dump(ref_bands, bf, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_bands, REF_BANDS_PATH)

        tmp_db = DB_PATH + ".tmp"
        with open(tmp_db, "w", encoding="utf-8") as df:
            json.dump(db, df, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_db, DB_PATH)

    elapsed = round(time.time() - t0, 1)
    print(
        f"DONE in {elapsed}s! Catalog: {stats['total_catalog']} items "
        f"(+{stats['added_new']} new, {stats['ids_linked']} IDs linked, "
        f"-{stats['removed_bad_stubs']} bad stubs, -{stats['purged_corrupted_lots']} corrupted lots), "
        f"Ref bands: {stats['ref_bands_count']}, Market lots preserved: {len(db.get('marketData') or [])}."
    )
    return stats


if __name__ == "__main__":
    run_catalog_sync(save_to_disk=True)
