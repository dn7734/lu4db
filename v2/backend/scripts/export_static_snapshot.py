"""Export sanitized read-only public JSON snapshots for standalone GitHub Pages hosting."""

import argparse
import json
import os
import shutil
import sys
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.abspath(os.path.join(_HERE, ".."))
_REPO_ROOT = os.path.abspath(os.path.join(_BACKEND_DIR, "..", ".."))
_LEGACY_APP_DIR = os.path.join(_REPO_ROOT, "app")
for _p in (_LEGACY_APP_DIR, _BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.db.models import Base  # noqa: E402
from app.db.session import SessionLocal, engine, ensure_v2_schema_upgrades  # noqa: E402
from app.services import (  # noqa: E402
    base_search_service,
    knowledge_service,
    market_service,
    tavern_service,
)


def _write_json(path: str, payload: Any) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(raw)
    return len(raw)


def _copy_dir_contents(src: str, dst: str) -> None:
    if not os.path.isdir(src):
        return
    os.makedirs(dst, exist_ok=True)
    shutil.copytree(src, dst, dirs_exist_ok=True)


def export_snapshot(out_dir: str) -> None:
    Base.metadata.create_all(bind=engine)
    ensure_v2_schema_upgrades(engine)

    snap_dir = os.path.join(out_dir, "snapshot")
    os.makedirs(snap_dir, exist_ok=True)

    total_bytes = 0
    with SessionLocal() as db:
        total_bytes += _write_json(
            os.path.join(snap_dir, "stats.json"),
            market_service.get_dashboard_stats(db),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "raidbosses.json"),
            knowledge_service.query_raidbosses(db, limit_drops=None)
            if "limit_drops" in knowledge_service.query_raidbosses.__code__.co_varnames
            else knowledge_service.query_raidbosses(db),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "base.json"),
            base_search_service.search_unified_base(
                db, q="", mode="all", limit_items=4000, limit_mobs=1200
            ),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "spoil.json"),
            knowledge_service.query_spoil(db, min_lvl=1, max_lvl=85, mode="all", limit=1200),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "mobmap.json"),
            knowledge_service.query_mobmap(db, min_lvl=1, max_lvl=85, limit=1000),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "books.json"),
            knowledge_service.query_books(db),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "alchemy.json"),
            knowledge_service.query_alchemy(db),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "guides.json"),
            knowledge_service.query_guides(),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "signals.json"),
            market_service.query_signals(db, limit=300),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "catalog.json"),
            market_service.query_catalog_page(db, page=1, page_size=4000),
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "market_lots.json"),
            market_service.query_market_lots(db, page=1, page_size=4000),
        )
        tavern_data = tavern_service.query_tavern_lots(
            db, status="active", page=1, page_size=1500
        )
        total_bytes += _write_json(
            os.path.join(snap_dir, "tavern_lots.json"),
            tavern_data,
        )

    # Copy maps & chibi avatars so GitHub Pages renders visuals standalone
    _copy_dir_contents(os.path.join(_REPO_ROOT, "v2", "data", "maps"), os.path.join(out_dir, "maps"))
    _copy_dir_contents(os.path.join(_REPO_ROOT, "app", "assets", "chibi"), os.path.join(out_dir, "assets", "chibi"))
    detail_map = os.path.join(_REPO_ROOT, "app", "assets", "detail_map.webp")
    if os.path.isfile(detail_map):
        os.makedirs(os.path.join(out_dir, "assets"), exist_ok=True)
        shutil.copy2(detail_map, os.path.join(out_dir, "assets", "detail_map.webp"))

    print(f"EXPORTED_SNAPSHOT_OK dir={snap_dir} json_mb={total_bytes / 1024 / 1024:.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export public static JSON snapshot for GitHub Pages")
    parser.add_argument("--out", required=True, help="Target dist directory (e.g. v2/frontend/dist)")
    args = parser.parse_args()
    export_snapshot(os.path.abspath(args.out))


if __name__ == "__main__":
    main()
