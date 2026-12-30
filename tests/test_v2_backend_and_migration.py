"""Unit & integration tests for LU4 Black Companion v2 FastAPI backend, security, real-time broker & migration."""

from datetime import datetime, timedelta, timezone
import os
import sys
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
V2_BACKEND = os.path.join(REPO_ROOT, "v2", "backend")
if V2_BACKEND not in sys.path:
    sys.path.insert(0, V2_BACKEND)

from app.auth import generate_api_key, hash_api_key  # noqa: E402
from app.config import settings  # noqa: E402
from app.db.models import ApiKey, Base, CatalogCraftIngredient, CatalogItem, MarketLot, Mob, MobDrop, TavernLot, User  # noqa: E402
from app.db.session import configure_database  # noqa: E402
from app.main import app  # noqa: E402
from app.realtime import broker  # noqa: E402
from app.services.tavern_service import clear_in_memory_claims  # noqa: E402
from scripts import migrate_v1_json  # noqa: E402


class TestV2BackendAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_url = settings.database_url
        db_file = os.path.join(self._tmp.name, "test_v2.db").replace("\\", "/")
        self._test_db_url = f"sqlite:///{db_file}"
        self._engine = configure_database(self._test_db_url)
        Base.metadata.drop_all(bind=self._engine)
        Base.metadata.create_all(bind=self._engine)
        clear_in_memory_claims()

        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            self.u1 = User(username="member1", display_name="Member 1", role="member", trust_score=0.6)
            self.u2 = User(username="member2", display_name="Member 2", role="member", trust_score=0.6)
            self.u_trusted = User(username="trusted1", display_name="Trusted Scanner", role="trusted_scanner", trust_score=1.0)
            db.add_all([self.u1, self.u2, self.u_trusted])
            db.flush()

            self.k_hud_u1 = generate_api_key("lu4_hud")
            self.k_ext_u1 = generate_api_key("lu4_ext")
            self.k_hud_u2 = generate_api_key("lu4_hud")
            self.k_trusted = generate_api_key("lu4_hud")

            db.add_all([
                ApiKey(user_id=self.u1.id, name="u1-hud", key_prefix=self.k_hud_u1[:12], key_hash=hash_api_key(self.k_hud_u1), scopes=["market:ingest", "settings:read"]),
                ApiKey(user_id=self.u1.id, name="u1-ext", key_prefix=self.k_ext_u1[:12], key_hash=hash_api_key(self.k_ext_u1), scopes=["tavern:ingest"]),
                ApiKey(user_id=self.u2.id, name="u2-hud", key_prefix=self.k_hud_u2[:12], key_hash=hash_api_key(self.k_hud_u2), scopes=["market:ingest", "tavern:ingest", "settings:read"]),
                ApiKey(user_id=self.u_trusted.id, name="tr-hud", key_prefix=self.k_trusted[:12], key_hash=hash_api_key(self.k_trusted), scopes=["market:ingest", "settings:read"]),
                CatalogItem(external_l2_id=1865, name="Varnish", name_norm="varnish", base_item_norm="varnish", category="Crafting", is_equipment=False, grade="NG", npc_price=200, lu4db_price=1800),
                CatalogItem(external_l2_id=1870, name="Coal", name_norm="coal", base_item_norm="coal", category="Crafting", is_equipment=False, grade="NG", npc_price=200, lu4db_price=1500),
                CatalogItem(external_l2_id=1458, name="Crystal: D-Grade", name_norm="crystal: d-grade", base_item_norm="crystal: d-grade", category="Crafting", is_equipment=False, grade="D", npc_price=0, lu4db_price=250),
                CatalogItem(external_l2_id=2411, name="Brigandine Helmet", name_norm="brigandine helmet", base_item_norm="brigandine helmet", category="Armor", is_equipment=True, grade="D", npc_price=86100, crystals=159, lu4db_price=170000),
            ])
            db.commit()
            self.u1_id = self.u1.id
            self.u2_id = self.u2.id

        self.client = TestClient(app)

    def tearDown(self) -> None:
        from app.db import session as sess_mod

        clear_in_memory_claims()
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

    def _auth(self, key: str) -> dict:
        return {"Authorization": f"Bearer {key}"}

    def test_health_and_scoped_auth_idempotency(self) -> None:
        r_hp = self.client.get("/api/v2/health")
        self.assertEqual(r_hp.status_code, 200)
        hp = r_hp.json()
        self.assertTrue(hp["ok"])
        self.assertNotIn("dbPath", hp)

        payload = {
            "device_id": "pc-1",
            "events": [
                {"event_id": "ev-coal-1", "item": "Coal", "type": "Sell", "price": 1450, "qty": 100, "seller": "MinerBob"}
            ],
        }
        # 1. Unauthenticated -> 401
        self.assertEqual(self.client.post("/api/v2/ingest/market-batch", json=payload).status_code, 401)
        # 2. Wrong-scope key (tavern:ingest hitting market:ingest) -> 403
        self.assertEqual(
            self.client.post("/api/v2/ingest/market-batch", json=payload, headers=self._auth(self.k_ext_u1)).status_code,
            403,
        )
        # 3. Valid key + real-time delta publish + duplicate event_id idempotency
        seq_before = broker.current_seq
        r_ok = self.client.post("/api/v2/ingest/market-batch", json=payload, headers=self._auth(self.k_hud_u1))
        self.assertEqual(r_ok.status_code, 200)
        b_ok = r_ok.json()
        self.assertEqual(b_ok["accepted"], 1)
        self.assertEqual(b_ok["duplicates"], 0)
        events = broker.events_since(seq_before)
        self.assertTrue(any(e["channel"] == "market:live" and e["event"] == "lot.batch_upsert" for e in events))

        r_dup = self.client.post("/api/v2/ingest/market-batch", json=payload, headers=self._auth(self.k_hud_u1))
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(r_dup.json()["accepted"], 0)
        self.assertEqual(r_dup.json()["duplicates"], 1)

    def test_20_lot_cap_without_age_autodeletion(self) -> None:
        now_ts = int(time.time())
        old_30d_ts = now_ts - 30 * 86400
        # Old 30-day lot on Varnish MUST stay forever when <= 20 lots in Varnish bucket
        r_old = self.client.post(
            "/api/v2/ingest/market-batch",
            headers=self._auth(self.k_hud_u1),
            json={
                "events": [
                    {"event_id": "var-old-30d", "item": "Varnish", "type": "Sell", "price": 1500, "qty": 50, "seller": "OldVarnishGuy", "observed_ts": old_30d_ts}
                ]
            },
        )
        self.assertEqual(r_old.status_code, 200)

        # Insert 25 distinct sellers on Coal Sell (trusted scanner so single-user cap doesn't trigger early) -> keeps 20 newest
        coal_events = [
            {
                "event_id": f"coal-ev-{i}",
                "item": "Coal",
                "type": "Sell",
                "price": 1400 + i,
                "qty": 10,
                "seller": f"CoalSeller{i:02d}",
                "observed_ts": now_ts - (25 - i) * 60,
            }
            for i in range(25)
        ]
        r_25 = self.client.post("/api/v2/ingest/market-batch", headers=self._auth(self.k_trusted), json={"events": coal_events})
        self.assertEqual(r_25.status_code, 200)
        self.assertEqual(r_25.json()["accepted"], 25)

        r_coal = self.client.get("/api/v2/market/lots", params={"q": "coal", "page_size": 50})
        self.assertEqual(r_coal.json()["total"], 20)
        sellers_kept = {x["seller"] for x in r_coal.json()["items"]}
        self.assertIn("CoalSeller24", sellers_kept)
        self.assertNotIn("CoalSeller00", sellers_kept)

        r_var = self.client.get("/api/v2/market/lots", params={"q": "varnish"})
        self.assertEqual(r_var.json()["total"], 1)
        self.assertEqual(r_var.json()["items"][0]["seller"], "OldVarnishGuy")

    def test_seat_holder_outliers_and_72h_live_buy_signal_rules(self) -> None:
        now_ts = int(time.time())
        stale_ts = now_ts - 90 * 3600  # 90h > 72h cutoff

        events = [
            # Seat-holder placeholders on Varnish (tagged outlier, kept in DB, excluded from signals)
            {"event_id": "v-seat-s", "item": "Varnish", "type": "Sell", "price": 9_999_999, "qty": 1, "seller": "SeatSell", "observed_ts": now_ts},
            {"event_id": "v-seat-b", "item": "Varnish", "type": "Buy", "price": 50, "qty": 1, "seller": "SeatBuy", "observed_ts": now_ts},
            # Stale (>72h) Coal arbitrage must NOT produce signals
            {"event_id": "c-stale-s", "item": "Coal", "type": "Sell", "price": 1000, "qty": 50, "seller": "OldSeller", "observed_ts": stale_ts},
            {"event_id": "c-stale-b", "item": "Coal", "type": "Buy", "price": 1600, "qty": 50, "seller": "OldBuyer", "observed_ts": stale_ts},
            # Fresh <=72h crystal arbitrage: Brigandine Helmet Sell 35k (159 Cry D * 250a = 39,750a -> +4,750a!)
            {"event_id": "d-cry-b", "item": "Crystal: D-Grade", "type": "Buy", "price": 250, "qty": 500, "seller": "CryBuyerD", "observed_ts": now_ts},
            {"event_id": "brig-s", "item": "Brigandine Helmet", "type": "Sell", "price": 35000, "qty": 1, "seller": "CheapHelm", "crystals": 159, "crystal_grade": "D", "observed_ts": now_ts},
        ]
        r = self.client.post("/api/v2/ingest/market-batch", headers=self._auth(self.k_hud_u1), json={"events": events})
        self.assertEqual(r.status_code, 200)

        # Outliers preserved in DB when include_outliers=true, excluded by default
        r_var_all = self.client.get("/api/v2/market/lots", params={"q": "varnish", "include_outliers": "true"}).json()
        self.assertEqual(r_var_all["total"], 2)
        self.assertTrue(all(it["backendPriceFlag"] == "outlier" for it in r_var_all["items"]))

        sigs = self.client.get("/api/v2/signals").json()["items"]
        sig_by_item = {s["baseItem"]: s for s in sigs}
        self.assertNotIn("varnish", sig_by_item)
        self.assertNotIn("coal", sig_by_item)
        self.assertIn("brigandine helmet", sig_by_item)
        self.assertEqual(sig_by_item["brigandine helmet"]["signalType"], "CRYSTAL_FLIP")
        self.assertEqual(sig_by_item["brigandine helmet"]["flipProfit"], 159 * 250 - 35000)

    def test_lot_gone_vote_quorum_and_user_isolation(self) -> None:
        now_ts = int(time.time())
        self.client.post(
            "/api/v2/ingest/market-batch",
            headers=self._auth(self.k_hud_u1),
            json={"events": [{"event_id": "ev-vg-1", "item": "Coal", "type": "Sell", "price": 1400, "qty": 10, "seller": "GoneSeller", "observed_ts": now_ts}]},
        )
        lot_id = self.client.get("/api/v2/market/lots", params={"q": "coal"}).json()["items"][0]["id"]

        # Member 1 votes gone -> hidden personally for Member 1, visible for Member 2
        v1 = self.client.post(f"/api/v2/market/lots/{lot_id}/vote-gone", headers=self._auth(self.k_hud_u1)).json()
        self.assertFalse(v1["globalDeleted"])
        self.assertEqual(self.client.get("/api/v2/market/lots", params={"q": "coal"}, headers=self._auth(self.k_hud_u1)).json()["total"], 0)
        self.assertEqual(self.client.get("/api/v2/market/lots", params={"q": "coal"}, headers=self._auth(self.k_hud_u2)).json()["total"], 1)

        # Member 2 votes gone -> quorum reached -> globally deleted
        v2 = self.client.post(f"/api/v2/market/lots/{lot_id}/vote-gone", headers=self._auth(self.k_hud_u2)).json()
        self.assertTrue(v2["globalDeleted"])
        self.assertEqual(self.client.get("/api/v2/market/lots", params={"q": "coal"}).json()["total"], 0)

        # Per-user settings isolation
        self.client.put("/api/v2/me/settings", headers=self._auth(self.k_hud_u1), json={"market_city": "Гіран", "min_signal_profit": 55000})
        s1 = self.client.get("/api/v2/me/settings", headers=self._auth(self.k_hud_u1)).json()["settings"]
        s2 = self.client.get("/api/v2/me/settings", headers=self._auth(self.k_hud_u2)).json()["settings"]
        self.assertEqual(s1["market_city"], "Гіран")
        self.assertEqual(s1["min_signal_profit"], 55000)
        self.assertEqual(s2["market_city"], "Глудіо")
        self.assertEqual(s2["min_signal_profit"], 10000)

    def test_tavern_claim_dedup_and_safe_server_purchase_url(self) -> None:
        c1 = self.client.post("/api/v2/tavern/claim", headers=self._auth(self.k_ext_u1), json={"shop_ids": [101, 102], "max_claim": 4}).json()
        self.assertEqual(c1["claimed"], [101, 102])
        # Same user can re-claim/renew its own lease without self-locking
        c1_retry = self.client.post("/api/v2/tavern/claim", headers=self._auth(self.k_ext_u1), json={"shop_ids": [101, 102], "max_claim": 4}).json()
        self.assertEqual(c1_retry["claimed"], [101, 102])
        self.assertEqual(c1_retry["skipped"], [])
        # Different user still skips IDs held by user 1
        c2 = self.client.post("/api/v2/tavern/claim", headers=self._auth(self.k_hud_u2), json={"shop_ids": [101, 102, 103], "max_claim": 4}).json()
        self.assertEqual(c2["claimed"], [103])
        self.assertEqual(c2["skipped"], [101, 102])

        # Syncing lot 101 immediately releases its lease so user 2 can claim it
        self.client.post(
            "/api/v2/tavern/sync",
            headers=self._auth(self.k_ext_u1),
            json={
                "lots": [
                    {
                        "shopId": 101,
                        "title": "Test Release (Lv. 50)",
                        "lvl": 50,
                        "mcPrice": 500,
                        "status": "active",
                        "inventoryItems": [],
                    }
                ]
            },
        )
        c2_after = self.client.post("/api/v2/tavern/claim", headers=self._auth(self.k_hud_u2), json={"shop_ids": [101, 102], "max_claim": 4}).json()
        self.assertEqual(c2_after["claimed"], [101])
        self.assertEqual(c2_after["skipped"], [102])

        r_sync = self.client.post(
            "/api/v2/tavern/sync",
            headers=self._auth(self.k_ext_u1),
            json={
                "lots": [
                    {
                        "shopId": 880001,
                        "title": "Bounty Hunter (Lv. 58)",
                        "lvl": 58,
                        "mcPrice": 900,
                        "purchaseUrl": "javascript:alert(1)",
                        "status": "active",
                        "inventoryItems": [{"name": "Varnish", "qty": 100, "grade": "NG", "tab": "resource"}],
                    }
                ]
            },
        )
        self.assertEqual(r_sync.status_code, 200)
        detail = self.client.get("/api/v2/tavern/lots/880001").json()
        self.assertEqual(detail["purchaseUrl"], "https://lu4.org/panel/market/purchase-character/880001")
        self.assertEqual(len(detail["inventoryItems"]), 1)

    def test_tavern_sync_clips_oversized_fields_instead_of_422(self) -> None:
        r_sync = self.client.post(
            "/api/v2/tavern/sync",
            headers=self._auth(self.k_ext_u1),
            json={
                "lots": [
                    {
                        "shopId": 880999,
                        "title": "Людина — Харциз (Lv. 58) " + ("Дуже Довга Назва " * 20),
                        "lvl": 150,
                        "mcPrice": 500,
                        "race": "Людина",
                        "mainClass": "Харциз",
                        "status": "active",
                        "inventoryItems": [
                            {
                                "name": "Homunkulus's Sword",
                                "qty": 0,
                                "grade": "SUPER_LONG_GRADE_TEXT",
                                "tab": "weapon",
                                "enchant": 40,
                                "sa": "Acumen " + ("X" * 120),
                                "augment": "Chance: Temporarily decreases target P. Def. " * 8,
                                "rarity": "Rare",
                                "iconFile": "weapon_" + ("a" * 300) + ".jpg",
                            },
                            {"name": "", "qty": 5, "grade": "NG", "tab": "other"},
                        ],
                        "skills": [
                            {
                                "name": "Archer's Will",
                                "lvl": 0,
                                "enchant": 150,
                                "kind": "toggle",
                                "subjob": "Дуже довгий сабклас " * 10,
                                "iconFile": "skill_" + ("b" * 150) + ".jpg",
                            },
                            {"name": "   ", "lvl": 1, "kind": "active"},
                        ],
                    }
                ]
            },
        )
        self.assertEqual(r_sync.status_code, 200)
        detail = self.client.get("/api/v2/tavern/lots/880999").json()
        self.assertEqual(detail["lvl"], 99)
        self.assertEqual(len(detail["title"]), 220)
        self.assertEqual(len(detail["inventoryItems"]), 1)
        it = detail["inventoryItems"][0]
        self.assertEqual(it["name"], "Homunkulus's Sword")
        self.assertEqual(it["qty"], 1)
        self.assertEqual(it["enchant"], 25)
        self.assertLessEqual(len(it["grade"]), 8)
        self.assertLessEqual(len(it["sa"]), 64)
        self.assertLessEqual(len(it["augment"]), 120)
        self.assertEqual(len(detail["skills"]), 1)
        sk = detail["skills"][0]
        self.assertEqual(sk["lvl"], 1)
        self.assertEqual(sk["enchant"], 99)
        self.assertEqual(sk["kind"], "active")
        self.assertLessEqual(len(sk["subjob"]), 80)

    def test_live_json_migration_parity(self) -> None:
        mig_file = os.path.join(self._tmp.name, "migrated_parity.db").replace("\\", "/")
        mig_url = f"sqlite:///{mig_file}"
        src_json = os.path.join(REPO_ROOT, "app", "lu4_db.json")
        res = migrate_v1_json.run_migration(db_path=src_json, target_db_url=mig_url, create_keys=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mobs"], 1133)
        self.assertEqual(res["quests"], 430)
        self.assertGreaterEqual(res["tavernLots"], 350)
        self.assertGreater(res["marketLots"], 1900)
        self.assertIn("hud", res["issuedKeys"])

        # Check catalog Varnish uniqueness = 1 and spawns endpoint via migrated DB
        r_cat = self.client.get("/api/v2/catalog", params={"q": "varnish"}).json()
        exact_v = [c for c in r_cat["items"] if c["name"].lower() == "varnish"]
        self.assertEqual(len(exact_v), 1)
        r_sp = self.client.get("/api/v2/spawns").json()
        self.assertGreaterEqual(len(r_sp["spawns"]), 1130)

    def test_stats_catalog_detail_and_safe_spa_serving(self) -> None:
        from app.db import session as sess_mod

        with sess_mod.SessionLocal() as db:
            var_row = db.query(CatalogItem).filter(CatalogItem.name_norm == "varnish").one()
            var_id = var_row.item_id
            db.add(CatalogCraftIngredient(product_item_id=var_id, ingredient_name_norm="animal bone", ingredient_name="Animal Bone", qty=5))
            db.add(Mob(mob_id=99001, name="Skeleton Tracker", name_norm="skeleton tracker", lvl=17, loc="Gludio", hp=500, exp=900))
            db.add(MobDrop(mob_id=99001, kind="spoil", item_name="Varnish", item_name_norm="varnish", chance=0.12, avg_qty=1.0))
            db.commit()

        r_st = self.client.get("/api/v2/stats")
        self.assertEqual(r_st.status_code, 200)
        st = r_st.json()
        self.assertGreaterEqual(st["catalogCount"], 4)
        self.assertEqual(st["mobsCount"], 1)

        r_det = self.client.get(f"/api/v2/catalog/{var_id}")
        self.assertEqual(r_det.status_code, 200)
        det = r_det.json()
        self.assertEqual(det["name"], "Varnish")
        self.assertEqual(det["craftIngredients"][0]["name"], "Animal Bone")
        self.assertEqual(det["spoilMobs"][0]["mob"], "Skeleton Tracker")
        self.assertEqual(self.client.get("/api/v2/catalog/9999999").status_code, 404)

        # Built React SPA & safe asset serving
        r_idx = self.client.get("/")
        self.assertEqual(r_idx.status_code, 200)
        self.assertIn("LU4 Grey — База, Таверна", r_idx.text)
        r_map = self.client.get("/assets/detail_map.webp")
        self.assertEqual(r_map.status_code, 200)
        self.assertEqual(self.client.get("/assets/%2e%2e/lu4_db.json").status_code, 404)
        self.assertEqual(self.client.get("/assets/../lu4_db.json").status_code, 404)
        self.assertEqual(self.client.get("/lu4_db.json").status_code, 404)

    def test_v2_frontend_code_hygiene_and_security(self) -> None:
        fe_dir = os.path.join(REPO_ROOT, "v2", "frontend")
        checked = 0
        for root_dir, _dirs, files in os.walk(os.path.join(fe_dir, "src")):
            for fn in files:
                if fn.endswith((".ts", ".tsx", ".css")):
                    checked += 1
                    with open(os.path.join(root_dir, fn), encoding="utf-8") as fh:
                        txt = fh.read()
                    self.assertNotIn("dangerouslySetInnerHTML", txt, fn)
                    self.assertNotIn("backdrop-filter: blur(", txt, fn)
                    for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
                        self.assertNotIn(bad, txt, f"{fn} contains forbidden char {bad!r}")
        with open(os.path.join(fe_dir, "index.html"), encoding="utf-8") as fh:
            idx_html = fh.read()
        for bad in ("ы", "э", "ё", "ъ", "Ы", "Э", "Ё", "Ъ"):
            self.assertNotIn(bad, idx_html)
        self.assertGreaterEqual(checked, 10)


if __name__ == "__main__":
    unittest.main()
