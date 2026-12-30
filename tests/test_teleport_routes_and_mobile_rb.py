"""Unit tests for Raid Boss teleport routing, LAN phone access, and mobile RB UI."""

import json
import os
from pathlib import Path
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_DIR = os.path.join(ROOT, "app")
V2_BACKEND = os.path.join(ROOT, "v2", "backend")
for _p in (APP_DIR, V2_BACKEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app as v2_app  # noqa: E402
from app.services.teleport_service import compass_direction_uk, compute_teleport_route  # noqa: E402


class TestTeleportRoutesAndMobileRB(unittest.TestCase):
    def test_compass_direction_uk_all_eight_sectors(self) -> None:
        self.assertEqual(compass_direction_uk(0, -1000), "на північ")
        self.assertEqual(compass_direction_uk(1000, -1000), "на північний схід")
        self.assertEqual(compass_direction_uk(1000, 0), "на схід")
        self.assertEqual(compass_direction_uk(1000, 1000), "на південний схід")
        self.assertEqual(compass_direction_uk(0, 1000), "на південь")
        self.assertEqual(compass_direction_uk(-1000, 1000), "на південний захід")
        self.assertEqual(compass_direction_uk(-1000, 0), "на захід")
        self.assertEqual(compass_direction_uk(-1000, -1000), "на північний захід")

    def test_verified_numbered_teleport_formats_slot_number(self) -> None:
        custom_points = [
            {
                "townEn": "Heine",
                "townUk": "Хейн",
                "tpNameEn": "Alligator Island",
                "tpNameUk": "Острів Алігаторів",
                "gx": 109900,
                "gy": 173300,
                "number": 8,
                "verified": True,
                "isTown": False,
            }
        ]
        route = compute_teleport_route(109900, 168000, points=custom_points)
        self.assertIsNotNone(route)
        self.assertTrue(route["verified"])
        self.assertEqual(route["tpNumber"], 8)
        self.assertEqual(route["directionUk"], "на північ")
        self.assertIn("ТП Хейн → №8 (Alligator Island) → на північ", route["summaryUk"])

    def test_all_161_raidbosses_have_teleport_routes(self) -> None:
        rb_path = os.path.join(ROOT, "v2", "data", "knowledge", "raidbosses.json")
        with open(rb_path, "r", encoding="utf-8") as fh:
            bosses = json.load(fh).get("bosses") or []
        self.assertGreaterEqual(len(bosses), 150)
        for rb in bosses:
            route = compute_teleport_route(rb.get("gx"), rb.get("gy"), rb.get("locations"))
            self.assertIsNotNone(route, f"Missing route for {rb.get('name')}")
            self.assertTrue(route["townUk"])
            self.assertTrue(route["summaryUk"].startswith("ТП "))

    def test_raidbosses_api_search_by_town_and_network_info(self) -> None:
        client = TestClient(v2_app)
        r_heine = client.get("/api/v2/raidbosses?q=Хейн")
        self.assertEqual(r_heine.status_code, 200)
        data = r_heine.json()
        self.assertGreater(len(data["bosses"]), 0)
        self.assertIn("Хейн", data["bosses"][0]["route"]["summaryUk"])

        r_net = client.get("/api/v2/network-info")
        self.assertEqual(r_net.status_code, 200)
        net = r_net.json()
        self.assertTrue(net["ok"])
        self.assertIn("lanUrl", net)
        self.assertIn("port", net)

    def test_mobile_rb_ui_defaults_and_pure_ukrainian(self) -> None:
        settings_tsx = (Path(ROOT) / "v2/frontend/src/tabs/SettingsTab.tsx").read_text(encoding="utf-8")
        self.assertIn("raidbosses: true", settings_tsx)
        self.assertIn("Доступ із телефону", settings_tsx)

        rb_tsx = (Path(ROOT) / "v2/frontend/src/tabs/RaidBossesTab.tsx").read_text(encoding="utf-8")
        self.assertIn("rb.route", rb_tsx)
        self.assertIn("detailPanelRef", rb_tsx)
        self.assertIn("grid-cols-2 gap-2 sm:grid-cols-5", rb_tsx)

        run_pyw = (Path(ROOT) / "v2/backend/run_server.pyw").read_text(encoding="utf-8")
        self.assertIn('"0.0.0.0"', run_pyw)

        bad_chars = set("ыэъёЫЭЪЁ")
        for rel in (
            "v2/frontend/src/tabs/RaidBossesTab.tsx",
            "v2/frontend/src/tabs/SettingsTab.tsx",
            "v2/backend/app/services/teleport_service.py",
            "v2/data/knowledge/teleports_lu4.json",
        ):
            txt = (Path(ROOT) / rel).read_text(encoding="utf-8")
            self.assertFalse(any(ch in txt for ch in bad_chars), f"Found forbidden letter in {rel}")


if __name__ == "__main__":
    unittest.main()
