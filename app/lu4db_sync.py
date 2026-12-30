"""
Sync & Merge Public Knowledge Base from https://lu4db.ru/ into local `lu4_db.json`.

Strictly preserves user-scanned `marketData`, `tavernLots`, `npcShopPrices`,
`signalHistory`, `deletedLotIds`, and `settings`.
External reference prices from lu4db.ru are stored separately in `ci["lu4dbPrice"]`
so live scanned prices remain untouched and external prices render in a distinct border.
"""

import html
import json
import os
import re
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


APP_DIR = os.path.dirname(os.path.abspath(__file__))
SPAWNS_PATH = os.path.join(APP_DIR, "lu4_spawns.json")
ASSETS_DIR = os.path.join(APP_DIR, "assets")
DETAIL_MAP_PATH = os.path.join(ASSETS_DIR, "detail_map.webp")

LU4DB_BASE_URL = "https://lu4db.ru"
LU4DB_MAP_URL = "https://lu4db.ru/media/site/maps/detail_map.webp"
LU4DB_ENDPOINTS: Dict[str, str] = {
    "craft": "/api/craft-market/data",
    "prices": "/api/craft-market/prices?server=black",
    "wiki": "/api/craft-market/wiki",
    "monsters": "/api/monsters",
    "spawns": "/api/monsters/spawn",
    "questsIndex": "/api/monsters/quests-index",
    "quests": "/api/quests",
    "locations": "/api/locations",
    "alchemy": "/api/alchemy",
    "leveling": "/api/leveling",
}

_FALLBACK_SOUL_CRYSTALS: Dict[str, Dict[str, Any]] = {
    "20647": {"levelTo": 1, "chance": ""},
    "20648": {"levelTo": 2, "chance": ""},
    "20649": {"levelTo": 3, "chance": ""},
    "20650": {"levelTo": 4, "chance": ""},
    "20679": {"levelTo": 5, "chance": ""},
    "20806": {"levelTo": 5, "chance": ""},
    "20832": {"levelTo": 5, "chance": ""},
    "20839": {"levelTo": 6, "chance": ""},
    "20840": {"levelTo": 7, "chance": ""},
    "20841": {"levelTo": 7, "chance": ""},
    "20842": {"levelTo": 7, "chance": ""},
    "20843": {"levelTo": 7, "chance": ""},
    "20844": {"levelTo": 7, "chance": ""},
    "20845": {"levelTo": 7, "chance": ""},
    "20846": {"levelTo": 8, "chance": ""},
    "21605": {"levelTo": 5, "chance": ""},
    "21606": {"levelTo": 5, "chance": ""},
    "29022": {"levelTo": 12, "chance": "100%"},
}

_LU4DB_RU_TO_UK_PHRASES: Tuple[Tuple[str, str], ...] = (
    ("Тень Древа Жизни", "Тінь Древа Життя"),
    ("Школа Магов Айнховант", "Школа Магів Айнховант"),
    ("Школа Темной Магии", "Школа Темної Магії"),
    ("Школа Полномочий", "Школа Повноважень"),
    ("Школа Сэдрика", "Школа Седріка"),
    ("Заброшенный Угольный Рудник", "Занедбана Вугільна Копальня"),
    ("Заброшенный Лагерь", "Занедбаний Табір"),
    ("Восточная Пограничная Застава", "Східна Прикордонна Застава"),
    ("Охотничьи Угодья Фельмер", "Мисливські Угіддя Фельмер"),
    ("Охотничьи Угодья Зла", "Мисливські Угіддя Зла"),
    ("Холм Ветряных Мельниц", "Пагорб Вітряків"),
    ("Холм Черного Камня", "Пагорб Чорного Каменя"),
    ("Перекресток Разбойников", "Перехрестя Розбійників"),
    ("Кратер Башни Слоновой Кости", "Кратер Вежі Слонової Кістки"),
    ("Башня Слоновой Кости", "Вежа Слонової Кістки"),
    ("Башня дерзости", "Вежа Зухвалості (ToI)"),
    ("Башня Крумы", "Вежа Круми"),
    ("Топи Крумы", "Болота Круми"),
    ("Сады Богини Евы", "Сади Богині Єви"),
    ("Сады богини Евы", "Сади Богині Єви"),
    ("Сад Цветов Горгон", "Сад Квітів Горгон"),
    ("Сад Горгон", "Сад Горгон"),
    ("Деревня Охотников", "Селище Мисливців"),
    ("Долина Охотников", "Долина Мисливців"),
    ("Деревня Орков", "Селище Орків"),
    ("Долина Драконов", "Долина Драконів"),
    ("Долина Святых", "Долина Святих"),
    ("Долина Ящеров", "Долина Ящерів"),
    ("Долина Безмолвия", "Долина Безмов'я"),
    ("Долина Смерти", "Долина Смерті"),
    ("Долина Героев", "Долина Героїв"),
    ("Волшебная Долина", "Чарівна Долина"),
    ("Зачарованная Долина", "Зачарована Долина"),
    ("Замерзшая Долина", "Замерзла Долина"),
    ("Поселение Ящеров Лангк", "Поселення Ящерів Лангк"),
    ("Лагерь Ящеров Мэль", "Табір Ящерів Мель"),
    ("Поселение Хатум", "Поселення Хатум"),
    ("Укрепление Бреки", "Укріплення Бреки"),
    ("Поместье Виндавуд", "Маєток Віндавуд"),
    ("Застава Тимак", "Застава Орків Тімак"),
    ("Лагерь Орков Тимак", "Табір Орків Тімак"),
    ("Лагерь Партизан", "Табір Партизан"),
    ("Лагерь Орков", "Табір Орків"),
    ("Остров Аллигаторов", "Острів Алігаторів"),
    ("Пляж Аллигаторов", "Пляж Алігаторів"),
    ("Пляж аллигаторов", "Пляж Алігаторів"),
    ("Остров Дьявола", "Острів Диявола"),
    ("Говорящий Остров", "Острів, що Говорить"),
    ("Логово антараса", "Лігво Антараса"),
    ("Логово Антараса", "Лігво Антараса"),
    ("Пещера Гигантов", "Печера Гігантів"),
    ("Ангельский Водопад", "Янгольський Водоспад"),
    ("Водопад Анхель", "Водоспад Анхель"),
    ("Водопад Ундины", "Водоспад Ундіни"),
    ("Академия Хардина", "Академія Хардіна"),
    ("Муравьиный Инкубатор", "Мурашиний Інкубатор"),
    ("Равнины Неистовства", "Рівнини Лютості"),
    ("Равнины Неистовых", "Рівнини Лютих"),
    ("Забытые Равнины", "Забуті Рівнини"),
    ("Равнины Славы", "Рівнини Слави"),
    ("Равнины Диона", "Рівнини Діона"),
    ("Равнины Ящеров", "Рівнини Ящерів"),
    ("Древнее Поле Битвы", "Давнє Поле Битви"),
    ("Разоренный Замок", "Зруйнований Замок"),
    ("Разоренный замок", "Зруйнований Замок"),
    ("Поле Брани", "Поле Битви"),
    ("Запретные Врата", "Заборонена Брама"),
    ("Раскаленные Топи", "Розпечені Топі"),
    ("Кровавые Топи", "Криваві Топі"),
    ("Забытый Храм", "Забутий Храм"),
    ("Земля Казненных", "Земля Страчених"),
    ("Болото Криков", "Болото Криків"),
    ("Поля Безмолвия", "Поля Безмов'я"),
    ("Шепчущие Поля", "Шепочучі Поля"),
    ("Плато Бессмертия", "Плато Безсмертя"),
    ("Окрестности Глудио", "Околиці Глудіо"),
    ("Окрестности Глудина", "Околиці Глудіна"),
    ("Окрестности Гирана", "Околиці Гірана"),
    ("Окрестности Орена", "Околиці Орена"),
    ("Окрестности Адена", "Околиці Адена"),
    ("Окрестности Хейна", "Околиці Хейна"),
    ("Земли Шутгарта", "Землі Шутгарта"),
    ("Земли Иннадрила", "Землі Іннадрілу"),
    ("Земли Глудио", "Землі Глудіо"),
    ("Земли Диона", "Землі Діона"),
    ("Земли Гирана", "Землі Гірана"),
    ("Земли Орена", "Землі Орена"),
    ("Земли Адена", "Землі Адена"),
    ("Угодья Флорана", "Угіддя Флорана"),
    ("Эльфийская Крепость", "Ельфійська Фортеця"),
    ("Эльфийские Руины", "Ельфійські Руїни"),
    ("Эльфийский Лес", "Ельфійський Ліс"),
    ("Нейтральные Воды", "Нейтральні Води"),
    ("Нейтральная Зона", "Нейтральна Зона"),
    ("Рудник Возрождения", "Копальня Відродження"),
    ("Мифриловый Рудник", "Міфрилова Копальня"),
    ("Восточные Рудники", "Східні Копальні"),
    ("Западные Рудники", "Західні Копальні"),
    ("Туманные Горы", "Туманні Гори"),
    ("Горный Хребет", "Гірський Хребет"),
    ("Подножье Горы", "Підніжжя Гори"),
    ("Жертвенный Лес", "Жертовний Ліс"),
    ("Руины Страданий", "Руїни Страждань"),
    ("Руины Отчаяния", "Руїни Відчаю"),
    ("Квестовые монстры", "Квестові монстри"),
    ("Алтарь Ритуалов", "Вівтар Ритуалів"),
    ("Застава Гноллов", "Застава Гнолів"),
    ("Гнездо Пауков", "Гніздо Павуків"),
    ("Озеро Фельмер", "Озеро Фельмер"),
    ("Лес Разбойников", "Ліс Розбійників"),
    ("Лес зеркал", "Ліс Дзеркал"),
    ("Лес Зеркал", "Ліс Дзеркал"),
    ("Тёмный Лес", "Темний Ліс"),
    ("Темный Лес", "Темний Ліс"),
    ("Лес Зла", "Ліс Зла"),
    ("Холмы Диона", "Пагорби Діона"),
    ("Холм Ветров", "Пагорб Вітрів"),
    ("Каньон Танор", "Каньйон Танор"),
    ("Храм Паагрио", "Храм Паагріо"),
    ("Храм Шилен", "Храм Шилен"),
    ("Сад Шилен", "Сад Шилен"),
    ("Муравейник", "Мурашник"),
    ("Кладбище", "Кладовище"),
    ("Вход в Руины", "Вхід до Руїн"),
    ("Море Спор", "Море Спор"),
    ("Колизей", "Колізей"),
    ("Пустошь", "Пустка"),
    ("Пасека", "Пасіка"),
    ("Улей", "Вулик"),
    ("Северо-восток", "Північний схід"),
    ("Северо-запад", "Північний захід"),
    ("Юго-запад", "Південний захід"),
    ("Юго-восток", "Південний схід"),
    ("Тоннель пиратов", "Тунель піратів"),
    ("После подъема", "Після підйому"),
    ("Под городом", "Під містом"),
    ("Под водой", "Під водою"),
    ("Вокруг лагеря", "Навколо табору"),
    ("В лагерях", "У таборах"),
    ("В кругах", "У колах"),
    ("На горе от тп", "На горі від ТП"),
    ("Вход в лоа", "Вхід до ЛоА"),
    ("Окресности", "Околиці"),
    ("Окрестности", "Околиці"),
    ("Инкубатор", "Інкубатор"),
    ("Некромансеры", "Некроманти"),
    ("Лизерманы дерево\\водопад", "Ящери (дерево / водоспад)"),
    ("Лизерманы", "Ящери"),
    ("Мандрагоры", "Мандрагори"),
    ("Гаргульи", "Гаргульї"),
    ("Суккубы", "Сукуби"),
    ("Зеркала", "Дзеркала"),
    ("Высокие", "Високі"),
    ("Крысы", "Щури"),
    ("Середина", "Середина"),
    ("Средний", "Середній"),
    ("комната", "кімната"),
    ("Огонь", "Вогонь"),
    ("огонь", "вогонь"),
    ("Мост", "Міст"),
    ("мост", "міст"),
    ("Виверна", "Віверна"),
    ("Карики", "Каріки"),
    ("Болото", "Болото"),
    ("Ниры", "Ніри"),
    ("Слева", "Ліворуч"),
    ("слева", "ліворуч"),
    ("Круг", "Коло"),
    ("Яма", "Яма"),
    ("Низ", "Низ"),
    ("Верх", "Верх"),
    ("В начале", "На початку"),
    ("Дальний", "Далекий"),
    ("Ближний", "Ближній"),
    ("Верхний", "Верхній"),
    ("Нижний", "Нижній"),
    ("Внешний", "Зовнішній"),
    ("Внутренний", "Внутрішній"),
    ("Глубина", "Глибина"),
    ("Этаж", "Поверх"),
    ("Восток", "Схід"),
    ("Запад", "Захід"),
    ("Север", "Північ"),
    ("ЮГ", "Південь"),
    ("Юг", "Південь"),
    ("Вход", "Вхід"),
    ("Центр", "Центр"),
)


def translate_lu4db_text_uk(text: str) -> str:
    """Convert Russian spot/location strings from lu4db.ru into clean Ukrainian without ы/э/ъ/ё."""
    out = str(text or "").strip()
    if not out:
        return ""
    for src, dst in _LU4DB_RU_TO_UK_PHRASES:
        out = re.sub(re.escape(src), lambda _m, rep=dst: rep, out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s*[-–]?\s*[йя]\s+этаж", r"\1-й поверх", out, flags=re.IGNORECASE)
    out = out.replace("ы", "и").replace("Ы", "И").replace("э", "е").replace("Э", "Е").replace("ё", "йо").replace("Ё", "Йо").replace("ъ", "'").replace("Ъ", "'")
    return re.sub(r"\s+", " ", out).strip()


_NON_BH_QUEST_IDS = {343}
_NON_BH_QUEST_RE = re.compile(
    r"тільки для магів|только для магов|магов и шаманов|магів і шаманів|тільки для шаман|"
    r"mystic only|mage only|wizard only|shaman only|only for mages|only for mystics|"
    r"elf only|dark elf only|orc only|human only|kamael only|"
    r"только для эльф|только для орк|только для светл|только для темн|только для люд|только для кама|"
    r"warsmith only|artisan only|maestro only|тільки для ковал|"
    r"under the shadow of the ivory tower|cema magic trader",
    re.IGNORECASE,
)
_ONETIME_QUEST_RE = re.compile(
    r"одноразов|one-time|ланцюж|цепоч|профес|shadow fox|сумрачн.*лис|seal removal|"
    r"\bpath of\b|\btrial of\b|\btest of\b|\btestimony\b|enhance your weapon|in search of cloth|"
    r"little wing|wishing potion|pursuit of clan|an adventure begins|deliver goods|letters of love|"
    r"miner's favor|sacrifice to the sea|what women want|a trip begins|deliver supplies|"
    r"find sir windawood|fruit of the mother tree|mass of darkness|long live the pa'agrio|"
    r"protect the water source|find glittering jewelry|go get the calculator|relics of the fallen",
    re.IGNORECASE,
)


def classify_quest_for_bounty_hunter(q: Dict[str, Any]) -> Tuple[bool, bool, str]:
    """Return `(is_repeatable, bounty_hunter_allowed, reason)` for a quest object."""
    if not isinstance(q, dict):
        return (False, False, "invalid")
    try:
        qid = int(q.get("id") or 0)
    except (TypeError, ValueError):
        qid = 0
    steps = q.get("steps") if isinstance(q.get("steps"), list) else []
    extra_steps = q.get("lu4dbSteps") if (isinstance(q.get("lu4dbSteps"), list) and not steps) else []
    combined = " ".join([
        str(q.get("name") or ""),
        str(q.get("type") or ""),
        str(q.get("reward") or ""),
        str(q.get("startNpc") or ""),
        " ".join(str(x) for x in steps[:10]),
        " ".join(str(x) for x in extra_steps[:10]),
    ])
    t_low = str(q.get("type") or "").lower()
    is_rep_type = ("повтор" in t_low) or ("repeat" in t_low)
    has_onetime_marker = bool(_ONETIME_QUEST_RE.search(combined))
    is_repeatable = not has_onetime_marker and (is_rep_type or not any(k in t_low for k in ("однораз", "ланцюж", "цепоч", "one-time", "профес")))
    bounty_hunter_allowed = (qid not in _NON_BH_QUEST_IDS) and not bool(_NON_BH_QUEST_RE.search(combined))
    reason = ""
    if not is_repeatable:
        reason = "one_time_or_chain"
    elif not bounty_hunter_allowed:
        reason = "restricted_not_bounty_hunter"
    return (is_repeatable, bounty_hunter_allowed, reason)


def repair_quests_in_db(db: Dict[str, Any]) -> Dict[str, int]:
    """Repair lu4db CMS-ID quest collisions, normalize Ukrainian text, and tag BH repeatable quests."""
    if not isinstance(db, dict):
        return {"collidedFixed": 0, "questsTagged": 0, "mobsQuestCleaned": 0}
    collided_fixed = 0
    quests_tagged = 0
    for q in (db.get("quests") or []):
        if not isinstance(q, dict):
            continue
        if q.get("steps") and q.get("lu4dbSteps") and not q.get("lu4dbMatchedByName"):
            q.pop("lu4dbSteps", None)
            collided_fixed += 1
        for k in ("reward", "startNpc", "town"):
            val = q.get(k)
            if isinstance(val, str) and val.strip():
                q[k] = translate_lu4db_text_uk(val)
        if isinstance(q.get("steps"), list):
            q["steps"] = [translate_lu4db_text_uk(str(st)) for st in q["steps"] if str(st).strip()]
        is_rep, bh_ok, _ = classify_quest_for_bounty_hunter(q)
        q["isRepeatable"] = is_rep
        q["bountyHunterAllowed"] = bh_ok
        quests_tagged += 1

    mobs_cleaned = 0
    for m in (db.get("mobs") or []):
        if not isinstance(m, dict):
            continue
        q_titles = m.get("questTitles")
        if isinstance(q_titles, list):
            cleaned_titles: List[str] = []
            for qt in q_titles:
                s = translate_lu4db_text_uk(str(qt))
                if not s:
                    continue
                if _ONETIME_QUEST_RE.search(s) or _NON_BH_QUEST_RE.search(s):
                    continue
                if s not in cleaned_titles:
                    cleaned_titles.append(s)
            if cleaned_titles != q_titles:
                mobs_cleaned += 1
            if cleaned_titles:
                m["questTitles"] = cleaned_titles
                m["questCount"] = len(cleaned_titles)
            else:
                m.pop("questTitles", None)
                m.pop("questCount", None)
    return {
        "collidedFixed": collided_fixed,
        "questsTagged": quests_tagged,
        "mobsQuestCleaned": mobs_cleaned,
    }


def format_lu4db_respawn_short(raw_respawn: Any) -> Tuple[int, str]:
    """Parse respawn string like '1 минута, 10 секунд' or '40s' into `(seconds, short_label)`."""
    s = str(raw_respawn or "").strip().lower()
    if not s:
        return (0, "")
    total_sec = 0
    m_hr = re.search(r"(\d+)\s*(?:ч|час|h)", s)
    m_min = re.search(r"(\d+)\s*(?:мин|хв|m\b)", s)
    m_sec = re.search(r"(\d+)\s*(?:сек|с\b|s\b)", s)
    if m_hr:
        total_sec += int(m_hr.group(1)) * 3600
    if m_min:
        total_sec += int(m_min.group(1)) * 60
    if m_sec:
        total_sec += int(m_sec.group(1))
    if total_sec <= 0:
        nums = re.findall(r"\d+", s)
        if nums:
            total_sec = int(nums[0])
    if total_sec <= 0:
        return (0, translate_lu4db_text_uk(str(raw_respawn)))
    return (total_sec, f"{total_sec}s")


def _clean_lu4db_ing_name(raw_name: str) -> str:
    """Normalize names like 'Maestro Anvil Lock (Замок Мастера)' while preserving '(70%)' or '(B-Grade)'."""
    s = str(raw_name or "").strip()
    if not s:
        return ""
    # Strip trailing parenthetical containing Cyrillic translation: 'Thons (Тонс)' -> 'Thons'
    s = re.sub(r"\s*\([^)]*[А-Яа-яЁёІіЇїЄєҐґ][^)]*\)\s*$", "", s).strip()
    return s


def _parse_qty_range(raw_qty: Any) -> float:
    if isinstance(raw_qty, (int, float)):
        return float(raw_qty)
    s = str(raw_qty or "1").strip()
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    if not nums:
        return 1.0
    if len(nums) >= 2:
        return round((float(nums[0]) + float(nums[1])) / 2.0, 2)
    return float(nums[0])


def _strip_html_steps(raw_html: str) -> List[str]:
    if not raw_html:
        return []
    txt = re.sub(r"<br\s*/?>|</p>|</tr>|</li>|</h\d>", "\n", str(raw_html), flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    lines: List[str] = []
    for ln in txt.splitlines():
        clean = re.sub(r"\s+", " ", ln).strip()
        if clean and len(clean) >= 2:
            lines.append(clean)
    return lines[:60]


def fetch_soul_crystals_from_bundle(timeout: int = 20) -> Dict[str, Dict[str, Any]]:
    """Extract the Soul Crystal leveling map (`{mob_id: {levelTo, name, chance}}`) from lu4db's JS bundle."""
    headers = {"User-Agent": "LU4-Black-Companion/1.0"}
    try:
        root_req = urllib.request.Request(LU4DB_BASE_URL + "/", headers=headers)
        with urllib.request.urlopen(root_req, timeout=timeout) as r_html:
            html_txt = r_html.read().decode("utf-8", "ignore")
        m_js = re.search(r'src="(/assets/index-[^"]+\.js)"', html_txt)
        if not m_js:
            return dict(_FALLBACK_SOUL_CRYSTALS)
        js_req = urllib.request.Request(LU4DB_BASE_URL + m_js.group(1), headers=headers)
        with urllib.request.urlopen(js_req, timeout=timeout) as r_js:
            js_txt = r_js.read().decode("utf-8", "ignore")
        m_tbl = re.search(r'\w+=\{((?:\d+:\{levelTo:\d+[^}]*\},?)+)\}', js_txt)
        if not m_tbl:
            return dict(_FALLBACK_SOUL_CRYSTALS)
        out: Dict[str, Dict[str, Any]] = {}
        for mid, lvl_to, nm, ch in re.findall(r'(\d+):\{levelTo:(\d+),name:"([^"]+)"(?:,chance:"([^"]+)")?', m_tbl.group(1)):
            out[str(mid)] = {"levelTo": int(lvl_to), "name": nm, "chance": ch or ""}
        return out or dict(_FALLBACK_SOUL_CRYSTALS)
    except Exception:
        return dict(_FALLBACK_SOUL_CRYSTALS)


def download_detail_map(target_path: str = DETAIL_MAP_PATH, timeout: int = 25) -> bool:
    """Download the 3004x3004 world detail map from lu4db.ru into `app/assets/detail_map.webp`."""
    try:
        if os.path.exists(target_path) and os.path.getsize(target_path) > 100_000:
            return True
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        req = urllib.request.Request(LU4DB_MAP_URL, headers={"User-Agent": "LU4-Black-Companion/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        if len(raw_bytes) < 50_000:
            return False
        tmp_path = f"{target_path}.{os.getpid()}.tmp"
        with open(tmp_path, "wb") as fh:
            fh.write(raw_bytes)
        os.replace(tmp_path, target_path)
        return True
    except Exception:
        return False


def build_compact_spawns_payload(spawn_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Convert raw `/api/monsters/spawn` payload into compact `{map, spawns}` JSON."""
    raw_map = spawn_payload.get("map") if isinstance(spawn_payload, dict) else {}
    raw_spawns = spawn_payload.get("spawns") if isinstance(spawn_payload, dict) else {}
    compact_spawns: Dict[str, List[List[float]]] = {}
    if isinstance(raw_spawns, dict):
        for mob_id, sdata in raw_spawns.items():
            pts = (sdata.get("points") if isinstance(sdata, dict) else None) or []
            if not pts:
                continue
            compact_pts: List[List[float]] = []
            for p in pts:
                if isinstance(p, dict) and p.get("left") is not None and p.get("top") is not None:
                    compact_pts.append([round(float(p["left"]), 1), round(float(p["top"]), 1)])
                elif isinstance(p, (list, tuple)) and len(p) >= 2:
                    compact_pts.append([round(float(p[0]), 1), round(float(p[1]), 1)])
            if compact_pts:
                compact_spawns[str(mob_id)] = compact_pts
    return {
        "map": {
            "url": "/assets/detail_map.webp",
            "width": int((raw_map or {}).get("width") or 3004),
            "height": int((raw_map or {}).get("height") or 3004),
        },
        "spawns": compact_spawns,
    }


def fetch_lu4db_payloads(timeout: int = 20) -> Dict[str, Any]:
    """Download public JSON datasets from https://lu4db.ru/api/..."""
    out: Dict[str, Any] = {}
    headers = {"User-Agent": "LU4-Black-Companion/1.0", "Accept": "application/json"}
    for key, path in LU4DB_ENDPOINTS.items():
        req = urllib.request.Request(LU4DB_BASE_URL + path, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out[key] = json.loads(resp.read().decode("utf-8"))
    out["soulCrystals"] = fetch_soul_crystals_from_bundle(timeout=timeout)
    return out


def merge_lu4db_into_db(db: Dict[str, Any], payloads: Dict[str, Any]) -> Dict[str, Any]:
    """
    Merge lu4db.ru payloads into `db` in-place without touching `marketData`,
    `tavernLots`, `npcShopPrices`, `signalHistory`, `deletedLotIds`, or `settings`.
    Returns sync summary statistics.
    """
    if not isinstance(db, dict):
        raise ValueError("db must be a dict")

    catalog: List[Dict[str, Any]] = db.setdefault("catalogItems", [])
    cat_by_low: Dict[str, Dict[str, Any]] = {}
    max_cat_id = 900000
    for ci in catalog:
        if not isinstance(ci, dict):
            continue
        nm = str(ci.get("name") or "").strip()
        if nm:
            cat_by_low[nm.lower()] = ci
        try:
            cid = int(ci.get("id") or 0)
            if cid >= max_cat_id:
                max_cat_id = cid + 1
        except (TypeError, ValueError):
            pass

    def _ensure_cat_item(name: str, cat_default: str = "Crafting", grade_default: str = "NG") -> Dict[str, Any]:
        nonlocal max_cat_id
        clean = _clean_lu4db_ing_name(name)
        low = clean.lower()
        existing = cat_by_low.get(low)
        if existing is not None:
            return existing
        entry: Dict[str, Any] = {
            "id": max_cat_id,
            "name": clean,
            "cat": cat_default,
            "grade": grade_default,
            "npcPrice": 0,
            "aliases": [],
            "source": "lu4db",
        }
        max_cat_id += 1
        catalog.append(entry)
        cat_by_low[low] = entry
        return entry

    # 1. External prices (`lu4dbPrice` — separate from live scanned prices!)
    prices_data = payloads.get("prices") or {}
    prices_map = prices_data.get("prices") if isinstance(prices_data, dict) else {}
    prices_updated = 0
    if isinstance(prices_map, dict):
        for raw_name, raw_val in prices_map.items():
            try:
                val = int(round(float(raw_val or 0)))
            except (TypeError, ValueError):
                val = 0
            if val <= 0:
                continue
            ci = _ensure_cat_item(str(raw_name), cat_default="Crafting")
            ci["lu4dbPrice"] = val
            prices_updated += 1

    # 2. Craft recipes (`itemRecipes` + `materialRecipes`)
    craft_data = payloads.get("craft") or {}
    recipes_updated = 0
    for rec in (craft_data.get("itemRecipes") or []):
        if not isinstance(rec, dict):
            continue
        nm = _clean_lu4db_ing_name(str(rec.get("itemName") or ""))
        if not nm:
            continue
        ings = [
            {
                "name": _clean_lu4db_ing_name(str(ing.get("name") or "")),
                "qty": max(1, int(round(float(ing.get("qty") or 1)))),
            }
            for ing in (rec.get("ingredients") or [])
            if isinstance(ing, dict) and _clean_lu4db_ing_name(str(ing.get("name") or ""))
        ]
        if not ings:
            continue
        ci = _ensure_cat_item(nm, cat_default="Equipment")
        ci["craftChance"] = str(rec.get("craftChance") or "100%")
        ci["craftOutputQty"] = max(1, int(rec.get("outputQty") or 1))
        ci["craftIngredients"] = ings
        recipes_updated += 1

    mat_recipes = craft_data.get("materialRecipes") or {}
    if isinstance(mat_recipes, dict):
        for raw_nm, rec in mat_recipes.items():
            if not isinstance(rec, dict):
                continue
            nm = _clean_lu4db_ing_name(str(raw_nm))
            ings = [
                {
                    "name": _clean_lu4db_ing_name(str(ing.get("name") or "")),
                    "qty": max(1, int(round(float(ing.get("qty") or 1)))),
                }
                for ing in (rec.get("ingredients") or [])
                if isinstance(ing, dict) and _clean_lu4db_ing_name(str(ing.get("name") or ""))
            ]
            if not nm or not ings:
                continue
            ci = _ensure_cat_item(nm, cat_default="Crafting")
            ci["craftChance"] = str(rec.get("craftChance") or "100%")
            ci["craftOutputQty"] = max(1, int(rec.get("outputQty") or 1))
            ci["craftIngredients"] = ings
            recipes_updated += 1

    # 3. Item Wiki stats (`itemWiki`)
    wiki_data = (payloads.get("wiki") or {}).get("itemWiki") or {}
    wiki_updated = 0
    if isinstance(wiki_data, dict):
        for raw_nm, winfo in wiki_data.items():
            if not isinstance(winfo, dict):
                continue
            nm = _clean_lu4db_ing_name(str(winfo.get("name") or raw_nm))
            if not nm:
                continue
            kind = str(winfo.get("kind") or "").lower()
            cat_def = "Weapon" if kind == "weapon" else ("Armor" if kind == "armor" else ("Accessory" if kind == "jewelry" else "Equipment"))
            ci = _ensure_cat_item(nm, cat_default=cat_def)
            ci["lu4dbWiki"] = {k: v for k, v in winfo.items() if k != "name"}
            wiki_updated += 1

    # 4. Monsters (`mobs`)
    mobs_list: List[Dict[str, Any]] = db.setdefault("mobs", [])
    mob_by_id: Dict[int, Dict[str, Any]] = {}
    mob_by_name: Dict[str, Dict[str, Any]] = {}
    for m in mobs_list:
        if not isinstance(m, dict):
            continue
        try:
            mid = int(m.get("id") or 0)
            if mid > 0:
                mob_by_id[mid] = m
        except (TypeError, ValueError):
            pass
        mname = str(m.get("mob") or m.get("name") or "").strip().lower()
        if mname:
            mob_by_name[mname] = m

    quests_idx_map = ((payloads.get("questsIndex") or {}).get("byMonsterId") or {}) if isinstance(payloads.get("questsIndex"), dict) else {}
    soul_crystals = payloads.get("soulCrystals") if isinstance(payloads.get("soulCrystals"), dict) else {}

    mobs_added = 0
    mobs_updated = 0
    for rm in ((payloads.get("monsters") or {}).get("monsters") or []):
        if not isinstance(rm, dict):
            continue
        mname = str(rm.get("name") or "").strip()
        if not mname:
            continue
        try:
            mid = int(rm.get("id") or 0)
        except (TypeError, ValueError):
            mid = 0
        locs_arr = [str(x).strip() for x in (rm.get("locations") or []) if str(x).strip()]
        locs_uk = [translate_lu4db_text_uk(x) for x in locs_arr]
        skills_arr = [str(x).strip() for x in (rm.get("skills") or []) if str(x).strip()]
        is_aggro = any("aggr" in sk.lower() for sk in skills_arr)

        hp_mult = rm.get("hpMultiplier")
        try:
            hp_mult_val = int(round(float(hp_mult))) if hp_mult else 1
        except (TypeError, ValueError):
            hp_mult_val = 1
        if hp_mult_val <= 1:
            for sk in skills_arr:
                m_hp_sk = re.search(r"HP\s+Increase\s*\((\d+)x\)", sk, re.IGNORECASE)
                if m_hp_sk:
                    hp_mult_val = max(hp_mult_val, int(m_hp_sk.group(1)))

        resp_sec, resp_short = format_lu4db_respawn_short(rm.get("respawn"))

        # Quest & Soul Crystal enrichment by monster ID
        q_entries = quests_idx_map.get(str(mid)) or []
        q_titles: List[str] = []
        for qe in q_entries[:4]:
            if isinstance(qe, dict) and qe.get("title"):
                q_titles.append(translate_lu4db_text_uk(str(qe["title"]).replace("Lu4: ", "").strip()))
        sa_info = soul_crystals.get(str(mid)) or _FALLBACK_SOUL_CRYSTALS.get(str(mid)) or {}
        sa_lvl = int(sa_info.get("levelTo") or 0) if isinstance(sa_info, dict) else 0
        sa_ch = str(sa_info.get("chance") or "") if isinstance(sa_info, dict) else ""

        def _conv_loot(arr: Any) -> List[Dict[str, Any]]:
            res: List[Dict[str, Any]] = []
            for d in (arr or []):
                if not isinstance(d, dict):
                    continue
                it_nm = _clean_lu4db_ing_name(str(d.get("name") or ""))
                if not it_nm:
                    continue
                try:
                    ch_pct = float(d.get("chance") or 0)
                except (TypeError, ValueError):
                    ch_pct = 0.0
                res.append({
                    "item": it_nm,
                    "grade": "NG",
                    "chance": round(ch_pct / 100.0, 6),
                    "avgQty": _parse_qty_range(d.get("qty")),
                })
            return res

        drop_conv = _conv_loot(rm.get("drop"))
        spoil_conv = _conv_loot(rm.get("spoil"))
        existing = (mob_by_id.get(mid) if mid > 0 else None) or mob_by_name.get(mname.lower())
        if existing is not None:
            if locs_arr:
                existing["huntSpots"] = locs_arr
                existing["huntSpotsUk"] = locs_uk
                if not existing.get("locations"):
                    existing["locations"] = locs_uk
                if not existing.get("loc"):
                    existing["loc"] = locs_uk[0]
            if skills_arr:
                existing["skills"] = skills_arr
                existing["aggressive"] = is_aggro
            existing["hpMultiplier"] = hp_mult_val
            if resp_sec > 0:
                existing["respawnSec"] = resp_sec
                existing["respawn"] = resp_short
            elif rm.get("respawn") and not existing.get("respawn"):
                existing["respawn"] = translate_lu4db_text_uk(str(rm["respawn"]))
            for dst_k, src_k in (("hp", "hp"), ("pAtk", "patk"), ("mAtk", "matk"), ("pDef", "pdef"), ("mDef", "mdef"), ("exp", "exp"), ("sp", "sp")):
                val_n = rm.get(src_k)
                if val_n is not None:
                    try:
                        n_i = int(round(float(val_n)))
                        if n_i > 0:
                            existing[dst_k] = n_i
                    except (TypeError, ValueError):
                        pass
            if q_entries:
                existing["questCount"] = len(q_entries)
                existing["questTitles"] = q_titles
            if sa_lvl > 0:
                existing["saLevel"] = sa_lvl
                if sa_ch:
                    existing["saChance"] = sa_ch
            if spoil_conv and not existing.get("spoil"):
                existing["spoil"] = spoil_conv
            if drop_conv and not existing.get("drop"):
                existing["drop"] = drop_conv
            existing["lu4dbSynced"] = True
            mobs_updated += 1
        else:
            new_mob: Dict[str, Any] = {
                "id": mid,
                "mob": mname,
                "lvl": int(rm.get("level") or 1),
                "race": skills_arr[0] if skills_arr else "Monster",
                "loc": locs_uk[0] if locs_uk else "",
                "locations": locs_uk,
                "huntSpots": locs_arr,
                "huntSpotsUk": locs_uk,
                "aggressive": is_aggro,
                "hpMultiplier": hp_mult_val,
                "respawnSec": resp_sec,
                "respawn": resp_short or translate_lu4db_text_uk(str(rm.get("respawn") or "")),
                "hp": int(rm.get("hp") or 0),
                "pAtk": int(rm.get("patk") or 0),
                "mAtk": int(rm.get("matk") or 0),
                "pDef": int(rm.get("pdef") or 0),
                "mDef": int(rm.get("mdef") or 0),
                "exp": int(rm.get("exp") or 0),
                "sp": int(rm.get("sp") or 0),
                "skills": skills_arr,
                "spoil": spoil_conv,
                "drop": drop_conv,
                "lu4dbSynced": True,
            }
            if q_entries:
                new_mob["questCount"] = len(q_entries)
                new_mob["questTitles"] = q_titles
            if sa_lvl > 0:
                new_mob["saLevel"] = sa_lvl
                if sa_ch:
                    new_mob["saChance"] = sa_ch
            mobs_list.append(new_mob)
            if mid > 0:
                mob_by_id[mid] = new_mob
            mob_by_name[mname.lower()] = new_mob
            mobs_added += 1

    # 5. Quests (`quests`)
    quests_list: List[Dict[str, Any]] = db.setdefault("quests", [])
    q_by_id: Dict[int, Dict[str, Any]] = {}
    q_by_name: Dict[str, Dict[str, Any]] = {}
    for q in quests_list:
        if not isinstance(q, dict):
            continue
        try:
            qid = int(q.get("id") or 0)
            if qid > 0:
                q_by_id[qid] = q
        except (TypeError, ValueError):
            pass
        qn = str(q.get("name") or "").strip().lower()
        if qn:
            q_by_name[qn] = q

    quests_added = 0
    for rq in ((payloads.get("quests") or {}).get("published") or []):
        if not isinstance(rq, dict):
            continue
        title = str(rq.get("title") or "").strip()
        if not title:
            continue
        try:
            qid = int(rq.get("id") or 0)
        except (TypeError, ValueError):
            qid = 0
        lv_from = int(rq.get("levelFrom") or 1)
        lv_to = int(rq.get("levelTo") or lv_from)
        steps = [translate_lu4db_text_uk(st) for st in _strip_html_steps(str(rq.get("content") or ""))]
        # Match strictly by normalized quest title (lu4db.ru CMS article IDs do not match L2 game quest IDs!)
        existing_q = q_by_name.get(title.lower())
        if existing_q is not None:
            if rq.get("reward") and (not existing_q.get("reward") or existing_q.get("reward") == "—"):
                existing_q["reward"] = translate_lu4db_text_uk(str(rq["reward"]))
            if steps:
                existing_q["lu4dbSteps"] = steps
            existing_q["lu4dbMatchedByName"] = True
            existing_q["lu4dbSynced"] = True
        else:
            synth_id = (900000 + qid) if qid > 0 else 0
            nq: Dict[str, Any] = {
                "id": synth_id,
                "name": title,
                "lvlRange": f"{lv_from}–{lv_to}" if lv_to > lv_from else str(lv_from),
                "minLvl": lv_from,
                "maxLvl": lv_to,
                "reward": translate_lu4db_text_uk(str(rq.get("reward") or "—")),
                "town": translate_lu4db_text_uk(str(rq.get("section") or "lu4db.ru")),
                "startNpc": "",
                "steps": steps or [title],
                "type": translate_lu4db_text_uk(str(rq.get("category") or "Квест")),
                "lu4dbMatchedByName": True,
                "lu4dbSynced": True,
            }
            quests_list.append(nq)
            if synth_id > 0:
                q_by_id[synth_id] = nq
            q_by_name[title.lower()] = nq
            quests_added += 1

    # 6. Locations & Hunt Spots (`huntSpots` + `locs`)
    loc_payload = payloads.get("locations") or {}
    raw_locs = loc_payload.get("locations") or {}
    raw_spots = loc_payload.get("spots") or []
    spots_by_loc: Dict[str, List[Dict[str, Any]]] = {}
    hunt_spots_out: List[Dict[str, Any]] = []

    def _add_spot_entry(spot_key: str, sval: Dict[str, Any]) -> None:
        loc_orig = str(sval.get("location") or sval.get("locationId") or "").strip()
        lbl_orig = str(sval.get("label") or "").strip()
        loc_uk = translate_lu4db_text_uk(loc_orig or spot_key.split(":")[0])
        lbl_uk = translate_lu4db_text_uk(lbl_orig)
        disp_uk = f"{loc_uk}: {lbl_uk}" if (lbl_uk and lbl_uk.lower() != loc_uk.lower()) else loc_uk
        party_list = [str(p).strip().lower() for p in (sval.get("party") or []) if str(p).strip()]
        rec = {
            "key": str(spot_key),
            "displayUk": disp_uk,
            "location": loc_orig,
            "locationUk": loc_uk,
            "labelUk": lbl_uk,
            "minLvl": int(sval.get("minLevel") or sval.get("levelMin") or 1),
            "maxLvl": int(sval.get("maxLevel") or sval.get("levelMax") or 85),
            "party": party_list,
        }
        hunt_spots_out.append(rec)
        if loc_orig:
            spots_by_loc.setdefault(loc_orig, []).append(rec)

    if isinstance(raw_spots, dict):
        for skey, sval in raw_spots.items():
            if isinstance(sval, dict):
                _add_spot_entry(str(skey), sval)
    elif isinstance(raw_spots, list):
        for item_sp in raw_spots:
            if isinstance(item_sp, (list, tuple)) and len(item_sp) >= 2 and isinstance(item_sp[1], dict):
                _add_spot_entry(str(item_sp[0]), item_sp[1])
            elif isinstance(item_sp, dict):
                skey = str(item_sp.get("key") or item_sp.get("name") or item_sp.get("location") or "")
                _add_spot_entry(skey, item_sp)

    if hunt_spots_out:
        db["huntSpots"] = hunt_spots_out

    locs_out: List[Dict[str, Any]] = []
    if isinstance(raw_locs, dict):
        for loc_key, lval in raw_locs.items():
            if not isinstance(lval, dict):
                continue
            loc_uk = translate_lu4db_text_uk(str(lval.get("name") or lval.get("title") or loc_key))
            locs_out.append({
                "id": str(loc_key),
                "name": loc_uk,
                "minLvl": int(lval.get("levelMin") or lval.get("minLevel") or lval.get("levelFrom") or 1),
                "maxLvl": int(lval.get("levelMax") or lval.get("maxLevel") or lval.get("levelTo") or 85),
                "party": lval.get("party") or lval.get("partyType") or [],
                "region": str(lval.get("region") or lval.get("town") or ""),
                "spots": spots_by_loc.get(str(loc_key), []),
                "lu4dbSynced": True,
            })
    elif isinstance(raw_locs, list):
        for lval in raw_locs:
            if isinstance(lval, dict):
                lk = str(lval.get("id") or lval.get("name") or "")
                locs_out.append({
                    "id": lk,
                    "name": translate_lu4db_text_uk(str(lval.get("name") or lval.get("title") or lk)),
                    "minLvl": int(lval.get("levelMin") or lval.get("minLevel") or 1),
                    "maxLvl": int(lval.get("levelMax") or lval.get("maxLevel") or 85),
                    "party": lval.get("party") or [],
                    "region": str(lval.get("region") or ""),
                    "spots": spots_by_loc.get(lk, []),
                    "lu4dbSynced": True,
                })
    if locs_out:
        db["locs"] = locs_out

    repair_stats = repair_quests_in_db(db)

    # 7. Meta (Alchemy & Leveling summaries + sync timestamp)
    alc = payloads.get("alchemy") or {}
    lvl_guide = payloads.get("leveling") or {}
    stats = {
        "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pricesUpdatedAt": str(prices_data.get("updatedAt") or ""),
        "pricesCount": prices_updated,
        "recipesCount": recipes_updated,
        "wikiCount": wiki_updated,
        "mobsAdded": mobs_added,
        "mobsUpdated": mobs_updated,
        "questsAdded": quests_added,
        "locsCount": len(locs_out),
        "spotsCount": len(hunt_spots_out),
        "spawnsCount": len(((payloads.get("spawns") or {}).get("spawns") or {})),
        "soulCrystalsCount": len(soul_crystals),
    }
    db["lu4dbMeta"] = {
        **stats,
        "alchemyMilestones": alc.get("milestones") or [],
        "alchemyIntro": alc.get("intro") or "",
        "levelingSections": [
            {"title": sec.get("title"), "range": sec.get("range")}
            for sec in (lvl_guide.get("sections") or [])[:20]
            if isinstance(sec, dict)
        ],
    }
    return stats


def sync_lu4db_to_live_db(timeout: int = 20) -> Dict[str, Any]:
    """Fetch public lu4db.ru datasets, world map, spawns & SA crystals, merge into lu4_db.json, and persist."""
    import server
    payloads = fetch_lu4db_payloads(timeout=timeout)
    map_ok = download_detail_map(timeout=max(20, timeout))
    if isinstance(payloads.get("spawns"), dict) and payloads["spawns"].get("spawns"):
        compact_spawns = build_compact_spawns_payload(payloads["spawns"])
        tmp_sp = f"{SPAWNS_PATH}.{os.getpid()}.tmp"
        with open(tmp_sp, "w", encoding="utf-8") as fh:
            json.dump(compact_spawns, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_sp, SPAWNS_PATH)
    db = server.read_db()
    stats = merge_lu4db_into_db(db, payloads)
    stats["mapDownloaded"] = map_ok
    server.write_db(db)
    return stats


if __name__ == "__main__":
    res = sync_lu4db_to_live_db()
    print("LU4DB sync complete:", json.dumps(res, ensure_ascii=False))
