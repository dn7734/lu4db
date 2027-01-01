"""FastAPI v2 application entrypoint for LU4 Black Companion (multi-user + real-time SSE/Centrifugo)."""

import asyncio
from datetime import datetime, timezone
import json
import os
import socket
import sys
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import (
    AuthPrincipal,
    generate_api_key,
    get_current_principal_optional,
    hash_api_key,
    require_principal,
    require_scope,
)
from app.config import settings
from app.db.models import (
    ApiKey,
    Base,
    Mob,
    MobDrop,
    MobSpawn,
    Quest,
    SyncMetadata,
    UserSetting,
    UserSignalHistory,
)
from app.db.session import engine, ensure_v2_schema_upgrades, get_db
from app.realtime import broker
from app.schemas import (
    ApiKeyCreateRequest,
    GiranBotImportRequest,
    MarketBatchIngestRequest,
    RaidBossStatusUpdateRequest,
    SignalHistoryCreateRequest,
    TavernClaimRequest,
    TavernSyncRequest,
    UserSettingsUpdateRequest,
    WidgetConfigUpdateRequest,
)
from app.services import base_search_service, knowledge_service, market_service, tavern_service

app = FastAPI(title="LU4 Grey Companion API", version="2.0.0")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_origin_regex=r"^https://([a-zA-Z0-9-]+\.)?(github\.io|hf\.space|onrender\.com|run\.app)$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Device-ID", "X-HUD-Version"],
)


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next: Any) -> Any:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


@app.exception_handler(RequestValidationError)
async def _log_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    brief = [
        {"loc": list(e.get("loc") or ()), "type": e.get("type"), "msg": e.get("msg")}
        for e in (exc.errors() or [])[:12]
    ]
    try:
        sys.stderr.write(f"[LU4 422] {request.method} {request.url.path} -> {json.dumps(brief, ensure_ascii=False)}\n")
        sys.stderr.flush()
    except Exception:
        pass
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": exc.errors()})


@app.on_event("startup")
def _ensure_tables() -> None:
    Base.metadata.create_all(bind=engine)
    ensure_v2_schema_upgrades(engine)


@app.get("/api/v2/health")
def api_health(db: Session = Depends(get_db)) -> Dict[str, Any]:
    # Never expose local filesystem paths in health responses
    db.scalar(select(func.count()).select_from(UserSetting))
    return {
        "ok": True,
        "service": "lu4-v2-api",
        "seq": broker.current_seq,
        "dialect": engine.dialect.name,
    }


def _detect_lan_ipv4() -> str:
    """Detect the primary LAN IPv4 without sending external traffic or leaking paths."""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("192.0.2.1", 80))
        ip = str(sock.getsockname()[0] or "").strip()
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except OSError:
        pass
    return ""


@app.get("/api/v2/network-info")
def api_network_info(request: Request) -> Dict[str, Any]:
    port = request.url.port or int(os.environ.get("LU4_PORT") or os.environ.get("PORT") or 8000)
    lan_ip = _detect_lan_ipv4()
    return {
        "ok": True,
        "lanIp": lan_ip,
        "port": int(port),
        "lanUrl": f"http://{lan_ip}:{port}" if lan_ip else "",
    }


@app.get("/api/v2/stats")
def api_get_stats(db: Session = Depends(get_db)) -> Dict[str, Any]:
    return market_service.get_dashboard_stats(db)


# ==================== CATALOG, MARKET & SIGNALS ====================


@app.get("/api/v2/catalog")
def api_get_catalog(
    q: str = Query(default="", max_length=120),
    cat: str = Query(default="all", max_length=48),
    grade: str = Query(default="all", max_length=16),
    only_priced: bool = Query(default=False),
    page: int = Query(default=1, ge=1, le=500),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return market_service.query_catalog_page(
        db,
        q=q,
        cat=cat,
        grade=grade,
        only_priced=only_priced,
        page=page,
        page_size=page_size,
    )


@app.get("/api/v2/catalog/{item_id}")
def api_get_catalog_item_detail(item_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    detail = market_service.get_catalog_item_detail(db, item_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Catalog item not found")
    return detail


@app.get("/api/v2/market/lots")
def api_get_market_lots(
    q: str = Query(default="", max_length=120),
    side: str = Query(default="all", max_length=8),
    include_outliers: bool = Query(default=False),
    page: int = Query(default=1, ge=1, le=500),
    page_size: int = Query(default=50, ge=1, le=200),
    principal: Optional[AuthPrincipal] = Depends(get_current_principal_optional),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    viewer_id = principal.user.id if principal else None
    return market_service.query_market_lots(
        db,
        q=q,
        side=side,
        include_outliers=include_outliers,
        viewer_user_id=viewer_id,
        page=page,
        page_size=page_size,
    )


@app.post("/api/v2/ingest/market-batch")
def api_ingest_market_batch(
    payload: MarketBatchIngestRequest,
    principal: AuthPrincipal = Depends(require_scope("market:ingest")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return market_service.ingest_market_batch(
        db,
        user=principal.user,
        device_id=payload.device_id,
        events=payload.events,
        server_name=payload.server_name,
    )


@app.post("/api/v2/market/lots/{lot_id}/vote-gone")
def api_vote_lot_gone(
    lot_id: int,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = market_service.vote_lot_gone(db, principal.user, lot_id)
    if res.get("notFound"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lot not found")
    return res


@app.get("/api/v2/signals")
def api_get_signals(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return market_service.query_signals(db, limit=limit)


# ==================== KNOWLEDGE & PUBLIC LU4 DATA ====================


@app.get("/api/v2/mobmap")
def api_get_mobmap(
    q: str = Query(default="", max_length=120),
    location: str = Query(default="", max_length=120),
    min_lvl: int = Query(default=1, ge=1, le=99),
    max_lvl: int = Query(default=85, ge=1, le=99),
    dungeon_only: bool = Query(default=False),
    limit: int = Query(default=250, ge=1, le=900),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.query_mobmap(
        db, q=q, location=location, min_lvl=min_lvl, max_lvl=max_lvl, dungeon_only=dungeon_only, limit=limit
    )


@app.get("/api/v2/spoil")
def api_get_spoil(
    q: str = Query(default="", max_length=120),
    location: str = Query(default="", max_length=120),
    min_lvl: int = Query(default=40, ge=1, le=99),
    max_lvl: int = Query(default=58, ge=1, le=99),
    mode: str = Query(default="spoil", max_length=16),
    sort: str = Query(default="profit", max_length=24),
    limit: int = Query(default=150, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.query_spoil(
        db, q=q, location=location, min_lvl=min_lvl, max_lvl=max_lvl, mode=mode, sort_by=sort, limit=limit
    )


@app.get("/api/v2/raidbosses")
def api_get_raidbosses(
    q: str = Query(default="", max_length=120),
    status_filter: str = Query(default="all", alias="status", max_length=24),
    min_lvl: int = Query(default=1, ge=1, le=99),
    max_lvl: int = Query(default=90, ge=1, le=99),
    epic_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.query_raidbosses(
        db, q=q, status_filter=status_filter, min_lvl=min_lvl, max_lvl=max_lvl, epic_only=epic_only
    )


@app.post("/api/v2/raidbosses/{boss_id}/status")
def api_update_raidboss_status(
    boss_id: int,
    payload: RaidBossStatusUpdateRequest,
    principal: Optional[AuthPrincipal] = Depends(get_current_principal_optional),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    actor = principal.user.username if principal else "guest"
    res = knowledge_service.update_raidboss_status(
        db,
        boss_id=boss_id,
        status_val=payload.status,
        killed_at_iso=payload.killed_at,
        note=payload.note,
        actor=actor,
    )
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Raid boss not found")
    return res


@app.get("/api/v2/books")
def api_get_books(
    q: str = Query(default="", max_length=120),
    class_slug: str = Query(default="all", max_length=64),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.query_books(db, q=q, class_slug=class_slug)


@app.get("/api/v2/alchemy")
def api_get_alchemy(
    q: str = Query(default="", max_length=120),
    grade: str = Query(default="all", max_length=16),
    group: str = Query(default="all", max_length=80),
    only_recipes: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.query_alchemy(db, q=q, grade=grade, group=group, only_recipes=only_recipes)


@app.get("/api/v2/guides")
def api_get_guides(
    q: str = Query(default="", max_length=120),
    category: str = Query(default="all", max_length=64),
) -> Dict[str, Any]:
    return knowledge_service.query_guides(q=q, category=category)


@app.post("/api/v2/market/import-giran-bot")
def api_import_giran_bot(
    payload: GiranBotImportRequest,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return knowledge_service.import_giran_bot_prices(db, payload.raw_text)


# ==================== UNIFIED BASE SEARCH & WIDGET CONTROL ====================


@app.get("/api/v2/base/search")
def api_base_search(
    q: str = Query(default="", max_length=120),
    mode: str = Query(default="all", max_length=16),
    grade: str = Query(default="all", max_length=16),
    min_lvl: int = Query(default=1, ge=1, le=99),
    max_lvl: int = Query(default=85, ge=1, le=99),
    only_priced: bool = Query(default=False),
    limit_items: int = Query(default=60, ge=1, le=200),
    limit_mobs: int = Query(default=40, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return base_search_service.search_unified_base(
        db,
        q=q,
        mode=mode,
        grade=grade,
        min_lvl=min_lvl,
        max_lvl=max_lvl,
        only_priced=only_priced,
        limit_items=limit_items,
        limit_mobs=limit_mobs,
    )


@app.get("/api/v2/widget/config")
def api_get_widget_config(db: Session = Depends(get_db)) -> Dict[str, Any]:
    return tavern_service.get_widget_config(db)


@app.put("/api/v2/widget/config")
def api_update_widget_config(
    payload: WidgetConfigUpdateRequest,
    request: Request,
    principal: Optional[AuthPrincipal] = Depends(get_current_principal_optional),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    client_host = (request.client.host if request.client else "") or ""
    is_loopback = client_host in ("127.0.0.1", "::1", "localhost", "testclient")
    if principal is None and not is_loopback:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to change widget settings remotely",
        )
    return tavern_service.update_widget_config(
        db,
        tavern_widget_enabled=payload.tavern_widget_enabled,
        enabled_modules=payload.enabled_modules,
    )


# ==================== TAVERN ====================


@app.get("/api/v2/tavern/known-ids")
def api_get_tavern_known_ids(db: Session = Depends(get_db)) -> Dict[str, Any]:
    return tavern_service.get_tavern_known_ids(db)


@app.get("/api/v2/tavern/lots")
def api_get_tavern_lots(
    lot_status: str = Query(default="all", alias="status", max_length=16),
    q: str = Query(default="", max_length=200),
    scope: str = Query(default="all", max_length=16),
    has_skills: bool = Query(default=False),
    races: str = Query(default="", max_length=160),
    classes: str = Query(default="", max_length=400),
    genders: str = Query(default="", max_length=40),
    has_subclass: bool = Query(default=False),
    has_enchanted: bool = Query(default=False),
    has_rare: bool = Query(default=False),
    only_deals: bool = Query(default=False),
    min_lvl: int = Query(default=0, ge=0, le=99),
    max_lvl: int = Query(default=0, ge=0, le=99),
    max_mc: float = Query(default=0.0, ge=0.0, le=1_000_000.0),
    sort: str = Query(default="", max_length=24),
    equip_tabs: str = Query(default="", max_length=80),
    equip_grades: str = Query(default="", max_length=40),
    min_enchant: int = Query(default=0, ge=0, le=25),
    page: int = Query(default=1, ge=1, le=200),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return tavern_service.query_tavern_lots(
        db,
        status=lot_status,
        q=q,
        scope=scope,
        has_skills=has_skills,
        races=races,
        classes=classes,
        genders=genders,
        has_subclass=has_subclass,
        has_enchanted=has_enchanted,
        has_rare=has_rare,
        only_deals=only_deals,
        min_lvl=min_lvl,
        max_lvl=max_lvl,
        max_mc=max_mc,
        sort_by=sort,
        equip_tabs=equip_tabs,
        equip_grades=equip_grades,
        min_enchant=min_enchant,
        page=page,
        page_size=page_size,
    )


@app.get("/api/v2/tavern/lots/{shop_id}")
def api_get_tavern_lot_detail(shop_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    detail = tavern_service.get_tavern_lot_detail(db, shop_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tavern lot not found")
    return detail


@app.post("/api/v2/tavern/lots/{shop_id}/mark-sold")
def api_mark_tavern_lot_sold(shop_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    res = tavern_service.mark_tavern_lot_sold(db, shop_id, reason="404")
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tavern lot not found")
    return res


@app.post("/api/v2/tavern/claim")
def api_claim_tavern_lots(
    payload: TavernClaimRequest,
    principal: AuthPrincipal = Depends(require_scope("tavern:ingest")),
) -> Dict[str, Any]:
    return tavern_service.claim_shop_ids(
        payload.shop_ids,
        user_id=principal.user.id,
        max_claim=payload.max_claim,
        ttl_sec=payload.ttl_sec,
    )


@app.post("/api/v2/tavern/sync")
def api_sync_tavern_lots(
    payload: TavernSyncRequest,
    principal: AuthPrincipal = Depends(require_scope("tavern:ingest")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return tavern_service.sync_tavern_lots(db, principal.user, payload)


# ==================== LORE (MOBS, QUESTS, SPAWNS) ====================


@app.get("/api/v2/mobs")
def api_get_mobs(
    q: str = Query(default="", max_length=120),
    min_lvl: int = Query(default=1, ge=1, le=99),
    max_lvl: int = Query(default=85, ge=1, le=99),
    page: int = Query(default=1, ge=1, le=200),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    stmt = select(Mob).where(Mob.lvl >= min_lvl, Mob.lvl <= max_lvl)
    q_low = q.strip().lower()
    if q_low:
        stmt = stmt.where(or_(Mob.name_norm.like(f"%{q_low}%"), func.lower(Mob.loc).like(f"%{q_low}%")))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(db.scalars(stmt.order_by(Mob.lvl.asc(), Mob.name.asc()).offset((page - 1) * page_size).limit(page_size)))
    mob_ids = [r.mob_id for r in rows]
    drops_by_mob: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
    if mob_ids:
        for md in db.scalars(select(MobDrop).where(MobDrop.mob_id.in_(mob_ids))):
            entry = drops_by_mob.setdefault(md.mob_id, {"drop": [], "spoil": []})
            entry["spoil" if md.kind == "spoil" else "drop"].append(
                {"item": md.item_name, "grade": md.grade, "chance": md.chance, "avgQty": md.avg_qty, "icon": md.icon_url}
            )
    items = []
    for m in rows:
        dl = drops_by_mob.get(m.mob_id, {"drop": [], "spoil": []})
        items.append(
            {
                "id": m.mob_id,
                "mob": m.name,
                "lvl": m.lvl,
                "race": m.race,
                "region": m.region,
                "loc": m.loc,
                "hp": m.hp,
                "exp": m.exp,
                "sp": m.sp,
                "pAtk": m.p_atk,
                "pDef": m.p_def,
                "aggressive": bool(m.aggressive),
                "respawnSec": m.respawn_sec,
                "baseKillsPerHour": m.base_kills_per_hour,
                "icon": m.icon_url,
                "spoil": dl["spoil"],
                "drop": dl["drop"],
                "meta": m.extra_meta,
            }
        )
    return {"total": total, "page": page, "pageSize": page_size, "items": items}


@app.get("/api/v2/quests")
def api_get_quests(
    q: str = Query(default="", max_length=120),
    bh_only: bool = Query(default=False),
    repeatable_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1, le=200),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    stmt = select(Quest)
    if bh_only:
        stmt = stmt.where(Quest.bounty_hunter_allowed.is_(True))
    if repeatable_only:
        stmt = stmt.where(Quest.is_repeatable.is_(True))
    q_low = q.strip().lower()
    if q_low:
        stmt = stmt.where(or_(func.lower(Quest.name).like(f"%{q_low}%"), func.lower(Quest.start_npc).like(f"%{q_low}%")))
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(db.scalars(stmt.order_by(Quest.min_lvl.asc(), Quest.name.asc()).offset((page - 1) * page_size).limit(page_size)))
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "items": [
            {
                "id": r.quest_id,
                "name": r.name,
                "minLvl": r.min_lvl,
                "maxLvl": r.max_lvl,
                "lvl": r.lvl_range,
                "town": r.town,
                "startNpc": r.start_npc,
                "isRepeatable": bool(r.is_repeatable),
                "bountyHunterAllowed": bool(r.bounty_hunter_allowed),
                "type": r.quest_type,
                "reward": r.reward,
                "url": r.url,
                "meta": r.extra_meta,
            }
            for r in rows
        ],
    }


@app.get("/api/v2/spawns")
def api_get_spawns(mob_id: Optional[int] = Query(default=None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    meta_row = db.scalar(select(SyncMetadata).where(SyncMetadata.key == "spawns_map"))
    map_info = meta_row.value if meta_row else {"url": "/assets/detail_map.webp", "width": 3004, "height": 3004}
    stmt = select(MobSpawn)
    if mob_id is not None:
        stmt = stmt.where(MobSpawn.mob_id == mob_id)
    spawns_out: Dict[str, List[List[float]]] = {}
    for row in db.scalars(stmt):
        spawns_out.setdefault(str(row.mob_id), []).append([row.x, row.y])
    return {"map": map_info, "spawns": spawns_out}


# ==================== PER-USER PRIVATE ENDPOINTS ====================


def _get_or_create_user_settings(db: Session, user_id: str) -> UserSetting:
    us = db.scalar(select(UserSetting).where(UserSetting.user_id == user_id))
    if us is None:
        us = UserSetting(user_id=user_id)
        db.add(us)
        db.flush()
    return us


def _serialize_user_settings(us: UserSetting) -> Dict[str, Any]:
    return {
        "market_city": us.market_city,
        "market_only_city": bool(us.market_only_city),
        "market_max_age_hours": int(us.market_max_age_hours),
        "new_seller_hours": int(us.new_seller_hours),
        "min_signal_profit": int(us.min_signal_profit),
        "min_signal_pct": float(us.min_signal_pct),
        "craft_hints_enabled": bool(us.craft_hints_enabled),
        "hud_prefs": us.hud_prefs or {},
        "tg_enabled": bool(us.tg_enabled),
        "tg_chat_linked": bool(us.tg_chat_linked),
        "tg_prefs": us.tg_prefs or {},
    }


@app.get("/api/v2/me/settings")
def api_get_my_settings(
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    us = _get_or_create_user_settings(db, principal.user.id)
    db.commit()
    return {"ok": True, "settings": _serialize_user_settings(us)}


@app.put("/api/v2/me/settings")
def api_update_my_settings(
    payload: UserSettingsUpdateRequest,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    us = _get_or_create_user_settings(db, principal.user.id)
    if payload.market_city is not None:
        us.market_city = payload.market_city
    if payload.market_only_city is not None:
        us.market_only_city = payload.market_only_city
    if payload.market_max_age_hours is not None:
        us.market_max_age_hours = payload.market_max_age_hours
    if payload.new_seller_hours is not None:
        us.new_seller_hours = payload.new_seller_hours
    if payload.min_signal_profit is not None:
        us.min_signal_profit = payload.min_signal_profit
    if payload.min_signal_pct is not None:
        us.min_signal_pct = payload.min_signal_pct
    if payload.craft_hints_enabled is not None:
        us.craft_hints_enabled = payload.craft_hints_enabled
    if payload.hud_prefs is not None:
        us.hud_prefs = payload.hud_prefs
    if payload.tg_enabled is not None:
        us.tg_enabled = payload.tg_enabled
    if payload.tg_prefs is not None:
        us.tg_prefs = payload.tg_prefs
    us.updated_at = datetime.now(timezone.utc)
    db.commit()
    ser = _serialize_user_settings(us)
    broker.publish("user:personal", "settings.updated", ser, target_user_id=principal.user.id)
    return {"ok": True, "settings": ser}


@app.get("/api/v2/me/signals-history")
def api_get_my_signal_history(
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    rows = list(
        db.scalars(
            select(UserSignalHistory)
            .where(UserSignalHistory.user_id == principal.user.id)
            .order_by(UserSignalHistory.recorded_at.desc(), UserSignalHistory.id.desc())
            .limit(500)
        )
    )
    return {
        "items": [
            {
                "id": r.id,
                "ts": int(market_service.as_utc(r.recorded_at).timestamp()),
                "status": r.status,
                "kind": r.kind,
                "item": r.item_name,
                "buyPrice": int(r.buy_price),
                "sellPrice": int(r.sell_price),
                "qty": int(r.qty),
                "profitUnit": int(r.profit_unit),
                "totalProfit": int(r.total_profit),
                "buySeller": r.buy_seller,
                "sellBuyer": r.sell_buyer,
                "note": r.note,
            }
            for r in rows
        ]
    }


@app.post("/api/v2/me/signals-history")
def api_add_my_signal_history(
    payload: SignalHistoryCreateRequest,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    row = UserSignalHistory(
        user_id=principal.user.id,
        status=payload.status,
        kind=payload.kind,
        item_name=payload.item_name,
        buy_price=payload.buy_price,
        sell_price=payload.sell_price,
        qty=payload.qty,
        profit_unit=payload.profit_unit,
        total_profit=payload.total_profit,
        buy_seller=payload.buy_seller,
        sell_buyer=payload.sell_buyer,
        note=payload.note,
    )
    db.add(row)
    db.commit()
    return {"ok": True, "id": row.id}


@app.post("/api/v2/me/api-keys")
def api_create_device_key(
    payload: ApiKeyCreateRequest,
    principal: AuthPrincipal = Depends(require_principal),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    allowed_scopes = {"market:ingest", "tavern:ingest", "settings:read"}
    requested = [s for s in payload.scopes if s in allowed_scopes] or ["market:ingest"]
    raw_key = generate_api_key(payload.prefix)
    ak = ApiKey(
        user_id=principal.user.id,
        name=payload.name,
        key_prefix=raw_key[:12],
        key_hash=hash_api_key(raw_key),
        scopes=requested,
        device_id=payload.device_id,
    )
    db.add(ak)
    db.commit()
    return {"ok": True, "apiKey": raw_key, "prefix": ak.key_prefix, "scopes": requested}


# ==================== REAL-TIME SSE STREAM ====================


@app.get("/api/v2/stream")
async def api_realtime_stream(
    request: Request,
    since_seq: int = Query(default=0, ge=0),
    channels: Optional[str] = Query(default=None),
    principal: Optional[AuthPrincipal] = Depends(get_current_principal_optional),
) -> StreamingResponse:
    user_id = principal.user.id if principal else None
    ch_set = {c.strip() for c in channels.split(",") if c.strip()} if channels else None
    loop = asyncio.get_running_loop()
    sub = broker.subscribe(loop=loop, user_id=user_id, channels=ch_set)

    async def _gen() -> AsyncIterator[str]:
        try:
            yield f"event: hello\ndata: {json.dumps({'seq': broker.current_seq})}\n\n"
            for missed in broker.events_since(since_seq, user_id=user_id, channels=ch_set):
                yield f"id: {missed['seq']}\nevent: {missed['event']}\ndata: {json.dumps(missed, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(sub.queue.get(), timeout=15.0)
                    yield f"id: {msg['seq']}\nevent: {msg['event']}\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.unsubscribe(sub)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ==================== SAFE ASSETS & BUILT REACT SPA SERVING ====================


def _safe_child_path(base_dir: str, rel_path: str) -> Optional[str]:
    base_abs = os.path.abspath(base_dir)
    if not os.path.isdir(base_abs):
        return None
    clean_rel = str(rel_path or "").lstrip("/\\")
    if not clean_rel:
        return None
    target_abs = os.path.abspath(os.path.join(base_abs, clean_rel))
    try:
        if os.path.commonpath([base_abs, target_abs]) != base_abs:
            return None
    except ValueError:
        return None
    if os.path.isfile(target_abs):
        return target_abs
    return None


def _frontend_dist_dir() -> str:
    return os.path.abspath(os.path.join(settings.repo_root, "v2", "frontend", "dist"))


@app.get("/assets/{filename:path}")
def serve_legacy_asset(filename: str) -> FileResponse:
    assets_dir = os.path.join(settings.legacy_app_dir, "assets")
    safe = _safe_child_path(assets_dir, filename)
    if not safe:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    return FileResponse(safe, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/maps/{filename:path}")
def serve_map_asset(filename: str) -> FileResponse:
    maps_dir = os.path.abspath(os.path.join(settings.repo_root, "v2", "data", "maps"))
    safe = _safe_child_path(maps_dir, filename)
    if not safe:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Map asset not found")
    return FileResponse(safe, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/ui-assets/{filename:path}")
def serve_spa_asset(filename: str) -> FileResponse:
    ui_assets_dir = os.path.join(_frontend_dist_dir(), "ui-assets")
    safe = _safe_child_path(ui_assets_dir, filename)
    if not safe:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="UI asset not found")
    return FileResponse(safe, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/")
def serve_spa_index() -> Any:
    index_path = os.path.join(_frontend_dist_dir(), "index.html")
    if os.path.isfile(index_path):
        return FileResponse(index_path)
    return JSONResponse({"ok": True, "service": "lu4-v2-api", "ui": "Run npm run build in v2/frontend"})


@app.get("/{full_path:path}")
def serve_spa_fallback(full_path: str) -> Any:
    clean = str(full_path or "").lstrip("/")
    if clean.startswith(("api/", "assets/", "ui-assets/", "static/")):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    # Block arbitrary file extension probes (e.g. /lu4_db.json, /.env) from receiving SPA HTML
    last_seg = clean.rsplit("/", 1)[-1]
    if "." in last_seg and not last_seg.endswith(".html"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    index_path = os.path.join(_frontend_dist_dir(), "index.html")
    if os.path.isfile(index_path):
        return FileResponse(index_path)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
