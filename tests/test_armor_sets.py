import os
import sys
import unittest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(ROOT_DIR, "app")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import armor_sets  # noqa: E402


class TestArmorSetsAndBonuses(unittest.TestCase):
    def test_all_grades_set_uppers_resolve_bonuses_rare_and_enchant(self) -> None:
        # NG, D, C, B, A, S upper-bodies must all resolve setInfo cleanly
        for name, expected_sub in [
            ("Bronze Breastplate", "P. Def."),
            ("Brigandine Breastplate", "+5%"),
            ("Salamander Skin Mail", "STR +2"),
            ("Sage's Worn Robe", "+12%"),
            ("Karmian Tunic", "+15%"),
            ("Plated Leather Shirt", "STR +4"),
            ("Full Plate Armor", "+270"),
            ("Rind Leather Armor", "STR +2"),
            ("Robe of Seal", "+15%"),
            ("Zubei's Breastplate", "STR +1"),
            ("Blue Wolf Breastplate", "STR +3"),
            ("Blue Wolf Tunic", "+206"),
            ("Doom Plate Armor", "CON +3"),
            ("Tallum Plate Armor", "+8%"),
            ("Majestic Leather Armor", "DEX +2"),
            ("Imperial Crusader Breastplate", "+8%"),
            ("Draconic Leather Armor", "DEX +1"),
            ("Major Arcana Robe", "+17%"),
        ]:
            info = armor_sets.get_set_info_for_item(name)
            self.assertIsNotNone(info, f"Missing setInfo for {name}")
            self.assertIn(expected_sub, info["setBonus"], f"Unexpected bonus for {name}: {info['setBonus']}")

        # Craftable B/A/S sets must expose Rare counterpart link & Rare bonus
        zubei = armor_sets.get_set_info_for_item("Zubei's Breastplate")
        self.assertTrue(zubei["hasRare"])
        self.assertEqual(zubei["rareItemName"], "Zubei's Breastplate [Rare]")
        self.assertIn("P. Def.", zubei["rareBonus"])
        self.assertIn("P. Def.", zubei["plus6SetBonus"])
        self.assertIn("+44", zubei["plus6SetBonus"])

        bw_robe = armor_sets.get_set_info_for_item("Blue Wolf Tunic")
        self.assertTrue(bw_robe["hasRare"])
        self.assertEqual(bw_robe["rareItemName"], "Blue Wolf Tunic [Rare]")
        self.assertIn("150", bw_robe["rareBonus"])

        # D/C sets do not falsely advertise craftable Rare upper-body
        karm = armor_sets.get_set_info_for_item("Karmian Tunic")
        self.assertFalse(karm["hasRare"])
        self.assertIn("P. Def.", karm["plus6SetBonus"])

    def test_enchant_scaling_for_plus4_and_plus6_variants(self) -> None:
        bw = armor_sets.get_set_info_for_item("Blue Wolf Breastplate")
        eff4 = armor_sets.compute_enchant_effect_for_upper(bw, 4)
        self.assertIn("Заточка +4", eff4)
        self.assertIn("Макс. HP +34", eff4)
        self.assertIn("лишилось +2", eff4)

        eff6 = armor_sets.compute_enchant_effect_for_upper(bw, 6)
        self.assertIn("Заточка +6", eff6)
        self.assertIn("Макс. HP +136", eff6)
        self.assertIn("При заточці всього сету ≥+6 активується", eff6)
        self.assertIn("+44", eff6)

    def test_enrich_catalog_attaches_set_info_to_normal_rare_and_enchanted_and_adds_missing_uppers(self) -> None:
        mock_full = [
            {"id": 358, "name": "Blue Wolf Breastplate", "cat": "Armor", "grade": "B"},
            {"id": 358, "name": "+4 Blue Wolf Breastplate", "cat": "Armor", "grade": "B"},
            {"id": 11402, "name": "Blue Wolf Tunic [Rare]", "cat": "Armor", "grade": "B"},
            {"id": 5287, "name": "Sealed Dark Crystal Breastplate", "cat": "Armor", "grade": "A"},
            {"id": 0, "name": "Full Plate Armor", "cat": "Armor", "grade": "C"},
        ]
        armor_sets.enrich_catalog_with_armor_sets(mock_full, add_missing_uppers=True)
        by_name = {x["name"]: x for x in mock_full}

        # Missing unsealed A/S/C upper-bodies added & Full Plate ID fixed to 356
        self.assertEqual(by_name["Full Plate Armor"]["id"], 356)
        self.assertIn("Chain Mail Shirt", by_name)
        self.assertIn("Dark Crystal Breastplate", by_name)
        self.assertIn("Tallum Plate Armor", by_name)
        self.assertIn("Majestic Robe", by_name)

        # Normal base item has setInfo without activeEnchant / isRareItem
        bw_norm = by_name["Blue Wolf Breastplate"]["setInfo"]
        self.assertEqual(bw_norm["setName"], "Blue Wolf Heavy Set")
        self.assertFalse(bw_norm.get("isRareItem", False))
        self.assertEqual(bw_norm.get("activeEnchant", 0), 0)

        # +4 item has activeEnchant=4 and computed bonus
        bw_p4 = by_name["+4 Blue Wolf Breastplate"]["setInfo"]
        self.assertEqual(bw_p4["activeEnchant"], 4)
        self.assertIn("Макс. HP +34", bw_p4["activeEnchantBonus"])

        # [Rare] item is flagged as Rare and receives rareEffect
        bwt_rare = by_name["Blue Wolf Tunic [Rare]"]
        self.assertTrue(bwt_rare["setInfo"]["isRareItem"])
        self.assertIn("150", bwt_rare["rareEffect"])

        # Sealed item is marked isSealed=True
        self.assertTrue(by_name["Sealed Dark Crystal Breastplate"]["setInfo"]["isSealed"])

    def test_no_russianisms_in_set_descriptions_and_index_html_hooks_present(self) -> None:
        forbidden_chars = set("ыэъёЫЭЪЁ")
        for spec in armor_sets.ARMOR_SET_DEFINITIONS:
            for field in ("setBonus", "shieldBonus", "rareBonus", "armorTypeLabel"):
                txt = str(spec.get(field) or "")
                bad = forbidden_chars.intersection(txt)
                self.assertFalse(bad, f"Russian characters {bad} found in {spec['setName']}.{field}: {txt}")

        index_path = os.path.join(APP_DIR, "index.html")
        with open(index_path, "r", encoding="utf-8") as fh:
            html = fh.read()

        self.assertIn("renderSetInfoCompactHtml", html)
        self.assertIn("renderSetInfoModalHtml", html)
        self.assertIn("computeSetEnchantBonusJs", html)
        self.assertIn("data-qchip=\"sets\"", html)
        self.assertIn("_setSearchLow", html)


if __name__ == "__main__":
    unittest.main()
