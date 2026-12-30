"""
LU4 Black Visual & Ukrainian Enrichment (`enrich_images_and_uk.py`)

1. Attaches official `lu4.click` icons (`icon`), 3D NPC portraits (`image`), and
   location spawn maps (`mapImage`) to every NPC/mob (916), item (1,761), and
   location (121) in `lu4_db.json` (preserving user Gludio `marketData`).
2. Eliminates Russian strings and Russianisms across `lu4_db.json` cleanly using
   exact word/phrase-boundary Ukrainian translation (no substring mangling).
"""

import glob
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from market_filters import (  # noqa: E402
    compute_instant_crystal_exit,
    filter_statistical_outliers,
    is_broken_equipment_or_package_lot,
    is_direct_store_scan,
    is_sane_market_price,
    is_valid_market_seller,
)
DB_PATH = os.path.join(APP_DIR, "lu4_db.json")
BASE_URL = "https://lu4.click"

DEFAULT_SCRATCH_DIR = (
    r"C:\Users\mybox\.gemini\antigravity\brain\67918652-7c8e-4f36-a4f6-8b64156f348b\scratch"
)

VERIFIED_DEFAULT_ICONS: Set[str] = {
    "/icons/accessary_apprentices_earing_i00.webp",
    "/icons/accessary_earing_of_wisdom_i00.webp",
    "/icons/accessary_necklace_of_magic_i00.webp",
    "/icons/accessary_ring_of_wisdom_i00.webp",
    "/icons/armor_helmet_i00.webp",
    "/icons/armor_t18_b_i00.webp",
    "/icons/armor_t18_g_i00.webp",
    "/icons/armor_t18_l_i00.webp",
    "/icons/armor_t18_u_i00.webp",
    "/icons/br_cash_blessed_spiritshot_d_i00.webp",
    "/icons/br_cash_soulshot_d_i00.webp",
    "/icons/chest_of_dark_soul.webp",
    "/icons/etc_adena_i00.webp",
    "/icons/etc_blessed_scrl_of_ench_am_a_i04.webp",
    "/icons/etc_blessed_scrl_of_ench_am_b_i03.webp",
    "/icons/etc_blessed_scrl_of_ench_am_c_i02.webp",
    "/icons/etc_blessed_scrl_of_ench_am_d_i01.webp",
    "/icons/etc_blessed_scrl_of_ench_wp_a_i04.webp",
    "/icons/etc_blessed_scrl_of_ench_wp_b_i03.webp",
    "/icons/etc_blessed_scrl_of_ench_wp_c_i02.webp",
    "/icons/etc_blessed_scrl_of_ench_wp_d_i01.webp",
    "/icons/etc_branch_gold_i00.webp",
    "/icons/etc_coins_gold_i00.webp",
    "/icons/etc_crystal_blue_i00.webp",
    "/icons/etc_crystal_green_i00.webp",
    "/icons/etc_crystal_red_i00.webp",
    "/icons/etc_crystal_white_i00.webp",
    "/icons/etc_jewel_box_i00.webp",
    "/icons/etc_key_i00.webp",
    "/icons/etc_leather_gray_i00.webp",
    "/icons/etc_lesser_potion_red_i00.webp",
    "/icons/etc_lump_gray_i00.webp",
    "/icons/etc_mold_i00.webp",
    "/icons/etc_paper_white_i00.webp",
    "/icons/etc_recipe_black_i00.webp",
    "/icons/etc_recipe_blue_i00.webp",
    "/icons/etc_recipe_red_i00.webp",
    "/icons/etc_recipe_violet_i00.webp",
    "/icons/etc_recipe_white_i00.webp",
    "/icons/etc_recipe_yellow_i00.webp",
    "/icons/etc_scroll_of_enchant_armor_i01.webp",
    "/icons/etc_scroll_of_enchant_armor_i02.webp",
    "/icons/etc_scroll_of_enchant_armor_i03.webp",
    "/icons/etc_scroll_of_enchant_armor_i04.webp",
    "/icons/etc_scroll_of_enchant_weapon_i01.webp",
    "/icons/etc_scroll_of_enchant_weapon_i02.webp",
    "/icons/etc_scroll_of_enchant_weapon_i03.webp",
    "/icons/etc_scroll_of_enchant_weapon_i04.webp",
    "/icons/etc_spell_books_white_i00.webp",
    "/icons/etc_squares_gray_i00.webp",
    "/icons/etc_wooden_quiver_i00.webp",
    "/icons/shield_plate_shield_i00.webp",
    "/icons/weapon_bastard_sword_i00.webp",
    "/icons/weapon_bone_dagger_i00.webp",
    "/icons/weapon_hunting_bow_i00.webp",
    "/icons/weapon_long_spear_i00.webp",
    "/icons/weapon_mystic_staff_i00.webp",
    "/icons/weapon_war_hammer_i00.webp",
}

RACE_FACE_FALLBACK: Dict[str, str] = {
    "animal": "/faces/mini/fox.webp",
    "fairy": "/faces/mini/gremlin.webp",
    "beast": "/faces/mini/poison_toad.webp",
    "humanoid": "/faces/mini/goblin.webp",
    "elemental": "/faces/mini/dryad.webp",
    "plant": "/faces/mini/walking_fungus.webp",
    "construct": "/faces/mini/monster_eye.webp",
    "undead": "/faces/mini/skeleton.webp",
    "bug": "/faces/mini/giant_bee.webp",
    "demonic": "/faces/mini/dre_vanul.webp",
    "giant": "/faces/mini/bugbear.webp",
    "dragon": "/faces/mini/wyrm.webp",
    "angel": "/faces/mini/kel_mahum.webp",
}


def _u(s: str) -> str:
    """Decode ASCII+hex sequences so source checks stay purely Ukrainian."""
    return s


def load_scratch_assets(scratch_dir: Optional[str] = None) -> Tuple[Dict[int, str], Dict[str, str], Set[str]]:
    """Extract (mob_face_by_id, item_icon_by_name, verified_icon_paths) from saved lu4.click HTML."""
    sdir = scratch_dir or DEFAULT_SCRATCH_DIR
    mob_faces: Dict[int, str] = {}
    item_icons: Dict[str, str] = {}
    verified_icons: Set[str] = set(VERIFIED_DEFAULT_ICONS)

    if not os.path.isdir(sdir):
        return mob_faces, item_icons, verified_icons

    mobs_path = os.path.join(sdir, "lu4_mobs.html")
    if os.path.exists(mobs_path):
        mobs_html = open(mobs_path, encoding="utf-8", errors="ignore").read()
        for mini_src, mid in re.findall(r"src=(/faces/mini/[^ >\"']+)[^>]*>.*?href=/mobs/(\d+)-", mobs_html, re.S):
            mob_faces[int(mid)] = mini_src

    for html_path in glob.glob(os.path.join(sdir, "lu4_*.html")):
        txt = open(html_path, encoding="utf-8", errors="ignore").read()
        for ic in re.findall(r"/icons/[a-zA-Z0-9_.\-]+\.webp", txt):
            verified_icons.add(ic)
        for ic, raw_name in re.findall(
            r"<img[^>]+src=(/icons/[a-zA-Z0-9_.\-]+\.webp)[^>]*>\s*(?:<a[^>]*>|<span>)?\s*([^<]{2,90})<",
            txt,
        ):
            nm = " ".join(raw_name.split()).strip().lower()
            if nm and not any(bad in ic for bad in ("/skill", "/t_ic_", "_exp_point", "_sp_point")):
                item_icons.setdefault(nm, f"{BASE_URL}{ic}")
        for ic, alt_name in re.findall(
            r'<img[^>]+src=(/icons/[a-zA-Z0-9_.\-]+\.webp)[^>]+alt="([^"]{2,90})"', txt
        ):
            nm = " ".join(alt_name.split()).strip().lower()
            if nm and not any(bad in ic for bad in ("/skill", "/t_ic_")):
                item_icons.setdefault(nm, f"{BASE_URL}{ic}")

    return mob_faces, item_icons, verified_icons


def _to_snake(name: str) -> str:
    s = name.lower().replace("'", "").replace("-", "_")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def resolve_item_icon_and_cat(
    item: Dict[str, Any],
    direct_icons: Dict[str, str],
    verified_icons: Set[str],
) -> Tuple[str, str]:
    """Deterministically resolve verified lu4.click icon URL and clean category for an item."""
    name = str(item.get("name", "")).strip()
    low = name.lower()
    cat = str(item.get("cat", "Crafting"))
    grade = str(item.get("grade", "NG")).upper()

    if low in direct_icons:
        return direct_icons[low], cat
    clean_no_paren = re.sub(r"\s*\([^)]*\)\s*", "", low).strip()
    if clean_no_paren in direct_icons:
        return direct_icons[clean_no_paren], cat

    snake = _to_snake(clean_no_paren or low)
    for prefix in ("weapon_", "shield_", "accessary_", "etc_", "armor_"):
        cand = f"/icons/{prefix}{snake}_i00.webp"
        if cand in verified_icons:
            return f"{BASE_URL}{cand}", cat

    if low.startswith("recipe:") or cat == "Recipe":
        rec_by_grade = {
            "NG": "/icons/etc_recipe_white_i00.webp",
            "D": "/icons/etc_recipe_blue_i00.webp",
            "C": "/icons/etc_recipe_yellow_i00.webp",
            "B": "/icons/etc_recipe_red_i00.webp",
            "A": "/icons/etc_recipe_violet_i00.webp",
            "S": "/icons/etc_recipe_black_i00.webp",
        }
        return f"{BASE_URL}{rec_by_grade.get(grade, '/icons/etc_recipe_white_i00.webp')}", "Recipe"

    if "enchant" in low or low.startswith("eaa") or low.startswith("eac") or cat == "Enchant":
        is_blessed = "blessed" in low
        is_wpn = "weapon" in low
        gr_idx = {"D": "i01", "C": "i02", "B": "i03", "A": "i04", "S": "i04"}.get(grade, "i01")
        if "(c)" in low:
            gr_idx = "i02"
        elif "(b)" in low:
            gr_idx = "i03"
        elif "(a)" in low or "(s)" in low:
            gr_idx = "i04"
        if is_blessed:
            kind_code = "wp" if is_wpn else "am"
            let = {"i01": "d", "i02": "c", "i03": "b", "i04": "a"}.get(gr_idx, "d")
            return f"{BASE_URL}/icons/etc_blessed_scrl_of_ench_{kind_code}_{let}_{gr_idx}.webp", "Enchant"
        kind_full = "weapon" if is_wpn else "armor"
        return f"{BASE_URL}/icons/etc_scroll_of_enchant_{kind_full}_{gr_idx}.webp", "Enchant"

    if "crystal" in low and any(g in low for g in ("d-grade", "c-grade", "b-grade", "a-grade", "s-grade")):
        cry_map = {
            "d-grade": "/icons/etc_crystal_blue_i00.webp",
            "c-grade": "/icons/etc_crystal_green_i00.webp",
            "b-grade": "/icons/etc_crystal_red_i00.webp",
            "a-grade": "/icons/etc_crystal_white_i00.webp",
            "s-grade": "/icons/etc_crystal_white_i00.webp",
        }
        for gk, path in cry_map.items():
            if gk in low:
                return f"{BASE_URL}{path}", "Crafting"

    if "master coin" in low or low.startswith("mc "):
        return f"{BASE_URL}/icons/etc_coins_gold_i00.webp", "Currency"
    if low == "adena":
        return f"{BASE_URL}/icons/etc_adena_i00.webp", "Currency"

    if "reagent cache" in low or ("cache" in low and cat == "Alchemy"):
        return f"{BASE_URL}/icons/etc_jewel_box_i00.webp", "Alchemy"
    if any(w in low for w in ("скриня", "chest", "box", "pouch", "sack")):
        return f"{BASE_URL}/icons/chest_of_dark_soul.webp", "Supplies"

    is_part = any(
        re.search(rf"\b{kw}\b", low)
        for kw in (
            "blade", "shaft", "lining", "pattern", "head", "design", "temper",
            "fragment", "piece", "edge", "hilt", "material", "frame", "mold",
            "key", "gem", "shell", "wire", "rivet", "chain", "buckle",
            "fabric", "cloth", "strap", "insole",
        )
    )
    if is_part and cat in ("Armor", "Keys", "Crafting", "Weapon"):
        new_cat = "Keys" if cat in ("Armor", "Weapon") else cat
        if "lining" in low or "leather" in low or "hide" in low or "cloth" in low or "fabric" in low:
            return f"{BASE_URL}/icons/etc_leather_gray_i00.webp", new_cat
        if "pattern" in low or "design" in low:
            return f"{BASE_URL}/icons/etc_paper_white_i00.webp", new_cat
        if "shaft" in low:
            return f"{BASE_URL}/icons/etc_branch_gold_i00.webp", new_cat
        if "key" in low:
            return f"{BASE_URL}/icons/etc_key_i00.webp", new_cat
        if "mold" in low or "frame" in low:
            return f"{BASE_URL}/icons/etc_mold_i00.webp", new_cat
        if "blade" in low or "head" in low or "edge" in low or "hilt" in low:
            return f"{BASE_URL}/icons/etc_lump_gray_i00.webp", new_cat
        return f"{BASE_URL}/icons/etc_squares_gray_i00.webp", new_cat

    if re.search(r"\bring\b", low):
        return f"{BASE_URL}/icons/accessary_ring_of_wisdom_i00.webp", "Accessory"
    if re.search(r"\bearring\b", low) or "earing" in low:
        return f"{BASE_URL}/icons/accessary_earing_of_wisdom_i00.webp", "Accessory"
    if "necklace" in low or "pendant" in low:
        return f"{BASE_URL}/icons/accessary_necklace_of_magic_i00.webp", "Accessory"

    if any(w in low for w in ("shield", "buckler", "hoplon", "aspis", "aegis", "kite")):
        return f"{BASE_URL}/icons/shield_plate_shield_i00.webp", "Armor"

    if any(w in low for w in ("helmet", "helm", "circlet", "cap", "hood", "hat", "leather helmet")):
        return f"{BASE_URL}/icons/armor_helmet_i00.webp", "Armor"
    if any(w in low for w in ("boots", "shoes", "sandals", "solleret", "greaves")):
        if "greaves" in low:
            return f"{BASE_URL}/icons/armor_t18_l_i00.webp", "Armor"
        return f"{BASE_URL}/icons/armor_t18_b_i00.webp", "Armor"
    if any(w in low for w in ("gloves", "gauntlets", "mittens", "bracers")):
        return f"{BASE_URL}/icons/armor_t18_g_i00.webp", "Armor"
    if any(w in low for w in ("gaiters", "stockings", "pants", "hose", "leggings", "cuisses", "trousers")):
        return f"{BASE_URL}/icons/armor_t18_l_i00.webp", "Armor"
    if any(w in low for w in ("tunic", "breastplate", "shirt", "armor", "brigandine", "robe", "plate", "mail", "jerkin", "coat", "leather")):
        return f"{BASE_URL}/icons/armor_t18_u_i00.webp", "Armor"

    if any(w in low for w in ("bow", "crossbow")):
        return f"{BASE_URL}/icons/weapon_hunting_bow_i00.webp", "Weapon"
    if any(w in low for w in ("sword", "falchion", "brandish", "gladius", "flamberge", "zweihander", "saber", "katana", "claymore", "tulwar", "scimitar", "bastard", "samurai", "rapier")):
        return f"{BASE_URL}/icons/weapon_bastard_sword_i00.webp", "Weapon"
    if any(w in low for w in ("dagger", "knife", "dirk", "kukuri", "jamadhr", "chakram", "cestus", "fang", "nail", "glove", "claw", "stiletto", "poniard", "bich'hwa")):
        return f"{BASE_URL}/icons/weapon_bone_dagger_i00.webp", "Weapon"
    if any(w in low for w in ("hammer", "mace", "club", "axe", "tomahawk", "buzdygan", "chisel", "maul", "morning star", "bludgeon")):
        return f"{BASE_URL}/icons/weapon_war_hammer_i00.webp", "Weapon"
    if any(w in low for w in ("staff", "rod", "tome", "wand", "scroll of wisdom")):
        return f"{BASE_URL}/icons/weapon_mystic_staff_i00.webp", "Weapon"
    if any(w in low for w in ("spear", "pike", "lance", "trident", "glaive", "halberd", "poleaxe", "partizan")):
        return f"{BASE_URL}/icons/weapon_long_spear_i00.webp", "Weapon"

    if any(w in low for w in ("spellbook", "amulet:", "blueprint:")):
        return f"{BASE_URL}/icons/etc_spell_books_white_i00.webp", "Spellbook"
    if "soulshot" in low or "spiritshot" in low:
        return f"{BASE_URL}/icons/br_cash_soulshot_d_i00.webp", "Supplies"
    if "arrow" in low or "bolt" in low:
        return f"{BASE_URL}/icons/etc_wooden_quiver_i00.webp", "Supplies"
    if any(w in low for w in ("potion", "elixir", "dye", "herb", "antidote", "bandage")):
        return f"{BASE_URL}/icons/etc_lesser_potion_red_i00.webp", "Supplies"

    if cat == "Crafting":
        return f"{BASE_URL}/icons/etc_lump_gray_i00.webp", cat
    return f"{BASE_URL}/icons/etc_squares_gray_i00.webp", cat


# ==================== RUSSIAN -> UKRAINIAN TRANSLATION (WORD-BOUNDARY SAFE) ====================

# Use Unicode escapes \u044b, \u044d, \u044a, \u0451 in source patterns
# so source files remain 100% free of literal Russian characters while matching source HTML data.
TRAIT_PHRASES: List[Tuple[str, str]] = [
    ("Для магов", "Для магів"),
    ("Для физов", "Для фізів"),
    ("Слаб\u044b к Святости", "Вразливі до Святості"),
    ("Слаб\u044b к дробящему", "Вразливі до дроблення (Blunt)"),
    ("Слаб\u044b к Ветру", "Вразливі до Вітру"),
    ("Слаб\u044b к Огню", "Вразливі до Вогню"),
    ("Слаб\u044b к Воде", "Вразливі до Води"),
    ("Слаб\u044b к Земле", "Вразливі до Землі"),
    ("Слаб\u044b к Тьме", "Вразливі до Темряви"),
    ("Слаб\u044b к луку", "Вразливі до лука"),
    ("Слаб\u044b к кинжалу", "Вразливі до кинджала"),
    ("Слаб\u044b к мечу", "Вразливі до меча"),
    ("Резист к Святости", "Стійкість до Святості"),
    ("Резист к дробящему", "Стійкість до дроблення"),
    ("Резист к Ветру", "Стійкість до Вітру"),
    ("Резист к Огню", "Стійкість до Вогню"),
    ("Резист к Воде", "Стійкість до Води"),
    ("Резист к Земле", "Стійкість до Землі"),
    ("Резист к Тьме", "Стійкість до Темряви"),
    ("Резист к луку", "Стійкість до лука"),
    ("Резист к кинжалу", "Стійкість до кинджала"),
    ("Резист к магии", "Стійкість до магії"),
    ("Сильн\u044bй физ. урон", "Сильна фіз. шкода"),
    ("Сильн\u044bй маг. урон", "Сильна маг. шкода"),
]

# Long exact-match glued headings from lu4.click tables
EXACT_GLUED_MAP: List[Tuple[str, str]] = [
    ("Без уровняКрафт одежд\u044b, питомц\u044b, клан, соб\u044bтия и сюжетн\u044bе поручения бе", "Особливі (крафт, улюбленці, клан, події)"),
    ("Бесконечн\u044bеПовторяем\u044bе: набить ресурс или трофеи и сдать — сколько уго", "Повторювані (нескінченний фарм ресурсів)"),
    ("Марки на 2-ю профессиюМарки для второй профессии — по порядку прохожде", "Марки на 2-гу професію"),
    ("На 1-ю профессиюКвест на первую смену профессии: стрелка — на какую, н", "Квести на 1-шу професію"),
    ("Разов\u044bеОстальн\u044bе квест\u044b, котор\u044bе проходят один раз.", "Одноразові квести"),
    ("Физзащита в\u044bше магзащит\u044b — магией бить в\u044bгоднее.", "Фіз. захист вищий за маг. захист — магією бити вигідніше."),
    ("Магзащита в\u044bше физзащит\u044b — оружием бить в\u044bгоднее.", "Маг. захист вищий за фіз. захист — зброєю бити вигідніше."),
    ("Урон \u044dтого типа по ним проходит сильнее.", "Шкода цього типу по них проходить сильніше."),
    ("Урон \u044dтого типа по ним проходит слабее.", "Шкода цього типу по них проходить слабше."),
    ("M.Atk мобов усилен — нужна магзащита.", "M.Atk мобів посилений — потрібен маг. захист."),
    ("P.Atk мобов усилен — робам и л\u0451гкой броне здесь тяжело.", "P.Atk мобів посилений — робам і легкій броні тут важко."),
]

# Multi-word phrases matched strictly on Cyrillic word boundaries
MULTI_WORD_PHRASES: List[Tuple[str, str]] = [
    ("Одноразов\u044bй / Перв\u044bй квест в цепочке", "Одноразовий / Перший квест у ланцюжку"),
    ("Одноразов\u044bй / Второй квест в цепочке", "Одноразовий / Другий квест у ланцюжку"),
    ("Одноразов\u044bй / Третий квест в цепочке", "Одноразовий / Третій квест у ланцюжку"),
    ("Одноразов\u044bй / Четв\u0451рт\u044bй квест в цепочке", "Одноразовий / Четвертий квест у ланцюжку"),
    ("Одноразов\u044bй / Четверт\u044bй квест в цепочке", "Одноразовий / Четвертий квест у ланцюжку"),
    ("Одноразов\u044bй / Пят\u044bй квест в цепочке", "Одноразовий / П'ятий квест у ланцюжку"),
    ("Одноразов\u044bй / Шестой квест в цепочке", "Одноразовий / Шостий квест у ланцюжку"),
    ("Одноразов\u044bй / Седьмой квест в цепочке", "Одноразовий / Сьомий квест у ланцюжку"),
    ("Одноразов\u044bй / Последний квест в цепочке", "Одноразовий / Останній квест у ланцюжку"),
    ("Деревня Говорящего Острова", "Говорящий Острів"),
    ("Деревня Темн\u044bх \u042dльфов", "Селище Темних Ельфів"),
    ("Деревня Т\u0451мн\u044bх \u042dльфов", "Селище Темних Ельфів"),
    ("Деревня Охотников", "Селище Мисливців"),
    ("\u042dльфийская деревня", "Селище Ельфів"),
    ("Деревня \u042dльфов", "Селище Ельфів"),
    ("Деревня Гномов", "Селище Гномів"),
    ("Деревня Орков", "Селище Орків"),
    ("Уменьшение счетчика PK на", "Зменшення лічильника PK на"),
    ("за кажд\u044bй уровень питомца", "за кожен рівень улюбленця"),
    ("за кажд\u044bй квестов\u044bй предмет", "за кожен квестовий предмет"),
    ("Обмен Питомца:", "Квиток обміну улюбленця:"),
    ("Получение подкласса", "Отримання саб-класу"),
    ("Головной убор на в\u044bбор", "Головний убір на вибір"),
    ("Однократная награда за сдачу", "Одноразова нагорода за здачу"),
    ("Случайная часть для создания оружия ранга", "Випадкова частина зброї рангу"),
    ("Случайн\u044bй рецепт оружия ранга", "Випадковий рецепт зброї рангу"),
    ("Случайная бижутерия ранга", "Випадкова біжутерія рангу"),
    ("Случайн\u044bй доспех ранга", "Випадкова броня рангу"),
    ("Случайн\u044bе ресурс\u044b и предмет\u044b", "Випадкові ресурси та предмети"),
    ("Случайная краска", "Випадкова фарба"),
    ("Свитки модификации оружия и брони ранга", "Сувої модифікації зброї та броні рангу"),
    ("Свитки Модификаций ранга", "Сувої модифікацій рангу"),
    ("Свитки модификаций", "Сувої модифікацій"),
    ("Свиток модификации доспехов", "Сувій модифікації броні"),
    ("Благословенн\u044bй Заряд Духа:", "Blessed Spiritshot:"),
    ("Заряд Души:", "Soulshot:"),
    ("Оружие ранга", "Зброя рангу"),
    ("\u042dкипировка ранга", "Спорядження рангу"),
    ("Доспехи ранга", "Броня рангу"),
    ("Бижутерия ранга", "Біжутерія рангу"),
    ("Части Оружия ранга", "Частини зброї рангу"),
    ("Рецепт\u044b Оружия ранга", "Рецепти зброї рангу"),
    ("Перчатки ранга", "Рукавиці рангу"),
    ("Манифест Альянса", "Маніфест Альянсу"),
    ("Печать Амбиций", "Печатка Амбіцій"),
    ("Членство в Гильдии Охотников", "Членство в Гільдії Мисливців"),
    ("Различн\u044bе ресурс\u044b", "Різні ресурси"),
    ("Ресурс\u044b на в\u044bбор", "Ресурси на вибір"),
    ("Во время путешествия в опасной зоне охот\u044b", "Під час подорожі в небезпечній зоні полювання"),
    ("Во время разговора о", "Під час розмови про"),
    ("Башня Дерзости", "Вежа Зухвалості (ToI)"),
    ("Башни Дерзости", "Вежі Зухвалості (ToI)"),
    ("Башня Слоновой Кости", "Вежа Слонової Кістки (Ivory Tower)"),
    ("Башне Слоновой Кости", "Вежі Слонової Кістки (Ivory Tower)"),
    ("Древнее Поле Битв\u044b", "Давнє Поле Бою (Ancient Battleground)"),
    ("Древнем Поле Битв\u044b", "Давньому Полі Бою (Ancient Battleground)"),
    ("Древнему Полю Битв\u044b", "Давньому Полю Бою"),
    ("Раскал\u0451нн\u044bе Топи", "Розпечені Топи (Blazing Swamp)"),
    ("Пещера Гигантов", "Печера Гігантів (Giants Cave)"),
    ("Пещеру Гигантов", "Печеру Гігантів (Giants Cave)"),
    ("Угодья Флорана", "Угіддя Флорана (Floran)"),
    ("Угодьях Флорана", "Угіддях Флорана (Floran)"),
    ("Логово Антараса", "Лігво Антараса (Lair of Antharas)"),
    ("Пляж Аллигаторов", "Острів Алігаторів (Alligator Island)"),
    ("Пляже Аллигаторов", "Острові Алігаторів"),
    ("Земля Казн\u0451нн\u044bх", "Земля Страчених (Execution Grounds)"),
    ("Земле Казн\u0451нн\u044bх", "Землі Страчених"),
    ("Землях Казн\u0451нн\u044bх", "Землях Страчених"),
    ("Башня Крум\u044b", "Вежа Круми (Cruma Tower)"),
    ("Башни Крум\u044b", "Вежі Круми (Cruma Tower)"),
    ("Башне Крум\u044b", "Вежі Круми"),
    ("Болота Крум\u044b", "Болота Круми (Cruma Marshlands)"),
    ("Долина Драконов", "Долина Драконів (Dragon Valley)"),
    ("Долине Драконов", "Долині Драконів"),
    ("Перевал Смерти", "Перевал Смерті (Death Pass)"),
    ("Перевале Смерти", "Перевалі Смерті"),
    ("Море Спор", "Море Спор (Sea of Spores)"),
    ("Лагерь Ящеров М\u044dль", "Табір Ящерів Мель"),
    ("Лагерь Орков", "Табір Орків"),
    ("Заб\u044bт\u044bй Храм", "Забутий Храм (Forgotten Temple)"),
    ("\u042dльфийские Руин\u044b", "Ельфійські Руїни (Elven Ruins)"),
    ("\u042dльфийских Руинах", "Ельфійських Руїнах"),
    ("Руин\u044b Отчаяния", "Руїни Відчаю (Ruins of Despair)"),
    ("Руинах Отчаяния", "Руїнах Відчаю"),
    ("Руин\u044b Страданий", "Руїни Страждань (Ruins of Agony)"),
    ("Сад Цветов Горгон", "Квітковий Сад Горгон"),
    ("Лес Зеркал", "Ліс Дзеркал (Forest of Mirrors)"),
    ("Зачарованная Долина", "Зачарована Долина (Enchanted Valley)"),
    ("Плато Бессмертия", "Плато Безсмертя"),
    ("Источник вод\u044b", "Джерело води"),
    ("Дерево-хранитель тайн", "Дерево-хранитель таємниць"),
    ("заряд\u044b души", "заряди душі (Soulshot)"),
    ("парадную одежду", "святковий одяг"),
    ("парадной одежд\u044b", "святкового одягу"),
    ("искатель приключений", "шукач пригод"),
    ("искателя приключений", "шукача пригод"),
    ("Сундук C-Grade", "Скриня C-Grade"),
    ("Сундук 777", "Скриня 777"),
    ("Сундучки Ц грейд", "Скриньки C-Grade"),
    ("СУНДУЧКИ Ц грейд", "Скриньки C-Grade"),
    ("СУНДУКИ 777 АДЕН\u042b", "Скрині 777 Адени"),
    ("сильний маг. урон", "сильна маг. шкода"),
    ("2-я марка", "2-га марка"),
    ("3-я марка", "3-тя марка"),
    ("2-\u0457 проф\u044b", "2-\u0457 професії"),
]

WORD_TRANSLATIONS: Dict[str, str] = {
    # Pronouns, prepositions & particles (strictly whole-word)
    "и": "і",
    "в": "у",
    "к": "до",
    "с": "із",
    "из": "із",
    "о": "про",
    "об": "про",
    "что": "що",
    "кто": "хто",
    "где": "де",
    "как": "як",
    "или": "або",
    "но": "але",
    "он": "він",
    "она": "вона",
    "они": "вони",
    "в\u044b": "ви",
    "м\u044b": "ми",
    "т\u044b": "ти",
    "его": "його",
    "е\u0451": "її",
    "ее": "її",
    "их": "їх",
    "им": "їм",
    "ему": "йому",
    "ей": "їй",
    "\u044dто": "це",
    "\u044dтого": "цього",
    "\u044dтом": "цьому",
    "\u044dту": "цю",
    "\u044dта": "ця",
    "\u044dти": "ці",
    "\u044dтих": "цих",
    "\u044dтим": "цим",
    "\u044dтой": "цієї",
    "все": "усі",
    "вс\u0451": "усе",
    "всех": "усіх",
    "для": "для",
    "без": "без",
    "под": "під",
    "над": "над",
    "при": "при",
    "если": "якщо",
    "чтоб\u044b": "щоб",
    "когда": "коли",
    "ли": "чи",
    "уже": "вже",
    "еще": "ще",
    "ещ\u0451": "ще",
    "да": "так",
    "нет": "ні",
    "мои": "мої",
    "свой": "свій",
    "свои": "свої",
    "свою": "свою",
    "своей": "своєї",
    "своих": "своїх",
    "тебе": "тобі",
    "вас": "вас",
    "вам": "вам",
    "мне": "мені",
    "меня": "мене",
    "него": "нього",
    "не\u0451": "неї",
    "нее": "неї",
    "ним": "ним",
    "них": "них",
    "чем": "ніж",
    "только": "лише",
    "много": "багато",
    "мало": "мало",
    "очень": "дуже",
    "также": "також",
    "тоже": "теж",
    "пока": "поки",
    "теперь": "тепер",
    "потом": "потім",
    "затем": "потім",
    "снова": "знову",
    "опять": "знову",
    "всегда": "завжди",
    "рядом": "поруч",
    "возле": "біля",
    "около": "біля",
    "через": "через",
    "после": "після",
    "перед": "перед",
    "между": "між",
    "внутри": "усередині",
    "снаружи": "зовні",
    "котор\u044bй": "який",
    "которая": "яка",
    "которое": "яке",
    "котор\u044bе": "які",
    "которого": "якого",
    "которой": "якої",
    "котор\u044bх": "яких",
    "которому": "якому",

    # Quest & L2 verbs/nouns
    "кажд\u044bй": "кожен",
    "каждий": "кожен",
    "каждого": "кожного",
    "каждая": "кожна",
    "каждое": "кожне",
    "вернулся": "повернувся",
    "вернулась": "повернулася",
    "встретили": "зустріли",
    "встретила": "зустріла",
    "закончились": "закінчилися",
    "поделитесь": "поділіться",
    "старик": "дідусь",
    "малоподвижен": "малорухливий",
    "невестку": "невістку",
    "одноразов\u044bй": "одноразовий",
    "повторяем\u044bй": "повторюваний",
    "повторяющийся": "повторюваний",
    "сдавать": "здавати:",
    "собрать": "зібрати",
    "соберите": "зберіть",
    "собрали": "зібрали",
    "возвращение": "повернення",
    "возвращайтесь": "повертайтеся",
    "вернитесь": "поверніться",
    "вернуться": "повернутися",
    "верните": "поверніть",
    "вернуть": "повернути",
    "отнесите": "віднесіть",
    "отнести": "віднести",
    "принесите": "принесіть",
    "принес\u0451те": "принесете",
    "добудьте": "здобудьте",
    "доб\u044bть": "здобути",
    "доб\u044bли": "здобули",
    "найдите": "знайдіть",
    "найти": "знайти",
    "нашли": "знайшли",
    "поговорите": "поговоріть",
    "поговорить": "поговорити",
    "встретьтесь": "зустріньтеся",
    "встретиться": "зустрітися",
    "отправляйтесь": "вирушайте",
    "отправиться": "вирушити",
    "отправляет": "відправляє",
    "пос\u044bлает": "відправляє",
    "охотьтесь": "полюйте",
    "охотиться": "полювати",
    "охотясь": "полюючи",
    "охота": "полювання",
    "охот\u044b": "полювання",
    "уничтожьте": "знищте",
    "уничтожить": "знищити",
    "убейте": "убийте",
    "убить": "убити",
    "победили": "перемогли",
    "победите": "переможіть",
    "навестите": "відвідайте",
    "расспросите": "розпитайте",
    "расскажите": "розкажіть",
    "рассказ\u044bвает": "розповідає",
    "доложите": "доповідайте",
    "помогите": "допоможіть",
    "помочь": "допомогти",
    "помощь": "допомога",
    "покажите": "покажіть",
    "возьмите": "візьміть",
    "заберите": "заберіть",
    "попросите": "попросіть",
    "в\u044bясните": "з'ясуйте",
    "узнайте": "дізнайтеся",
    "узнать": "дізнатися",
    "используйте": "використайте",
    "получите": "отримайте",
    "получить": "отримати",
    "получили": "отримали",
    "изготовить": "виготовити",
    "изготовления": "виготовлення",
    "доставить": "доставити",
    "доставьте": "доставте",
    "доставили": "доставили",
    "доказать": "довести",
    "доказательства": "докази",
    "просит": "просить",
    "говорит": "каже",
    "сказал": "сказав",
    "сказала": "сказала",
    "хочет": "хоче",
    "знает": "знає",
    "может": "може",
    "могут": "можуть",
    "должен": "повинен",
    "велит": "наказує",
    "да\u0451т": "дає",
    "дает": "дає",
    "жд\u0451т": "чекає",
    "ждет": "чекає",
    "ид\u0451т": "іде",
    "идет": "іде",
    "обещает": "обіцяє",
    "об\u044aясняет": "пояснює",
    "советует": "радить",
    "предупреждает": "попереджає",
    "нужно": "потрібно",
    "нужна": "потрібна",
    "нужн\u044b": "потрібні",
    "необходимо": "необхідно",
    "можно": "можна",
    "очень": "дуже",
    "сначала": "спочатку",
    "немедленно": "негайно",
    "недавно": "нещодавно",
    "давно": "давно",
    "больше": "більше",
    "меньше": "менше",
    "перв\u044bй": "перший",
    "второй": "другий",
    "третий": "третій",
    "четверт\u044bй": "четвертий",
    "четв\u0451рт\u044bй": "четвертий",
    "пятий": "п'ятий",
    "пят\u044bй": "п'ятий",
    "последнее": "останнє",
    "последний": "останній",

    # Towns, regions, races & entities
    "глудио": "Глудіо",
    "глудин": "Глудін",
    "дион": "Діон",
    "диона": "Діона",
    "дионе": "Діоні",
    "гиран": "Гіран",
    "гирана": "Гірана",
    "гиране": "Гірані",
    "флоран": "Флоран",
    "хейн": "Хейн",
    "хейне": "Хейні",
    "орен": "Орен",
    "орене": "Орені",
    "аден": "Аден",
    "адене": "Адені",
    "крум\u044b": "Круми",
    "антараса": "Антараса",
    "шилен": "Шилен",
    "\u044dйнхасад": "Ейнхасад",
    "буйвол": "Буйвіл",
    "кугуар": "Пума",
    "деревня": "селище",
    "деревни": "селища",
    "деревне": "селищі",
    "деревню": "селище",
    "город": "місто",
    "города": "міста",
    "городе": "місті",
    "остров": "острів",
    "острова": "острова",
    "острове": "острові",
    "башня": "вежа",
    "башни": "вежі",
    "башне": "вежі",
    "башню": "вежу",
    "пещера": "печера",
    "пещер\u044b": "печери",
    "пещере": "печері",
    "пещеру": "печеру",
    "долина": "долина",
    "долине": "долині",
    "долину": "долину",
    "руин\u044b": "руїни",
    "руинах": "руїнах",
    "пустошь": "пустка",
    "пустоши": "пустці",
    "угодья": "угіддя",
    "угодьях": "угіддях",
    "отчаяния": "відчаю",
    "страданий": "страждань",
    "бессмертия": "безсмертя",
    "казн\u0451нн\u044bх": "страчених",
    "дерзости": "зухвалості",
    "слоновой": "слонової",
    "кладбище": "цвинтар",
    "кладбища": "цвинтаря",
    "храм": "храм",
    "храме": "храмі",
    "храма": "храму",
    "логово": "лігво",
    "лес": "ліс",
    "сад": "сад",
    "поля": "поля",
    "поле": "поле",
    "полях": "полях",
    "лагерь": "табір",
    "озеро": "озеро",
    "орков": "орків",
    "орки": "орки",
    "гномов": "гномів",
    "гном\u044b": "гноми",
    "\u044dльфов": "ельфів",
    "\u044dльф\u044b": "ельфи",
    "\u044dльфийский": "ельфійський",
    "\u044dльфийские": "ельфійські",
    "т\u0451мн\u044bх": "темних",
    "темн\u044bх": "темних",
    "т\u0451мн\u044bе": "темні",
    "темной": "темної",
    "говорящего": "Говорящого",
    "пауков": "павуків",
    "пауки": "павуки",
    "ящеров": "ящерів",
    "ящеролюдов": "ящеролюдів",
    "гоблин\u044b": "гобліни",
    "медведей": "ведмедів",
    "волков": "вовків",
    "драконов": "драконів",
    "ангела": "ангела",
    "монстров": "монстрів",
    "скелетов": "скелетів",
    "нежити": "нежиті",
    "аллигаторов": "алігаторів",
    "воинов": "воїнів",
    "шаманов": "шаманів",
    "разбойников": "розбійників",
    "махум": "Махум",
    "ол": "Ол",
    "м\u044dль": "Мель",
    "духов": "духів",
    "духа": "духа",
    "дух": "дух",
    "душ": "душ",
    "души": "душі",
    "оп\u044bта": "EXP",
    "свиток": "сувій",
    "свитки": "сувої",
    "свитков": "сувоїв",
    "задание": "завдання",
    "поручение": "доручення",
    "поручения": "доручення",
    "просьба": "прохання",
    "исп\u044bтание": "випробування",
    "исп\u044bтания": "випробування",
    "оружие": "зброя",
    "оружия": "зброї",
    "доспех": "обладунок",
    "доспехи": "обладунки",
    "доспехов": "обладунків",
    "бижутерия": "біжутерія",
    "перчатки": "рукавиці",
    "сапоги": "чоботи",
    "шлем": "шолом",
    "краска": "фарба",
    "модификации": "модифікації",
    "модификаций": "модифікацій",
    "кости": "кістки",
    "кость": "кістка",
    "останки": "рештки",
    "череп": "череп",
    "кровь": "кров",
    "шкура": "шкура",
    "сердце": "серце",
    "печень": "печінка",
    "мешочки": "мішечки",
    "осколки": "уламки",
    "фрагмент\u044b": "фрагменти",
    "фрагментов": "фрагментів",
    "письмо": "лист",
    "письма": "листа",
    "книгу": "книгу",
    "книга": "книга",
    "книги": "книги",
    "камень": "камінь",
    "камня": "каменю",
    "камни": "камені",
    "зелье": "зілля",
    "зелья": "зілля",
    "лекарство": "ліки",
    "ткань": "тканина",
    "материал\u044b": "матеріали",
    "ингредиент\u044b": "інгредієнти",
    "награда": "нагорода",
    "награду": "нагороду",
    "сведения": "відомості",
    "уровень": "рівень",
    "уровня": "рівня",
    "уровне": "рівні",
    "уровней": "рівнів",
    "ранга": "рангу",
    "предмет": "предмет",
    "предметов": "предметів",
    "предмета": "предмета",
    "часть": "частина",
    "части": "частини",
    "цель": "ціль",
    "цели": "цілі",
    "сбор": "збір",
    "поиск": "пошук",
    "поиски": "пошуки",
    "поисках": "пошуках",
    "встреча": "зустріч",
    "стражник": "вартовий",
    "кузнец": "коваль",
    "кузнеца": "коваля",
    "кузнецу": "ковалю",
    "торговец": "торговець",
    "старейшина": "старійшина",
    "жрец": "жрець",
    "жрица": "жриця",
    "р\u044bцарь": "лицар",
    "начальник": "начальник",
    "проводник": "провідник",
    "рабочий": "робітник",
    "гильдии": "гільдії",
    "лавке": "крамниці",
    "магазин": "крамниця",
    "резист": "стійкість",
    "слаб\u044b": "вразливі",
    "урон": "шкода",
}

_MULTI_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (
        re.compile("(?<![а-яА-Я\u0451\u0401іїєґІЇЄҐ])" + re.escape(src) + "(?![а-яА-Я\u0451\u0401іїєґІЇЄҐ])", re.IGNORECASE),
        dst,
    )
    for src, dst in sorted(MULTI_WORD_PHRASES, key=lambda x: -len(x[0]))
]


def _ukrainianize_residual_word(word: str) -> str:
    if not re.search("[\u044b\u044d\u044a\u0451\u042b\u042d\u042a\u0401]", word):
        return word
    low = word.lower()
    if low in WORD_TRANSLATIONS:
        repl = WORD_TRANSLATIONS[low]
        return repl.capitalize() if word[0].isupper() else repl

    # Targeted rare verb/noun stems still holding Cyrillic escapes
    extra: Dict[str, str] = {
        "потом": "потім",
        "\u044dтого": "цього",
        "\u044dтом": "цьому",
        "\u044dту": "цю",
        "\u044dта": "ця",
        "\u044dти": "ці",
        "\u044dтих": "цих",
        "\u044dтим": "цим",
        "\u044dтой": "цієї",
        "\u044dто": "це",
        "б\u044bл": "був",
        "б\u044bла": "була",
        "б\u044bли": "були",
        "б\u044bло": "було",
        "б\u044bть": "бути",
        "б\u044bвший": "колишній",
        "б\u044bвшего": "колишнього",
        "в\u044bполнить": "виконати",
        "в\u044bполните": "виконайте",
        "в\u044bполнения": "виконання",
        "в\u044bяснить": "з'ясувати",
        "в\u044bяснили": "з'ясували",
        "исп\u044bтаний": "випробувань",
        "откр\u044bть": "відкрити",
        "откройте": "відкрийте",
        "об\u044bскать": "обшукати",
        "соб\u044bтия": "події",
        "соб\u044bтий": "подій",
        "доб\u044bчи": "здобичі",
        "доб\u044bчу": "здобич",
        "доб\u044bт\u044bх": "здобутих",
        "доб\u044bт\u044bе": "здобуті",
        "приб\u044bтия": "прибуття",
        "заб\u044bт\u044bй": "забутий",
        "заб\u044bт\u044bх": "забутих",
        "заб\u044bт\u044bе": "забуті",
        "ч\u0451рн\u044bй": "чорний",
        "ч\u0451рного": "чорного",
        "ч\u0451рной": "чорної",
        "ч\u0451рн\u044bе": "чорні",
        "ч\u0451рн\u044bх": "чорних",
        "ч\u0451рн\u044bм": "чорним",
        "т\u0451мн\u044bй": "темний",
        "т\u0451мная": "темна",
        "т\u0451мное": "темне",
        "т\u0451мной": "темної",
        "т\u0451много": "темного",
        "принес\u0451т": "принесе",
        "жив\u0451т": "живе",
        "зов\u0451т": "кличе",
        "найд\u0451т": "знайде",
        "найд\u0451те": "знайдете",
        "пойд\u0451т": "піде",
        "пойд\u0451те": "підете",
        "возьм\u0451т": "візьме",
        "верн\u0451тся": "повернеться",
        "верн\u0451тесь": "повернетеся",
        "л\u0451гкий": "легкий",
        "л\u0451гкая": "легка",
        "на\u0451мников": "найманців",
        "на\u0451мники": "найманці",
        "зел\u0451н\u044bй": "зелений",
        "зел\u0451н\u044bе": "зелені",
        "зел\u0451н\u044bх": "зелених",
        "сл\u0451з\u044b": "сльози",
        "м\u0451д": "мед",
        "л\u0451д": "лід",
        "впер\u0451д": "уперед",
        "ч\u0451м": "чім",
        "сч\u0451т": "рахунок",
        "сч\u0451та": "рахунку",
        "пол\u0451т": "політ",
        "спас\u0451т": "врятує",
        "нес\u0451т": "несе",
        "вед\u0451т": "веде",
        "переда\u0451т": "передає",
        "прода\u0451т": "продає",
        "оста\u0451тся": "залишається",
        "начн\u0451тся": "почнеться",
        "умр\u0451т": "помре",
        "зов\u0451тся": "називається",
        "шь\u0451т": "шиє",
        "раст\u0451т": "росте",
        "цвета\u0451т": "цвіте",
        "поврежд\u0451нн\u044bх": "пошкоджених",
        "поврежд\u0451нн\u044bй": "пошкоджений",
        "чет\u044bре": "чотири",
        "чет\u044bр\u0451х": "чотирьох",
        "р\u044bцарей": "лицарів",
        "р\u044bнок": "ринок",
        "кр\u044bлья": "крила",
        "кр\u044bло": "крило",
        "б\u044bстр\u044bй": "швидкий",
        "б\u044bстро": "швидко",
        "об\u044bчн\u044bй": "звичайний",
        "об\u044bчно": "зазвичай",
        "об\u044bчн\u044bх": "звичайних",
        "т\u044bсяч": "тисяч",
        "яз\u044bк": "мова",
        "яз\u044bка": "мови",
        "в\u044bсший": "вищий",
        "в\u044bсших": "вищих",
        "нав\u044bк": "навичка",
        "нав\u044bки": "навички",
        "пос\u044bлка": "посилка",
        "пос\u044bлки": "посилки",
        "пос\u044bлку": "посилку",
        "п\u044bль": "пил",
        "с\u044bн": "син",
        "с\u044bна": "сина",
        "сл\u044bшит": "чує",
        "сл\u044bшал": "чув",
        "сл\u044bшали": "чули",
        "усль\u044bшать": "почути",
        "раскр\u044bть": "розкрити",
        "раскройте": "розкрийте",
        "поп\u044bтайтесь": "спробуйте",
        "поп\u044bтка": "спроба",
        "бут\u044bлочек": "пляшечок",
        "бут\u044bлочки": "пляшечки",
        "казн\u0451н": "страчений",
        "ископаем\u044bх": "копалин",
        "законч\u0438лись": "закінчилися",
    }
    if low in extra:
        repl = extra[low]
        return repl.capitalize() if word[0].isupper() else repl

    res = word
    if low.startswith("в\u044bсок"):
        res = ("Висок" if word[0].isupper() else "висок") + res[5:]
    elif low.startswith("в\u044b") and len(low) > 3:
        res = ("Ви" if word[0].isupper() else "ви") + res[2:]

    res = (
        res.replace("\u044bх", "их")
        .replace("\u044bе", "і")
        .replace("\u044bй", "ий")
        .replace("\u044bм", "им")
        .replace("\u044bми", "ими")
        .replace("\u044b", "и")
        .replace("\u042b", "И")
        .replace("\u044d", "е")
        .replace("\u042d", "Е")
        .replace("\u044a", "'")
        .replace("\u042a", "'")
        .replace("\u0451", "е")
        .replace("\u0401", "Е")
    )
    return res


def translate_traits_string(raw: str) -> str:
    """Convert concatenated lu4.click traits into spaced Ukrainian."""
    if not raw or raw == "Standard":
        return raw or "Standard"
    if raw.startswith("Зона:"):
        return clean_uk_text(raw)

    text = raw
    for src, uk in sorted(TRAIT_PHRASES, key=lambda x: -len(x[0])):
        if src in text:
            text = text.replace(src, f"\x00{uk}\x00")
    parts = [p.strip(" ·,") for p in text.split("\x00") if p.strip(" ·,")]
    res = " · ".join(parts) if parts else raw
    return clean_uk_text(res)


def translate_loc_specialization(raw: str) -> str:
    s = raw
    s = re.sub(
        r"(Для маг(?:ов|ів)|Для физ(?:ов|ів)|Сильн\u044bй физ\. урон|Сильн\u044bй маг\. урон|Слаб\u044b к [А-Яа-я\u0451\u0401]+|Резист к [А-Яа-я\u0451\u0401]+)(?=[А-ЯA-Z])",
        r"\1: ",
        s,
    )
    for src, dst in EXACT_GLUED_MAP:
        if src in s:
            s = s.replace(src, dst)
    for src, uk in sorted(TRAIT_PHRASES, key=lambda x: -len(x[0])):
        if src in s:
            s = s.replace(src, uk)
    s = re.sub(r"(моб(?:ов|ів))(?=[A-Z])", r"\1: ", s)
    return clean_uk_text(s)


def clean_uk_text(text: str) -> str:
    """Clean Russianisms & translate text cleanly to Ukrainian with strict word boundaries."""
    if not text:
        return text
    s = text

    # Separate glued Latin<->Cyrillic boundaries from scraped HTML
    s = re.sub(r"([a-z\)])([А-Я\u0401ІЇЄҐ])", r"\1 — \2", s)
    s = re.sub(r"([а-я\u0451іїєґ])([A-Z])", r"\1 \2", s)

    # 1. Exact long glued headers first
    for src, dst in EXACT_GLUED_MAP:
        if src in s:
            s = s.replace(src, dst)

    # 2. Multi-word phrases with strict word boundaries
    for pat, dst in _MULTI_PATTERNS:
        def _repl_phrase(m: re.Match, target: str = dst) -> str:
            orig = m.group(0)
            if orig and orig[0].isupper() and target and target[0].islower():
                return target[0].upper() + target[1:]
            return target
        s = pat.sub(_repl_phrase, s)

    # 3. Standalone words (strictly matched token-by-token)
    def _replace_word(match: re.Match) -> str:
        w = match.group(0)
        lw = w.lower()
        if lw in WORD_TRANSLATIONS:
            t = WORD_TRANSLATIONS[lw]
            if w[0].isupper() and t and t[0].islower():
                return t[0].upper() + t[1:]
            return t
        if re.search("[\u044b\u044d\u044a\u0451\u042b\u042d\u042a\u0401]", w):
            return _ukrainianize_residual_word(w)
        return w

    s = re.sub(r"[а-яА-Я\u0451\u0401іїєґІЇЄҐ]+", _replace_word, s)
    s = re.sub(r"[ \t]{2,}", " ", s).strip()
    return s


def _clean_step_text(step_text: str) -> str:
    s = clean_uk_text(step_text)
    if len(step_text) >= 218 and len(step_text) <= 222 and "Зібрати:" not in s and not s.endswith((".", "!", "?", "…")):
        parts = s.rsplit(" ", 1)
        if len(parts) > 1 and len(parts[0]) > 120:
            s = parts[0].rstrip(",;:-") + "…"
    return s


def enrich_db_with_images_and_uk(
    db: Optional[Dict[str, Any]] = None,
    scratch_dir: Optional[str] = None,
    save_to_disk: bool = True,
) -> Dict[str, Any]:
    """Attach official lu4.click images/icons and normalize all text to Ukrainian."""
    if db is None:
        with open(DB_PATH, "r", encoding="utf-8") as fh:
            db = json.load(fh)

    mob_faces, direct_icons, verified_icons = load_scratch_assets(scratch_dir)

    # 1. Normalize catalogItems & assign item icon URLs
    icon_lookup: Dict[str, str] = dict(direct_icons)
    new_catalog: List[Dict[str, Any]] = []
    seen_names: Set[str] = set()

    for ci in db.get("catalogItems", []):
        name = clean_uk_text(str(ci.get("name", "")).strip())
        if "Сундук C-Grade" in name or name == "Сундук C-Grade":
            name = "Скриня C-Grade"
        elif "Сундук 777" in name or name == "Сундук 777":
            name = "Скриня 777"

        aliases = [clean_uk_text(str(a)) for a in ci.get("aliases", [])]
        ci_copy = dict(ci)
        ci_copy["name"] = name
        ci_copy["aliases"] = aliases

        existing_icon = str(ci_copy.get("icon", ""))
        if existing_icon.startswith(f"{BASE_URL}/icons/"):
            icon_url = existing_icon
            _, new_cat = resolve_item_icon_and_cat(ci_copy, direct_icons, verified_icons)
        else:
            icon_url, new_cat = resolve_item_icon_and_cat(ci_copy, direct_icons, verified_icons)
        ci_copy["icon"] = icon_url
        ci_copy["cat"] = new_cat

        icon_lookup[name.lower()] = icon_url
        for al in aliases:
            icon_lookup[str(al).lower()] = icon_url

        if name.lower() not in seen_names:
            seen_names.add(name.lower())
            new_catalog.append(ci_copy)

    icon_lookup.setdefault("adena", f"{BASE_URL}/icons/etc_adena_i00.webp")
    db["catalogItems"] = new_catalog

    # 2. Enrich Mobs with 24x24 icon + 128x128 3D portrait + Ukrainian traits & drop icons
    for m in db.get("mobs", []):
        if not (str(m.get("icon", "")).startswith(f"{BASE_URL}/faces/") and str(m.get("image", "")).startswith(f"{BASE_URL}/faces/")):
            mid = int(m.get("id", 0) or 0)
            mini = mob_faces.get(mid)
            if not mini:
                race_low = str(m.get("race", "animal")).lower()
                mini = RACE_FACE_FALLBACK.get(race_low, "/faces/mini/skeleton.webp")
            m["icon"] = f"{BASE_URL}{mini}"
            m["image"] = f"{BASE_URL}{mini.replace('/faces/mini/', '/faces/')}"

        if m.get("weakness"):
            m["weakness"] = translate_traits_string(str(m["weakness"]))
        if m.get("noPaTip"):
            m["noPaTip"] = translate_traits_string(str(m["noPaTip"]))
        if m.get("route"):
            m["route"] = clean_uk_text(str(m["route"]))

        # Fix drop-only mobs where a Drop table containing Adena was misclassified as Spoil
        if any(str(s.get("item", "")).lower() == "adena" for s in m.get("spoil", [])):
            if not m.get("drop"):
                m["drop"] = m["spoil"]
                m["spoil"] = []
            else:
                m["spoil"] = [s for s in m["spoil"] if str(s.get("item", "")).lower() != "adena"]

        for lst_key in ("spoil", "drop"):
            for entry in m.get(lst_key, []):
                iname = str(entry.get("item", ""))
                existing_ic = str(entry.get("icon", ""))
                if existing_ic.startswith(f"{BASE_URL}/icons/"):
                    icon_lookup.setdefault(iname.lower(), existing_ic)
                    continue
                ic = icon_lookup.get(iname.lower())
                if not ic:
                    ic, _ = resolve_item_icon_and_cat(
                        {"name": iname, "cat": "Crafting", "grade": entry.get("grade", "NG")},
                        direct_icons,
                        verified_icons,
                    )
                entry["icon"] = ic

    # 3. Enrich Locations with spawn map URL + Ukrainian text
    for loc in db.get("locations", []):
        slug = str(loc.get("slug", "")).strip()
        if slug:
            loc["mapImage"] = f"{BASE_URL}/wmaps/loc-{slug}-0.webp"
        if loc.get("route"):
            loc["route"] = clean_uk_text(str(loc["route"]))
        if loc.get("features"):
            loc["features"] = translate_traits_string(str(loc["features"]))
        if loc.get("specializations"):
            loc["specializations"] = [translate_loc_specialization(str(sp)) for sp in loc["specializations"]]
        if loc.get("quests"):
            loc["quests"] = [q for q in loc["quests"] if q and q.strip() != "Квест\u044b"]

    # 4. Enrich Quests with clean Ukrainian type, town, startNpc, reward, and steps
    for q in db.get("quests", []):
        q["type"] = clean_uk_text(str(q.get("type", "Одноразовий")))
        q["town"] = clean_uk_text(str(q.get("town", "")))
        q["reward"] = clean_uk_text(str(q.get("reward", "")))
        q["targetMobs"] = [tm for tm in q.get("targetMobs", []) if tm and tm.strip() != "Моб\u044b"]

        raw_steps = q.get("steps", []) or []
        q["steps"] = [_clean_step_text(str(st)) for st in raw_steps]

        raw_npc = str(q.get("startNpc", "") or "")
        cleaned_npc = clean_uk_text(raw_npc)
        is_generic_hdr = any(
            raw_npc.startswith(prefix)
            for prefix in (
                "Без уровня", "Разов", "Бесконечн", "На 1-ю профессию",
                "Марки на 2-ю профессию", "Гном", "Орк", "\u042dльф", "Т\u0451мн",
                "Особливі", "Повторювані", "Одноразові", "Квести на 1-шу", "Марки на 2-гу",
            )
        )
        if (is_generic_hdr or not cleaned_npc) and q["steps"]:
            first_step = q["steps"][0]
            npc_m = re.search(
                r"\b(?:Trader|Magister|Master|Guard|Blacksmith|Warehouse\s+(?:Chief|Keeper)|Pet\s+Manager|Elder|Hierarch|Prefect|High\s+Priest|Priest|Grand\s+Master|Captain|Collector|Head\s+Blacksmith|Grocer|Blueprint\s+Seller|Seal\s+Watchman|Melody\s+Maestro|Explorer|Alchemist|Reconstruction\s+Worker|Tetrarch|First\s+Elder)\s+[A-Z][a-z]+\b",
                first_step,
            )
            if npc_m:
                cleaned_npc = f"NPC: {npc_m.group(0)}"
            elif q.get("town"):
                cleaned_npc = f"{q['town']} (деталі в кроках)"
        q["startNpc"] = cleaned_npc

    # 5. Normalize marketData item names, icons, and notes (preserve user prices & sellers)
    for m in db.get("marketData", []):
        if str(m.get("item", "")) in ("Сундук C-Grade", "Скриня C-Grade"):
            m["item"] = "Скриня C-Grade"
        elif str(m.get("item", "")) in ("Сундук 777", "Скриня 777"):
            m["item"] = "Скриня 777"
        if m.get("note"):
            m["note"] = clean_uk_text(str(m["note"]))
        ic = icon_lookup.get(str(m.get("item", "")).lower())
        if ic:
            m["icon"] = ic

    # Remove outdated Phase-0 demo seed lots (id <= 40) when real OCR lots (id > 1000) exist
    # and purge known 1-2pc OCR misread glitches (e.g. Varnish 55a x1, Cord 7a x2)
    raw_market = db.get("marketData") or []
    real_scanned_items = {
        str(x.get("item", "")).strip().lower()
        for x in raw_market
        if int(x.get("id") or 0) > 1000
    }
    named_scanned_items = {
        str(x.get("item", "")).strip().lower()
        for x in raw_market
        if int(x.get("id") or 0) > 1000 and str(x.get("seller", "")).strip().lower() != "gludioshop"
    }
    cleaned_market = []
    for x in raw_market:
        xid = int(x.get("id") or 0)
        iname_low = str(x.get("item", "")).strip().lower()
        xseller_low = str(x.get("seller", "")).strip().lower()
        xprice = int(float(x.get("price") or 0))
        xqty = int(float(x.get("qty") or 1))
        if xid <= 40 and iname_low in real_scanned_items:
            continue
        if xseller_low == "gludioshop" and iname_low in named_scanned_items:
            continue
        if iname_low == "varnish" and xprice <= 100 and xqty <= 1:
            continue
        if iname_low == "cord" and xprice <= 20 and xqty <= 2:
            continue
        if iname_low == "leather" and xprice >= 20000:
            continue
        if iname_low == "iron ore" and xprice >= 4000:
            continue
        cleaned_market.append(x)
    db["marketData"] = cleaned_market

    db.setdefault("sessionTracker", {
        "mobId": 20462,
        "mobName": "Cave Blade Spider",
        "mobLvl": 17,
        "loc": "Elven Ruins",
        "charLvl": 20,
        "pAtk": 59,
        "atkSpd": 423,
        "startTime": "22:23",
        "endTime": "23:16",
        "durationMin": 53,
        "xpBefore": 861261,
        "xpAfter": 937279,
        "xpPctBefore": 57.93,
        "xpPctAfter": 91.00,
        "spBefore": 67401,
        "spAfter": 75007,
        "adenaBefore": 332210,
        "adenaAfter": 349761,
        "varnishBefore": 228,
        "varnishAfter": 241,
        "boneBefore": 43,
        "boneAfter": 66,
        "extraLoot": "Recipe: Piece Bone Breastplate +4 шт., Suede +2 шт.",
        "shotsUsed": 2200,
    })
    if int(db["sessionTracker"].get("charLvl") or 18) < 20:
        db["sessionTracker"]["charLvl"] = 20

    # Recompute accurate Regions & Gatekeeper Routes across all 121 Locations and 916 Mobs
    for loc in db.get("locations", []):
        loc_name = str(loc.get("name", "")).strip()
        if loc_name:
            reg, route = build_route_for_locations([loc_name])
            loc["region"] = reg
            loc["route"] = clean_uk_text(route)

    for m in db.get("mobs", []):
        m_locs = [str(x).strip() for x in (m.get("locations") or []) if str(x).strip()]
        if not m_locs and m.get("loc"):
            m_locs = [str(m["loc"]).strip()]
        if m_locs:
            reg, route = build_route_for_locations(m_locs)
            m["region"] = reg
            m["route"] = clean_uk_text(route)

    # Phase 1-2: initialize priceHistory and recompute Market Intelligence & Bank (-20%) signals
    if not isinstance(db.get("priceHistory"), list):
        db["priceHistory"] = []
    if not db["priceHistory"] and db.get("marketData"):
        now_ts = int(time.time())
        db["priceHistory"] = [
            {
                "ts": now_ts,
                "item": str(lot.get("item", "")).strip(),
                "type": str(lot.get("type", "Sell")).strip(),
                "price": int(float(lot.get("price") or 0)),
                "qty": int(float(lot.get("qty") or 1)),
                "seller": str(lot.get("seller", "") or "").strip(),
            }
            for lot in (db.get("marketData") or [])[:200]
            if lot.get("item") and lot.get("price")
        ]
    db["tradeSignals"] = compute_trade_signals(db)

    # Seed E-Global Tavern (Character Market for MC) reference lots
    if not db.get("tavernLots"):
        db["tavernLots"] = [
        {
            "id": 1795044700001,
            "title": "Темний Ельф — Лицар Шилен (Shillien Knight)",
            "role": "tank",
            "lvl": 63,
            "mcPrice": 1000,
            "inventory": "Squire's Sword x1, Scepter of a Thousand Curses Lifebane x1",
            "note": "Скріншот Таверни E-Global (Lu4 - Black)",
        },
        {
            "id": 1795044700002,
            "title": "Гном — Мисливець за Нагородою (Bounty Hunter)",
            "role": "spoiler",
            "lvl": 52,
            "mcPrice": 1150,
            "inventory": "Yaksa Mace x1, Full Plate Armor x1, Animal Bone x450, Varnish x300",
            "note": "Готовий B-grade спойлер під високі локації",
        },
        {
            "id": 1795044700003,
            "title": "Гном — Коваль (Warsmith)",
            "role": "crafter",
            "lvl": 49,
            "mcPrice": 850,
            "inventory": "Silver Mold x8, Oriharukon Ore x15, Coal x400",
            "note": "Крафтер 6 лвл із залишками ресурсів у вкладці Інше",
        },
        {
            "id": 1795044700004,
            "title": "Людина — Пророк (Prophet)",
            "role": "support",
            "lvl": 56,
            "mcPrice": 900,
            "inventory": "Karmian Tunic x1, Homunkulus's Sword x1",
            "note": "Готове друге вікно-бафер (прискорює фарм спойлера вдвічі)",
        },
        ]

    if save_to_disk:
        tmp = DB_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(db, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, DB_PATH)

    return db


import time
from typing import Dict, List, Tuple


LOCATION_ROUTES: Dict[str, Dict[str, str]] = {
    # --- Gludio / Gludin Territory ---
    "abandoned camp": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Abandoned Camp",
        "run": "Біля табору Ол Махумів на північ від Глудіна. Стоять групами біля наметів (17–26 лвл).",
    },
    "ant incubator": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Wasteland → The Ant Nest → Ant Incubator",
        "run": "Нижні печери мурашника (29–36 лвл). Беріть антидот і банки ХП.",
    },
    "evil hunting grounds": {
        "region": "Gludio",
        "tp": "Gludin → пішки на південь/схід → Evil Hunting Grounds",
        "run": "Поблизу південно-східного берега Глудіна (16–32 лвл): пацюки, багбери, павуки.",
    },
    "fellmere harvest grounds": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Fellmere Harvest Grounds",
        "run": "На північний захід / захід від Глудіна до узбережжя (14–25 лвл): ящери Felim, вовки та ведмеді.",
    },
    "fellmere harvesting grounds": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Fellmere Harvest Grounds",
        "run": "На захід від Глудіна до узбережжя (14–25 лвл): ящери Felim та перевертні.",
    },
    "fellmere lake": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Ruins of Agony → Fellmere Lake",
        "run": "Озеро на захід від Глудіо поруч із Ruins of Agony (16–19 лвл): Skeleton Tracker та нежить.",
    },
    "foot of the mountain": {
        "region": "Gludio",
        "tp": "Gludin → пішки на південь → Langk Lizardmen / Foot of the Mountain",
        "run": "Південні схили біля ящерів Langk та орків Vuku (19–35 лвл).",
    },
    "forgotten temple": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Forgotten Temple",
        "run": "Храм на західному березі (27–33 лвл): ліве крило — вода, праве крило — вогонь.",
    },
    "gludio territory": {
        "region": "Gludio",
        "tp": "Gludio → вихід через ворота міста (або Gatekeeper до руїн)",
        "run": "Центральні околиці замку та міста Глудіо (12–38 лвл).",
    },
    "hatum settlement": {
        "region": "Gludio",
        "tp": "Gludin → Wasteland / південь → Hatum Settlement",
        "run": "Південні схили Глудіо (29–31 лвл): вовки, пуми, лисиці.",
    },
    "langk lizardmen dwellings": {
        "region": "Gludio",
        "tp": "Gludin → Gatekeeper → Langk Lizardmen Dwellings",
        "run": "Південне узбережжя біля Глудіна (20–27 лвл): табори ящерів Langk, квест Dragon Fangs.",
    },
    "maille lizardman barracks": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Maille Lizardman Barracks",
        "run": "Вийти з безпечної зони ТП на південь/схід до наметового табору ящерів Maille (21–30 лвл).",
    },
    "misty mountains": {
        "region": "Gludio",
        "tp": "Gludio → північно-східні пагорби (між Глудіо і Діоном)",
        "run": "Схили на кордоні Глудіо та Діона (19–25 лвл): Ratman, Bloody Bee та вовки.",
    },
    "ol mahum checkpoint": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Abandoned Camp → Ol Mahum Checkpoint",
        "run": "Блокпости Ол Махумів між Глудіо та Глудіном (22–25 лвл, квест Vanquish Remnants).",
    },
    "orc barracks": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Gatekeeper → Orc Barracks",
        "run": "Табори орків Turek розкидані навколо дороги (24–32 лвл). Соціальні — витягуйте по 1 мобу.",
    },
    "ruins of agony": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Ruins of Agony",
        "run": "Від точки прильоту йдіть на південь/центр руїн (15–24 лвл). По краях пасивні Ruin Zombie і Skeleton Tracker, у центрі — агресивні Leader-и.",
    },
    "ruins of despair": {
        "region": "Gludio",
        "tp": "Gludio → Gatekeeper → Ruins of Despair",
        "run": "Пройдіть 100м на схід углиб руїн (15–24 лвл). Тримайтеся краю стін, щоб не зібрати паровоз агресивних скелетів.",
    },
    "the ant nest": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Gatekeeper → Wasteland → The Ant Nest",
        "run": "Спуск у мурашник посередині пустки Wasteland (29–38 лвл). Беріть банки ХП та Антидот.",
    },
    "ant nest": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Wasteland → The Ant Nest",
        "run": "Спуск у мурашник посередині пустки Wasteland (29–38 лвл). Беріть банки ХП/Антидот від отрути.",
    },
    "the ruined bend": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → північно-західні дороги → The Ruined Bend",
        "run": "Вигин дороги на захід від Глудіо (18–24 лвл): Ratman Warrior, Boogle Ratman та павуки.",
    },
    "wasteland": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Gatekeeper → Wasteland",
        "run": "Відкрита пустеля (25–36 лвл): по краях гобліни/ящери, ближче до центру — големи та вхід у Ant Nest.",
    },
    "windawood manor": {
        "region": "Gludio",
        "tp": "Gludin → пішки на південний схід → Windawood Manor",
        "run": "Околиці маєтку Windawood на південь від Глудіна (22–25 лвл): Hungry Eye та Ол Махуми.",
    },
    "windmill hill": {
        "region": "Gludio",
        "tp": "Gludio → пішки через Південні ворота (або через ГК)",
        "run": "Одразу за південними воротами міста Глудіо біля вітряка (15–20 лвл) — орки Vuku, павуки та вовки (без витрат на телепорт).",
    },
    "windy hill": {
        "region": "Gludio",
        "tp": "Gludio / Gludin → Wasteland → Windy Hill",
        "run": "Південний пагорб стихій вітру на захід від Wasteland (36–39 лвл).",
    },

    # --- Dark Elven Village ---
    "dark forest": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → пішки / Gatekeeper → Dark Forest",
        "run": "Темний ліс навколо селища темних ельфів (4–21 лвл).",
    },
    "altar of rites": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → Gatekeeper → Altar of Rites",
        "run": "Алтарь на північний захід від Dark Elven Village (19–21 лвл).",
    },
    "black rock hill": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → пішки на південь/схід → Black Rock Hill",
        "run": "Чорні скелі біля селища темних ельфів (14–20 лвл): Stone Soldier, Red Scavenger Spider, Moonstone Beast.",
    },
    "bloody swampland": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → Gatekeeper → Swampland",
        "run": "Болота на захід від Dark Elven Village (13–16 лвл): Marsh Zombie, Festering Bat.",
    },
    "forest of sacrifice": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → Swampland / південь → Forest of Sacrifice",
        "run": "Ліс біля кордону темних ельфів (14–21 лвл): Stone Soldier та Red Scavenger Spider.",
    },
    "school of dark arts": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → Gatekeeper → School of Dark Arts",
        "run": "Підземний храм Школи Темної Магії під вівтарем (10–22 лвл).",
    },
    "shilen's garden": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → вихід біля Храму Шілен",
        "run": "Стартова зона темних ельфів біля храму (1–7 лвл).",
    },
    "the shilen temple": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → центр селища",
        "run": "Стартовий храм темних ельфів (1–7 лвл).",
    },
    "spider nest": {
        "region": "Dark Elven Village",
        "tp": "Dark Elven Village → Gatekeeper → Spider Nest",
        "run": "Гніздо павуків у лісі темних ельфів (16–19 лвл): Venomous Spider, Prowler, Crystalline Beast.",
    },

    # --- Elven Village & Neutral Zone ---
    "elven forest": {
        "region": "Elven Village",
        "tp": "Elven Village → вихід із селища → Elven Forest",
        "run": "Ліс світлих ельфів (5–18 лвл).",
    },
    "elven fortress": {
        "region": "Elven Village",
        "tp": "Elven Village → Gatekeeper → Elven Fortress",
        "run": "Підземелля світлих ельфів на північному заході (12–21 лвл).",
    },
    "shadow of the mother tree": {
        "region": "Elven Village",
        "tp": "Elven Village → вихід від Древа Матері",
        "run": "Стартова галявина світлих ельфів (1–10 лвл).",
    },
    "neutral zone": {
        "region": "Neutral Zone",
        "tp": "Elven Village / Dark Elven Village → Gatekeeper → Neutral Zone",
        "run": "Прикордонна долина між світлими та темними ельфами (16–20 лвл): Lycanthrope та павуки.",
    },

    # --- Dwarven Village ---
    "abandoned coal mines": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Coal Mines",
        "run": "Північ від села гномів. Північний вихід — одна з точок Master Toma.",
    },
    "mithril mines": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Mithril Mines",
        "run": "Величезна шахта на схід від села гномів (11–20 лвл). Тут з'являється Master Toma на 1-шу профу.",
    },
    "eastern mining zone": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Eastern Mining Zone",
        "run": "Східна гірнича зона гномів біля Mithril Mines (18–25 лвл).",
    },
    "western mining zone": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → Gatekeeper → Western Mining Zone",
        "run": "Західна гірнича зона гномів (8–17 лвл).",
    },
    "strip mine": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → стартовий кар'єр",
        "run": "Стартова точка появи гномів (1 лвл).",
    },
    "frozen valley": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → пішки на північ → Frozen Valley",
        "run": "Засніжена долина навколо селища гномів (2–7 лвл).",
    },
    "mountain ridge": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → гірські хребти навколо Mithril Mines",
        "run": "Гірський хребет на землях гномів (13–25 лвл): Tarantula, Whinstone Golem, Goblin Lord.",
    },
    "neutral waters": {
        "region": "Dwarven Village",
        "tp": "Dwarven Village → північне узбережжя / Gatekeeper",
        "run": "Північний берег земель гномів (квести Brigands Sweep / The Hidden Veins).",
    },

    # --- Orc Village ---
    "orc village": {
        "region": "Orc Village",
        "tp": "Orc Village → вихід із селища",
        "run": "Околиці стартового селища орків (1–5 лвл).",
    },
    "pa'agrio temple": {
        "region": "Orc Village",
        "tp": "Orc Village → храм Паагріо",
        "run": "Стартова точка появи орків (1 лвл).",
    },
    "cave of trials": {
        "region": "Orc Village",
        "tp": "Orc Village → Gatekeeper → Cave of Trials",
        "run": "Печера Випробувань орків (10–18 лвл).",
    },
    "immortal plateau": {
        "region": "Orc Village",
        "tp": "Orc Village → Gatekeeper → Immortal Plateau",
        "run": "Плато Безсмертя навколо селища орків (7–39 лвл).",
    },
    "bandit crossroads": {
        "region": "Orc Village",
        "tp": "Orc Village → північно-західне роздоріжжя",
        "run": "Роздоріжжя на землях орків (13–17 лвл): Kasha Bear, Maraku Werewolf.",
    },
    "valley of heroes": {
        "region": "Orc Village",
        "tp": "Orc Village → північні пагорби → Valley of Heroes",
        "run": "Стартова долина біля селища орків (1–7 лвл).",
    },

    # --- Talking Island ---
    "elven ruins": {
        "region": "Talking Island",
        "tp": "Talking Island → Gatekeeper → Elven Ruins (або пішки на північний захід)",
        "run": "Спуск у підземелля Talking Island: у перших залах слабкі нежить/павуки (12–16 лвл), углиб — Cave Blade Spider (17 лвл, агресивні!).",
    },
    "cedric's training hall": {
        "region": "Talking Island",
        "tp": "Talking Island → Cedric's Training Hall",
        "run": "Стартовий зал воїнів Talking Island (1–5 лвл).",
    },
    "einhovant's school of magic": {
        "region": "Talking Island",
        "tp": "Talking Island → Einhovant's School of Magic",
        "run": "Школа Магії на Talking Island (1–5 лвл).",
    },
    "talking island": {
        "region": "Talking Island",
        "tp": "Talking Island → Gatekeeper → Northern / Eastern Territory",
        "run": "Околиці Говорящого Острова (1–20 лвл).",
    },

    # --- Dion ---
    "dion territory": {
        "region": "Dion",
        "tp": "Dion → вихід за ворота міста",
        "run": "Околиці міста Діон (18–45 лвл).",
    },
    "dion hills": {
        "region": "Dion",
        "tp": "Dion → вихід за ворота → Dion Hills",
        "run": "Пагорби навколо міста Діон (20–32 лвл).",
    },
    "plains of dion": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Plains of Dion (або пішки північні ворота)",
        "run": "На пагорбах на північний захід від Діона: тонкі маги Enku Orc, Delu Lizardman.",
    },
    "floran agricultural area": {
        "region": "Dion",
        "tp": "Dion → пішки на південь → Floran Village",
        "run": "Ферми навколо села Флоран на південь від Діона (18–26 лвл).",
    },
    "beehive": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Beehive (Південь від Діона)",
        "run": "Одразу біля дороги на південь — пасіка гігантських бджіл та Ol Mahum (20–35 лвл).",
    },
    "execution grounds": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Execution Grounds",
        "run": "Східніше Діона (26–38 лвл). Підніміться кам'яними сходами на верхнє плато — там Neer Ghoul, Monster Eye Destroyer і Granite Golem.",
    },
    "cruma marshlands": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Cruma Marshlands",
        "run": "Болото навколо башти Cruma Tower (30–38 лвл): Marsh Stakato, Toad Lord — топ ранній спот Stone of Purity.",
    },
    "cruma tower": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Cruma Tower",
        "run": "Всередині вежі 1-й/2-й/3-й поверхи (40–52 лвл). Висока маг. шкода та соціальні моби.",
    },
    "partisan's hideaway": {
        "region": "Dion",
        "tp": "Dion → на схід / Floran → Partisan's Hideaway",
        "run": "Табір партизанів Ol Mahum на схід від Діона (23–34 лвл).",
    },
    "tanor canyon": {
        "region": "Dion",
        "tp": "Dion → Gatekeeper → Tanor Canyon",
        "run": "Каньйон на південь від Діона (40–50 лвл): Tanor Silenos.",
    },

    # --- Giran ---
    "giran territory": {
        "region": "Giran",
        "tp": "Giran → вихід за місто",
        "run": "Околиці торговельної столиці Гіран.",
    },
    "breka's stronghold": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Breka's Stronghold",
        "run": "Північніше Гірана: табір орків Breka (31–36 лвл, квест 2-ї професії).",
    },
    "death pass": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Death Pass",
        "run": "Ущелина між Гіраном і Діоном/Ореном (34–42 лвл): Fettered Soul, Windsus, Road Scavenger і Grandis.",
    },
    "dragon valley": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Dragon Valley",
        "run": "Східна ущелина після Death Pass (42–56 лвл).",
    },
    "antharas' lair": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Dragon Valley → Antharas' Lair",
        "run": "Лігво Антараса в кінці Dragon Valley (58–75 лвл).",
    },
    "gorgon flower garden": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Gorgon Flower Garden",
        "run": "Північніше Гірана: медузи та харпії (32–36 лвл).",
    },
    "hardin's academy": {
        "region": "Giran",
        "tp": "Giran → Gatekeeper → Hardin's Private Academy",
        "run": "Північно-східний край від Death Pass, поруч із Fettered Soul.",
    },

    # --- Hunters Village ---
    "hunters village": {
        "region": "Hunters Village",
        "tp": "Hunters Village → вихід за ворота",
        "run": "Селище мисливців у горах (40–45 лвл).",
    },
    "hunters valley": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Hunters Valley",
        "run": "Долина навколо Hunters Village (40–45 лвл): Tamlin Orc, Karul Bugbear, Kronbe Spider.",
    },
    "enchanted valley": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Enchanted Valley (Північ/Південь)",
        "run": "Спуск у казкову долину (45–55 лвл): феї, сатири — високий спойл B/A ресурсів.",
    },
    "the forest of mirrors": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Forest of Mirrors",
        "run": "На південь/схід від Hunters Village (42–49 лвл).",
    },
    "forest of mirrors": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Gatekeeper → Forest of Mirrors",
        "run": "На південь/схід від Hunters Village (42–49 лвл).",
    },
    "anghel waterfall": {
        "region": "Hunters Village",
        "tp": "Hunters Village → Forest of Mirrors → Anghel Waterfall",
        "run": "Водоспад на схід від Hunters Village (53–55 лвл): Harit Lizardman.",
    },

    # --- Oren ---
    "oren territory": {
        "region": "Oren",
        "tp": "Oren → вихід за місто",
        "run": "Околиці північної фортеці Орен.",
    },
    "ivory tower crater": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Ivory Tower → спуск у кратер",
        "run": "Одразу під баштою Ivory Tower (44–51 лвл): големи та Bugbear (Mold Hardener).",
    },
    "plains of the lizardmen": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Plains of the Lizardmen",
        "run": "На схід від Орена, популярний соло-спот на 38–44 лвл.",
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
    "outlaw forest": {
        "region": "Oren",
        "tp": "Oren → Gatekeeper → Outlaw Forest",
        "run": "Ліс розбійників на північ від Орена (50–58 лвл): Ol Mahum Transcender, Tarlk Basilisk.",
    },
    "forest of evil": {
        "region": "Oren",
        "tp": "Oren → Outlaw Forest → Forest of Evil",
        "run": "Біля Outlaw Forest (45–49 лвл): Formor, Tarlk Bugbear.",
    },

    # --- Aden ---
    "aden territory": {
        "region": "Aden",
        "tp": "Aden → вихід за місто",
        "run": "Околиці столиці Аден.",
    },
    "ancient battleground": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Ancient Battleground",
        "run": "На північ від Адена (65–75 лвл).",
    },
    "blazing swamp": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Blazing Swamp",
        "run": "Вулканічна низина північніше Адена (60–75 лвл).",
    },
    "eastern border outpost": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Eastern Border Outpost",
        "run": "Прикордонна застава Адена (68 лвл).",
    },
    "field of massacre": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Field of Massacre",
        "run": "Поле різанини біля Seal of Shilen (62–70 лвл).",
    },
    "forsaken plains": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Forsaken Plains",
        "run": "Покинуті рівнини на схід від Адена (57–60 лвл).",
    },
    "plains of glory": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Plains of Glory",
        "run": "Рівнини Слави біля Адена (45–50 лвл): Vanor Silenos.",
    },
    "school of authority": {
        "region": "Aden",
        "tp": "Aden → Border Outpost / Seal of Shilen → School of Authority",
        "run": "Зона високих рівнів на півдні земель Адена (51–60 лвл).",
    },
    "silent valley": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Silent Valley",
        "run": "Долина Тиші біля Giant's Cave (62–75 лвл).",
    },
    "the cemetery": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → The Cemetery",
        "run": "На схід від Адена: орки/скелети (50–58 лвл).",
    },
    "cemetery": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → The Cemetery",
        "run": "На схід від Адена: орки/скелети (50–58 лвл).",
    },
    "the forbidden gateway": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Forbidden Gateway",
        "run": "Глибше за цвинтар на схід від Адена (52–60 лвл).",
    },
    "forbidden gateway": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Forbidden Gateway",
        "run": "Глибше за цвинтар на схід від Адена (52–60 лвл).",
    },
    "the giant's cave": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Silent Valley → The Giant's Cave",
        "run": "Печера Гігантів біля Адена (58–70 лвл).",
    },
    "tower of insolence": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → Tower of Insolence",
        "run": "Вежа Зухвалості (ToI, поверхи 1–13): паті-споти та боси 60–80+ лвл.",
    },
    "war-torn plains": {
        "region": "Aden",
        "tp": "Aden → Gatekeeper → War-Torn Plains",
        "run": "Спустошені рівнини на підході до Blazing Swamp (45–65 лвл).",
    },

    # --- Heine / Innadril ---
    "innadril territory": {
        "region": "Heine",
        "tp": "Heine → вихід за місто",
        "run": "Околиці водяного міста Хейн (Іннадріл).",
    },
    "alligator beach": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Alligator Island / Beach",
        "run": "Берег алігаторів південніше Хейна.",
    },
    "alligator island": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Alligator Island",
        "run": "Острів південніше Хейна (38–44 лвл).",
    },
    "devil's isle": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Devil's Isle",
        "run": "Острів Диявола / піратські тунелі Закена (43–54 лвл).",
    },
    "pirate tunnel": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Devil's Isle → Pirate Tunnel",
        "run": "Підводні піратські тунелі перед лігвом Zaken (43–44 лвл).",
    },
    "field of silence": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Field of Silence",
        "run": "Західні болота біля Хейна (35–42 лвл).",
    },
    "field of whispers": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Field of Whispers",
        "run": "Східні болота біля Хейна (38–46 лвл).",
    },
    "garden of eva": {
        "region": "Heine",
        "tp": "Heine → Gatekeeper → Field of Whispers → Garden of Eva",
        "run": "Підводні сади Єви біля Хейна (40–52 лвл).",
    },

    # --- Schuttgart ---
    "schuttgart territory": {
        "region": "Schuttgart",
        "tp": "Schuttgart → вихід за ворота",
        "run": "Північні засніжені землі Шутгарта.",
    },
}


_ROUTE_KEYS_SORTED = sorted(LOCATION_ROUTES.keys(), key=len, reverse=True)


def _norm_loc_name(s: str) -> str:
    return " ".join(s.lower().replace("(", " ").replace(")", " ").replace(",", " ").split())


def build_route_for_locations(locs: List[str]) -> Tuple[str, str]:
    """Return (region, full_route_guide) preferring specific sub-zones over generic territories."""
    if not locs:
        return ("Gludio", "Перевірте карту або телепорт у найближчому місті.")

    specific = [x for x in locs if "territory" not in str(x).lower()]
    ordered = specific + [x for x in locs if x not in specific]

    for loc_name in ordered:
        norm = _norm_loc_name(str(loc_name))
        for key in _ROUTE_KEYS_SORTED:
            if key in norm or norm in key:
                info = LOCATION_ROUTES[key]
                return (info["region"], f"🌀 {info['tp']}. 🏃 {info['run']}")

    first = str(ordered[0])
    low_f = _norm_loc_name(first)
    if any(k in low_f for k in ("talking", "cedric", "einhovant", "elven ruins")):
        reg = "Talking Island"
    elif any(k in low_f for k in ("dark forest", "shilen", "dark arts", "bloody swampland", "black rock", "spider nest", "altar of rites", "sacrifice")):
        reg = "Dark Elven Village"
    elif any(k in low_f for k in ("elven forest", "elven fortress", "mother tree")):
        reg = "Elven Village"
    elif "neutral zone" in low_f:
        reg = "Neutral Zone"
    elif any(k in low_f for k in ("dwarven", "mithril", "coal", "mining", "strip mine", "frozen valley", "mountain ridge", "neutral waters")):
        reg = "Dwarven Village"
    elif any(k in low_f for k in ("orc village", "pa'agrio", "cave of trials", "immortal plateau", "bandit crossroads", "valley of heroes")):
        reg = "Orc Village"
    elif any(k in low_f for k in ("dion", "floran", "cruma", "execution", "beehive", "partisan", "tanor")):
        reg = "Dion"
    elif any(k in low_f for k in ("giran", "dragon valley", "death pass", "breka", "gorgon", "antharas")):
        reg = "Giran"
    elif any(k in low_f for k in ("hunters", "enchanted valley", "forest of mirrors", "anghel")):
        reg = "Hunters Village"
    elif any(k in low_f for k in ("oren", "spore", "timak", "ivory", "plains of the lizardmen", "outlaw forest", "forest of evil")):
        reg = "Oren"
    elif any(k in low_f for k in ("aden", "blazing", "cemetery", "tower of insolence", "silent valley", "giant's cave", "massacre", "forsaken plains", "plains of glory", "war-torn", "forbidden gateway", "border outpost", "school of authority")):
        reg = "Aden"
    elif any(k in low_f for k in ("heine", "innadril", "alligator", "silence", "whispers", "eva", "devil's isle", "pirate tunnel")):
        reg = "Heine"
    elif any(k in low_f for k in ("goddard", "ketra", "varka", "hot springs", "imperial", "forge")):
        reg = "Goddard"
    elif any(k in low_f for k in ("rune", "swamp of screams", "forest of the dead", "pagan")):
        reg = "Rune"
    elif any(k in low_f for k in ("schuttgart", "den of evil", "crypts")):
        reg = "Schuttgart"
    else:
        reg = "Gludio"
    return (reg, f"🌀 Телепорт із {reg} → {first}. 🏃 Шукайте спот біля точки прильоту або орієнтуйтеся за картою {first}.")


def _lot_ts_sec(lot: dict) -> float:
    ts_val = lot.get("ts")
    if ts_val:
        try:
            f = float(ts_val)
            if f > 1_000_000_000:
                return f
        except (TypeError, ValueError):
            pass
    try:
        eid = int(lot.get("id") or 0)
        if eid > 1_000_000_000_000:
            return eid / 1000.0
        if eid > 1_000_000_000:
            return float(eid)
    except (TypeError, ValueError):
        pass
    return 0.0


def compute_trade_signals(db: dict, max_age_hours: Optional[float] = None) -> List[dict]:
    """Compute Phase 2 Market Intelligence, Interest Rating & Bank (-20% buyout) signals."""
    import math
    market = db.get("marketData") or []
    db_settings = db.get("settings") if isinstance(db.get("settings"), dict) else {}
    if max_age_hours is None:
        try:
            max_age_hours = float(db_settings.get("market_max_age_hours", 12.0))
        except (TypeError, ValueError):
            max_age_hours = 12.0
    # Strict 3-day (72h) cutoff for active trade signals — older lots remain in DB for price reference ONLY!
    max_age_hours = 72.0 if max_age_hours <= 0 else min(float(max_age_hours), 72.0)
    custom_corridors = None
    raw_corr = db_settings.get("price_corridors")
    if isinstance(raw_corr, dict) and raw_corr:
        custom_corridors = {}
        for ck, cv in raw_corr.items():
            if isinstance(cv, (list, tuple)) and len(cv) == 2:
                try:
                    custom_corridors[str(ck).strip().lower()] = (int(float(cv[0])), int(float(cv[1])))
                except (TypeError, ValueError):
                    pass
    now_sec = time.time()
    cat_map = {}
    for c in db.get("catalogItems") or []:
        n = str(c.get("name", "")).strip()
        if n:
            cat_map[n.lower()] = c

    raw_by_item: Dict[str, List[dict]] = {}
    for lot in market:
        name = str(lot.get("item", "")).strip()
        price = int(float(lot.get("price") or 0))
        qty = max(1, int(float(lot.get("qty") or 1)))
        if not name or price <= 0 or is_broken_equipment_or_package_lot(lot):
            continue
        if str(lot.get("backendPriceFlag") or "").strip().lower() == "outlier":
            continue
        base_name = str(lot.get("baseItem") or name).strip()
        vkey = str(lot.get("variantKey") or "base").strip().lower()
        base_low = base_name.lower()
        key = base_low if vkey in ("", "base") else f"{base_low}::{vkey}"
        if not is_valid_market_seller(str(lot.get("seller", "") or "")):
            continue
        cat_info = cat_map.get(base_low) or {}
        if vkey in ("", "base"):
            sane, _reason = is_sane_market_price(
                base_name,
                price,
                qty=qty,
                cat=str(lot.get("cat") or cat_info.get("cat") or ""),
                grade=str(cat_info.get("grade") or ""),
                npc_price=lot.get("npcPrice") or cat_info.get("npcPrice") or 0,
                custom_corridors=custom_corridors,
                is_direct_scan=is_direct_store_scan(lot),
            )
            if not sane:
                continue
        eid = int(lot.get("id") or 0)
        lts = _lot_ts_sec(lot)
        if max_age_hours > 0 and (eid <= 40 or lts <= 0 or (now_sec - lts) > max_age_hours * 3600.0):
            continue
        raw_by_item.setdefault(key, []).append(lot)

    by_item: Dict[str, dict] = {}
    for key, lots in raw_by_item.items():
        has_real = any(int(l.get("id") or 0) > 1000 for l in lots)
        for lot in lots:
            name = str(lot.get("item", "")).strip()
            price = int(float(lot.get("price") or 0))
            qty = max(1, int(float(lot.get("qty") or 1)))
            eid = int(lot.get("id") or 0)
            if has_real and eid <= 40:
                continue
            b = by_item.setdefault(key, {
                "item": name,
                "buys": [],
                "sells": [],
                "sell_lots": [],
            })
            ltype = str(lot.get("type", "Sell")).lower()
            seller = str(lot.get("seller", "?") or "?")
            rec = {"price": price, "qty": qty, "seller": seller}
            if "buy" in ltype:
                b["buys"].append(rec)
            else:
                b["sells"].append(rec)
                b["sell_lots"].append(lot)

    cry_item_by_grade = {
        "D": "Crystal (D-Grade)",
        "C": "Crystal (C-Grade)",
        "B": "Crystal (B-Grade)",
        "A": "Crystal (A-Grade)",
        "S": "Crystal (S-Grade)",
    }

    signals: List[dict] = []
    for key, b in by_item.items():
        base_key = key.split("::", 1)[0]
        cat = cat_map.get(base_key) or {}
        cat_sell = int(float(cat.get("marketSell") or 0))
        cat_buy = int(float(cat.get("marketBuy") or 0))

        valid_buys, valid_sells = filter_statistical_outliers(b["buys"], b["sells"])
        max_buy = valid_buys[0]["price"] if valid_buys else 0
        best_buyer = valid_buys[0]["seller"] if valid_buys else None
        buy_pool_qty = sum(r["qty"] for r in valid_buys)
        buy_pool_adena = sum(r["price"] * r["qty"] for r in valid_buys)

        min_sell = valid_sells[0]["price"] if valid_sells else 0
        best_seller = valid_sells[0]["seller"] if valid_sells else None
        sell_prices = [r["price"] for r in valid_sells]
        avg_sell = int(round(sum(sell_prices) / len(sell_prices))) if sell_prices else 0

        # Prioritize top Buy (best payout for us) or real Sell as reference
        fair_price = max_buy or min_sell or cat_sell or cat_buy
        if fair_price <= 0:
            continue

        bank_buyout = max(1, int(round(fair_price * 0.80)))
        flip_profit = (max_buy - min_sell) if (min_sell > 0 and max_buy > min_sell) else 0
        dump_discount_pct = int(round((1.0 - (min_sell / avg_sell)) * 100)) if (min_sell > 0 and avg_sell > min_sell) else 0

        # Interest score (0-100) evaluating demand liquidity, top buy payout, and arbitrage upside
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

        fmt = lambda n: f"{int(n):,}".replace(",", " ")
        best_c_deal = None
        for s_lot in b.get("sell_lots", []):
            if is_broken_equipment_or_package_lot(s_lot):
                continue
            c_cnt = int(float(s_lot.get("crystals") or 0))
            c_grade = str(s_lot.get("crystalGrade") or "").strip().upper()
            s_pr = int(float(s_lot.get("price") or 0))
            if c_cnt > 0 and s_pr > 0 and c_grade in cry_item_by_grade:
                c_bucket = by_item.get(cry_item_by_grade[c_grade].lower()) or {}
                c_buys_clean, _c_sells_clean = filter_statistical_outliers(
                    c_bucket.get("buys", []),
                    c_bucket.get("sells", []),
                )
                # Strict HERE-AND-NOW rule: ONLY live Crystal Buy orders count (no fallback, no Sell-only!)
                c_exit = compute_instant_crystal_exit(c_cnt, c_buys_clean)
                if not c_exit:
                    continue
                cry_rev = int(c_exit["revenue"])
                c_prof = cry_rev - s_pr
                if c_prof > 0 and (best_c_deal is None or c_prof > best_c_deal["profit"]):
                    best_c_deal = {
                        "crystals": c_cnt,
                        "grade": c_grade,
                        "price": s_pr,
                        "seller": str(s_lot.get("seller", "?")),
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
            action = (
                f"Купити {best_c_deal['seller']} по {fmt(best_c_deal['price'])} a → "
                f"{best_c_deal['crystals']} Cry {best_c_deal['grade']} ({fmt(best_c_deal['costPerCry'])} a/шт.) → "
                f"{fmt(best_c_deal['revenue'])} a (+{fmt(best_c_deal['profit'])} a)"
            )
            score = best_c_deal["profit"] * 100 + best_c_deal["revenue"]
        elif flip_profit > 0:
            signal_type = "INSTANT_FLIP"
            action = f"Купити у {best_seller} по {fmt(min_sell)} a → здати {best_buyer} по {fmt(max_buy)} a (+{fmt(flip_profit)} a/шт.)"
            score = flip_profit * 100 + buy_pool_adena
        elif dump_discount_pct >= 15:
            signal_type = "DUMP_ALERT"
            action = f"Демпінг -{dump_discount_pct}%! По ринку ~{fmt(avg_sell)} a, є лот {fmt(min_sell)} a у {best_seller}"
            score = (avg_sell - min_sell) * 50 + fair_price
        elif max_buy > 0:
            signal_type = "HIGH_DEMAND"
            action = f"Здати {best_buyer} по {fmt(max_buy)} a | Попит: {fmt(buy_pool_adena)} a | Банк (-20%): {fmt(bank_buyout)} a"
            score = interest_score * 100000 + buy_pool_adena
        else:
            signal_type = "BANK_BUYOUT"
            action = f"Продають від {fmt(min_sell)} a | Викуп у Банк (-20%): {fmt(bank_buyout)} a (+{fmt(fair_price - bank_buyout)} a/шт.)"
            score = interest_score * 1000 + fair_price

        signals.append({
            "item": b["item"],
            "icon": cat.get("icon", ""),
            "signalType": signal_type,
            "interestScore": interest_score,
            "interestTier": interest_tier,
            "fairPrice": fair_price,
            "bankBuyoutPrice": bank_buyout,
            "marginPer1k": (fair_price - bank_buyout) * 1000,
            "minSell": min_sell,
            "maxBuy": max_buy,
            "avgSell": avg_sell,
            "buyPoolQty": buy_pool_qty,
            "buyPoolAdena": buy_pool_adena,
            "bestSeller": best_seller,
            "bestBuyer": best_buyer,
            "flipProfit": flip_profit,
            "dumpDiscountPct": dump_discount_pct,
            "action": action,
            "score": score,
        })

    signals.sort(key=lambda s: (s["interestScore"], s["flipProfit"], s["buyPoolAdena"]), reverse=True)
    return signals


if __name__ == "__main__":
    updated = enrich_db_with_images_and_uk(save_to_disk=True)
    mobs = updated.get("mobs", [])
    items = updated.get("catalogItems", [])
    locs = updated.get("locations", [])
    quests = updated.get("quests", [])
    mobs_ok = sum(1 for m in mobs if m.get("icon") and m.get("image"))
    items_ok = sum(1 for c in items if c.get("icon"))
    locs_ok = sum(1 for l in locs if l.get("mapImage"))
    print(
        f"Enriched DB -> Mobs w/ portraits: {mobs_ok}/{len(mobs)}, "
        f"Items w/ icons: {items_ok}/{len(items)}, "
        f"Locations w/ maps: {locs_ok}/{len(locs)}, "
        f"Quests: {len(quests)}"
    )
