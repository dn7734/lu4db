"""Download and normalize public Lineage 2 LU4 knowledge data & maps from giran.info.

Fetches ONLY public, unauthenticated pages/assets:
- https://giran.info/js/data-dungeons-lu4.min.js -> v2/data/knowledge/dungeons.json
- https://giran.info/img/map-lu4.webp -> v2/data/maps/map-lu4.webp
- https://giran.info/img/dungeons/<file>.webp -> v2/data/maps/dungeons/<file>.webp
- https://giran.info/uk/lu4/mobmap/ + /data/mobloot.json -> v2/data/knowledge/mobmap.json
- https://giran.info/uk/lu4/raidbosses/ -> v2/data/knowledge/raidbosses.json
- https://giran.info/uk/lu4/books/ + class subpages -> v2/data/knowledge/books.json
- https://giran.info/uk/lu4/alchemy/ -> v2/data/knowledge/alchemy.json
"""

from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request


BASE_URL = "https://giran.info"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LU4CompanionSync/2.0"

_HERE = os.path.dirname(os.path.abspath(__file__))
_V2_DIR = os.path.abspath(os.path.join(_HERE, "..", ".."))
KNOWLEDGE_DIR = os.path.join(_V2_DIR, "data", "knowledge")
MAPS_DIR = os.path.join(_V2_DIR, "data", "maps")
DUNGEONS_IMG_DIR = os.path.join(MAPS_DIR, "dungeons")


def _http_get_bytes(url: str, timeout: int = 30, retries: int = 3) -> bytes:
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def _http_get_text(url: str, timeout: int = 30) -> str:
    return _http_get_bytes(url, timeout=timeout).decode("utf-8", errors="replace")


def _pair_coords(flat_coords: Any) -> List[List[int]]:
    if not isinstance(flat_coords, list):
        return []
    out: List[List[int]] = []
    # Either already [[x, y], ...] or flat [x0, y0, x1, y1, ...]
    if flat_coords and isinstance(flat_coords[0], list):
        for pt in flat_coords:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                out.append([int(pt[0]), int(pt[1])])
        return out
    for idx in range(0, len(flat_coords) - 1, 2):
        try:
            out.append([int(flat_coords[idx]), int(flat_coords[idx + 1])])
        except (TypeError, ValueError):
            continue
    return out


def _clean_text(raw_html: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw_html)
    txt = unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _extract_attr(tag_html: str, attr_name: str) -> str:
    m = re.search(
        rf"""\b{re.escape(attr_name)}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
        tag_html,
        re.I,
    )
    if not m:
        return ""
    return unescape(m.group(1) or m.group(2) or m.group(3) or "").strip()


def sync_dungeons() -> Dict[str, Dict[str, Any]]:
    js_text = _http_get_text(f"{BASE_URL}/js/data-dungeons-lu4.min.js")
    m = re.search(r"window\.DUNGEONS\s*=\s*(\{.*\})\s*;?\s*$", js_text.strip(), re.S)
    if not m:
        raise RuntimeError("Could not locate window.DUNGEONS in data-dungeons-lu4.min.js")
    obj_text = m.group(1)
    # Quote unquoted JS object keys safely without touching strings
    def _quote_keys(raw_js: str) -> str:
        out: List[str] = []
        i = 0
        n = len(raw_js)
        in_str = False
        esc = False
        quote_char = ""
        while i < n:
            ch = raw_js[i]
            if in_str:
                out.append(ch)
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == quote_char:
                    in_str = False
                i += 1
                continue
            if ch in ('"', "'"):
                in_str = True
                quote_char = ch
                out.append('"')
                i += 1
                continue
            # Check for unquoted key after { or ,
            if ch.isalpha() or ch == "_":
                j = i
                while j < n and (raw_js[j].isalnum() or raw_js[j] in ("_", "-")):
                    j += 1
                k = j
                while k < n and raw_js[k].isspace():
                    k += 1
                if k < n and raw_js[k] == ":":
                    out.append(f'"{raw_js[i:j]}"')
                    i = j
                    continue
            out.append(ch)
            i += 1
        return "".join(out)

    parsed = json.loads(_quote_keys(obj_text))
    normalized: Dict[str, Dict[str, Any]] = {}
    for slug, info in parsed.items():
        if not isinstance(info, dict):
            continue
        filename = os.path.basename(str(info.get("f") or "")).strip()
        normalized[str(slug)] = {
            "slug": str(slug),
            "name": str(info.get("n") or slug),
            "file": filename,
            "imageUrl": f"/maps/dungeons/{filename}" if filename else "",
            "x": float(info.get("x") or 0.0),
            "y": float(info.get("y") or 0.0),
            "w": float(info.get("w") or 0.0),
            "h": float(info.get("h") or 0.0),
        }
    return normalized


def download_map_images(dungeons: Dict[str, Dict[str, Any]]) -> Tuple[int, int]:
    os.makedirs(MAPS_DIR, exist_ok=True)
    os.makedirs(DUNGEONS_IMG_DIR, exist_ok=True)

    world_path = os.path.join(MAPS_DIR, "map-lu4.webp")
    if not os.path.exists(world_path) or os.path.getsize(world_path) < 10_000:
        data = _http_get_bytes(f"{BASE_URL}/img/map-lu4.webp", timeout=45)
        with open(world_path, "wb") as f:
            f.write(data)

    downloaded = 0
    total = 0
    for d in dungeons.values():
        fname = str(d.get("file") or "").strip()
        if not fname:
            continue
        total += 1
        dst = os.path.join(DUNGEONS_IMG_DIR, fname)
        if not os.path.exists(dst) or os.path.getsize(dst) < 1000:
            data = _http_get_bytes(f"{BASE_URL}/img/dungeons/{fname}", timeout=30)
            with open(dst, "wb") as f:
                f.write(data)
            downloaded += 1
    return total, downloaded


def _normalize_loot_entries(raw_list: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw_list, list):
        return out
    for row in raw_list:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        name = str(row[0] or "").strip()
        if not name:
            continue
        try:
            chance = round(float(row[1]), 4)
        except (TypeError, ValueError):
            chance = 0.0
        try:
            min_qty = int(row[2])
        except (TypeError, ValueError):
            min_qty = 1
        try:
            max_qty = int(row[3])
        except (TypeError, ValueError):
            max_qty = min_qty
        icon = str(row[4] or "").strip() if len(row) > 4 else ""
        out.append({
            "name": name,
            "chance": chance,
            "min": min_qty,
            "max": max_qty,
            "icon": icon,
        })
    return out


def sync_mobmap(dungeons: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    html = _http_get_text(f"{BASE_URL}/uk/lu4/mobmap/")
    m = re.search(r"<script[^>]*id\s*=\s*[\"']?mm-data[\"']?[^>]*>(.*?)</script>", html, re.S | re.I)
    if not m:
        raise RuntimeError("Could not find mm-data JSON in /uk/lu4/mobmap/")
    raw_mobs = json.loads(m.group(1))
    loot_raw = json.loads(_http_get_text(f"{BASE_URL}/data/mobloot.json", timeout=45))

    mobs_out: List[Dict[str, Any]] = []
    locations_seen: Dict[str, Dict[str, Any]] = {}
    for item in raw_mobs:
        if not isinstance(item, dict):
            continue
        mob_id = int(item.get("id") or 0)
        loot_entry = loot_raw.get(str(mob_id), {}) if isinstance(loot_raw, dict) else {}
        drops = _normalize_loot_entries(loot_entry.get("d"))
        spoils = _normalize_loot_entries(loot_entry.get("s"))
        pts = _pair_coords(item.get("p"))
        prob_pts = _pair_coords(item.get("x"))

        locs: List[Dict[str, Any]] = []
        dungeon_slugs: List[str] = []
        for loc in item.get("l") or []:
            if not isinstance(loc, dict):
                continue
            slug = str(loc.get("slug") or "").strip()
            name = str(loc.get("name") or slug).strip()
            has_dungeon = slug in dungeons
            if has_dungeon and slug not in dungeon_slugs:
                dungeon_slugs.append(slug)
            locs.append({
                "slug": slug,
                "name": name,
                "isDungeon": has_dungeon,
            })
            if slug:
                entry = locations_seen.setdefault(
                    slug,
                    {"slug": slug, "name": name, "isDungeon": has_dungeon, "mobCount": 0},
                )
                entry["mobCount"] += 1

        mobs_out.append({
            "id": mob_id,
            "name": str(item.get("n") or "").strip(),
            "level": int(item.get("lv") or 0),
            "slug": str(item.get("slug") or "").strip(),
            "locations": locs,
            "dungeonSlugs": dungeon_slugs,
            "points": pts,
            "probablePoints": prob_pts,
            "drops": drops,
            "spoils": spoils,
        })

    locations_list = sorted(locations_seen.values(), key=lambda x: (-x["mobCount"], x["name"]))
    return {
        "mapWidth": 3072,
        "mapHeight": 4096,
        "mapImageUrl": "/maps/map-lu4.webp",
        "mobsCount": len(mobs_out),
        "lootEntriesCount": len(loot_raw) if isinstance(loot_raw, dict) else 0,
        "locations": locations_list,
        "mobs": mobs_out,
    }


def sync_raidbosses() -> Dict[str, Any]:
    html = _http_get_text(f"{BASE_URL}/uk/lu4/raidbosses/")
    m = re.search(r"<script[^>]*id\s*=\s*[\"']?rb-data[\"']?[^>]*>(.*?)</script>", html, re.S | re.I)
    if not m:
        raise RuntimeError("Could not find rb-data JSON in /uk/lu4/raidbosses/")
    raw_bosses = json.loads(m.group(1))
    bosses_out: List[Dict[str, Any]] = []
    for rb in raw_bosses:
        if not isinstance(rb, dict):
            continue
        bosses_out.append({
            "id": int(rb.get("id") or 0),
            "name": str(rb.get("name") or "").strip(),
            "level": int(rb.get("level") or 0),
            "slug": str(rb.get("slug") or "").strip(),
            "epic": bool(rb.get("epic")),
            "race": str(rb.get("race") or "").strip(),
            "respawn": str(rb.get("respawn") or "").strip(),
            "respawnHours": rb.get("rh"),
            "windowHours": rb.get("wr"),
            "windowVariance": rb.get("wv"),
            "x": rb.get("x"),
            "y": rb.get("y"),
            "gx": rb.get("gx"),
            "gy": rb.get("gy"),
            "locations": rb.get("locs") or [],
            "stats": rb.get("stats") or {},
            "drops": rb.get("drops") or [],
        })
    bosses_out.sort(key=lambda b: (b["level"], b["name"]))
    return {
        "mapWidth": 3072,
        "mapHeight": 4096,
        "mapImageUrl": "/maps/map-lu4.webp",
        "bossesCount": len(bosses_out),
        "bosses": bosses_out,
    }


class _TableParser(HTMLParser):
    """Lightweight HTML table row/cell parser preserving rowspan and cell HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.rows: List[List[Tuple[int, str]]] = []
        self._in_tbody = False
        self._in_tr = False
        self._in_td = False
        self._td_depth = 0
        self._current_rowspan = 1
        self._buf: List[str] = []
        self._current_row: List[Tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l == "tbody":
            self._in_tbody = True
            return
        if not self._in_tbody:
            return
        if tag_l == "tr":
            self._in_tr = True
            self._current_row = []
            return
        if self._in_tr and not self._in_td and tag_l in ("td", "th"):
            self._in_td = True
            self._td_depth = 1
            try:
                self._current_rowspan = max(1, int(attr_map.get("rowspan") or 1))
            except ValueError:
                self._current_rowspan = 1
            self._buf = []
            return
        if self._in_td:
            if tag_l in ("td", "th"):
                self._td_depth += 1
            attr_s = "".join(f' {k}="{v}"' if v is not None else f" {k}" for k, v in attrs)
            self._buf.append(f"<{tag}{attr_s}>")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "tbody":
            self._in_tbody = False
            return
        if not self._in_tbody:
            return
        if self._in_td:
            if tag_l in ("td", "th"):
                self._td_depth -= 1
                if self._td_depth <= 0:
                    self._current_row.append((self._current_rowspan, "".join(self._buf)))
                    self._in_td = False
                    self._buf = []
                    return
            self._buf.append(f"</{tag}>")
        if tag_l == "tr" and self._in_tr:
            if self._current_row:
                self.rows.append(self._current_row)
            self._in_tr = False

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._buf.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._in_td:
            self._buf.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._in_td:
            self._buf.append(f"&#{name};")


def sync_books() -> Dict[str, Any]:
    index_html = _http_get_text(f"{BASE_URL}/uk/lu4/books/")
    class_links: List[Tuple[str, str]] = []
    seen_slugs = set()
    for m in re.finditer(
        r"""<a\b([^>]*href\s*=\s*["']?/uk/lu4/books/([a-z0-9-]+)/["']?[^>]*)>(.*?)</a>""",
        index_html,
        re.S | re.I,
    ):
        slug = m.group(2).strip()
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        inner = m.group(3)
        name_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']?c-n[\"']?[^>]*>(.*?)</span>", inner, re.S | re.I)
        cname = _clean_text(name_m.group(1) if name_m else inner)
        if cname:
            class_links.append((slug, cname))

    classes_out: List[Dict[str, Any]] = []
    books_by_key: Dict[str, Dict[str, Any]] = {}

    for slug, cname in class_links:
        page_html = _http_get_text(f"{BASE_URL}/uk/lu4/books/{slug}/")
        parser = _TableParser()
        parser.feed(page_html)

        class_entries: List[Dict[str, Any]] = []
        current_lvl = 0
        current_book = ""
        current_icon = ""
        remaining_span = 0

        for cells in parser.rows:
            if len(cells) >= 6 and remaining_span <= 0:
                lvl_str = _clean_text(cells[0][1])
                current_lvl = int(re.sub(r"\D+", "", lvl_str) or 0)
                book_html = cells[1][1]
                img_m = re.search(r"<img\b([^>]+)>", book_html, re.I)
                current_icon = _extract_attr(img_m.group(1), "src") if img_m else ""
                if current_icon and not current_icon.startswith("http"):
                    current_icon = f"{BASE_URL}{current_icon}"
                current_book = _clean_text(book_html)
                remaining_span = max(cells[0][0], cells[1][0]) - 1
                mob_cell, loc_cell, ch_cell, pa_cell = cells[2][1], cells[3][1], cells[4][1], cells[5][1]
            elif len(cells) >= 4:
                remaining_span = max(0, remaining_span - 1)
                mob_cell, loc_cell, ch_cell, pa_cell = cells[0][1], cells[1][1], cells[2][1], cells[3][1]
            else:
                continue

            mob_m = re.search(r"/uk/lu4/mobs/(\d+)-([^/\"'>\s]+)/?[^>]*>(.*?)</a>", mob_cell, re.S | re.I)
            mob_id = int(mob_m.group(1)) if mob_m else 0
            mob_name = _clean_text(mob_m.group(3)) if mob_m else _clean_text(re.sub(r"<span\b[^>]*class=[\"']?dim.*", "", mob_cell, flags=re.S))
            mob_lvl_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']?dim[\"']?[^>]*>(\d+)</span>", mob_cell, re.I)
            mob_level = int(mob_lvl_m.group(1)) if mob_lvl_m else 0

            locs: List[Dict[str, str]] = []
            for lm in re.finditer(r"/uk/lu4/locations/([a-z0-9-]+)/?[^>]*>(.*?)</a>", loc_cell, re.S | re.I):
                locs.append({"slug": lm.group(1).strip(), "name": _clean_text(lm.group(2))})

            chance_str = _clean_text(ch_cell)
            pa_chance_str = _clean_text(pa_cell)

            drop_info = {
                "mobId": mob_id,
                "mobName": mob_name,
                "mobLevel": mob_level,
                "locations": locs,
                "chance": chance_str,
                "paChance": pa_chance_str,
            }

            class_entries.append({
                "skillLevel": current_lvl,
                "bookName": current_book,
                "icon": current_icon,
                **drop_info,
            })

            bkey = current_book.lower()
            bentry = books_by_key.setdefault(
                bkey,
                {
                    "name": current_book,
                    "icon": current_icon,
                    "classes": [],
                    "minSkillLevel": current_lvl,
                    "drops": [],
                    "_dropKeys": set(),
                },
            )
            if current_lvl and (bentry["minSkillLevel"] == 0 or current_lvl < bentry["minSkillLevel"]):
                bentry["minSkillLevel"] = current_lvl
            if not any(c["slug"] == slug for c in bentry["classes"]):
                bentry["classes"].append({"slug": slug, "name": cname, "skillLevel": current_lvl})
            dkey = f"{mob_id}:{mob_name}:{chance_str}"
            if dkey not in bentry["_dropKeys"]:
                bentry["_dropKeys"].add(dkey)
                bentry["drops"].append(drop_info)

        classes_out.append({
            "slug": slug,
            "name": cname,
            "entriesCount": len(class_entries),
            "entries": class_entries,
        })

    unique_books: List[Dict[str, Any]] = []
    for bentry in books_by_key.values():
        bentry.pop("_dropKeys", None)
        unique_books.append(bentry)
    unique_books.sort(key=lambda b: (b["minSkillLevel"], b["name"]))

    return {
        "classesCount": len(classes_out),
        "booksCount": len(unique_books),
        "classes": classes_out,
        "books": unique_books,
    }


def _parse_itile(tag_attrs: str, inner_html: str) -> Dict[str, Any]:
    href = _extract_attr(tag_attrs, "href")
    data_k = _extract_attr(tag_attrs, "data-k")
    cls_attr = _extract_attr(tag_attrs, "class")
    item_id = 0
    slug = ""
    m_href = re.search(r"/uk/lu4/alchemy/item/(\d+)-([^/\"'>\s]+)/?", href)
    if m_href:
        item_id = int(m_href.group(1))
        slug = m_href.group(2).strip()
    img_m = re.search(r"<img\b([^>]+)>", inner_html, re.I)
    icon = _extract_attr(img_m.group(1), "src") if img_m else ""
    if icon and not icon.startswith("http"):
        icon = f"{BASE_URL}{icon}"
    n_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']?n[\"']?[^>]*>(.*?)</span>", inner_html, re.S | re.I)
    name = _clean_text(n_m.group(1) if n_m else inner_html)
    g_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']g[^\"']*[\"'][^>]*>(.*?)</span>", inner_html, re.S | re.I)
    grade = _clean_text(g_m.group(1)) if g_m else ""
    is_recipe = "rcp" in cls_attr.split() or name.lower().startswith("рецепт:") or name.lower().startswith("recipe:")
    return {
        "id": item_id,
        "name": name,
        "slug": slug,
        "grade": grade,
        "isRecipe": is_recipe,
        "icon": icon,
        "searchText": data_k,
        "href": f"{BASE_URL}{href}" if href.startswith("/") else href,
    }


def sync_alchemy() -> Dict[str, Any]:
    html = _http_get_text(f"{BASE_URL}/uk/lu4/alchemy/")

    # 1. Caches
    caches: List[Dict[str, Any]] = []
    m_caches = re.search(r"<h2[^>]*id\s*=\s*[\"']?caches[\"']?[^>]*>.*?<div[^>]*class\s*=\s*[\"']?cache-row[\"']?[^>]*>(.*?)</div>", html, re.S | re.I)
    if m_caches:
        for am in re.finditer(r"<a\b([^>]*class\s*=\s*[\"']?ctile[^>]*)>(.*?)</a>", m_caches.group(1), re.S | re.I):
            attrs, inner = am.group(1), am.group(2)
            href = _extract_attr(attrs, "href")
            slug_m = re.search(r"/caches/([^/\"'>\s]+)/?", href)
            slug = slug_m.group(1) if slug_m else ""
            img_m = re.search(r"<img\b([^>]+)>", inner, re.I)
            icon = _extract_attr(img_m.group(1), "src") if img_m else ""
            if icon and not icon.startswith("http"):
                icon = f"{BASE_URL}{icon}"
            n_m = re.search(r"<span\b([^>]*class\s*=\s*[\"']?n[\"']?[^>]*)>(.*?)</span>", inner, re.S | re.I)
            short_name = _clean_text(n_m.group(2)) if n_m else ""
            full_name = _extract_attr(n_m.group(1), "title") if n_m else short_name
            g_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']g[^\"']*[\"'][^>]*>(.*?)</span>", inner, re.S | re.I)
            grade = _clean_text(g_m.group(1)) if g_m else ""
            m_m = re.search(r"<span\b[^>]*class\s*=\s*[\"']?m[\"']?[^>]*>(.*?)</span>", inner, re.S | re.I)
            meta = _clean_text(m_m.group(1)) if m_m else ""
            caches.append({
                "slug": slug,
                "shortName": short_name,
                "name": full_name or short_name,
                "grade": grade,
                "meta": meta,
                "icon": icon,
                "href": f"{BASE_URL}{href}" if href.startswith("/") else href,
            })

    # 2. Reagents from caches
    reagents_forks: List[Dict[str, Any]] = []
    pos_reagents = html.find("id=reagents")
    pos_items = html.find("id=items")
    reagents_block = html[pos_reagents:pos_items] if pos_reagents >= 0 and pos_items > pos_reagents else ""
    if reagents_block:
        for fm in re.finditer(
            r"""<div\b[^>]*class\s*=\s*["'][^"']*fork-cache[^"']*["'][^>]*>\s*<a\b([^>]*)>(.*?)</a>\s*<div\b[^>]*class\s*=\s*["']?fork-a["']?[^>]*>(.*?)</div>\s*</div>""",
            reagents_block,
            re.S | re.I,
        ):
            parent = _parse_itile(fm.group(1), fm.group(2))
            arms_html = fm.group(3)
            reagents: List[Dict[str, Any]] = []
            for arm_m in re.finditer(
                r"""<div\b[^>]*class\s*=\s*["']?arm["']?[^>]*>(.*?)<a\b([^>]*)>(.*?)</a>\s*</div>""",
                arms_html,
                re.S | re.I,
            ):
                pct = _clean_text(arm_m.group(1))
                reagent = _parse_itile(arm_m.group(2), arm_m.group(3))
                reagent["chance"] = pct
                reagents.append(reagent)
            reagents_forks.append({
                "cacheName": parent["name"],
                "grade": parent["grade"],
                "icon": parent["icon"],
                "reagents": reagents,
            })

    # 3. Grouped alchemy items under id=list
    groups: List[Dict[str, Any]] = []
    list_idx = html.find("id=list")
    items_block = html[list_idx:] if list_idx >= 0 else ""
    if items_block:
        grp_matches = list(re.finditer(r"""<h3\b[^>]*class\s*=\s*["']?grp["']?[^>]*>(.*?)</h3>""", items_block, re.S | re.I))
        for idx, gm in enumerate(grp_matches):
            start = gm.end()
            end = grp_matches[idx + 1].start() if idx + 1 < len(grp_matches) else len(items_block)
            grp_title_raw = _clean_text(re.sub(r"<span\b[^>]*>.*?</span>", "", gm.group(1), flags=re.S | re.I))
            section_html = items_block[start:end]

            # Split by family blocks (<div class="fam ...">)
            families: List[Dict[str, Any]] = []
            fam_matches = list(re.finditer(r"""<div\b[^>]*class\s*=\s*["']?fam\b[^>]*>""", section_html, re.I))
            if fam_matches:
                for f_idx, f_m in enumerate(fam_matches):
                    f_start = f_m.end()
                    f_end = fam_matches[f_idx + 1].start() if f_idx + 1 < len(fam_matches) else len(section_html)
                    f_html = section_html[f_start:f_end]
                    fh_m = re.search(r"""<div\b[^>]*class\s*=\s*["']?fam-h["']?[^>]*>(.*?)</div>""", f_html, re.S | re.I)
                    fd_m = re.search(r"""<div\b[^>]*class\s*=\s*["']?fam-d["']?[^>]*>(.*?)</div>""", f_html, re.S | re.I)
                    fam_name = _clean_text(fh_m.group(1)) if fh_m else ""
                    fam_desc = _clean_text(fd_m.group(1)) if fd_m else ""
                    tiles = [
                        _parse_itile(tm.group(1), tm.group(2))
                        for tm in re.finditer(r"""<a\b([^>]*class\s*=\s*["']?itile[^>]*)>(.*?)</a>""", f_html, re.S | re.I)
                    ]
                    if tiles:
                        families.append({
                            "name": fam_name or tiles[0]["name"],
                            "description": fam_desc,
                            "items": tiles,
                        })
            else:
                tiles = [
                    _parse_itile(tm.group(1), tm.group(2))
                    for tm in re.finditer(r"""<a\b([^>]*class\s*=\s*["']?itile[^>]*)>(.*?)</a>""", section_html, re.S | re.I)
                ]
                for t in tiles:
                    families.append({"name": t["name"], "description": "", "items": [t]})

            flat_count = sum(len(f["items"]) for f in families)
            groups.append({
                "name": grp_title_raw,
                "itemsCount": flat_count,
                "families": families,
            })

    total_items = sum(g["itemsCount"] for g in groups)
    return {
        "cachesCount": len(caches),
        "reagentCachesCount": len(reagents_forks),
        "groupsCount": len(groups),
        "itemsCount": total_items,
        "caches": caches,
        "reagentForks": reagents_forks,
        "groups": groups,
    }


def _write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def main() -> int:
    os.makedirs(KNOWLEDGE_DIR, exist_ok=True)

    print("1/6 Syncing dungeons metadata...")
    dungeons = sync_dungeons()
    _write_json(os.path.join(KNOWLEDGE_DIR, "dungeons.json"), dungeons)
    print(f"    Saved {len(dungeons)} dungeons.")

    print("2/6 Downloading world & dungeon map images...")
    total_imgs, new_imgs = download_map_images(dungeons)
    print(f"    Dungeon images present: {total_imgs} (downloaded now: {new_imgs}).")

    print("3/6 Syncing mobmap + mobloot...")
    mobmap = sync_mobmap(dungeons)
    _write_json(os.path.join(KNOWLEDGE_DIR, "mobmap.json"), mobmap)
    print(f"    Saved {mobmap['mobsCount']} mobs, {len(mobmap['locations'])} locations.")

    print("4/6 Syncing raid bosses...")
    raidbosses = sync_raidbosses()
    _write_json(os.path.join(KNOWLEDGE_DIR, "raidbosses.json"), raidbosses)
    print(f"    Saved {raidbosses['bossesCount']} raid bosses.")

    print("5/6 Syncing skill books across classes...")
    books = sync_books()
    _write_json(os.path.join(KNOWLEDGE_DIR, "books.json"), books)
    print(f"    Saved {books['booksCount']} unique books across {books['classesCount']} classes.")

    print("6/6 Syncing alchemy...")
    alchemy = sync_alchemy()
    _write_json(os.path.join(KNOWLEDGE_DIR, "alchemy.json"), alchemy)
    print(f"    Saved {alchemy['cachesCount']} caches, {alchemy['reagentCachesCount']} forks, {alchemy['itemsCount']} items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
