"""Unit & integration tests for Tavern gender parsing, multi-tasking multifilter, sorting, extension v1.8.0, and unified page header."""

import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(REPO_ROOT, "app")
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")

for p in (APP_DIR, V2_BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import server  # noqa: E402
import tavern_engine  # noqa: E402

from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings as v2_settings  # noqa: E402
from app.db.models import ApiKey, Base, User  # noqa: E402
from app.db.session import configure_database, ensure_v2_schema_upgrades  # noqa: E402
from app.main import app as v2_fastapi_app  # noqa: E402


class TestGenderAndMultifilterEngine(unittest.TestCase):
    def test_parse_gender_from_chibi_and_real_html_snapshots(self) -> None:
        self.assertEqual(tavern_engine.parse_gender_from_chibi("url(/chibi/0_1_1.jpg)"), ("female", "0_1_1.jpg"))
        self.assertEqual(tavern_engine.parse_gender_from_chibi("./Покупка персонажа_files/0_0_0.jpg"), ("male", "0_0_0.jpg"))
        self.assertEqual(tavern_engine.parse_gender_from_chibi("invalid.png"), ("", ""))

        tav_html_path = os.path.join(REPO_ROOT, "Таверна.html")
        if os.path.exists(tav_html_path):
            with open(tav_html_path, "r", encoding="utf-8") as fh:
                list_rows = tavern_engine.parse_tavern_list_html(fh.read())
            self.assertGreaterEqual(len(list_rows), 10)
            female_rows = [r for r in list_rows if r.get("gender") == "female"]
            male_rows = [r for r in list_rows if r.get("gender") == "male"]
            self.assertGreater(len(female_rows), 0)
            self.assertGreater(len(male_rows), 0)

        purch_html_path = os.path.join(REPO_ROOT, "Покупка персонажа.html")
        if os.path.exists(purch_html_path):
            with open(purch_html_path, "r", encoding="utf-8") as fh:
                purch = tavern_engine.parse_tavern_purchase_html(fh.read())
            self.assertEqual(purch.get("gender"), "male")
            self.assertEqual(purch.get("chibi"), "0_0_0.jpg")

    def test_search_tavern_lots_multifilter_and_sorting(self) -> None:
        lots = [
            {
                "shopId": 101,
                "title": "Темний Ельф — Старійшина Шилен (Lv. 61)",
                "race": "Темний Ельф",
                "gender": "female",
                "mainClass": "Старійшина Шилен",
                "lvl": 61,
                "mcPrice": 900.0,
                "subclasses": [],
                "status": "active",
                "inventoryItems": [],
                "skills": [],
                "evaluation": {"verdictCode": "fair", "netBodyMcEst": 800, "netProfitEstMc": -100},
            },
            {
                "shopId": 102,
                "title": "Темний Ельф — Заклинач Вітрів (Lv. 67) · Некромант (Lv. 55)",
                "race": "Темний Ельф",
                "gender": "female",
                "mainClass": "Заклинач Вітрів",
                "lvl": 67,
                "mcPrice": 1500.0,
                "subclasses": [{"cls": "Некромант", "lvl": 55}],
                "status": "active",
                "inventoryItems": [{"name": "Avadon Robe", "enchant": 6, "tab": "armor"}],
                "skills": [{"name": "Hurricane", "lvl": 28, "kind": "active", "subjob": "Заклинач Вітрів", "skillId": 1239}],
                "evaluation": {"verdictCode": "profit", "hasEnchantedGear": True, "netBodyMcEst": 400, "netProfitEstMc": 450},
            },
            {
                "shopId": 103,
                "title": "Темний Ельф — Призивач Тіней (Lv. 62) · Тиран (Lv. 61)",
                "race": "Темний Ельф",
                "gender": "male",
                "mainClass": "Призивач Тіней",
                "lvl": 62,
                "mcPrice": 1100.0,
                "subclasses": [{"cls": "Тиран", "lvl": 61}],
                "status": "active",
                "inventoryItems": [],
                "skills": [],
                "evaluation": {"verdictCode": "cheap_body", "netBodyMcEst": 950, "netProfitEstMc": 50},
            },
            {
                "shopId": 104,
                "title": "Людина — Гладіатор (Lv. 56) · Стрілець (Lv. 50)",
                "race": "Людина",
                "gender": "male",
                "mainClass": "Гладіатор",
                "lvl": 56,
                "mcPrice": 700.0,
                "subclasses": [{"cls": "Стрілець", "lvl": 50}],
                "status": "active",
                "inventoryItems": [],
                "skills": [],
                "evaluation": {"verdictCode": "fair", "netBodyMcEst": 650, "netProfitEstMc": -50},
            },
        ]

        # 1. Cheapest with subclass (price_asc + has_subclass)
        res_sub = tavern_engine.search_tavern_lots(lots, has_subclass=True, sort_by="price_asc")
        self.assertEqual([r["lot"]["shopId"] for r in res_sub], [104, 103, 102])

        # 2. Dark Elf Female
        res_de_f = tavern_engine.search_tavern_lots(lots, races=["Темний Ельф"], genders=["female"], sort_by="price_asc")
        self.assertEqual([r["lot"]["shopId"] for r in res_de_f], [101, 102])

        # 3. Class match across subclasses ("Некромант") + enchanted gear
        res_cls_ench = tavern_engine.search_tavern_lots(lots, classes=["Некромант"], has_enchanted=True)
        self.assertEqual([r["lot"]["shopId"] for r in res_cls_ench], [102])

        # 4. Level & max MC cap + sorting modes
        res_lvl = tavern_engine.search_tavern_lots(lots, min_lvl=60, max_lvl=65, max_mc=1200, sort_by="lvl_desc")
        self.assertEqual([r["lot"]["shopId"] for r in res_lvl], [103, 101])
        res_body = tavern_engine.search_tavern_lots(lots, sort_by="body_asc")
        self.assertEqual(res_body[0]["lot"]["shopId"], 102)
        res_prof = tavern_engine.search_tavern_lots(lots, sort_by="profit_desc")
        self.assertEqual(res_prof[0]["lot"]["shopId"], 102)


class TestV1MultifilterAndGenderBackfill(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = server.DB_PATH
        server.DB_PATH = os.path.join(self._tmp.name, "test_v1_multi.json")
        server._invalidate_db_cache()
        server.write_db(server._default_db())
        self.client = server.app.test_client()

    def tearDown(self) -> None:
        server.DB_PATH = self._orig_db_path
        server._invalidate_db_cache()
        self._tmp.cleanup()

    def test_v1_visible_meta_backfill_and_search_multifilter(self) -> None:
        # Initial scan without gender
        self.client.post(
            "/api/tavern/sync",
            json={
                "server": "Lu4 - Black",
                "lots": [
                    {
                        "shopId": 5001,
                        "race": "Темний Ельф",
                        "title": "Темний Ельф — Старійшина Шилен (Lv. 60)",
                        "mainClass": "Старійшина Шилен",
                        "lvl": 60,
                        "mcPrice": 800,
                        "subclasses": [{"cls": "Некромант", "lvl": 45}],
                        "inventoryItems": [],
                    },
                    {
                        "shopId": 5002,
                        "race": "Темний Ельф",
                        "title": "Темний Ельф — Мандрівник Безодні (Lv. 59)",
                        "mainClass": "Мандрівник Безодні",
                        "lvl": 59,
                        "mcPrice": 600,
                        "subclasses": [],
                        "gender": "male",
                        "chibi": "2_0_0.jpg",
                        "inventoryItems": [],
                    },
                ],
            },
        )
        # Subsequent list visit sends visibleMeta with chibi 2_1_1.jpg for 5001 -> backfills female!
        self.client.post(
            "/api/tavern/sync",
            json={
                "server": "Lu4 - Black",
                "visibleIds": [5001, 5002],
                "visibleMeta": [{"shopId": 5001, "gender": "female", "chibi": "2_1_1.jpg"}],
                "lots": [],
            },
        )
        r_f = self.client.get(
            "/api/tavern/search?races=%D0%A2%D0%B5%D0%BC%D0%BD%D0%B8%D0%B9%20%D0%95%D0%BB%D1%8C%D1%84&genders=female&has_subclass=1&sort=price_asc"
        ).get_json()
        self.assertEqual(r_f["total"], 1)
        self.assertEqual(r_f["items"][0]["shopId"], 5001)
        self.assertEqual(r_f["items"][0]["gender"], "female")


class TestV2MultifilterAndSchemaUpgrade(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = v2_settings.database_url
        db_file = os.path.join(self._tmp.name, "test_v2_multi.db").replace("\\", "/")
        self._engine = configure_database(f"sqlite:///{db_file}")
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            user = User(username="multi_tester", display_name="Multi Tester", role="trusted_scanner", trust_score=1.0)
            db.add(user)
            db.flush()
            self.ext_key = generate_api_key("lu4_ext")
            db.add(
                ApiKey(
                    user_id=user.id,
                    name="ext-multi",
                    key_prefix=self.ext_key[:12],
                    key_hash=hash_api_key(self.ext_key),
                    scopes=["tavern:ingest"],
                )
            )
            db.commit()
        self.client = TestClient(v2_fastapi_app)

    def tearDown(self) -> None:
        from app.db import session as sess_mod

        try:
            self.client.close()
        except Exception:
            pass
        for eng_obj in (self._engine, sess_mod.engine):
            try:
                eng_obj.dispose()
            except Exception:
                pass
        configure_database(self._orig_db_url)
        self._tmp.cleanup()

    def test_v2_multifilter_gender_subclass_sort_and_upgrade(self) -> None:
        headers = {"Authorization": f"Bearer {self.ext_key}"}
        r_sync = self.client.post(
            "/api/v2/tavern/sync",
            headers=headers,
            json={
                "lots": [
                    {
                        "shopId": 888001,
                        "title": "Темний Ельф — Старійшина Шилен (Lv. 62) · Некромант (Lv. 50)",
                        "mcPrice": 1400,
                        "lvl": 62,
                        "race": "Темний Ельф",
                        "gender": "female",
                        "chibi": "2_1_1.jpg",
                        "mainClass": "Старійшина Шилен",
                        "subclasses": [{"cls": "Некромант", "lvl": 50}],
                        "inventoryItems": [
                            {"name": "Cursed Dagger", "grade": "C", "enchant": 4, "tab": "weapon", "qty": 1, "isPersonal": False},
                            {"name": "Personal Necklace", "grade": "A", "enchant": 6, "tab": "accessory", "qty": 1, "isPersonal": True},
                        ],
                    },
                    {
                        "shopId": 888002,
                        "title": "Темний Ельф — Старійшина Шилен (Lv. 58)",
                        "mcPrice": 700,
                        "lvl": 58,
                        "race": "Темний Ельф",
                        "gender": "male",
                        "chibi": "2_1_0.jpg",
                        "mainClass": "Старійшина Шилен",
                        "subclasses": [],
                        "inventoryItems": [
                            {"name": "Zubei's Breastplate", "grade": "B", "enchant": 3, "tab": "armor", "qty": 1, "isPersonal": False},
                        ],
                    },
                ]
            },
        )
        self.assertEqual(r_sync.status_code, 200)

        r_q = self.client.get(
            "/api/v2/tavern/lots?races=%D0%A2%D0%B5%D0%BC%D0%BD%D0%B8%D0%B9%20%D0%95%D0%BB%D1%8C%D1%84&genders=female&has_subclass=true&sort=price_asc"
        )
        self.assertEqual(r_q.status_code, 200)
        d = r_q.json()
        self.assertEqual(d["total"], 1)
        self.assertEqual(d["withGenderCount"], 2)
        self.assertEqual(d["items"][0]["shopId"], 888001)
        self.assertEqual(d["items"][0]["gender"], "female")

        # Filter by equipment class (weapon), grade (C), and min_enchant (+4): matches 888001, not 888002
        r_eq = self.client.get("/api/v2/tavern/lots?equip_tabs=weapon&equip_grades=C&min_enchant=4")
        self.assertEqual(r_eq.status_code, 200)
        d_eq = r_eq.json()
        self.assertEqual(d_eq["total"], 1)
        self.assertEqual(d_eq["items"][0]["shopId"], 888001)
        self.assertEqual(d_eq["items"][0]["matchedItems"][0]["name"], "Cursed Dagger")
        self.assertEqual(d_eq["items"][0]["matchedItems"][0]["enchant"], 4)
        self.assertEqual(d_eq["items"][0]["avatarUrl"], "/assets/chibi/2_1_1.jpg")

        # Chibi static asset must be served cleanly from /assets/chibi/
        r_img = self.client.get("/assets/chibi/2_0_0.jpg")
        self.assertEqual(r_img.status_code, 200)
        self.assertGreater(len(r_img.content), 1000)

        # Personal A +6 accessory MUST NOT match non-personal equipment filters
        r_pers = self.client.get("/api/v2/tavern/lots?equip_tabs=accessory&equip_grades=A&min_enchant=5")
        self.assertEqual(r_pers.status_code, 200)
        self.assertEqual(r_pers.json()["total"], 0)

        # Armor grade B min_enchant +3 matches 888002
        r_arm = self.client.get("/api/v2/tavern/lots?equip_tabs=armor&equip_grades=B&min_enchant=3")
        self.assertEqual(r_arm.status_code, 200)
        self.assertEqual(r_arm.json()["total"], 1)
        self.assertEqual(r_arm.json()["items"][0]["shopId"], 888002)

        legacy_db = os.path.join(self._tmp.name, "legacy_v2_multi.db")
        con = sqlite3.connect(legacy_db)
        con.execute("CREATE TABLE tavern_lots (shop_id BIGINT PRIMARY KEY, title VARCHAR(220) NOT NULL)")
        con.commit()
        con.close()
        eng_tmp = configure_database(f"sqlite:///{legacy_db.replace(chr(92), '/')}")
        try:
            ensure_v2_schema_upgrades(eng_tmp)
            con2 = sqlite3.connect(legacy_db)
            cols = {row[1] for row in con2.execute("PRAGMA table_info(tavern_lots)").fetchall()}
            con2.close()
            self.assertTrue({"skills", "gender", "chibi"}.issubset(cols))
        finally:
            eng_tmp.dispose()


class TestUnifiedHeadersAndExtensionV180(unittest.TestCase):
    def test_extension_v180_and_page_headers(self) -> None:
        ext_dir = os.path.join(REPO_ROOT, "tavern_extension")
        with open(os.path.join(ext_dir, "manifest.json"), "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        ver = str(manifest.get("version") or "")
        self.assertRegex(ver, r"^1\.(8|9)\.\d+$")
        self.assertRegex(str(manifest.get("version_name") or ""), rf"^{re.escape(ver)} \(\d{{4}}-\d{{2}}-\d{{2}}\)$")

        with open(os.path.join(ext_dir, "content.js"), "r", encoding="utf-8") as fh:
            cs = fh.read()
        self.assertIn("function parseChibiGender", cs)
        self.assertIn("visibleMeta", cs)

        with open(os.path.join(ext_dir, "background.js"), "r", encoding="utf-8") as fh:
            bg = fh.read()
        self.assertIn("visible_meta", bg)

        with open(os.path.join(APP_DIR, "index.html"), "r", encoding="utf-8") as fh:
            idx_html = fh.read()
        for hook in (
            'id="hdr-page-title"',
            'id="hdr-page-pill"',
            'id="tav-filter-sort"',
            'id="tavern-multifilter"',
            'id="tav-flt-has-sub"',
            'id="tav-class-chips"',
            "updateActivePageHeader",
            "applyTavernPreset",
        ):
            self.assertIn(hook, idx_html)

        with open(os.path.join(REPO_ROOT, "v2", "frontend", "src", "App.tsx"), "r", encoding="utf-8") as fh:
            app_tsx = fh.read()
        self.assertIn("v2-active-page-title", app_tsx)
        self.assertIn("Поточна сторінка", app_tsx)

        with open(os.path.join(REPO_ROOT, "v2", "frontend", "src", "tabs", "TavernTab.tsx"), "r", encoding="utf-8") as fh:
            tav_tsx = fh.read()
        for tok in ("Амуніція:", "Зброя", "Броня", "Біжутерія", "equip_tabs", "equip_grades", "min_enchant", "<table", "lvl_asc", "body_desc", "resolveLotAvatarUrl", "♂ Чоловік", "♀ Жінка"):
            self.assertIn(tok, tav_tsx)
        self.assertNotIn("Темні Ельфи (Female)", tav_tsx)
        self.assertNotIn("Темні Ельфи (Female)", idx_html)
        self.assertIn("resolveTavernAvatarUrl", idx_html)
        self.assertIn("♂ Чоловік", idx_html)
        self.assertIn("♀ Жінка", idx_html)
        self.assertLess(tav_tsx.index("Пошук по всій Таверні"), tav_tsx.index("<table"))


class TestEquipmentFiltersEngine(unittest.TestCase):
    def test_chibi_assets_and_resolver(self) -> None:
        chibi_dir = os.path.join(APP_DIR, "assets", "chibi")
        for r in range(5):
            for m in range(2):
                for s in range(2):
                    self.assertTrue(os.path.isfile(os.path.join(chibi_dir, f"{r}_{m}_{s}.jpg")))

        self.assertEqual(
            tavern_engine.resolve_tavern_chibi(race="Темний Ельф", main_class="Танцюрист з Лезами", gender="male"),
            "/assets/chibi/2_0_0.jpg",
        )
        self.assertEqual(
            tavern_engine.resolve_tavern_chibi(race="Гном", main_class="Мисливець за Винагородою", gender="female"),
            "/assets/chibi/4_0_1.jpg",
        )
        self.assertEqual(
            tavern_engine.resolve_tavern_chibi(chibi="1_1_1.jpg", race="Гном", gender="male"),
            "/assets/chibi/1_1_1.jpg",
        )
    def test_search_tavern_lots_by_equip_class_grade_and_enchant(self) -> None:
        from tavern_engine import search_tavern_lots

        lots = [
            {
                "shopId": 1,
                "title": "Char Weapon C +4",
                "status": "active",
                "mcPrice": 500,
                "lvl": 45,
                "inventoryItems": [
                    {"name": "Mithril Shirt", "tab": "armor", "grade": "D", "enchant": 0, "isPersonal": False},
                    {"name": "Homunkulus's Sword", "tab": "weapon", "grade": "C", "enchant": 4, "sa": "Acumen", "isPersonal": False},
                    {"name": "Enchanted Scroll", "tab": "other", "grade": "A", "enchant": 5, "isPersonal": False},
                ],
                "skills": [],
            },
            {
                "shopId": 2,
                "title": "Char Jewelry B +3",
                "status": "active",
                "mcPrice": 900,
                "lvl": 58,
                "inventoryItems": [
                    {"name": "Ring of Black Ore", "tab": "accessory", "grade": "B", "enchant": 3, "isPersonal": False},
                    {"name": "Personal Sword", "tab": "weapon", "grade": "B", "enchant": 8, "isPersonal": True},
                ],
                "skills": [],
            },
        ]

        # 1. Weapon + C/B grade + min_enchant 4 -> only lot 1
        res1 = search_tavern_lots(lots, equip_tabs=["weapon"], equip_grades=["C", "B"], min_enchant=4)
        self.assertEqual([r["lot"]["shopId"] for r in res1], [1])
        self.assertEqual(res1[0]["matchedItems"][0]["name"], "Homunkulus's Sword")

        # 2. Grade A + min_enchant 5 -> 0 (Enchanted Scroll has tab='other', not equipment!)
        res2 = search_tavern_lots(lots, equip_grades=["A"], min_enchant=5)
        self.assertEqual(res2, [])

        # 3. Accessory grade B -> lot 2
        res3 = search_tavern_lots(lots, equip_tabs=["accessory"], equip_grades=["B"])
        self.assertEqual([r["lot"]["shopId"] for r in res3], [2])

        # 4. Personal weapon +8 must be ignored by equip filter
        res4 = search_tavern_lots(lots, equip_tabs=["weapon"], min_enchant=7)
        self.assertEqual(res4, [])

        # 5. Bidirectional column sorting modes (lvl_asc vs lvl_desc, price_asc vs price_desc, body_desc)
        asc_lvl = [r["lot"]["shopId"] for r in search_tavern_lots(lots, sort_by="lvl_asc")]
        desc_lvl = [r["lot"]["shopId"] for r in search_tavern_lots(lots, sort_by="lvl_desc")]
        self.assertEqual(asc_lvl, [1, 2])
        self.assertEqual(desc_lvl, [2, 1])

        asc_pr = [r["lot"]["shopId"] for r in search_tavern_lots(lots, sort_by="price_asc")]
        desc_pr = [r["lot"]["shopId"] for r in search_tavern_lots(lots, sort_by="price_desc")]
        self.assertEqual(asc_pr, [1, 2])
        self.assertEqual(desc_pr, [2, 1])
