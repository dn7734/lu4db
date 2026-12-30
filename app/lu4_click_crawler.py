"""
LU4 Click Full Crawler (`lu4.click` -> `lu4_db.json`)

Fetches ALL mobs (~916), quests (~238), locations (~121), and spoil/drop item
catalogs directly from https://lu4.click/, enriching them with town teleport &
walking routes while 100% preserving all user-collected Gludio market prices.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from lxml import html as lxml_html
import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from wiki_scraper import CATALOG_ITEMS, DB_PATH, normalize_market_entries  # noqa: E402
from enrich_images_and_uk import enrich_db_with_images_and_uk  # noqa: E402


BASE_URL = "https://lu4.click"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

_thread_local = threading.local()


def _get_session() -> requests.Session:
    if not hasattr(_thread_local, "session"):
        s = requests.Session()
        s.headers.update(HEADERS)
        adapter = requests.adapters.HTTPAdapter(pool_connections=24, pool_maxsize=24)
        s.mount("https://", adapter)
        _thread_local.session = s
    return _thread_local.session


def _fetch_html(url: str, timeout: int = 12) -> Optional[str]:
    try:
        r = _get_session().get(url, timeout=timeout)
        if r.status_code == 200:
            r.encoding = "utf-8"
            return r.text
    except Exception:
        pass
    return None


# Exact Town -> Gatekeeper Teleport -> Direction guide for key LU4 zones
LOCATION_ROUTES: Dict[str, Dict[str, str]] = {
    "elven ruins": {
        "region": "Talking Island / Gludio",
        "tp": "Talking Island → Elven Ruins (або пішки на північний захід острова)",
        "run": "Спуск у підземелля: у перших залах слабкі нежить/павуки (12–16 лвл), углиб — Cave Blade Spider (17 лвл, агресивні!).",
    },
    "ruins of agony": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Ruins of Agony",
        "run": "Від точки прильоту йдіть на південь/центр руїн. По краях пасивні Ruin Zombie (15) і Skeleton Tracker (17), у центрі — агресивні Leader-и.",
    },
    "ruins of despair": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Ruins of Despair",
        "run": "Пройдіть 100м на схід углиб руїн. Тримайтеся краю стін, щоб не зібрати паровоз агресивних скелетів.",
    },
    "windmill hill": {
        "region": "Gludio",
        "tp": "Gludio → пішки через Південні ворота (або через ГК)",
        "run": "Одразу за південними воротами міста Глудіо біля вітряка — Vuku Orc, павуки та вовки (без витрат на телепорт).",
    },
    "orc barracks": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Gatekeeper → Orc Barracks",
        "run": "Табори орків розкидані навколо дороги. Соціальні — витягуйте по 1 мобу луком або дистанційним скілом.",
    },
    "abandoned camp": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Abandoned Camp",
        "run": "Біля табору Ол Махумів на північ від Глудіна. Стоять групами біля наметів (20–26 лвл).",
    },
    "maille lizardman barracks": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Maille Lizardman Barracks",
        "run": "Вийти з безпечної зони ТП на південь/схід до наметового табору ящерів.",
    },
    "ant nest": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Wasteland → Ant Nest",
        "run": "Спуск у мурашник посередині пустки Wasteland. Беріть банки ХП/Антидот від отрути.",
    },
    "wasteland": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Gatekeeper → Wasteland",
        "run": "Відкрита пустеля: по краях гобліни/ящери, ближче до центру — големи та вхід в Ant Nest.",
    },
    "fellmere harvesting grounds": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Fellmere Harvesting Grounds",
        "run": "На північний схід від Глудіна до узбережжя (зона 15–22 лвл).",
    },
    "forgotten temple": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Forgotten Temple",
        "run": "Храм на західному березі: ліве крило — вода, праве крило — вогонь.",
    },
    "plains of dion": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Plains of Dion (або пішки північні ворота)",
        "run": "На пагорбах на північний захід від Діона: тонкі маги Enku Orc, Delu Lizardman.",
    },
    "execution grounds": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Execution Grounds",
        "run": "Східніше Діона. Підніміться кам'яними сходами на верхнє плато — там Neer Ghoul, Monster Eye Destroyer і Granite Golem.",
    },
    "cruma marshlands": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Cruma Marshlands",
        "run": "Болото навколо башти Cruma Tower (30–38 лвл): Marsh Stakato, Toad Lord — топ ранній спот Stone of Purity.",
    },
    "cruma tower": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Cruma Tower",
        "run": "Всередині вежі 1-й/2-й поверхи. Увага на високі рівні мобів і сильну маг. шкоду.",
    },
    "floran agricultural area": {
        "region": "Dion",
        "tp": "Dion → пішки на південь до Floran Village",
        "run": "Поля біля селища Флоран (20–28 лвл).",
    },
    "beehive": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Beehive (Південь від Діона)",
        "run": "Одразу біля дороги на південь — пасіка гігантських бджіл та Ol Mahum.",
    },
    "breka's stronghold": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Breka's Stronghold",
        "run": "Північніше Гірана: табір орків Breka (31–36 лвл, потрібні для квесту 2-ї професії).",
    },
    "gorgon flower garden": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Gorgon Flower Garden",
        "run": "Північніше Гірана: медузи та харпії (32–36 лвл).",
    },
    "death pass": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Death Pass",
        "run": "Ущелина між Гіраном і Діоном/Ореном. По краях дороги стоять Fettered Soul, Windsus, Road Scavenger і Grandis.",
    },
    "dragon valley": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Dragon Valley",
        "run": "Східна ущелина після Death Pass (42–56 лвл). На вході помірні моби, всередині — хай-лвл дракони.",
    },
    "hardin's academy": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Hardin's Private Academy",
        "run": "Північно-східний край від Death Pass, поруч із локацією Fettered Soul.",
    },
    "enchanted valley": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Enchanted Valley (Північ/Південь)",
        "run": "Спуск у казкову долину (45–55 лвл): феї, сатири — високий спойл B/A ресурсів.",
    },
    "forest of mirrors": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Forest of Mirrors",
        "run": "На південь/схід від Hunters Village (42–49 лвл).",
    },
    "plains of the lizardmen": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Plains of the Lizardmen",
        "run": "На схід від Орена, дуже популярний соло-спот на 38–44 лвл.",
    },
    "sea of spores": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Sea of Spores",
        "run": "На північний захід від Орена (40–45 лвл) — Rotting Tree, спорові павуки та гриби.",
    },
    "timak outpost": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Timak Outpost",
        "run": "Південний захід від Орена (40–46 лвл) — високий шанс Enria та Asofe.",
    },
    "ivory tower crater": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Ivory Tower → спуск у кратер",
        "run": "Одразу під баштою Ivory Tower (44–51 лвл): кратери з големами та Bugbear (Mold Hardener).",
    },
    "cemetery": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → The Cemetery",
        "run": "На схід від Адена: орки/скелети (50–58 лвл).",
    },
    "forbidden gateway": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Forbidden Gateway",
        "run": "Глибше за цвинтар на схід від Адена (52–60 лвл).",
    },
    "fields of massacre": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Fields of Massacre",
        "run": "На південь від Адена (55–64 лвл) — високий фарм для магів та лучників.",
    },
    "blazing swamp": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Blazing Swamp",
        "run": "Вулканічна низина північніше Адена (60–75 лвл).",
    },
    "ancient battleground": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Ancient Battleground",
        "run": "На північ від Адена (65–75 лвл).",
    },
    "field of silence": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Field of Silence",
        "run": "Західні болота біля Хейна (35–42 лвл).",
    },
    "field of whispers": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Field of Whispers",
        "run": "Східні болота біля Хейна (38–44 лвл).",
    },
    "alligator island": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Alligator Island",
        "run": "Острів південніше Хейна (38–44 лвл).",
    },
    "mithril mines": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Mithril Mines",
        "run": "Величезна шахта на схід від села гномів. Тут періодично стоїть Master Toma на 1-шу профу!",
    },
    "abandoned coal mines": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Coal Mines",
        "run": "Північ від села гномів. Північний вихід — одна з 3 точок телепорту Master Toma.",
    },
}


# Canonical LOCATION_ROUTES and build_route_for_locations live in enrich_images_and_uk.py
from enrich_images_and_uk import LOCATION_ROUTES, build_route_for_locations  # noqa: F401


def _parse_num(s: str) -> int:
    digits = re.sub(r"[^\d]", "", s or "")
    return int(digits) if digits else 0


def _parse_chance_pct(s: str) -> float:
    m = re.search(r"(\d{1,3}(?:[.,]\d{1,8})?)\s*%", s or "")
    if not m:
        return 0.0
    return round(float(m.group(1).replace(",", ".")) / 100.0, 6)


def _parse_avg_qty(s: str) -> float:
    s = s.replace("\xa0", " ").replace(" ", "")
    m = re.match(r"(\d+)[–\-](\d+)", s)
    if m:
        return (int(m.group(1)) + int(m.group(2))) / 2.0
    m1 = re.match(r"(\d+)", s)
    return float(m1.group(1)) if m1 else 1.0


def _strip_grade_suffix(name: str) -> Tuple[str, str]:
    m = re.search(r"\s+(NG|D|C|B|A|S)\s*$", name.strip())
    if m:
        return (name[: m.start()].strip(), m.group(1))
    return (name.strip(), "NG")


def parse_mob_detail(url: str, summary_row: Dict[str, Any]) -> Dict[str, Any]:
    raw = _fetch_html(url)
    mob = dict(summary_row)
    if not raw:
        return mob

    tree = lxml_html.fromstring(raw)

    # Facts (<div class="fact"><span class="k">HP</span><span class="v">1 297</span></div>)
    facts: Dict[str, str] = {}
    for f in tree.xpath("//div[contains(@class,'fact')]"):
        k_el = f.xpath("./span[contains(@class,'k')]/text()")
        v_el = f.xpath("./span[contains(@class,'v')]/text()")
        if k_el and v_el:
            facts[k_el[0].strip().lower()] = " ".join(v_el[0].split())

    if facts.get("hp"):
        mob["hp"] = _parse_num(facts["hp"])
    if facts.get("mp"):
        mob["mp"] = _parse_num(facts["mp"])
    if facts.get("оп\u044bт") or facts.get("exp"):
        mob["exp"] = _parse_num(facts.get("оп\u044bт") or facts.get("exp", "0"))
    if facts.get("sp"):
        mob["sp"] = _parse_num(facts["sp"])
    if facts.get("p.def"):
        mob["pDef"] = _parse_num(facts["p.def"])
    if facts.get("m.def"):
        mob["mDef"] = _parse_num(facts["m.def"])
    if facts.get("p.atk"):
        mob["pAtk"] = _parse_num(facts["p.atk"])
    if facts.get("m.atk"):
        mob["mAtk"] = _parse_num(facts["m.atk"])

    face_el = tree.xpath("//img[contains(@class,'mob-face')]/@src")
    if face_el:
        f_src = face_el[0].strip()
        if f_src.startswith("/"):
            mob["image"] = f"{BASE_URL}{f_src}"
            mob["icon"] = f"{BASE_URL}{f_src.replace('/faces/', '/faces/mini/')}"

    full_text = " ".join(tree.text_content().split())
    if "strikes without warning" in full_text.lower() or "агрессив" in full_text.lower() or "grumpy" in full_text.lower():
        mob["aggressive"] = True

    # Traits & passive skills
    traits = [
        " ".join(x.text_content().split())
        for x in tree.xpath("//*[contains(@class,'trait') or contains(@class,'feat') or contains(@class,'passive')]//li | //*[contains(@class,'chip')]")
    ]
    if traits:
        mob["skills"] = traits[:10]

    # Drop & Spoil tables
    drop_list: List[Dict[str, Any]] = []
    spoil_list: List[Dict[str, Any]] = []
    adena_drop = 0

    for tbl in tree.xpath("//table"):
        heading = " ".join(tbl.xpath("preceding::h2[1]//text()")).lower()
        is_spoil = "спойл" in heading or "spoil" in heading
        is_drop = "дроп" in heading or "drop" in heading
        if not (is_spoil or is_drop):
            continue

        for tr in tbl.xpath(".//tr[td]"):
            tds = [" ".join(td.text_content().split()) for td in tr.xpath("./td")]
            if len(tds) < 3:
                continue
            item_name, grade = _strip_grade_suffix(tds[0])
            avg_qty = _parse_avg_qty(tds[1])
            chance = _parse_chance_pct(tds[2])
            if not item_name or chance <= 0:
                continue
            ic_src = tr.xpath("./td[1]//img[contains(@src,'/icons/')]/@src")
            if item_name.lower() == "adena" and is_drop:
                adena_drop = int(round(avg_qty * chance))
            entry: Dict[str, Any] = {"item": item_name, "grade": grade, "chance": chance, "avgQty": avg_qty}
            if ic_src:
                entry["icon"] = f"{BASE_URL}{ic_src[0].strip()}"
            if is_spoil:
                spoil_list.append(entry)
            else:
                drop_list.append(entry)

    if any(str(s.get("item", "")).lower() == "adena" for s in spoil_list):
        if not drop_list:
            drop_list = spoil_list
            spoil_list = []
        else:
            spoil_list = [s for s in spoil_list if str(s.get("item", "")).lower() != "adena"]
        for d in drop_list:
            if str(d.get("item", "")).lower() == "adena":
                adena_drop = int(round(d["avgQty"] * d["chance"]))

    mob["spoil"] = spoil_list
    mob["drop"] = drop_list
    if adena_drop > 0:
        mob["adenaDrop"] = adena_drop
    # Adjust kills/hour if HP x2/x3/x4
    hp_mult = 1.0
    if "×3" in full_text or "3x" in full_text:
        hp_mult = 0.55
    elif "×2" in full_text or "2x" in full_text:
        hp_mult = 0.72
    elif "×4" in full_text or "4x" in full_text:
        hp_mult = 0.42
    mob["baseKillsPerHour"] = max(25, int(105 * hp_mult))
    return mob


def parse_quest_detail(url: str, summary_row: Dict[str, Any]) -> Dict[str, Any]:
    raw = _fetch_html(url)
    q = dict(summary_row)
    if not raw:
        return q

    tree = lxml_html.fromstring(raw)
    facts: Dict[str, str] = {}
    for f in tree.xpath("//div[contains(@class,'fact')]"):
        k_el = f.xpath("./span[contains(@class,'k')]/text()")
        v_el = f.xpath("./span[contains(@class,'v')]/text()")
        if k_el and v_el:
            facts[k_el[0].strip().lower()] = " ".join(v_el[0].split())

    q["type"] = facts.get("тип", q.get("type", "Одноразовий"))
    rew_items = [
        " ".join(li.xpath(".//text()")).strip()
        for li in tree.xpath("//ul[contains(@class,'qrew-lines')]/li")
    ]
    rew_items = [re.sub(r"\s+", " ", r) for r in rew_items if r]
    if rew_items:
        q["reward"] = " · ".join(rew_items)[:260]

    subs = [" ".join(p.text_content().split()) for p in tree.xpath("//p[contains(@class,'sub')]")]
    turn_in = next((s for s in subs if "сдавать" in s.lower() or "start" in s.lower() or "брать" in s.lower()), "")
    if turn_in:
        q["startNpc"] = turn_in
        town_m = re.search(r"\(([^)]+)\)", turn_in)
        if town_m:
            q["town"] = town_m.group(1)

    steps = []
    for st in tree.xpath("//div[contains(@class,'qsteps')]/*"):
        hdr = " ".join(st.xpath("./header//text()")).strip()
        paras = [
            " ".join(p.text_content().split())
            for p in st.xpath(".//div[contains(@class,'nc-t')]//p[not(contains(@class,'tiny'))]")
        ]
        tiny = [
            " ".join(p.text_content().split())
            for p in st.xpath(".//div[contains(@class,'nc-t')]//p[contains(@class,'tiny')]")
        ]
        parts = [x for x in [hdr, " ".join(paras), " ".join(tiny)] if x]
        full_step = re.sub(r"\s+", " ", " — ".join(parts)).strip()
        if not full_step:
            full_step = " ".join(st.text_content().split())
        if full_step:
            steps.append(full_step[:500])

    if steps:
        q["steps"] = steps[:12]
        if not q.get("startNpc"):
            q["startNpc"] = steps[0][:140]

    target_mobs = []
    for a in tree.xpath("//a[contains(@href,'/mobs/')]"):
        m_name = " ".join(a.text_content().split())
        if m_name and m_name not in target_mobs:
            target_mobs.append(m_name)
    q["targetMobs"] = target_mobs[:15]
    return q


def parse_location_detail(url: str, summary_row: Dict[str, Any]) -> Dict[str, Any]:
    raw = _fetch_html(url)
    loc = dict(summary_row)
    if not raw:
        return loc

    tree = lxml_html.fromstring(raw)
    specs = [
        " ".join(x.text_content().split())[:100]
        for x in tree.xpath("//h2[contains(.,'Специализация')]/following-sibling::*[1]//strong | //h2[contains(.,'Специализация')]/following-sibling::div[1]/*")
    ]
    if specs:
        loc["specializations"] = [s for s in specs if s][:5]

    zone_quests = []
    for a in tree.xpath("//a[contains(@href,'/quests/')]"):
        qn = " ".join(a.text_content().split())
        if qn and qn not in zone_quests:
            zone_quests.append(qn)
    loc["quests"] = zone_quests[:15]
    return loc


def scrape_spoil_drop_catalog() -> List[Dict[str, Any]]:
    """Fetch `/spoil/` and `/drop/` from lu4.click and merge with canonical CATALOG_ITEMS."""
    by_name: Dict[str, Dict[str, Any]] = {x["name"].lower(): dict(x) for x in CATALOG_ITEMS}

    def ingest_catalog_page(path: str) -> None:
        raw = _fetch_html(f"{BASE_URL}{path}")
        if not raw:
            return
        tree = lxml_html.fromstring(raw)
        current_cat = "Crafting"
        for node in tree.xpath("//h3 | //a[contains(@href,'/spoil/') or contains(@href,'/drop/')]"):
            if node.tag == "h3":
                h = " ".join(node.text_content().split()).lower()
                if "рецепт" in h:
                    current_cat = "Recipe"
                elif "заточ" in h:
                    current_cat = "Enchant"
                elif "ключ" in h:
                    current_cat = "Keys"
                elif "зел" in h or "тату" in h:
                    current_cat = "Supplies"
                elif "книг" in h:
                    current_cat = "Spellbook"
                elif "вещи" in h:
                    current_cat = "Armor"
                else:
                    current_cat = "Crafting"
            else:
                name = " ".join(node.text_content().split()).strip()
                if not name or len(name) < 2:
                    continue
                low = name.lower()
                ic_el = node.xpath(".//img[contains(@src,'/icons/')]/@src")
                if low not in by_name:
                    by_name[low] = {
                        "id": 0,
                        "name": name,
                        "cat": current_cat,
                        "grade": "NG",
                        "npcPrice": 0,
                        "aliases": [],
                        "lu4Click": f"{BASE_URL}{node.get('href', '')}",
                    }
                    if ic_el:
                        by_name[low]["icon"] = f"{BASE_URL}{ic_el[0].strip()}"
                elif ic_el and not by_name[low].get("icon"):
                    by_name[low]["icon"] = f"{BASE_URL}{ic_el[0].strip()}"

    ingest_catalog_page("/spoil/")
    ingest_catalog_page("/drop/")
    return list(by_name.values())


def run_full_crawl(max_workers: int = 16) -> Dict[str, Any]:
    t0 = time.time()
    print("[1/5] Downloading index pages from lu4.click...")
    mobs_html = _fetch_html(f"{BASE_URL}/mobs/", timeout=20)
    quests_html = _fetch_html(f"{BASE_URL}/quests/", timeout=20)
    locs_html = _fetch_html(f"{BASE_URL}/locations/", timeout=20)

    if not mobs_html:
        raise RuntimeError("Failed to fetch https://lu4.click/mobs/ (check network).")

    # 1. Parse Mobs index
    mobs_tree = lxml_html.fromstring(mobs_html)
    mob_summaries: List[Dict[str, Any]] = []
    for tr in mobs_tree.xpath("//table//tr[td]"):
        tds = tr.xpath("./td")
        if len(tds) < 7:
            continue
        link = tds[1].xpath(".//a[@href]")
        if not link:
            continue
        href = link[0].get("href", "")
        id_m = re.search(r"/mobs/(\d+)-", href)
        mob_id = int(id_m.group(1)) if id_m else 0
        face_el = tds[1].xpath(".//img[contains(@src,'/faces/')]/@src")
        mini_src = face_el[0].strip() if face_el else ""
        lvl = _parse_num(tds[0].text_content()) or 1
        name = " ".join(link[0].text_content().split())
        race = " ".join(tds[2].text_content().split())
        feats = " ".join(tds[3].text_content().split())
        locs_raw = [x.strip() for x in " ".join(tds[4].text_content().split()).split(",") if x.strip()]
        region, route = build_route_for_locations(locs_raw)
        mob_summaries.append({
            "id": mob_id,
            "mob": name,
            "lvl": lvl,
            "race": race,
            "region": region,
            "loc": locs_raw[0] if locs_raw else region,
            "locations": locs_raw,
            "route": route,
            "icon": f"{BASE_URL}{mini_src}" if mini_src else "",
            "image": f"{BASE_URL}{mini_src.replace('/faces/mini/', '/faces/')}" if mini_src else "",
            "aggressive": "агрес" in feats.lower() or "grumpy" in feats.lower(),
            "respawn": "17–25 сек",
            "hp": lvl * 35,
            "mp": lvl * 12,
            "exp": lvl * 40,
            "sp": lvl * 4,
            "pAtk": lvl * 3 + 5,
            "mAtk": lvl * 2,
            "pDef": lvl * 4 + 15,
            "mDef": lvl * 3 + 12,
            "acc": lvl + 33,
            "evasion": lvl + 27,
            "atkSpd": 253,
            "moveSpd": 120,
            "weakness": feats or "Standard",
            "skills": [race],
            "alchemyCache": "Lunar / Argent / Ashen Cache",
            "spoil": [],
            "drop": [],
            "baseKillsPerHour": 95,
            "adenaDrop": lvl * 12,
            "noPaTip": feats or f"Зона: {locs_raw[0] if locs_raw else region}",
            "lu4Click": f"{BASE_URL}{href}",
            "wiki": f"https://masterwork.wiki/lu4-b-w-c/npc/{mob_id}",
        })

    print(f"[2/5] Fetching details for {len(mob_summaries)} mobs with {max_workers} threads...")
    enriched_mobs: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(parse_mob_detail, m["lu4Click"], m): m for m in mob_summaries}
        for i, fut in enumerate(as_completed(futs), 1):
            enriched_mobs.append(fut.result())
            if i % 200 == 0:
                print(f"   ...mobs processed: {i}/{len(mob_summaries)}")
    enriched_mobs.sort(key=lambda x: (x["lvl"], x["mob"]))

    # 2. Parse Quests index & details
    quest_summaries: List[Dict[str, Any]] = []
    if quests_html:
        qt = lxml_html.fromstring(quests_html)
        cur_section = "Gludio / General"
        for tr in qt.xpath("//table//tr"):
            tds = tr.xpath("./td")
            if len(tds) == 1:
                cur_section = " ".join(tds[0].text_content().split())[:70]
                continue
            if len(tds) < 5:
                continue
            qlink = tds[1].xpath(".//a[@href]")
            if not qlink:
                continue
            href = qlink[0].get("href", "")
            qid_m = re.search(r"/quests/(\d+)-", href)
            qid = int(qid_m.group(1)) if qid_m else 0
            lvl_str = " ".join(tds[0].text_content().split())
            nums = [int(n) for n in re.findall(r"\d+", lvl_str)]
            min_l = nums[0] if nums else 1
            max_l = nums[1] if len(nums) > 1 else min_l
            locs_q = [x.strip() for x in " ".join(tds[3].text_content().split()).split(",") if x.strip() and x.strip() != "—"]
            quest_summaries.append({
                "id": qid,
                "name": " ".join(qlink[0].text_content().split()),
                "lvlRange": lvl_str,
                "minLvl": min_l,
                "maxLvl": max_l,
                "reward": " ".join(tds[2].text_content().split())[:140],
                "locations": locs_q,
                "town": cur_section,
                "startNpc": cur_section,
                "targetsCount": _parse_num(tds[4].text_content()),
                "targetMobs": [],
                "steps": [],
                "url": f"{BASE_URL}{href}",
            })

    print(f"[3/5] Fetching details for {len(quest_summaries)} quests...")
    enriched_quests: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        qfuts = {pool.submit(parse_quest_detail, q["url"], q): q for q in quest_summaries}
        for fut in as_completed(qfuts):
            enriched_quests.append(fut.result())
    enriched_quests.sort(key=lambda x: (x["minLvl"], x["name"]))

    # 3. Parse Locations index & details
    loc_summaries: List[Dict[str, Any]] = []
    if locs_html:
        lt = lxml_html.fromstring(locs_html)
        for tr in lt.xpath("//table//tr[td]"):
            tds = tr.xpath("./td")
            if len(tds) < 5:
                continue
            llink = tds[0].xpath(".//a[@href]")
            if not llink:
                continue
            href = llink[0].get("href", "")
            lname = " ".join(llink[0].text_content().split())
            slug = href.strip("/").split("/")[-1]
            region, route = build_route_for_locations([lname])
            loc_summaries.append({
                "slug": slug,
                "name": lname,
                "region": region,
                "route": route,
                "lvlRange": " ".join(tds[1].text_content().split()),
                "mobCount": _parse_num(tds[2].text_content()),
                "features": " ".join(tds[3].text_content().split()),
                "alchemyCaches": " ".join(tds[4].text_content().split()),
                "quests": [],
                "specializations": [],
                "url": f"{BASE_URL}{href}",
            })

    print(f"[4/5] Fetching details for {len(loc_summaries)} locations...")
    enriched_locs: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        lfuts = {pool.submit(parse_location_detail, l["url"], l): l for l in loc_summaries}
        for fut in as_completed(lfuts):
            enriched_locs.append(fut.result())
    enriched_locs.sort(key=lambda x: x["name"])

    # 4. Build full Item catalog from /spoil/, /drop/, and discovered mob drops
    print("[5/5] Building full catalogItems and preserving user marketData...")
    catalog_list = scrape_spoil_drop_catalog()
    cat_index: Dict[str, Dict[str, Any]] = {c["name"].lower(): c for c in catalog_list}

    for mob in enriched_mobs:
        for entry in mob.get("spoil", []) + mob.get("drop", []):
            iname = entry["item"]
            low = iname.lower()
            if low == "adena":
                continue
            if low not in cat_index:
                inferred_cat = "Recipe" if low.startswith("recipe:") else (
                    "Enchant" if "enchant" in low else (
                        "Spellbook" if "spellbook" in low or "amulet" in low else (
                            "Supplies" if "potion" in low or "shot" in low else "Armor"
                        )
                    )
                )
                cat_index[low] = {
                    "id": 0,
                    "name": iname,
                    "cat": inferred_cat,
                    "grade": entry.get("grade", "NG"),
                    "npcPrice": 0,
                    "aliases": [],
                }
            if entry.get("icon") and not cat_index[low].get("icon"):
                cat_index[low]["icon"] = entry["icon"]

    full_catalog = list(cat_index.values())

    # Preserve existing user marketData, promos, questProgress, clanBasket
    current_db: Dict[str, Any] = {}
    if os.path.exists(DB_PATH):
        with open(DB_PATH, "r", encoding="utf-8") as fh:
            current_db = json.load(fh)

    cleaned_market = normalize_market_entries(current_db.get("marketData", []), full_catalog)

    final_db = {
        "version": 4,
        "server": "LU4 Black (lu4.click Full Sync)",
        "wikiBase": "https://masterwork.wiki/lu4-b-w-c/posts",
        "lu4ClickBase": BASE_URL,
        "lastFullCrawl": time.strftime("%Y-%m-%d %H:%M:%S"),
        "catalogItems": full_catalog,
        "marketData": cleaned_market,
        "mobs": enriched_mobs,
        "quests": enriched_quests,
        "locations": enriched_locs,
        "promos": current_db.get("promos", []),
        "questProgress": current_db.get("questProgress", {}),
        "clanBasket": current_db.get("clanBasket", [
            {"item": "Steel", "qty": 100},
            {"item": "Coal", "qty": 500},
            {"item": "Stone of Purity", "qty": 20},
        ]),
    }

    final_db = enrich_db_with_images_and_uk(db=final_db, save_to_disk=True)

    elapsed = round(time.time() - t0, 1)
    print(
        f"DONE in {elapsed}s! Mobs: {len(enriched_mobs)}, "
        f"Items: {len(full_catalog)}, Quests: {len(enriched_quests)}, "
        f"Locations: {len(enriched_locs)}, User Market Lots preserved: {len(cleaned_market)}"
    )
    return final_db


if __name__ == "__main__":
    run_full_crawl()
