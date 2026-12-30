"""
LU4 Black (lu4-b-w-c) — Canonical Catalog Builder, Wiki Scraper & OCR Item Matcher

Builds and maintains the structured catalog of Items (matching Item Broker &
masterwork.wiki/lu4-b-w-c categories) and NPCs/Monsters (with Spoil, Drop, and
exact walking routes from town teleports), and ensures OCR captures map strictly
to canonical catalog items without polluting the database with OCR typos.
"""

from difflib import SequenceMatcher
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from lxml import html as lxml_html
import requests


APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "lu4_db.json")
WIKI_BASE = "https://masterwork.wiki/lu4-b-w-c"


CATALOG_ITEMS: List[Dict[str, Any]] = [
    # Currency
    {"id": 4037, "name": "MC (Master Coin)", "cat": "Currency", "grade": "Event", "npcPrice": 0, "aliases": ["MC", "Master Coin", "Coin of Luck", "COL"]},

    # Crafting / Materials (Item Broker -> Crafting tab + tier 2/3)
    {"id": 1864, "name": "Stem", "cat": "Crafting", "grade": "NG", "npcPrice": 100, "aliases": []},
    {"id": 1865, "name": "Varnish", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "aliases": []},
    {"id": 1866, "name": "Suede", "cat": "Crafting", "grade": "NG", "npcPrice": 300, "aliases": []},
    {"id": 1867, "name": "Animal Skin", "cat": "Crafting", "grade": "NG", "npcPrice": 150, "aliases": []},
    {"id": 1868, "name": "Thread", "cat": "Crafting", "grade": "NG", "npcPrice": 100, "aliases": []},
    {"id": 1869, "name": "Iron Ore", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "aliases": []},
    {"id": 1870, "name": "Coal", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "aliases": []},
    {"id": 1871, "name": "Charcoal", "cat": "Crafting", "grade": "NG", "npcPrice": 200, "aliases": []},
    {"id": 1872, "name": "Animal Bone", "cat": "Crafting", "grade": "NG", "npcPrice": 150, "aliases": []},
    {"id": 1873, "name": "Silver Nugget", "cat": "Crafting", "grade": "NG", "npcPrice": 500, "aliases": []},
    {"id": 1874, "name": "Oriharukon Ore", "cat": "Crafting", "grade": "NG", "npcPrice": 3000, "aliases": ["Oriharc", "Oriharukon"]},
    {"id": 1875, "name": "Stone of Purity", "cat": "Crafting", "grade": "NG", "npcPrice": 3000, "aliases": ["SOP", "SOP (Stone of Purity)"]},
    {"id": 1876, "name": "Mithril Ore", "cat": "Crafting", "grade": "NG", "npcPrice": 1000, "aliases": []},
    {"id": 1877, "name": "Adamantite Nugget", "cat": "Crafting", "grade": "NG", "npcPrice": 5000, "aliases": []},
    {"id": 1878, "name": "Braided Hemp", "cat": "Crafting", "grade": "NG", "npcPrice": 500, "aliases": []},
    {"id": 1879, "name": "Cokes", "cat": "Crafting", "grade": "NG", "npcPrice": 1200, "aliases": []},
    {"id": 1880, "name": "Steel", "cat": "Crafting", "grade": "NG", "npcPrice": 2000, "aliases": []},
    {"id": 1881, "name": "Coarse Bone Powder", "cat": "Crafting", "grade": "NG", "npcPrice": 1500, "aliases": ["CBP", "Coarse Bone Powder (CBP)"]},
    {"id": 1882, "name": "Leather", "cat": "Crafting", "grade": "NG", "npcPrice": 900, "aliases": []},
    {"id": 1884, "name": "Cord", "cat": "Crafting", "grade": "NG", "npcPrice": 325, "aliases": []},
    {"id": 1885, "name": "High-Grade Suede", "cat": "Crafting", "grade": "NG", "npcPrice": 2400, "aliases": []},
    {"id": 1887, "name": "Varnish of Purity", "cat": "Crafting", "grade": "NG", "npcPrice": 8100, "aliases": []},
    {"id": 1888, "name": "Synthetic Cokes", "cat": "Crafting", "grade": "NG", "npcPrice": 6600, "aliases": []},
    {"id": 1889, "name": "Compound Braid", "cat": "Crafting", "grade": "NG", "npcPrice": 3000, "aliases": []},
    {"id": 1890, "name": "Mithril Alloy", "cat": "Crafting", "grade": "NG", "npcPrice": 13100, "aliases": []},
    {"id": 1894, "name": "Crafted Leather", "cat": "Crafting", "grade": "NG", "npcPrice": 5700, "aliases": []},
    {"id": 1895, "name": "Metallic Fiber", "cat": "Crafting", "grade": "NG", "npcPrice": 700, "aliases": []},
    {"id": 4039, "name": "Mold Glue", "cat": "Crafting", "grade": "NG", "npcPrice": 6000, "aliases": []},
    {"id": 4040, "name": "Mold Lubricant", "cat": "Crafting", "grade": "NG", "npcPrice": 10000, "aliases": []},
    {"id": 4041, "name": "Mold Hardener", "cat": "Crafting", "grade": "NG", "npcPrice": 23000, "aliases": ["Mold Harden"]},
    {"id": 4042, "name": "Enria", "cat": "Crafting", "grade": "NG", "npcPrice": 12000, "aliases": []},
    {"id": 4043, "name": "Asofe", "cat": "Crafting", "grade": "NG", "npcPrice": 6000, "aliases": []},
    {"id": 4044, "name": "Thons", "cat": "Crafting", "grade": "NG", "npcPrice": 6000, "aliases": []},
    {"id": 5220, "name": "Metal Hardener", "cat": "Crafting", "grade": "NG", "npcPrice": 5000, "aliases": []},
    {"id": 5549, "name": "Metallic Thread", "cat": "Crafting", "grade": "NG", "npcPrice": 2000, "aliases": []},
    {"id": 1458, "name": "Crystal (D-Grade)", "cat": "Crafting", "grade": "D", "npcPrice": 650, "aliases": ["Cry D", "Crystal: D-Grade"]},
    {"id": 1459, "name": "Crystal (C-Grade)", "cat": "Crafting", "grade": "C", "npcPrice": 3000, "aliases": ["Cry C", "Crystal: C-Grade"]},
    {"id": 1460, "name": "Crystal (B-Grade)", "cat": "Crafting", "grade": "B", "npcPrice": 9000, "aliases": ["Cry B", "Crystal: B-Grade"]},
    {"id": 1461, "name": "Crystal (A-Grade)", "cat": "Crafting", "grade": "A", "npcPrice": 15000, "aliases": ["Cry A", "Crystal: A-Grade"]},
    {"id": 1462, "name": "Crystal (S-Grade)", "cat": "Crafting", "grade": "S", "npcPrice": 25000, "aliases": ["Cry S", "Crystal: S-Grade"]},

    # Alchemy / Reagent Caches (real LU4 IDs & exact Tiers — NEVER alias across tiers!)
    {"id": 39455, "name": "Ashen Reagent Cache Tier D", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
    {"id": 39456, "name": "Argent Reagent Cache Tier C", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
    {"id": 39457, "name": "Lunar Reagent Cache Tier B", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
    {"id": 39458, "name": "Gilded Reagent Cache Tier A", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},
    {"id": 39459, "name": "Aetheric Reagent Cache Tier S", "cat": "Alchemy", "grade": "NG", "npcPrice": 0, "aliases": []},

    # Supplies
    {"id": 734, "name": "Haste Potion", "cat": "Supplies", "grade": "NG", "npcPrice": 1200, "aliases": []},
    {"id": 1374, "name": "Greater Haste Potion", "cat": "Supplies", "grade": "NG", "npcPrice": 4000, "aliases": []},
    {"id": 1463, "name": "Soulshot: D-grade", "cat": "Supplies", "grade": "D", "npcPrice": 10, "aliases": ["SSD", "Soulshot (D-Grade)", "Крафт D/C Соски & Ресурси"]},
    {"id": 1464, "name": "Soulshot: C-grade", "cat": "Supplies", "grade": "C", "npcPrice": 15, "aliases": ["SSC", "Soulshot (C-Grade)"]},
    {"id": 9910, "name": "Proof of Loyalty", "cat": "Supplies", "grade": "NG", "npcPrice": 0, "aliases": ["Proof of Loyalt"]},
    {"id": 9001, "name": "Скриня C-Grade", "cat": "Supplies", "grade": "C", "npcPrice": 0, "aliases": ["Скриньки C-Grade", "Chest C-Grade"]},
    {"id": 9002, "name": "Скриня 777", "cat": "Supplies", "grade": "NG", "npcPrice": 0, "aliases": ["Chest 777"]},

    # Recipe
    {"id": 1817, "name": "Recipe: Leather", "cat": "Recipe", "grade": "NG", "npcPrice": 400, "aliases": []},
    {"id": 1818, "name": "Recipe: Cord", "cat": "Recipe", "grade": "NG", "npcPrice": 400, "aliases": []},
    {"id": 2135, "name": "Recipe: High-Grade Suede", "cat": "Recipe", "grade": "NG", "npcPrice": 3200, "aliases": []},
    {"id": 1825, "name": "Recipe: Oriharukon", "cat": "Recipe", "grade": "NG", "npcPrice": 5000, "aliases": []},
    {"id": 1804, "name": "Recipe: Soulshot (D-Grade)", "cat": "Recipe", "grade": "D", "npcPrice": 2500, "aliases": []},
    {"id": 1805, "name": "Recipe: Soulshot (C-Grade)", "cat": "Recipe", "grade": "C", "npcPrice": 12000, "aliases": []},
    {"id": 1806, "name": "Recipe: Soulshot (B-Grade)", "cat": "Recipe", "grade": "B", "npcPrice": 30000, "aliases": []},
    {"id": 1807, "name": "Recipe: Soulshot (A-Grade)", "cat": "Recipe", "grade": "A", "npcPrice": 80000, "aliases": []},
    {"id": 2152, "name": "Recipe: Piece Bone Breastplate", "cat": "Recipe", "grade": "D", "npcPrice": 2800, "aliases": []},

    # Keys / Craft Parts
    {"id": 1933, "name": "Leather Gloves Lining", "cat": "Keys", "grade": "D", "npcPrice": 600, "aliases": []},
    {"id": 1934, "name": "Leather Stockings Pattern", "cat": "Keys", "grade": "D", "npcPrice": 550, "aliases": []},
    {"id": 2013, "name": "Forest Bow Shaft", "cat": "Keys", "grade": "NG", "npcPrice": 450, "aliases": []},
    {"id": 5495, "name": "DC / TM Keys & Rec", "cat": "Keys", "grade": "A", "npcPrice": 50000, "aliases": ["DC Keys / Rec", "TM Keys / Rec"]},

    # Enchant
    {"id": 956, "name": "Scroll: Enchant Armor (D)", "cat": "Enchant", "grade": "D", "npcPrice": 60000, "aliases": ["EAD", "Dx", "Scroll: Enchant Armor (D-Grade)"]},
    {"id": 955, "name": "Scroll: Enchant Weapon (D)", "cat": "Enchant", "grade": "D", "npcPrice": 150000, "aliases": ["EWD", "Scroll: Enchant Weapon (D-Grade)"]},
    {"id": 952, "name": "Scroll: Enchant Armor (C)", "cat": "Enchant", "grade": "C", "npcPrice": 180000, "aliases": ["EAC", "Scroll: Enchant Armor (C-Grade)"]},
    {"id": 951, "name": "Scroll: Enchant Weapon (C)", "cat": "Enchant", "grade": "C", "npcPrice": 450000, "aliases": ["EWC", "Scroll: Enchant Weapon (C-Grade)"]},
    {"id": 948, "name": "Scroll: Enchant Armor (B)", "cat": "Enchant", "grade": "B", "npcPrice": 400000, "aliases": ["EAB", "Bx", "Scroll: Enchant Armor (B-Grade)"]},
    {"id": 947, "name": "Scroll: Enchant Weapon (B)", "cat": "Enchant", "grade": "B", "npcPrice": 1200000, "aliases": ["EWB", "Scroll: Enchant Weapon (B-Grade)"]},
    {"id": 730, "name": "Scroll: Enchant Armor (A)", "cat": "Enchant", "grade": "A", "npcPrice": 800000, "aliases": ["EAA", "Scroll: Enchant Armor (A-Grade)"]},
    {"id": 729, "name": "Scroll: Enchant Weapon (A)", "cat": "Enchant", "grade": "A", "npcPrice": 2500000, "aliases": ["EWA", "Scroll: Enchant Weapon (A-Grade)"]},

    # Weapon / Armor / Accessory
    {"id": 356, "name": "Full Plate Set +6", "cat": "Armor", "grade": "C", "npcPrice": 0, "aliases": ["Full Plate Set", "FP +6"]},
    {"id": 98, "name": "Dwarven Hammer +6", "cat": "Weapon", "grade": "C", "npcPrice": 0, "aliases": ["Dwarven Hammer"]},
    {"id": 79, "name": "Damascus", "cat": "Weapon", "grade": "B", "npcPrice": 0, "aliases": ["Sword of Damascus"]},
    {"id": 234, "name": "Demon's Dagger", "cat": "Weapon", "grade": "B", "npcPrice": 0, "aliases": []},
    {"id": 258, "name": "Cestus", "cat": "Weapon", "grade": "NG", "npcPrice": 32500, "aliases": []},
    {"id": 2411, "name": "Brigandine Helmet", "cat": "Armor", "grade": "D", "npcPrice": 85000, "aliases": []},
    {"id": 862, "name": "Majestic Ring", "cat": "Accessory", "grade": "A", "npcPrice": 0, "aliases": ["MJ Ring"]},
]


CATALOG_MOBS: List[Dict[str, Any]] = [
    # ---- GLUDIO ----
    {
        "id": 20026, "mob": "Ruin Zombie", "lvl": 15, "race": "Undead", "region": "Gludio",
        "loc": "Ruins of Agony (Глудіо)",
        "route": "Телепорт із Глудіо → Ruins of Agony. Від точки прильоту йдіть усередину руїн на південь/схід; моби стоять поодинці, неагресивні.",
        "aggressive": False, "respawn": "17 сек", "hp": 374, "mp": 150,
        "spoil": [
            {"item": "Varnish", "chance": 0.307, "avgQty": 1},
            {"item": "Leather Stockings Pattern", "chance": 0.152, "avgQty": 1},
            {"item": "Suede", "chance": 0.42, "avgQty": 1},
        ],
        "drop": [
            {"item": "Adena", "chance": 0.70, "avgQty": 162},
            {"item": "Zombie Head (Grim Collector)", "chance": 0.45, "avgQty": 1},
        ],
        "baseKillsPerHour": 115, "adenaDrop": 162,
        "noPaTip": "Топ-спот для старту без ПА: неагресивні, падають трави (Herbs) HP/MP + Varnish (950а скуповування у Глудіо!) + квест Grim Collector.",
        "wiki": f"{WIKI_BASE}/npc/20026-ruin-zombie",
    },
    {
        "id": 20029, "mob": "Ruin Zombie Leader", "lvl": 16, "race": "Undead", "region": "Gludio",
        "loc": "Ruins of Agony (Глудіо)",
        "route": "Телепорт із Глудіо → Ruins of Agony. Ходить у центрі руїн поруч зі звичайними Ruin Zombie (агресивний).",
        "aggressive": True, "respawn": "17 сек", "hp": 412, "mp": 165,
        "spoil": [
            {"item": "Suede", "chance": 0.48, "avgQty": 1},
            {"item": "Varnish", "chance": 0.35, "avgQty": 1},
            {"item": "Thread", "chance": 0.50, "avgQty": 1},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 185}],
        "baseKillsPerHour": 108, "adenaDrop": 185,
        "noPaTip": "Добре поєднується в одній кімнаті з Ruin Zombie; падають трави (Herbs).",
        "wiki": f"{WIKI_BASE}/npc/20029-ruin-zombie-leader",
    },
    {
        "id": 20035, "mob": "Skeleton Tracker", "lvl": 17, "race": "Undead", "region": "Gludio",
        "loc": "Ruins of Agony (Глудіо)",
        "route": "Телепорт із Глудіо → Ruins of Agony. Тримайтесь західної та центральної частини руїн, між кам'яними стінами.",
        "aggressive": False, "respawn": "17 сек", "hp": 455, "mp": 190,
        "spoil": [
            {"item": "Thread", "chance": 0.590587, "avgQty": 1},
            {"item": "Leather Gloves Lining", "chance": 0.193636, "avgQty": 1},
            {"item": "Recipe: High-Grade Suede", "chance": 0.059059, "avgQty": 1},
        ],
        "drop": [
            {"item": "Adena", "chance": 0.70, "avgQty": 210},
            {"item": "Skeleton Bones (Grim Collector)", "chance": 0.50, "avgQty": 1},
        ],
        "baseKillsPerHour": 105, "adenaDrop": 210,
        "noPaTip": "Підтверджено з вікна гри! Неагресивні, дають 59% Thread, шматки D-рукавиць і кістки на Grim Collector.",
        "wiki": f"{WIKI_BASE}/npc/20035-skeleton-tracker",
    },
    {
        "id": 20042, "mob": "Skeleton Tracker Leader", "lvl": 18, "race": "Undead", "region": "Gludio",
        "loc": "Ruins of Agony (Глудіо)",
        "route": "Телепорт із Глудіо → Ruins of Agony. Глибина руїн (агресивний, тримається серед звичайних Skeleton Tracker).",
        "aggressive": True, "respawn": "17 сек", "hp": 483, "mp": 214,
        "exp": 518, "sp": 52, "pAtk": 57, "mAtk": 30, "pDef": 83, "mDef": 67, "acc": 51, "evasion": 45,
        "weakness": "Blunt / Holy", "skills": ["Undead", "Blunt Vulnerability", "Poison Attack"],
        "alchemyCache": "Argent Reagent Cache Tier A/B",
        "spoil": [
            {"item": "Haste Potion", "chance": 0.034442, "avgQty": 1},
            {"item": "Forest Bow Shaft", "chance": 0.00446, "avgQty": 1},
        ],
        "drop": [
            {"item": "Animal Bone", "chance": 0.18, "avgQty": 1},
            {"item": "Animal Skin", "chance": 0.14, "avgQty": 1},
            {"item": "Leather", "chance": 0.05, "avgQty": 1},
        ],
        "baseKillsPerHour": 98, "adenaDrop": 235,
        "noPaTip": "Увага (Lu4: B-W-C): у лідера слабкий спойл (лише Haste Potion 3.44% і Forest Bow Shaft 0.446%). Краще спойлити звичайних Skeleton Tracker Lv.17 або Ruin Zombie Lv.15!",
        "wiki": f"{WIKI_BASE}/npc/20042-skeleton-tracker-leader",
        "lu4Click": "https://lu4.click/mobs/20042-skeleton-tracker-leader/",
    },
    {
        "id": 20462, "mob": "Cave Blade Spider", "lvl": 17, "race": "Bug / Insect", "region": "Gludio",
        "loc": "Elven Ruins (Talking Island / Глудіо)",
        "route": "Телепорт у Talking Island → Elven Ruins (або морем із Глудіо). Середні кімнати підземелля; агресивний, бити по одному!",
        "aggressive": True, "respawn": "18 сек", "hp": 462, "mp": 180,
        "exp": 515, "sp": 22, "pAtk": 52, "mAtk": 25, "pDef": 79, "mDef": 61, "acc": 49, "evasion": 43,
        "weakness": "Fire / Blunt", "skills": ["Insect", "Bleed / Slash", "Aggressive"],
        "alchemyCache": "Argent Reagent Cache Tier B",
        "spoil": [
            {"item": "Animal Bone", "chance": 0.45, "avgQty": 1},
            {"item": "Varnish", "chance": 0.34, "avgQty": 1},
            {"item": "Recipe: Piece Bone Breastplate", "chance": 0.06, "avgQty": 1},
        ],
        "drop": [
            {"item": "Adena", "chance": 0.70, "avgQty": 195},
            {"item": "Animal Skin", "chance": 0.22, "avgQty": 1},
            {"item": "Animal Bone", "chance": 0.18, "avgQty": 1},
            {"item": "Cestus", "chance": 0.0005, "avgQty": 1},
        ],
        "baseKillsPerHour": 96, "adenaDrop": 195,
        "noPaTip": "Чудовий спойл Animal Bone + Varnish! Агресивний, тримайтесь входу в кімнату без паровозів.",
        "wiki": f"{WIKI_BASE}/npc/20462-cave-blade-spider",
        "lu4Click": "https://lu4.click/mobs/20462-cave-blade-spider/",
    },
    {
        "id": 20017, "mob": "Vuku Orc Fighter", "lvl": 17, "race": "Humanoid", "region": "Gludio",
        "loc": "Windmill Hill (Південь від Глудіо)",
        "route": "Вийти пішки через південні ворота Глудіо прямо на пагорб біля вітряка (Windmill Hill) — без витрат на телепорт!",
        "aggressive": False, "respawn": "18 сек", "hp": 440, "mp": 170,
        "spoil": [
            {"item": "Animal Skin", "chance": 0.48, "avgQty": 1.5},
            {"item": "Animal Bone", "chance": 0.35, "avgQty": 1.2},
            {"item": "Stem", "chance": 0.25, "avgQty": 2},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 190}],
        "baseKillsPerHour": 112, "adenaDrop": 190,
        "noPaTip": "Дуже вигідно при дорогій скупці Animal Bone (до 1,444а у veSPa!) і близько до ринку Глудіо.",
        "wiki": f"{WIKI_BASE}/npc/20017-vuku-orc-fighter",
    },
    {
        "id": 20051, "mob": "Ruins Spartoi", "lvl": 21, "race": "Undead", "region": "Gludio",
        "loc": "Ruins of Despair (Глудіо)",
        "route": "Телепорт із Глудіо → Ruins of Despair. Пройти 100м на схід углиб руїн; тримайтесь краю, щоб не агрити натовп.",
        "aggressive": True, "respawn": "20 сек", "hp": 585, "mp": 220,
        "spoil": [
            {"item": "Animal Bone", "chance": 0.56, "avgQty": 1.5},
            {"item": "Coal", "chance": 0.38, "avgQty": 1},
            {"item": "Varnish", "chance": 0.30, "avgQty": 1},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 245}],
        "baseKillsPerHour": 95, "adenaDrop": 245,
        "noPaTip": "Топ-спот на 19–23 лвл: нежить (падають херби!) + одразу 3 дорогі ресурси (Bone, Coal, Varnish).",
        "wiki": f"{WIKI_BASE}/npc/20051-ruins-spartoi",
    },
    {
        "id": 20495, "mob": "Turek Orc Footman", "lvl": 26, "race": "Humanoid", "region": "Gludio",
        "loc": "Orc Barracks (Північ від Глудіо)",
        "route": "Телепорт із Глудіо → Orc Barracks (або пішки на північний захід від Глудіо). Соціальні — тягніть по 1 мобу!",
        "aggressive": False, "respawn": "20 сек", "hp": 770, "mp": 260,
        "spoil": [
            {"item": "Coal", "chance": 0.58, "avgQty": 2},
            {"item": "Charcoal", "chance": 0.45, "avgQty": 1.5},
            {"item": "Animal Bone", "chance": 0.42, "avgQty": 1.5},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 340}],
        "baseKillsPerHour": 88, "adenaDrop": 340,
        "noPaTip": "Найкраще місце під D-Grade для фарму Coal (950а) та Animal Bone (1,444а).",
        "wiki": f"{WIKI_BASE}/npc/20495-turek-orc-footman",
    },
    {
        "id": 20080, "mob": "Ant", "lvl": 32, "race": "Insect", "region": "Gludio",
        "loc": "Ant Nest (Wasteland / Глудіо)",
        "route": "Телепорт із Глудіо → Wasteland / Ant Nest. На вході та першому ярусі печери. Також потрібен для квесту 2-ї професії!",
        "aggressive": False, "respawn": "22 сек", "hp": 1080, "mp": 320,
        "spoil": [
            {"item": "Coarse Bone Powder", "chance": 0.16, "avgQty": 1},
            {"item": "Varnish", "chance": 0.52, "avgQty": 1.5},
            {"item": "Animal Bone", "chance": 0.55, "avgQty": 2},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 460}],
        "baseKillsPerHour": 82, "adenaDrop": 460,
        "noPaTip": "Швидкий фарм CBP і кісток для D/C-грейду + підготовка до Trial of the Guildsman.",
        "wiki": f"{WIKI_BASE}/npc/20080-ant",
    },

    # ---- DION ----
    {
        "id": 20476, "mob": "Enku Orc Shaman", "lvl": 20, "race": "Humanoid", "region": "Dion",
        "loc": "Околиці Діона (Plains of Dion)",
        "route": "Телепорт із Діона → Plains of Dion (північно-західний схил). Тонкі по ХП маги — падають із 3–4 ударів.",
        "aggressive": False, "respawn": "18 сек", "hp": 510, "mp": 280,
        "spoil": [
            {"item": "Varnish", "chance": 0.45, "avgQty": 1.4},
            {"item": "Animal Skin", "chance": 0.40, "avgQty": 1.5},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 260}],
        "baseKillsPerHour": 98, "adenaDrop": 260,
        "noPaTip": "Швидкий вихід Varnish у соло без бафера (маги мають мало P.Def).",
        "wiki": f"{WIKI_BASE}/npc/20476-enku-orc-shaman",
    },
    {
        "id": 20200, "mob": "Monster Eye Destroyer", "lvl": 29, "race": "Magical", "region": "Dion",
        "loc": "Execution Grounds (Діон)",
        "route": "Телепорт із Діона → Execution Grounds. Підніміться сходами на плато — літають між зомбі та големами.",
        "aggressive": False, "respawn": "20 сек", "hp": 910, "mp": 310,
        "spoil": [
            {"item": "Coarse Bone Powder", "chance": 0.14, "avgQty": 1},
            {"item": "Varnish", "chance": 0.46, "avgQty": 1.5},
            {"item": "Iron Ore", "chance": 0.40, "avgQty": 1.5},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 410}],
        "baseKillsPerHour": 80, "adenaDrop": 410,
        "noPaTip": "Прямий спойл дорогого Coarse Bone Powder (CBP).",
        "wiki": f"{WIKI_BASE}/npc/20200-monster-eye-destroyer",
    },
    {
        "id": 20232, "mob": "Marsh Stakato Soldier", "lvl": 34, "race": "Humanoid", "region": "Dion",
        "loc": "Cruma Marshlands (Діон)",
        "route": "Телепорт із Діона → Cruma Marshlands. Від точки прильоту навколо болота до входу в Cruma Tower.",
        "aggressive": False, "respawn": "22 сек", "hp": 1190, "mp": 350,
        "spoil": [
            {"item": "Stone of Purity", "chance": 0.055, "avgQty": 1},
            {"item": "Thread", "chance": 0.62, "avgQty": 2},
            {"item": "Cokes", "chance": 0.18, "avgQty": 1},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 520}],
        "baseKillsPerHour": 76, "adenaDrop": 520,
        "noPaTip": "Один із перших спотів, де спойлиться дорогий Stone of Purity (SOP).",
        "wiki": f"{WIKI_BASE}/npc/20232-marsh-stakato-soldier",
    },

    # ---- GIRAN ----
    {
        "id": 20552, "mob": "Fettered Soul", "lvl": 38, "race": "Undead", "region": "Giran",
        "loc": "Death Pass (Гіран)",
        "route": "Телепорт із Гірана → Death Pass (або Dragon Valley вхід). Тримайтесь дороги в ущелині; нежить — падають трави (Herbs)!",
        "aggressive": False, "respawn": "22 сек", "hp": 1410, "mp": 400,
        "spoil": [
            {"item": "Stone of Purity", "chance": 0.065, "avgQty": 1},
            {"item": "Coarse Bone Powder", "chance": 0.22, "avgQty": 1},
            {"item": "Varnish", "chance": 0.45, "avgQty": 2},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 650}],
        "baseKillsPerHour": 75, "adenaDrop": 650,
        "noPaTip": "Найкращий спот 36–41 лвл без ПА: трави (Herbs) на ХП/МП + SOP + CBP.",
        "wiki": f"{WIKI_BASE}/npc/20552-fettered-soul",
    },
    {
        "id": 20553, "mob": "Windsus", "lvl": 39, "race": "Beast", "region": "Giran",
        "loc": "Death Pass (Гіран)",
        "route": "Телепорт із Гірана → Death Pass, спуститися в долину поруч із Fettered Soul та Grandis.",
        "aggressive": False, "respawn": "22 сек", "hp": 1480, "mp": 390,
        "spoil": [
            {"item": "Mithril Ore", "chance": 0.35, "avgQty": 1},
            {"item": "Leather", "chance": 0.22, "avgQty": 1},
            {"item": "Animal Skin", "chance": 0.65, "avgQty": 2},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 690}],
        "baseKillsPerHour": 72, "adenaDrop": 690,
        "noPaTip": "Відмінний фарм Mithril Ore (1,456а) та Leather (2,222а) за цінами Глудіо.",
        "wiki": f"{WIKI_BASE}/npc/20553-windsus",
    },

    # ---- OREN ----
    {
        "id": 20585, "mob": "Timak Orc Soldier", "lvl": 44, "race": "Humanoid", "region": "Oren",
        "loc": "Timak Outpost (Орен)",
        "route": "Телепорт із Орена → Timak Outpost (південний захід від Орена). Потрібне мінімум C-Grade спорядження і соски.",
        "aggressive": True, "respawn": "25 сек", "hp": 1820, "mp": 450,
        "spoil": [
            {"item": "Enria", "chance": 0.035, "avgQty": 1},
            {"item": "Asofe", "chance": 0.055, "avgQty": 1},
            {"item": "Varnish of Purity", "chance": 0.08, "avgQty": 1},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 850}],
        "baseKillsPerHour": 62, "adenaDrop": 850,
        "noPaTip": "Високомаржинальний спойл Enria (20,000а) та Asofe (15,000а).",
        "wiki": f"{WIKI_BASE}/npc/20585-timak-orc-soldier",
    },
    {
        "id": 20572, "mob": "Tarlk Bugbear Warrior", "lvl": 49, "race": "Humanoid", "region": "Oren",
        "loc": "Ivory Tower Crater / Околиці Орена",
        "route": "Телепорт із Орена → Ivory Tower, спуститися в кратер або йти на північний край лісу.",
        "aggressive": True, "respawn": "25 сек", "hp": 2180, "mp": 500,
        "spoil": [
            {"item": "Mold Hardener", "chance": 0.015, "avgQty": 1},
            {"item": "Thons", "chance": 0.05, "avgQty": 1},
            {"item": "Mithril Alloy", "chance": 0.09, "avgQty": 1},
        ],
        "drop": [{"item": "Adena", "chance": 0.70, "avgQty": 1050}],
        "baseKillsPerHour": 56, "adenaDrop": 1050,
        "noPaTip": "Спойл Mold Hardener (на ринку Глудіо вже по 175,000а за штуку!).",
        "wiki": f"{WIKI_BASE}/npc/20572-tarlk-bugbear-warrior",
    },
]


def _normalize_text(s: str) -> str:
    """Normalize item title while STRICTLY preserving Tier/Grade letters (e.g. 'Tier D', '(C-Grade)', '(D)')."""
    cleaned = re.sub(r"\(\s*[\d.,]+\s*\)$", "", str(s or "").strip())
    # Strip trailing standalone grade badge ONLY when NOT preceded by Tier/Grade/Rank/Class/Type/Mark/Stage/Part/Key
    cleaned = re.sub(
        r"(?<!\btier)(?<!\bgrade)(?<!\brank)(?<!\bclass)(?<!\btype)(?<!\bmark)(?<!\bstage)(?<!\bpart)(?<!\bkey)\s+\[\s*(?:NG|D|C|B|A|S)\s*\]\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip().lower()


_QUAL_TIER_RE = re.compile(r"\btier\s+([a-z0-9]+)\b", re.IGNORECASE)
_QUAL_GRADE_RE = re.compile(
    r"(?:\b([dcbas]|ng)\s*-\s*grade\b|\bgrade\s+([dcbas0-9]+)\b|\(\s*([dcbas])\s*(?:-\s*grade)?\s*\))",
    re.IGNORECASE,
)
_QUAL_LVL_RE = re.compile(r"\b(?:lv\.?|lvl\.?|level)\s*(\d+)\b", re.IGNORECASE)
_QUAL_RARITY_RE = re.compile(
    r"\b(common|uncommon|rare|epic|superior|top-grade|high-grade|mid-grade|low-grade)\b",
    re.IGNORECASE,
)
_QUAL_FAMILY_RE = re.compile(r"\b(ashen|argent|lunar|gilded|aetheric)\b", re.IGNORECASE)
_QUAL_KIND_RE = re.compile(r"\b(weapon|armor|soulshot|spiritshot|blessed\s+spiritshot)\b", re.IGNORECASE)
_QUAL_ENCHANT_RE = re.compile(r"(?:^|\s)\+(\d+)\b")
_STEM_BOILERPLATE_RE = re.compile(
    r"\b(?:recipe|scroll|enchant|blessed|sealed|potion|elixir|reagent|cache|tier|grade|of|the)\b",
    re.IGNORECASE,
)


def _extract_item_qualifiers(text: str) -> Dict[str, str]:
    """Extract strict discriminating qualifiers (tier, grade, family, kind, level, rarity, blessed, sealed, enchant)."""
    low = str(text or "").strip().lower()
    tier_m = _QUAL_TIER_RE.search(low)
    grade_m = _QUAL_GRADE_RE.search(low)
    lvl_m = _QUAL_LVL_RE.search(low)
    rar_m = _QUAL_RARITY_RE.search(low)
    fam_m = _QUAL_FAMILY_RE.search(low)
    kind_m = _QUAL_KIND_RE.search(low)
    ench_m = _QUAL_ENCHANT_RE.search(low)
    grade_val = ""
    if grade_m:
        grade_val = (grade_m.group(1) or grade_m.group(2) or grade_m.group(3) or "").lower()
    return {
        "tier": tier_m.group(1).lower() if tier_m else "",
        "grade": grade_val,
        "family": fam_m.group(1).lower() if fam_m else "",
        "kind": re.sub(r"\s+", " ", kind_m.group(1).lower()) if kind_m else "",
        "level": lvl_m.group(1) if lvl_m else "",
        "rarity": rar_m.group(1).lower() if rar_m else "",
        "blessed": "blessed" if re.search(r"\bblessed\b", low) else "",
        "sealed": "sealed" if re.search(r"\bsealed\b", low) else "",
        "enchant": ench_m.group(1) if ench_m else "",
    }


def _qualifiers_compatible(raw_q: Dict[str, str], cand_q: Dict[str, str], allow_prefix_missing: bool = False) -> bool:
    """
    Prevent cross-tier / cross-grade / cross-family / blessed-vs-normal mismatches during prefix & fuzzy matching.
    E.g. 'Argent Reagent Cache Tier D' MUST NEVER match 'Ashen Reagent Cache Tier D' or 'Argent Reagent Cache Tier C'.
    """
    for key in ("tier", "grade", "family", "kind", "level", "rarity", "blessed", "sealed", "enchant"):
        rv = raw_q.get(key, "")
        cv = cand_q.get(key, "")
        if rv == cv:
            continue
        # On prefix matches where OCR clipped the tail, raw may lack trailing grade/level ONLY if no competing sibling
        if allow_prefix_missing and not rv and key in ("grade", "level"):
            continue
        return False
    return True


def _core_stem(text: str) -> str:
    s = _STEM_BOILERPLATE_RE.sub(" ", str(text or "").lower())
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def match_catalog_item(
    raw_name: str, catalog_items: Optional[List[Dict[str, Any]]] = None
) -> Optional[Dict[str, Any]]:
    """
    Strictly map a raw OCR/input item string to a canonical item in `catalog_items`.
    NEVER cross-matches across Tiers (Tier D vs Tier C vs Tier A), Grades ((D) vs (A)),
    Levels, Rarities, or Blessed/Sealed variants, and rejects ambiguous clipped prefixes.
    """
    items = catalog_items if catalog_items is not None else CATALOG_ITEMS
    cleaned = _normalize_text(raw_name)
    if len(cleaned) < 2:
        return None

    # Ignore obvious UI button / junk strings
    ui_noise = {
        "refresh", "itetl", "item", "items", "cancel", "search", "for sale",
        "items on sale", "adena", "weight", "purchase list", "all", "ok",
        "private store", "<private store", "private store - sell", "private store - buy",
    }
    if cleaned in ui_noise or "private store" in cleaned:
        return None

    # 1. Exact match on canonical name or alias
    for item in items:
        if cleaned == str(item.get("name") or "").strip().lower():
            return item
        for al in item.get("aliases", []):
            if cleaned == str(al or "").strip().lower():
                return item

    raw_q = _extract_item_qualifiers(cleaned)

    # 2. Unambiguous prefix match (for truncated tooltip titles >= 5 chars)
    # Never guess if multiple distinct items share the same clipped prefix (e.g. 'Argent Reagent Cache Tie')!
    if len(cleaned) >= 5:
        prefix_matches: List[Dict[str, Any]] = []
        seen_names = set()
        for item in items:
            cname = str(item.get("name") or "").strip().lower()
            if not cname:
                continue
            cand_q = _extract_item_qualifiers(cname)
            hit = False
            if cname.startswith(cleaned) and _qualifiers_compatible(raw_q, cand_q, allow_prefix_missing=True):
                hit = True
            else:
                for al in item.get("aliases", []):
                    al_low = str(al or "").strip().lower()
                    if al_low.startswith(cleaned) and _qualifiers_compatible(
                        raw_q, _extract_item_qualifiers(al_low), allow_prefix_missing=True
                    ):
                        hit = True
                        break
            if hit and cname not in seen_names:
                seen_names.add(cname)
                prefix_matches.append(item)
        if len(prefix_matches) == 1:
            return prefix_matches[0]
        if len(prefix_matches) > 1:
            # Ambiguous prefix across tiers/grades/items -> refuse to misclassify!
            return None

    # 3. High-confidence fuzzy match (>= 0.88) strictly guarded by Tier/Grade/Family/Blessed & core-stem similarity
    best_item: Optional[Dict[str, Any]] = None
    best_score = 0.0
    raw_stem = _core_stem(cleaned)
    for item in items:
        cname = str(item.get("name") or "").strip().lower()
        if not cname:
            continue
        candidates = [cname] + [str(a or "").strip().lower() for a in item.get("aliases", []) if a]
        for cand in candidates:
            if not _qualifiers_compatible(raw_q, _extract_item_qualifiers(cand), allow_prefix_missing=False):
                continue
            score = SequenceMatcher(None, cleaned, cand).ratio()
            if score >= 0.88 and score > best_score:
                cand_stem = _core_stem(cand)
                if raw_stem and cand_stem and SequenceMatcher(None, raw_stem, cand_stem).ratio() < 0.78:
                    continue
                best_score = score
                best_item = item
    if best_score >= 0.88:
        return best_item

    return None


def normalize_market_entries(
    raw_entries: List[Dict[str, Any]], catalog_items: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    """
    Clean existing marketData: map every entry strictly to a canonical catalog item,
    drop OCR junk, and deduplicate by (canonical_item, type, seller).
    """
    items = catalog_items if catalog_items is not None else CATALOG_ITEMS
    dedup: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    ordered: List[Dict[str, Any]] = []

    for entry in raw_entries:
        matched = match_catalog_item(str(entry.get("item", "")), items)
        if not matched:
            continue
        canon_name = matched["name"]
        t_type = entry.get("type", "Sell")
        seller = str(entry.get("seller", "GludioShop")).strip() or "GludioShop"
        key = (canon_name.lower(), t_type, seller.lower())
        normalized = {
            "id": int(entry.get("id") or int(time.time() * 1000)),
            "item": canon_name,
            "cat": matched["cat"],
            "type": t_type,
            "price": int(entry.get("price", 0)),
            "qty": int(entry.get("qty", 1)),
            "seller": seller,
            "note": str(entry.get("note", "Глудіо")),
        }
        if key not in dedup:
            dedup[key] = normalized
            ordered.append(normalized)
        else:
            # Keep the higher-confidence / more specific seller note if updated
            existing = dedup[key]
            if int(normalized["price"]) > 0 and existing["price"] <= 0:
                existing["price"] = normalized["price"]

    return ordered


def try_scrape_wiki_catalog(timeout: int = 8) -> Dict[str, Any]:
    """
    Attempt live fetch from https://masterwork.wiki/lu4-b-w-c/ to discover any
    additional NPC or Item links/updates. Safely degrades if offline/blocked.
    """
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0"}
    discovered = {"npcs": 0, "items": 0, "status": "ok"}
    try:
        for path in ("/lu4-b-w-c/npcs", "/lu4-b-w-c/items", "/lu4-b-w-c/posts"):
            r = requests.get(f"https://masterwork.wiki{path}", headers=headers, timeout=timeout)
            if r.status_code == 200:
                tree = lxml_html.fromstring(r.text)
                links = tree.xpath("//a[@href]/@href")
                discovered["npcs"] += sum(1 for l in links if "/npc/" in l)
                discovered["items"] += sum(1 for l in links if "/item/" in l)
    except Exception as exc:
        discovered["status"] = f"offline_fallback ({exc})"
    return discovered


def _enrich_mob_defaults(m: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure every mob carries complete lu4.click-style stat fields."""
    lvl = int(m.get("lvl", 17))
    slug = re.sub(r"[^a-z0-9]+", "-", str(m.get("mob", "mob")).lower()).strip("-")
    mob_id = int(m.get("id", 20000))
    race = str(m.get("race", "Monster"))
    m.setdefault("loc", "Gludio")
    m.setdefault("exp", lvl * 28)
    m.setdefault("sp", lvl * 3)
    m.setdefault("pAtk", lvl * 3 + 5)
    m.setdefault("mAtk", lvl * 2)
    m.setdefault("pDef", lvl * 4 + 12)
    m.setdefault("mDef", lvl * 3 + 10)
    m.setdefault("acc", lvl + 33)
    m.setdefault("evasion", lvl + 27)
    m.setdefault("atkSpd", 253)
    m.setdefault("moveSpd", 110 if not m.get("aggressive") else 135)
    m.setdefault("weakness", "Blunt / Holy" if "undead" in race.lower() else ("Fire / Blunt" if "bug" in race.lower() else "Standard"))
    m.setdefault("skills", [race, "Aggressive" if m.get("aggressive") else "Passive"])
    m.setdefault("alchemyCache", "Lunar / Argent Reagent Cache")
    m.setdefault("lu4Click", f"https://lu4.click/mobs/{mob_id}-{slug}/")
    return m


def rebuild_and_save_db(attempt_live_scrape: bool = False) -> Dict[str, Any]:
    """Load lu4_db.json, install canonical catalogItems & mobs, and normalize marketData."""
    current: Dict[str, Any] = {}
    if os.path.exists(DB_PATH):
        with open(DB_PATH, "r", encoding="utf-8") as fh:
            current = json.load(fh)

    scrape_report = try_scrape_wiki_catalog() if attempt_live_scrape else {"status": "local_catalog"}
    cleaned_market = normalize_market_entries(current.get("marketData", []), CATALOG_ITEMS)

    # Merge any user-customized mobs into CATALOG_MOBS by mob name
    mobs_by_name: Dict[str, Dict[str, Any]] = {m["mob"].lower(): _enrich_mob_defaults(dict(m)) for m in CATALOG_MOBS}
    for custom in current.get("mobs", []):
        cname = str(custom.get("mob", "")).lower()
        if cname and cname not in mobs_by_name:
            mobs_by_name[cname] = _enrich_mob_defaults(dict(custom))

    updated_db = {
        "version": 3,
        "server": "LU4 Black (lu4-b-w-c)",
        "wikiBase": f"{WIKI_BASE}/posts",
        "scrapeStatus": scrape_report,
        "catalogItems": CATALOG_ITEMS,
        "marketData": cleaned_market,
        "mobs": list(mobs_by_name.values()),
        "promos": current.get("promos", []),
        "questProgress": current.get("questProgress", {}),
        "clanBasket": current.get("clanBasket", [
            {"item": "Steel", "qty": 100},
            {"item": "Coal", "qty": 500},
            {"item": "Stone of Purity", "qty": 20},
        ]),
    }

    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(updated_db, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, DB_PATH)
    return updated_db


if __name__ == "__main__":
    db = rebuild_and_save_db(attempt_live_scrape=True)
    print(
        f"Catalog ready! Items: {len(db['catalogItems'])}, "
        f"NPCs/Mobs: {len(db['mobs'])}, "
        f"Clean Market Lots: {len(db['marketData'])}, "
        f"Wiki check: {db['scrapeStatus']}"
    )
