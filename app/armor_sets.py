"""
LU4 Black (lu4-b-w-c) — Armor Set Upper-Body Bonuses, Rare Effects & Enchant Scaling.

Enriches every upper-body / full-body piece of an armor set in `catalogItems` with:
  - Set Effect bonuses (stats, P. Def., M. Def., Casting Spd., Atk. Spd., Speed, resistances, etc.),
  - Set components & optional Shield bonus,
  - Rare ([Rare]) upper-body counterpart link & Rare Effect bonus (for craftable B/A/S sets),
  - Per-level Enchant (+1..+10) P. Def. & Max HP scaling + full +6 Set Enchant bonus,
  - Bilingual (Ukrainian + English) search tags so players can search sets by any bonus/perk.
"""

from typing import Any, Dict, List, Optional


# Fixed Max HP bonus granted by enchanting an armor piece to +4..+10+ on LU4 / Masterwork.
# Values are `(single_upper_hp, fullbody_hp)` per enchant level (capped at +10 baseline).
_ENCHANT_HP_TABLE: Dict[str, Dict[int, tuple]] = {
    "D": {4: (19, 29), 5: (39, 59), 6: (78, 117), 7: (112, 168), 8: (148, 222), 9: (184, 276), 10: (220, 330)},
    "C": {4: (27, 41), 5: (54, 81), 6: (108, 162), 7: (154, 231), 8: (202, 303), 9: (250, 375), 10: (300, 450)},
    "B": {4: (34, 51), 5: (68, 102), 6: (136, 204), 7: (195, 292), 8: (256, 384), 9: (318, 477), 10: (380, 570)},
    "A": {4: (42, 63), 5: (84, 126), 6: (168, 252), 7: (240, 360), 8: (315, 472), 9: (390, 585), 10: (468, 702)},
    "S": {4: (52, 78), 5: (104, 156), 6: (208, 312), 7: (298, 447), 8: (392, 588), 9: (486, 729), 10: (580, 870)},
}

# Full Set +6 Over-Enchant bonus by (grade, armorType) for full sets (3+ pieces, D..S grades)
_SET_PLUS6_BONUS: Dict[str, Dict[str, str]] = {
    "D": {
        "Heavy": "Фіз. захист (P. Def.) +25, Регенерація MP +1.5, Витрата MP фіз. умінь -3%",
        "Light": "Маг. захист (M. Def.) +14, Ухилення (Evasion) +2",
        "Robe": "Фіз. захист (P. Def.) +18, Ліміт ваги (Weight Limit) +30%",
    },
    "C": {
        "Heavy": "Фіз. захист (P. Def.) +38, Регенерація MP +2, Витрата MP фіз. умінь -4%",
        "Light": "Маг. захист (M. Def.) +21, Ухилення (Evasion) +2",
        "Robe": "Фіз. захист (P. Def.) +27, Ліміт ваги (Weight Limit) +30%",
    },
    "B": {
        "Heavy": "Фіз. захист (P. Def.) +44, Регенерація MP +2.5, Витрата MP фіз. умінь -4%",
        "Light": "Маг. захист (M. Def.) +25, Ухилення (Evasion) +2",
        "Robe": "Фіз. захист (P. Def.) +32, Ліміт ваги (Weight Limit) +30%",
    },
    "A": {
        "Heavy": "Фіз. захист (P. Def.) +50, Регенерація MP +3, Витрата MP фіз. умінь -5%",
        "Light": "Маг. захист (M. Def.) +28, Ухилення (Evasion) +3",
        "Robe": "Фіз. захист (P. Def.) +36, Ліміт ваги (Weight Limit) +30%",
    },
    "S": {
        "Heavy": "Фіз. захист (P. Def.) +68, Регенерація MP +3.5, Витрата MP фіз. умінь -5%",
        "Light": "Маг. захист (M. Def.) +38, Ухилення (Evasion) +3",
        "Robe": "Фіз. захист (P. Def.) +48, Ліміт ваги (Weight Limit) +30%",
    },
}


# Canonical upper-body / full-body catalog entries that MUST exist in `catalogItems`
# (fills in unsealed A/S upper-bodies & Chain Mail / Full Plate IDs if absent).
REQUIRED_SET_UPPER_CATALOG_ITEMS: List[Dict[str, Any]] = [
    {"id": 354, "name": "Chain Mail Shirt", "cat": "Armor", "grade": "C", "npcPrice": 391000, "aliases": ["Chain Shirt"], "icon": "https://lu4.store/icon/354.png"},
    {"id": 356, "name": "Full Plate Armor", "cat": "Armor", "grade": "C", "npcPrice": 1152000, "aliases": ["FP Armor"], "icon": "https://lu4.store/icon/356.png"},
    {"id": 365, "name": "Dark Crystal Breastplate", "cat": "Armor", "grade": "A", "npcPrice": 3650000, "aliases": ["DC Breastplate", "DC Heavy"], "icon": "https://lu4.store/icon/365.png"},
    {"id": 2385, "name": "Dark Crystal Leather Armor", "cat": "Armor", "grade": "A", "npcPrice": 2737000, "aliases": ["DC Light", "DC Leather"], "icon": "https://lu4.store/icon/2385.png"},
    {"id": 2407, "name": "Dark Crystal Robe", "cat": "Armor", "grade": "A", "npcPrice": 4380000, "aliases": ["DC Robe"], "icon": "https://lu4.store/icon/2407.png"},
    {"id": 2382, "name": "Tallum Plate Armor", "cat": "Armor", "grade": "A", "npcPrice": 5840000, "aliases": ["TM Heavy", "TM Plate", "Tallum Heavy"], "icon": "https://lu4.store/icon/2382.png"},
    {"id": 2393, "name": "Tallum Leather Armor", "cat": "Armor", "grade": "A", "npcPrice": 4380000, "aliases": ["TM Light", "Tallum Light"], "icon": "https://lu4.store/icon/2393.png"},
    {"id": 2400, "name": "Tallum Tunic", "cat": "Armor", "grade": "A", "npcPrice": 2737000, "aliases": ["TM Robe", "Tallum Robe"], "icon": "https://lu4.store/icon/2400.png"},
    {"id": 374, "name": "Armor of Nightmare", "cat": "Armor", "grade": "A", "npcPrice": 7900000, "aliases": ["NM Heavy", "Nightmare Heavy"], "icon": "https://lu4.store/icon/374.png"},
    {"id": 2394, "name": "Leather Armor of Nightmare", "cat": "Armor", "grade": "A", "npcPrice": 5925000, "aliases": ["NM Light", "Nightmare Light"], "icon": "https://lu4.store/icon/2394.png"},
    {"id": 2408, "name": "Robe of Nightmare", "cat": "Armor", "grade": "A", "npcPrice": 5925000, "aliases": ["NM Robe", "Nightmare Robe"], "icon": "https://lu4.store/icon/2408.png"},
    {"id": 2383, "name": "Majestic Plate Armor", "cat": "Armor", "grade": "A", "npcPrice": 7900000, "aliases": ["MJ Heavy", "Majestic Heavy"], "icon": "https://lu4.store/icon/2383.png"},
    {"id": 2395, "name": "Majestic Leather Armor", "cat": "Armor", "grade": "A", "npcPrice": 5925000, "aliases": ["MJ Light", "Majestic Light"], "icon": "https://lu4.store/icon/2395.png"},
    {"id": 2409, "name": "Majestic Robe", "cat": "Armor", "grade": "A", "npcPrice": 5925000, "aliases": ["MJ Robe"], "icon": "https://lu4.store/icon/2409.png"},
    {"id": 6373, "name": "Imperial Crusader Breastplate", "cat": "Armor", "grade": "S", "npcPrice": 12300000, "aliases": ["IC Heavy", "IC Breastplate"], "icon": "https://lu4.store/icon/6373.png"},
    {"id": 6379, "name": "Draconic Leather Armor", "cat": "Armor", "grade": "S", "npcPrice": 14750000, "aliases": ["Draconic Set", "Draconic Light"], "icon": "https://lu4.store/icon/6379.png"},
    {"id": 6383, "name": "Major Arcana Robe", "cat": "Armor", "grade": "S", "npcPrice": 14750000, "aliases": ["MA Robe", "Major Arcana"], "icon": "https://lu4.store/icon/6383.png"},
]


# Complete LU4 Black Set Upper-Body Definitions
# Keyed by lowercase canonical upper-body item name.
ARMOR_SET_DEFINITIONS: List[Dict[str, Any]] = [
    # ==================== NG-GRADE ====================
    {
        "upperItems": ["Wooden Breastplate"],
        "setName": "Wooden Set",
        "grade": "NG",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Wooden Breastplate", "Wooden Gaiters", "Wooden Helmet"],
        "setBonus": "Фіз. захист (P. Def.) +2.2%, Макс. HP +41",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set wooden фіз захист p.def p def макс хп hp легка light старт",
    },
    {
        "upperItems": ["Bronze Breastplate"],
        "setName": "Bronze Set",
        "grade": "NG",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": True,
        "pieces": ["Bronze Breastplate", "Bronze Gaiters", "(+) Bronze Shield"],
        "setBonus": "Фіз. захист (P. Def.) +2.4%, Макс. HP +52",
        "shieldBonus": "Опір кровотечі (Bleed) +20% (Bronze Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set bronze фіз захист p.def p def макс хп hp щит shield кровотеча bleed важка heavy",
    },
    {
        "upperItems": ["Hard Leather Shirt"],
        "setName": "Hard Leather Set",
        "grade": "NG",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Hard Leather Shirt", "Hard Leather Gaiters", "Hard Leather Helmet"],
        "setBonus": "Швидкість атаки (Atk. Spd.) +4%, Макс. MP +35",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set hard leather швидкість атаки atk spd хаст мана mp легка light",
    },
    {
        "upperItems": ["Tunic of Devotion"],
        "setName": "Devotion Set",
        "grade": "NG",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Tunic of Devotion", "Stockings of Devotion", "Leather Helmet"],
        "setBonus": "Швидкість магії / касту (Casting Spd.) +9%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set devotion каст швидкість магії casting spd cast маг роба robe",
    },
    {
        "upperItems": ["Tunic of Magic"],
        "setName": "Magic Set",
        "grade": "NG",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": True,
        "pieces": ["Tunic of Magic", "Stockings of Magic"],
        "setBonus": "Маг. атака (M. Atk.) +10%, Сила лікування (Heal) +28",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set magic маг атака m.atk m atk хіл лікування heal роба robe",
    },

    # ==================== D-GRADE ====================
    {
        "upperItems": ["Brigandine Breastplate"],
        "setName": "Brigandine Heavy Set",
        "grade": "D",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Brigandine Breastplate", "Brigandine Gaiters", "Brigandine Helmet", "(+) Brigandine Shield"],
        "setBonus": "Фіз. захист (P. Def.) +5%, Макс. HP +153",
        "shieldBonus": "Макс. HP +20 (Brigandine Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set brigandine бриг фіз захист p.def p def хп hp щит shield танк важка heavy",
    },
    {
        "upperItems": ["Mithril Breastplate"],
        "setName": "Mithril Heavy Set",
        "grade": "D",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Mithril Breastplate", "Mithril Gaiters", "Mithril Helmet", "(+) Hoplon"],
        "setBonus": "Опір отруті (Poison) +20%",
        "shieldBonus": "Макс. HP +126 (Hoplon)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set mithril отрута poison хп hp щит shield hoplon важка heavy",
    },
    {
        "upperItems": ["Half Plate Armor"],
        "setName": "Half Plate Heavy Set",
        "grade": "D",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Half Plate Armor", "Half Plate Gaiters", "Half Plate Helmet", "(+) Half Plate Shield"],
        "setBonus": "Макс. HP +184, Маг. захист (M. Def.) +5%",
        "shieldBonus": "Відбиття магії +2% (Half Plate Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set half plate хп hp маг захист m.def m def щит shield відбиття важка heavy",
    },
    {
        "upperItems": ["Reinforced Leather Shirt"],
        "setName": "Reinforced Leather Set",
        "grade": "D",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Reinforced Leather Shirt", "Reinforced Leather Gaiters", "Reinforced Leather Boots"],
        "setBonus": "Макс. MP +80",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set reinforced leather мана mp легка light",
    },
    {
        "upperItems": ["Manticore Skin Shirt"],
        "setName": "Manticore Skin Set",
        "grade": "D",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Manticore Skin Shirt", "Manticore Skin Gaiters", "Manticore Skin Boots"],
        "setBonus": "Макс. MP +92",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set manticore мантікора мана mp легка light",
    },
    {
        "upperItems": ["Salamander Skin Mail"],
        "setName": "Salamander Skin Set",
        "grade": "D",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": True,
        "pieces": ["Salamander Skin Mail", "Salamander Skin Boots"],
        "setBonus": "STR +2, CON -1, Макс. MP +102",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set salamander саламандра str сил сила con вит мана mp дд лук легка light",
    },
    {
        "upperItems": ["Tunic of Knowledge"],
        "setName": "Knowledge Robe Set",
        "grade": "D",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Tunic of Knowledge", "Stockings of Knowledge", "Gloves of Knowledge"],
        "setBonus": "Маг. атака (M. Atk.) +10%, Регенерація MP -5%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set knowledge маг атака m.atk m atk роба robe маг",
    },
    {
        "upperItems": ["Elven Mithril Tunic"],
        "setName": "Elven Mithril Robe Set",
        "grade": "D",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Elven Mithril Tunic", "Elven Mithril Stockings", "Elven Mithril Gloves"],
        "setBonus": "WIT +1, INT -1, Швидкість бігу (Speed) +7",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set elven mithril wit мдр каст швидкість бігу біг speed роба robe",
    },
    {
        "upperItems": ["Sage's Worn Robe"],
        "setName": "Sage's Worn Robe Set",
        "grade": "D",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": True,
        "pieces": ["Sage's Worn Robe", "Sage's Worn Gloves"],
        "setBonus": "INT +1, Швидкість магії / касту (Casting Spd.) +12%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set sage worn int інт інтелект каст швидкість магії casting spd роба robe",
    },

    # ==================== C-GRADE ====================
    {
        "upperItems": ["Chain Mail Shirt"],
        "setName": "Chain Mail Heavy Set",
        "grade": "C",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Chain Mail Shirt", "Chain Gaiters", "Chain Hood", "(+) Chain Shield"],
        "setBonus": "Захист від кинджалів (Dagger Resist) +6%",
        "shieldBonus": "Макс. HP +198 (Chain Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set chain mail чейн кинджал ніж dagger хп hp щит shield важка heavy",
    },
    {
        "upperItems": ["Composite Armor"],
        "setName": "Composite Heavy Set",
        "grade": "C",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Composite Armor", "Composite Helmet", "(+) Composite Shield"],
        "setBonus": "Ліміт ваги (Weight Limit) +5795",
        "shieldBonus": "Маг. захист (M. Def.) +5.26% (Composite Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set composite композит вага ліміт ваги weight limit спойл крафт маг захист m.def щит shield важка heavy",
    },
    {
        "upperItems": ["Full Plate Armor", "Full Plate Set", "Full Plate Set +6"],
        "setName": "Full Plate Heavy Set",
        "grade": "C",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Full Plate Armor", "Full Plate Helmet", "Full Plate Gauntlets", "Full Plate Boots", "(+) Full Plate Shield"],
        "setBonus": "STR +1, Макс. HP +270, Вампіризм (Vampiric Rage) +4%",
        "shieldBonus": "Шанс блоку щитом (Shield Rate) +12%, Макс. HP +126 (Full Plate Shield)",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set full plate фп fp str сил сила хп hp вампіризм вампір vampiric щит shield танк важка heavy",
    },
    {
        "upperItems": ["Reinforced Mithril Shirt"],
        "setName": "Reinforced Mithril Light Set",
        "grade": "C",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Reinforced Mithril Shirt", "Reinforced Mithril Gaiters", "Reinforced Mithril Boots"],
        "setBonus": "Ухилення (Evasion) +4",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set reinforced mithril ухилення уворот evasion легка light",
    },
    {
        "upperItems": ["Plated Leather Shirt"],
        "setName": "Plated Leather Light Set",
        "grade": "C",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Plated Leather Shirt", "Plated Leather Gaiters", "Plated Leather Boots"],
        "setBonus": "STR +4, CON -1 (максимальна фіз. атака C-грейду)",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set plated leather пл pl str сил сила фіз атака p.atk дд лук легка light",
    },
    {
        "upperItems": ["Rind Leather Armor"],
        "setName": "Rind Leather Light Set",
        "grade": "C",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Rind Leather Armor", "Rind Leather Gaiters", "Rind Leather Gloves", "Rind Leather Boots"],
        "setBonus": "STR +2, Швидкість атаки (Atk. Spd.) +4%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set rind leather str сил сила швидкість атаки atk spd хаст легка light",
    },
    {
        "upperItems": ["Theca Leather Armor"],
        "setName": "Theca Leather Light Set",
        "grade": "C",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Theca Leather Armor", "Theca Leather Gaiters", "Theca Leather Boots"],
        "setBonus": "Фіз. захист (P. Def.) +5.26%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set theca тека фіз захист p.def p def легка light",
    },
    {
        "upperItems": ["Drake Leather Armor"],
        "setName": "Drake Leather Light Set",
        "grade": "C",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Drake Leather Armor", "Drake Leather Boots", "Drake Leather Gloves"],
        "setBonus": "Маг. захист (M. Def.) +5.26%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set drake дрейк маг захист m.def m def легка light",
    },
    {
        "upperItems": ["Karmian Tunic"],
        "setName": "Karmian Robe Set",
        "grade": "C",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Karmian Tunic", "Karmian Stockings", "Karmian Gloves"],
        "setBonus": "Фіз. захист (P. Def.) +5.26%, Швидкість магії / касту (Casting Spd.) +15%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set karmian карміан каст швидкість магії casting spd фіз захист p.def роба robe маг саппорт",
    },
    {
        "upperItems": ["Robe of Seal"],
        "setName": "Set of Seal (Robe)",
        "grade": "C",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Robe of Seal", "Gloves of Seal", "Boots of Seal"],
        "setBonus": "Маг. захист (M. Def.) +6%, Швидкість магії / касту (Casting Spd.) +15%",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set robe of seal каст швидкість магії casting spd маг захист m.def роба robe",
    },
    {
        "upperItems": ["Demon's Tunic"],
        "setName": "Demon's Robe Set",
        "grade": "C",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Demon's Tunic", "Demon's Stockings", "Demon's Gloves"],
        "setBonus": "INT +4, WIT -1, Макс. HP -270 (максимальна маг. атака)",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set demon демон int інт інтелект маг атака m.atk m atk роба robe некр маг",
    },
    {
        "upperItems": ["Divine Tunic"],
        "setName": "Divine Robe Set",
        "grade": "C",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Divine Tunic", "Divine Stockings", "Divine Gloves"],
        "setBonus": "WIT +1, INT -1, Фіз. захист (P. Def.) +5.26%, Макс. MP +171",
        "shieldBonus": "",
        "hasRare": False,
        "rareItemName": "",
        "rareBonus": "",
        "searchTags": "сет set divine дівайн wit мдр каст фіз захист p.def мана mp хіл заливка роба robe",
    },

    # ==================== B-GRADE (Craftable [Rare] Upper Bodies!) ====================
    {
        "upperItems": ["Zubei's Breastplate"],
        "setName": "Zubei's Heavy Set",
        "grade": "B",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Zubei's Breastplate", "Zubei's Gaiters", "Zubei's Helmet", "Zubei's Gauntlets", "Zubei's Boots", "(+) Zubei's Shield"],
        "setBonus": "STR +1, Фіз. захист (P. Def.) +6%, Макс. HP +300, Відбиття шкоди +5%, Опір паралічу та окам'янінню +30%",
        "shieldBonus": "Захист щитом (Shield Def.) +16% (Zubei's Shield)",
        "hasRare": True,
        "rareItemName": "Zubei's Breastplate [Rare]",
        "rareBonus": "Фіз. захист (P. Def.) +2%, Макс. HP +150, Опір паралічу/окам'янінню +7% (зберігає бонус сету)",
        "searchTags": "сет set zubei зубей рар rare str сил фіз захист p.def хп hp параліч paralyze медуза відбиття reflect щит shield важка heavy",
    },
    {
        "upperItems": ["Zubei's Leather Shirt"],
        "setName": "Zubei's Light Set",
        "grade": "B",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Zubei's Leather Shirt", "Zubei's Leather Gaiters", "Zubei's Helmet", "Zubei's Gauntlets", "Zubei's Boots"],
        "setBonus": "Ухилення (Evasion) +4, Швидкість атаки (Atk. Spd.) +4%, Опір паралічу +30%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Zubei's Leather Shirt [Rare]",
        "rareBonus": "Ухилення (Evasion) +2, Фіз. захист (P. Def.) +2%, Опір паралічу +7% (зберігає бонус сету)",
        "searchTags": "сет set zubei зубей рар rare ухилення evasion швидкість атаки atk spd параліч paralyze легка light",
    },
    {
        "upperItems": ["Tunic of Zubei"],
        "setName": "Zubei's Robe Set",
        "grade": "B",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Tunic of Zubei", "Stockings of Zubei", "Zubei's Helmet", "Zubei's Gauntlets", "Zubei's Boots"],
        "setBonus": "Маг. атака (M. Atk.) +10%, Опір паралічу +30%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Tunic of Zubei [Rare]",
        "rareBonus": "Маг. атака (M. Atk.) +3%, Макс. MP +120, Опір паралічу +7% (зберігає бонус сету)",
        "searchTags": "сет set zubei зубей рар rare маг атака m.atk m atk параліч paralyze мана mp роба robe",
    },
    {
        "upperItems": ["Avadon Breastplate"],
        "setName": "Avadon Heavy Set",
        "grade": "B",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Avadon Breastplate", "Avadon Gaiters", "Avadon Circlet", "Avadon Gloves", "Avadon Boots", "(+) Avadon Shield"],
        "setBonus": "CON +1, Макс. HP +300, Маг. захист (M. Def.) +8%, Опір ментальним атакам +30%",
        "shieldBonus": "Шанс блоку щитом (Shield Rate) +24% (Avadon Shield)",
        "hasRare": True,
        "rareItemName": "Avadon Breastplate [Rare]",
        "rareBonus": "Макс. HP +175, Маг. захист (M. Def.) +3%, Опір ментальним атакам +7% (зберігає бонус сету)",
        "searchTags": "сет set avadon авадон рар rare con вит хп hp маг захист m.def ментал mental щит shield танк важка heavy",
    },
    {
        "upperItems": ["Avadon Leather Armor"],
        "setName": "Avadon Light Set",
        "grade": "B",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Avadon Leather Armor", "Avadon Circlet", "Avadon Gloves", "Avadon Boots"],
        "setBonus": "Маг. захист (M. Def.) +5.25%, Ліміт ваги (Weight Limit) +5795, Швидкість атаки (Atk. Spd.) +4%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Avadon Leather Armor [Rare]",
        "rareBonus": "Маг. захист (M. Def.) +3.5%, Ліміт ваги +2400, Швидкість атаки +2% (зберігає бонус сету)",
        "searchTags": "сет set avadon авадон рар rare маг захист m.def вага ліміт ваги weight швидкість атаки atk spd легка light",
    },
    {
        "upperItems": ["Avadon Robe"],
        "setName": "Avadon Robe Set",
        "grade": "B",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Avadon Robe", "Avadon Circlet", "Avadon Gloves", "Avadon Boots"],
        "setBonus": "Фіз. захист (P. Def.) +5.26%, Швидкість магії / касту (Casting Spd.) +15%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Avadon Robe [Rare]",
        "rareBonus": "Фіз. захист (P. Def.) +3.5%, Швидкість касту (Casting Spd.) +3%, Макс. MP +120 (зберігає бонус сету)",
        "searchTags": "сет set avadon авадон рар rare каст швидкість магії casting spd фіз захист p.def роба robe маг саппорт",
    },
    {
        "upperItems": ["Blue Wolf Breastplate"],
        "setName": "Blue Wolf Heavy Set",
        "grade": "B",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Blue Wolf Breastplate", "Blue Wolf Gaiters", "Blue Wolf Helmet", "Blue Wolf Gloves", "Blue Wolf Boots"],
        "setBonus": "STR +3, CON -1, DEX -2, Швидкість бігу (Speed) +7, Регенерація HP +5.26%, Опір оглушенню / стану (Stun) +30%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Blue Wolf Breastplate [Rare]",
        "rareBonus": "Швидкість бігу (Speed) +3, Регенерація HP +2.5%, Фіз. захист (P. Def.) +2%, Опір шоку/стану +7% (зберігає бонус сету)",
        "searchTags": "сет set blue wolf бв bw рар rare str сил сила біг швидкість бігу speed реген hp стан оглушення шок stun shock дд важка heavy",
    },
    {
        "upperItems": ["Blue Wolf Leather Armor"],
        "setName": "Blue Wolf Light Set",
        "grade": "B",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Blue Wolf Leather Armor", "Blue Wolf Helmet", "Blue Wolf Gloves", "Blue Wolf Boots"],
        "setBonus": "MEN +3, INT -2, WIT -1, Фіз. захист (P. Def.) +5.26%, Швидкість магії / касту (Casting Spd.) +15%, Опір стану (Stun) +30%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Blue Wolf Leather Armor [Rare]",
        "rareBonus": "Фіз. захист (P. Def.) +3.5%, Швидкість касту +3%, Опір шоку/стану +7% (зберігає бонус сету)",
        "searchTags": "сет set blue wolf бв bw рар rare men дух фіз захист p.def каст casting spd стан шок stun shock легка light",
    },
    {
        "upperItems": ["Blue Wolf Tunic"],
        "setName": "Blue Wolf Robe Set",
        "grade": "B",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Blue Wolf Tunic", "Blue Wolf Stockings", "Blue Wolf Helmet", "Blue Wolf Gloves", "Blue Wolf Boots"],
        "setBonus": "WIT +3, INT -2, MEN -1, Макс. MP +206, Регенерація MP +16%, Опір стану (Stun) +30%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Blue Wolf Tunic [Rare]",
        "rareBonus": "Макс. MP +150, Регенерація MP +4.2%, Опір шоку/стану (Shock) +7% (зберігає бонус сету)",
        "searchTags": "сет set blue wolf бв bw рар rare wit мдр каст мана mp реген mp regeneration стан шок stun shock роба robe хіл",
    },
    {
        "upperItems": ["Doom Plate Armor"],
        "setName": "Doom Heavy Set",
        "grade": "B",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Doom Plate Armor", "Doom Helmet", "Doom Gloves", "Doom Boots", "(+) Doom Shield"],
        "setBonus": "CON +3, STR -3, Макс. HP +320, Дихання під водою",
        "shieldBonus": "Шанс блоку щитом (Shield Rate) +24% (Doom Shield)",
        "hasRare": True,
        "rareItemName": "Doom Plate Armor [Rare]",
        "rareBonus": "Макс. HP +220, Фіз. захист (P. Def.) +2.5%, Захист щитом +5% (зберігає бонус сету)",
        "searchTags": "сет set doom дум рар rare con вит хп hp щит shield танк важка heavy",
    },
    {
        "upperItems": ["Leather Armor of Doom"],
        "setName": "Doom Light Set",
        "grade": "B",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Leather Armor of Doom", "Doom Helmet", "Doom Gloves", "Doom Boots"],
        "setBonus": "DEX +3, STR -1, CON -2, Фіз. атака (P. Atk.) +2.7%, Регенерація MP +2.5%, Опір отруті (Poison) +20%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Leather Armor of Doom [Rare]",
        "rareBonus": "Фіз. атака (P. Atk.) +2%, Регенерація MP +2%, Опір отруті +10% (зберігає бонус сету)",
        "searchTags": "сет set doom дум рар rare dex спр лвк крит фіз атака p.atk реген mp отрута poison лук ніж легка light",
    },
    {
        "upperItems": ["Tunic of Doom"],
        "setName": "Doom Robe Set",
        "grade": "B",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Tunic of Doom", "Stockings of Doom", "Doom Helmet", "Doom Gloves", "Doom Boots"],
        "setBonus": "INT +2, MEN +1, WIT -3, Швидкість бігу (Speed) +7, Регенерація MP +20%, Дихання під водою",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Tunic of Doom [Rare]",
        "rareBonus": "Швидкість бігу (Speed) +3, Регенерація MP +4%, Макс. MP +140 (зберігає бонус сету)",
        "searchTags": "сет set doom дум рар rare int інт біг швидкість бігу speed реген mp мана роба robe",
    },

    # ==================== A-GRADE (Unsealed + Sealed + [Rare]) ====================
    {
        "upperItems": ["Dark Crystal Breastplate", "Sealed Dark Crystal Breastplate"],
        "setName": "Dark Crystal Heavy Set",
        "grade": "A",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Dark Crystal Breastplate", "Dark Crystal Gaiters", "Dark Crystal Helmet", "Dark Crystal Gloves", "Dark Crystal Boots", "(+) Dark Crystal Shield"],
        "setBonus": "CON +2, STR -2, Сила лікування (Heal) +4%, Регенерація MP +20%, Опір паралічу (Paralyze) +50%",
        "shieldBonus": "Шанс блоку щитом (Shield Rate) +18% (Dark Crystal Shield)",
        "hasRare": True,
        "rareItemName": "Dark Crystal Breastplate [Rare]",
        "rareBonus": "Сила лікування +3%, Макс. HP +190, Опір паралічу +10% (зберігає бонус сету)",
        "searchTags": "сет set dark crystal дк dc рар rare con вит хіл heal реген mp параліч paralyze щит shield танк важка heavy",
    },
    {
        "upperItems": ["Dark Crystal Leather Armor", "Sealed Dark Crystal Leather Armor"],
        "setName": "Dark Crystal Light Set",
        "grade": "A",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Dark Crystal Leather Armor", "Dark Crystal Leggings", "Dark Crystal Helmet", "Dark Crystal Gloves", "Dark Crystal Boots"],
        "setBonus": "STR +1, CON -1, Фіз. атака (P. Atk.) +4%, Швидкість атаки (Atk. Spd.) +4%, Опір паралічу (Paralyze) +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Dark Crystal Leather Armor [Rare]",
        "rareBonus": "Фіз. атака (P. Atk.) +2%, Швидкість атаки (Atk. Spd.) +2%, Опір паралічу +10% (зберігає бонус сету)",
        "searchTags": "сет set dark crystal дк dc рар rare str сил фіз атака p.atk швидкість атаки atk spd параліч paralyze легка light",
    },
    {
        "upperItems": ["Dark Crystal Robe", "Sealed Dark Crystal Robe"],
        "setName": "Dark Crystal Robe Set",
        "grade": "A",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Dark Crystal Robe", "Dark Crystal Helmet", "Dark Crystal Gloves", "Dark Crystal Boots"],
        "setBonus": "WIT +2, MEN -2, Фіз. захист (P. Def.) +8%, Швидкість магії / касту (Casting Spd.) +15%, Швидкість бігу (Speed) +7, Переривання касту -50%, Опір паралічу +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Dark Crystal Robe [Rare]",
        "rareBonus": "Фіз. захист (P. Def.) +3.5%, Швидкість касту +3%, Швидкість бігу +3, Опір паралічу +10% (зберігає бонус сету)",
        "searchTags": "сет set dark crystal дк dc рар rare wit мдр каст casting spd фіз захист p.def біг speed параліч paralyze роба robe маг біш",
    },
    {
        "upperItems": ["Tallum Plate Armor", "Sealed Tallum Plate Armor"],
        "setName": "Tallum Heavy Set",
        "grade": "A",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Tallum Plate Armor", "Tallum Helmet", "Tallum Gloves", "Tallum Boots"],
        "setBonus": "STR +2, Швидкість атаки (Atk. Spd.) +8%, Ліміт ваги +5759, Опір отруті та кровотечі +80%, Опір ментальним атакам +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Tallum Plate Armor [Rare]",
        "rareBonus": "Швидкість атаки (Atk. Spd.) +3%, Ліміт ваги +2400, Опір отруті/кровотечі +15% (зберігає бонус сету)",
        "searchTags": "сет set tallum таллум тм tm рар rare str сил швидкість атаки atk spd хаст вага weight отрута кровотеча ментал дд важка heavy",
    },
    {
        "upperItems": ["Tallum Leather Armor", "Sealed Tallum Leather Armor"],
        "setName": "Tallum Light Set",
        "grade": "A",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Tallum Leather Armor", "Tallum Helmet", "Tallum Gloves", "Tallum Boots"],
        "setBonus": "MEN +2, DEX +1, Швидкість касту (Casting Spd.) +15%, Макс. MP +360, Регенерація MP +20%, Опір отруті/кровотечі +80%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Tallum Leather Armor [Rare]",
        "rareBonus": "Регенерація MP +4%, Макс. MP +150, Швидкість касту +3% (зберігає бонус сету)",
        "searchTags": "сет set tallum таллум тм tm рар rare men дух dex спр каст casting spd мана mp реген отрута легка light",
    },
    {
        "upperItems": ["Tallum Tunic", "Sealed Tallum Tunic"],
        "setName": "Tallum Robe Set",
        "grade": "A",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Магічна)",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Tallum Tunic", "Tallum Stockings", "Tallum Helmet", "Tallum Gloves", "Tallum Boots"],
        "setBonus": "WIT +2, INT -2, Маг. захист (M. Def.) +8%, Швидкість магії / касту (Casting Spd.) +15%, Опір отруті та кровотечі +80%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Tallum Tunic [Rare]",
        "rareBonus": "Маг. захист (M. Def.) +3.5%, Швидкість касту +3%, Опір отруті/кровотечі +15% (зберігає бонус сету)",
        "searchTags": "сет set tallum таллум тм tm рар rare wit мдр каст casting spd маг захист m.def отрута кровотеча роба robe саппорт",
    },
    {
        "upperItems": ["Armor of Nightmare"],
        "setName": "Nightmare Heavy Set",
        "grade": "A",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Armor of Nightmare", "Helm of Nightmare", "Gauntlets of Nightmare", "Boots of Nightmare", "(+) Shield of Nightmare"],
        "setBonus": "CON +2, DEX -2, Фіз. атака (P. Atk.) +4%, Фіз. захист (P. Def.) +6%, Опір сну та утриманню (Sleep/Hold) +70%",
        "shieldBonus": "Відбиття ближньої шкоди 5% (Shield of Nightmare)",
        "hasRare": True,
        "rareItemName": "Armor of Nightmare [Rare]",
        "rareBonus": "Фіз. атака (P. Atk.) +2.5%, Макс. HP +220, Опір сну/утриманню +12% (зберігає бонус сету)",
        "searchTags": "сет set nightmare найтмар нм nm рар rare con вит фіз атака p.atk фіз захист p.def сон рут утримання sleep hold щит відбиття танк важка heavy",
    },
    {
        "upperItems": ["Leather Armor of Nightmare"],
        "setName": "Nightmare Light Set",
        "grade": "A",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Leather Armor of Nightmare", "Helm of Nightmare", "Gauntlets of Nightmare", "Boots of Nightmare"],
        "setBonus": "DEX +1, CON -1, Маг. захист (M. Def.) +7%, Вампіризм (Vampiric Rage) +3%, Ухилення від умінь, Опір сну та утриманню (Sleep/Hold) +70%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Leather Armor of Nightmare [Rare]",
        "rareBonus": "Маг. захист (M. Def.) +3.5%, Вампіризм +1.5%, Опір сну/утриманню +12% (зберігає бонус сету)",
        "searchTags": "сет set nightmare найтмар нм nm рар rare dex спр маг захист m.def вампіризм вампір vampiric сон утримання sleep hold легка light",
    },
    {
        "upperItems": ["Robe of Nightmare"],
        "setName": "Nightmare Robe Set",
        "grade": "A",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Robe of Nightmare", "Helm of Nightmare", "Gauntlets of Nightmare", "Boots of Nightmare"],
        "setBonus": "INT +2, Маг. атака (M. Atk.) +15%, Швидкість касту +5%, Маг. крит. шкода +15%, Регенерація MP +4%, Опір сну та утриманню (Sleep/Hold) +70%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Robe of Nightmare [Rare]",
        "rareBonus": "Маг. атака (M. Atk.) +4%, Регенерація MP +3%, Опір сну/утриманню +12% (зберігає бонус сету)",
        "searchTags": "сет set nightmare найтмар нм nm рар rare int інт маг атака m.atk крит реген mp сон утримання sleep hold роба robe маг",
    },
    {
        "upperItems": ["Majestic Plate Armor"],
        "setName": "Majestic Heavy Set",
        "grade": "A",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Majestic Plate Armor", "Majestic Circlet", "Majestic Gauntlets", "Majestic Boots"],
        "setBonus": "STR +2, Фіз. атака (P. Atk.) +8%, Точність (Accuracy) +5, Макс. HP +438, Опір оглушенню / стану (Stun) +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Majestic Plate Armor [Rare]",
        "rareBonus": "Фіз. атака (P. Atk.) +3%, Точність +2, Опір стану (Stun) +10% (зберігає бонус сету)",
        "searchTags": "сет set majestic маджестік мж mj рар rare str сил фіз атака p.atk точність accuracy хп hp стан оглушення stun дд пвп важка heavy",
    },
    {
        "upperItems": ["Majestic Leather Armor"],
        "setName": "Majestic Light Set",
        "grade": "A",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Majestic Leather Armor", "Majestic Circlet", "Majestic Gauntlets", "Majestic Boots"],
        "setBonus": "DEX +2, Фіз. атака луком (Bow P. Atk.) +8%, Макс. MP +360, Ліміт ваги +5759, Опір оглушенню / стану (Stun) +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Majestic Leather Armor [Rare]",
        "rareBonus": "Атака луком (Bow P. Atk.) +3.5%, Макс. MP +150, Опір стану (Stun) +10% (зберігає бонус сету)",
        "searchTags": "сет set majestic маджестік мж mj рар rare dex спр лук лучник bow p.atk мана mp вага weight стан оглушення stun легка light",
    },
    {
        "upperItems": ["Majestic Robe"],
        "setName": "Majestic Robe Set",
        "grade": "A",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Majestic Robe", "Majestic Circlet", "Majestic Gauntlets", "Majestic Boots"],
        "setBonus": "MEN +2, INT -2, Швидкість магії / касту (Casting Spd.) +15%, Макс. MP +360, Регенерація MP +24%, Опір оглушенню / стану (Stun) +50%",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Majestic Robe [Rare]",
        "rareBonus": "Швидкість касту +3%, Регенерація MP +4.5%, Опір стану (Stun) +10% (зберігає бонус сету)",
        "searchTags": "сет set majestic маджестік мж mj рар rare men дух каст casting spd мана mp реген стан оглушення stun роба robe біш хіл маг",
    },

    # ==================== S-GRADE ====================
    {
        "upperItems": ["Imperial Crusader Breastplate"],
        "setName": "Imperial Crusader Heavy Set",
        "grade": "S",
        "armorType": "Heavy",
        "armorTypeLabel": "Важка броня",
        "fullbody": False,
        "miniSet": False,
        "pieces": ["Imperial Crusader Breastplate", "Imperial Crusader Gaiters", "Imperial Crusader Helmet", "Imperial Crusader Gauntlets", "Imperial Crusader Boots", "(+) Imperial Crusader Shield"],
        "setBonus": "STR +2, DEX -2, Фіз. захист (P. Def.) +8%, Макс. HP +445, Опір сну та утриманню (Sleep/Hold) +70%",
        "shieldBonus": "Опір отруті та кровотечі +80% (Imperial Crusader Shield)",
        "hasRare": True,
        "rareItemName": "Imperial Crusader Breastplate [Rare]",
        "rareBonus": "Фіз. захист (P. Def.) +3.5%, Макс. HP +260, Опір сну/утриманню +12% (зберігає бонус сету)",
        "searchTags": "сет set imperial crusader ік ic рар rare str сил фіз захист p.def хп hp сон утримання sleep hold отрута щит танк дд важка heavy",
    },
    {
        "upperItems": ["Draconic Leather Armor"],
        "setName": "Draconic Leather Light Set",
        "grade": "S",
        "armorType": "Light",
        "armorTypeLabel": "Легка броня (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Draconic Leather Armor", "Draconic Leather Helmet", "Draconic Leather Gloves", "Draconic Leather Boots"],
        "setBonus": "DEX +1, STR +1, CON -2, Фіз. атака (P. Atk.) +4%, Швидкість атаки (Atk. Spd.) +4%, Макс. MP +289, Ліміт ваги +5759",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Draconic Leather Armor [Rare]",
        "rareBonus": "Фіз. атака (P. Atk.) +2.5%, Швидкість атаки (Atk. Spd.) +2.5%, Макс. MP +160 (зберігає бонус сету)",
        "searchTags": "сет set draconic драконік рар rare dex спр str сил фіз атака p.atk швидкість атаки atk spd мана mp вага лук ніж легка light",
    },
    {
        "upperItems": ["Major Arcana Robe"],
        "setName": "Major Arcana Robe Set",
        "grade": "S",
        "armorType": "Robe",
        "armorTypeLabel": "Роба (Цільна)",
        "fullbody": True,
        "miniSet": False,
        "pieces": ["Major Arcana Robe", "Major Arcana Circlet", "Major Arcana Gloves", "Major Arcana Boots"],
        "setBonus": "WIT +1, INT +1, MEN -2, Маг. атака (M. Atk.) +17%, Швидкість бігу (Speed) +7, Переривання магії -50%, Ліміт ваги +5759",
        "shieldBonus": "",
        "hasRare": True,
        "rareItemName": "Major Arcana Robe [Rare]",
        "rareBonus": "Маг. атака (M. Atk.) +4%, Швидкість бігу +3, Опір стану (Stun) +10% (зберігає бонус сету)",
        "searchTags": "сет set major arcana аркана ма ma рар rare wit мдр int інт маг атака m.atk біг speed вага роба robe маг",
    },
]


def _strip_variant_name(raw_name: str) -> str:
    """Extract clean base armor name (stripping leading `+N`, trailing `[Rare]`/`[Epic]`/`+6`)."""
    s = str(raw_name or "").strip()
    if not s:
        return ""
    import re
    s = re.sub(r"^\+\d+\s+", "", s)
    s = re.sub(r"\s*\[(?:Rare|Epic)\]\s*$", "", s, flags=re.IGNORECASE)
    return s.strip()


def build_set_lookup() -> Dict[str, Dict[str, Any]]:
    """Build O(1) lowercase lookup from upper-body item name -> complete `setInfo` payload."""
    out: Dict[str, Dict[str, Any]] = {}
    for spec in ARMOR_SET_DEFINITIONS:
        grade = spec["grade"]
        atype = spec["armorType"]
        fullbody = bool(spec.get("fullbody"))
        mini_set = bool(spec.get("miniSet"))

        plus6_set = "" if (mini_set or grade == "NG") else _SET_PLUS6_BONUS.get(grade, {}).get(atype, "")
        hp_map = _ENCHANT_HP_TABLE.get(grade, {})
        hp_idx = 1 if fullbody else 0
        hp4 = hp_map.get(4, (0, 0))[hp_idx]
        hp6 = hp_map.get(6, (0, 0))[hp_idx]

        if grade == "NG":
            enchant_guide = "Окрема заточка речі дає +Фіз. захист (P. Def.); бонус сету +6 діє для D–S грейдів."
        elif mini_set:
            enchant_guide = (
                f"Заточка верху +4 дає +{hp4} Макс. HP, +6 дає +{hp6} Макс. HP (+P. Def.). "
                "Міні-сет із 2 речей не має додаткового сетового бонусу +6."
            )
        else:
            enchant_guide = (
                f"Верх +4: +{hp4} HP · Верх +6: +{hp6} HP (+P. Def.) · "
                f"Увесь сет +6+: {plus6_set}"
            )

        canonical_base = spec["upperItems"][0]
        for u_name in spec["upperItems"]:
            is_sealed = u_name.lower().startswith("sealed ")
            info = {
                "setName": spec["setName"],
                "baseUpperName": canonical_base,
                "grade": grade,
                "armorType": atype,
                "armorTypeLabel": spec["armorTypeLabel"],
                "fullbody": fullbody,
                "miniSet": mini_set,
                "isSealed": is_sealed,
                "pieces": list(spec["pieces"]),
                "setBonus": spec["setBonus"],
                "shieldBonus": spec["shieldBonus"],
                "hasRare": bool(spec["hasRare"]),
                "rareItemName": spec["rareItemName"],
                "rareBonus": spec["rareBonus"],
                "plus6SetBonus": plus6_set,
                "enchantGuide": enchant_guide,
                "hpAt4": hp4,
                "hpAt6": hp6,
                "searchTags": spec["searchTags"],
            }
            out[u_name.lower()] = info
    return out


_SET_LOOKUP_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def get_set_info_for_item(item_name: str, base_item: str = "") -> Optional[Dict[str, Any]]:
    """Return `setInfo` if `item_name` or `base_item` is a set upper-body (normal, +N, Sealed, or [Rare])."""
    global _SET_LOOKUP_CACHE
    if _SET_LOOKUP_CACHE is None:
        _SET_LOOKUP_CACHE = build_set_lookup()
    for candidate in (item_name, base_item, _strip_variant_name(item_name), _strip_variant_name(base_item)):
        k = str(candidate or "").strip().lower()
        if k and k in _SET_LOOKUP_CACHE:
            return dict(_SET_LOOKUP_CACHE[k])
    return None


def compute_enchant_effect_for_upper(set_info: Dict[str, Any], enchant_lvl: int) -> str:
    """Compute exact Ukrainian bonus description for a specific `+N` enchant level on a set upper-body."""
    lvl = max(0, int(enchant_lvl or 0))
    if lvl <= 0 or not set_info:
        return ""
    grade = str(set_info.get("grade") or "NG").upper()
    fullbody = bool(set_info.get("fullbody"))
    # P. Def gain: +1 per lvl up to +3, +3 per lvl from +4 onwards (fullbody slightly higher)
    if lvl <= 3:
        pdef_gain = lvl * (2 if fullbody else 1)
    else:
        pdef_gain = 3 * (2 if fullbody else 1) + (lvl - 3) * (4 if fullbody else 3)

    hp_gain = 0
    if lvl >= 4 and grade in _ENCHANT_HP_TABLE:
        clamped = min(10, lvl)
        hp_gain = _ENCHANT_HP_TABLE[grade][clamped][1 if fullbody else 0]

    parts = [f"Заточка +{lvl}: Фіз. захист (P. Def.) +{pdef_gain}"]
    if hp_gain > 0:
        parts.append(f"Макс. HP +{hp_gain}")
    plus6 = str(set_info.get("plus6SetBonus") or "")
    if plus6:
        if lvl >= 6:
            parts.append(f"🔥 При заточці всього сету ≥+6 активується: {plus6}")
        else:
            parts.append(f"До бонусу сету +6 лишилось +{6 - lvl} ({plus6})")
    return " · ".join(parts)


def enrich_catalog_with_armor_sets(
    catalog_items: List[Dict[str, Any]],
    add_missing_uppers: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """
    Ensure canonical set upper-body items exist in full `catalog_items` and attach `setInfo`
    to every upper-body set item (normal, Sealed, +N, and [Rare]).
    """
    if not isinstance(catalog_items, list):
        return []

    if add_missing_uppers is None:
        add_missing_uppers = len(catalog_items) >= 100

    by_low: Dict[str, Dict[str, Any]] = {}
    for it in catalog_items:
        if isinstance(it, dict) and it.get("name"):
            by_low[str(it["name"]).strip().lower()] = it

    # 1. Add missing canonical unsealed upper-body items & fix Full Plate Armor ID=0 -> 356
    if add_missing_uppers:
        for req in REQUIRED_SET_UPPER_CATALOG_ITEMS:
            rk = req["name"].lower()
            existing = by_low.get(rk)
            if existing is None:
                new_entry = dict(req)
                catalog_items.append(new_entry)
                by_low[rk] = new_entry
            else:
                if not int(existing.get("id") or 0) and req.get("id"):
                    existing["id"] = req["id"]
                if not existing.get("icon") and req.get("icon"):
                    existing["icon"] = req["icon"]
                ex_al = list(existing.get("aliases") or [])
                for al in (req.get("aliases") or []):
                    if al not in ex_al:
                        ex_al.append(al)
                existing["aliases"] = ex_al

    # 2. Enrich every upper-body set item (normal, Sealed, pre-enchanted +N, and [Rare])
    import re
    for it in catalog_items:
        if not isinstance(it, dict):
            continue
        nm = str(it.get("name") or "").strip()
        if not nm:
            continue
        base_nm = str(it.get("baseItem") or "").strip()
        sinfo = get_set_info_for_item(nm, base_nm)
        if sinfo is None:
            continue

        is_rare = "[rare]" in nm.lower() or str(it.get("rarity") or "").lower() == "rare"
        m_ench = re.match(r"^\+(\d+)\s+", nm)
        ench_lvl = int(m_ench.group(1)) if m_ench else int(it.get("enchant") or 0)
        if nm.lower().endswith(" +6") and ench_lvl == 0:
            ench_lvl = 6

        sinfo_item = dict(sinfo)
        if ench_lvl > 0:
            sinfo_item["activeEnchant"] = ench_lvl
            sinfo_item["activeEnchantBonus"] = compute_enchant_effect_for_upper(sinfo_item, ench_lvl)
        if is_rare:
            sinfo_item["isRareItem"] = True
            if not it.get("rareEffect") and sinfo_item.get("rareBonus"):
                it["rareEffect"] = sinfo_item["rareBonus"]

        it["setInfo"] = sinfo_item

    return catalog_items
