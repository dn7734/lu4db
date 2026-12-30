"""Normalized multi-user relational models for LU4 Black Companion v2 (Python 3.9 + PG17/SQLite)."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid.uuid4())


# ==================== AUTH, RBAC & MULTI-USER IDENTITY ====================


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    discord_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    telegram_user_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="member")
    trust_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    api_keys: Mapped[List["ApiKey"]] = relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False, default="device")
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scopes: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    user: Mapped["User"] = relationship("User", back_populates="api_keys")


# ==================== SHARED GLOBAL CATALOG & REFERENCE ====================


class CatalogItem(Base):
    __tablename__ = "catalog_items"

    item_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_l2_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    name: Mapped[str] = mapped_column(String(220), nullable=False)
    name_norm: Mapped[str] = mapped_column(String(220), unique=True, nullable=False, index=True)
    base_item_norm: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    variant_key: Mapped[str] = mapped_column(String(120), nullable=False, default="base")
    is_variant_entry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enchant: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    sa: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    augment: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    rarity: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    rare_effect: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="Supplies", index=True)
    is_equipment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="NG", index=True)
    icon_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    npc_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    npc_price_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    crystals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lu4db_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    ref_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    ref_price_tier: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    craft_chance: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    craft_output_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    giran_info_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    giran_info_meta: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    aliases: Mapped[List[str]] = mapped_column(JSON, nullable=False, default=list)
    armor_set_meta: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    __table_args__ = (
        Index("idx_catalog_base_var", "base_item_norm", "variant_key"),
        Index("idx_catalog_cat_grade", "category", "grade"),
    )


class CatalogCraftIngredient(Base):
    __tablename__ = "catalog_craft_ingredients"

    product_item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_items.item_id", ondelete="CASCADE"), primary_key=True
    )
    ingredient_name_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    ingredient_name: Mapped[str] = mapped_column(String(220), nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class NpcShopPrice(Base):
    __tablename__ = "npc_shop_prices"

    item_name_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(220), nullable=False)
    item_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("catalog_items.item_id", ondelete="SET NULL"), nullable=True)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    mc_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="Adena")
    untradeable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    crystals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="NG")
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="Supplies")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_npc")
    derived_meta: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# ==================== SHARED LIVE MARKET & SIGNALS ====================


class MarketLot(Base):
    __tablename__ = "market_lots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    legacy_lot_id: Mapped[Optional[int]] = mapped_column(BigInteger, unique=True, nullable=True)
    item_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("catalog_items.item_id", ondelete="SET NULL"), nullable=True)
    item_name: Mapped[str] = mapped_column(String(240), nullable=False)
    base_item_norm: Mapped[str] = mapped_column(String(220), nullable=False)
    variant_key: Mapped[str] = mapped_column(String(120), nullable=False, default="base")
    enchant: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    sa: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    augment: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    rarity: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    rare_effect: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="Supplies")
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    seller: Mapped[str] = mapped_column(String(80), nullable=False)
    seller_norm: Mapped[str] = mapped_column(String(80), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False, default="Глудіо")
    note: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="tooltip")
    is_direct_scan: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    crystals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    crystal_grade: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    npc_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    is_crystal_item: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    backend_price_flag: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    is_broken: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    submitted_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)

    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="chk_market_lot_side"),
        CheckConstraint("price > 0", name="chk_market_lot_price_pos"),
        CheckConstraint("qty > 0", name="chk_market_lot_qty_pos"),
        CheckConstraint("backend_price_flag IN ('ok', 'outlier')", name="chk_market_lot_flag"),
        Index("idx_lots_group_cap", "base_item_norm", "variant_key", "side", "observed_at"),
        Index("idx_lots_active_window", "observed_at", "base_item_norm", "variant_key", "side"),
        Index("idx_lots_seller", "seller_norm", "observed_at"),
        Index("idx_lots_crystal_buys", "is_crystal_item", "side", "observed_at"),
    )


class MarketObservation(Base):
    """Append-only immutable audit stream of raw scanner observations (idempotent via event_id)."""

    __tablename__ = "market_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    base_item_norm: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    variant_key: Mapped[str] = mapped_column(String(120), nullable=False, default="base")
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    seller_norm: Mapped[str] = mapped_column(String(80), nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="tooltip")
    trust_weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PriceHistory(Base):
    __tablename__ = "price_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    base_item_norm: Mapped[str] = mapped_column(String(220), nullable=False)
    variant_key: Mapped[str] = mapped_column(String(120), nullable=False, default="base")
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    seller_norm: Mapped[str] = mapped_column(String(80), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False, default="Глудіо")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="tooltip")

    __table_args__ = (
        Index("idx_price_hist_item_ts", "base_item_norm", "variant_key", "side", "observed_at"),
    )


class TradeSignal(Base):
    __tablename__ = "trade_signals"

    base_item_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    variant_key: Mapped[str] = mapped_column(String(120), primary_key=True, default="base")
    item_name: Mapped[str] = mapped_column(String(240), nullable=False)
    icon_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    signal_type: Mapped[str] = mapped_column(String(24), nullable=False)
    interest_score: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    interest_tier: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    fair_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    bank_buyout_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    min_sell: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_buy: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    avg_sell: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    buy_pool_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    buy_pool_adena: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    best_seller: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    best_buyer: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    flip_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    dump_discount_pct: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    action_text: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    score: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    crystal_meta: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (
        Index("idx_signals_rank", "interest_score", "flip_profit", "buy_pool_adena"),
    )


# ==================== SHARED TAVERN & RESEARCH TASKS ====================


class TavernLot(Base):
    __tablename__ = "tavern_lots"

    shop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    server_name: Mapped[str] = mapped_column(String(64), nullable=False, default="Lu4 - Grey")
    race: Mapped[str] = mapped_column(String(48), nullable=False, default="")
    gender: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    chibi: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    main_class: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    lvl: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    subclasses: Mapped[List[Any]] = mapped_column(JSON, nullable=False, default=list)
    skills: Mapped[List[Any]] = mapped_column(JSON, nullable=False, default=list)
    mc_price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    purchase_url: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    first_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    sold_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    evaluation: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    items: Mapped[List["TavernLotItem"]] = relationship(
        "TavernLotItem", back_populates="lot", cascade="all, delete-orphan"
    )


class TavernLotItem(Base):
    __tablename__ = "tavern_lot_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tavern_lots.shop_id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_name: Mapped[str] = mapped_column(String(240), nullable=False)
    base_item_norm: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    variant_key: Mapped[str] = mapped_column(String(120), nullable=False, default="base")
    enchant: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    sa: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    augment: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    rarity: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="NG")
    tab: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    qty: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    is_personal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    icon_file: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    lot: Mapped["TavernLot"] = relationship("TavernLot", back_populates="items")


class GlobalResearchTask(Base):
    __tablename__ = "global_research_tasks"

    base_item_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    item_name: Mapped[str] = mapped_column(String(240), nullable=False)
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="NG")
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="Supplies")
    tab: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    priority_tier: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    consistent_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    needed_scans: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=3)
    est_unit_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tavern_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sample_shop_ids: Mapped[List[int]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# ==================== SHARED LORE (MOBS, DROPS, SPAWNS, QUESTS) ====================


class Mob(Base):
    __tablename__ = "mobs"

    mob_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    name_norm: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    lvl: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, index=True)
    race: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    region: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    loc: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    hp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    p_atk: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    m_atk: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    p_def: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    m_def: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    aggressive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    respawn_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    base_kills_per_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    adena_drop: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    icon_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    image_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    wiki_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    extra_meta: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class MobDrop(Base):
    __tablename__ = "mob_drops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mob_id: Mapped[int] = mapped_column(Integer, ForeignKey("mobs.mob_id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    item_name: Mapped[str] = mapped_column(String(220), nullable=False)
    item_name_norm: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    grade: Mapped[str] = mapped_column(String(8), nullable=False, default="NG")
    chance: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_qty: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    icon_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")

    __table_args__ = (Index("idx_mob_drop_item_kind", "item_name_norm", "kind"),)


class MobSpawn(Base):
    __tablename__ = "mob_spawns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mob_id: Mapped[int] = mapped_column(Integer, ForeignKey("mobs.mob_id", ondelete="CASCADE"), nullable=False, index=True)
    x: Mapped[float] = mapped_column(Float, nullable=False)
    y: Mapped[float] = mapped_column(Float, nullable=False)


class Quest(Base):
    __tablename__ = "quests"

    quest_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    min_lvl: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    max_lvl: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=85)
    lvl_range: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    town: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    start_npc: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    is_repeatable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bounty_hunter_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    quest_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    reward: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    extra_meta: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class Promo(Base):
    __tablename__ = "promos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    streamer: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    reward: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="active")


class SyncMetadata(Base):
    __tablename__ = "sync_metadata"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# ==================== PER-USER PRIVATE DATA (RLS ISOLATED) ====================


class UserSetting(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    market_city: Mapped[str] = mapped_column(String(64), nullable=False, default="Глудіо")
    market_only_city: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    market_max_age_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=72)
    new_seller_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    min_signal_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=10000)
    min_signal_pct: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    craft_hints_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hud_prefs: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    tg_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tg_chat_linked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tg_prefs: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserWatchlist(Base):
    __tablename__ = "user_watchlists"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    item_name_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), primary_key=True)
    item_name: Mapped[str] = mapped_column(String(220), nullable=False)
    target_price: Mapped[int] = mapped_column(BigInteger, nullable=False)


class UserPriceCorridor(Base):
    __tablename__ = "user_price_corridors"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    item_name_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    min_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_price: Mapped[int] = mapped_column(BigInteger, nullable=False)


class UserQuestProgress(Base):
    __tablename__ = "user_quest_progress"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    quest_key: Mapped[str] = mapped_column(String(120), primary_key=True)
    payload: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserClanBasket(Base):
    __tablename__ = "user_clan_basket"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    item_name_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    item_name: Mapped[str] = mapped_column(String(220), nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserFarmSession(Base):
    __tablename__ = "user_farm_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mob_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    loc: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    char_lvl: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=40)
    metrics: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserSignalHistory(Base):
    __tablename__ = "user_signal_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="flip")
    item_name: Mapped[str] = mapped_column(String(240), nullable=False)
    buy_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sell_price: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    profit_unit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_profit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    buy_seller: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    sell_buyer: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(300), nullable=False, default="")


class UserTavernTaskPref(Base):
    __tablename__ = "user_tavern_task_prefs"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    base_item_norm: Mapped[str] = mapped_column(String(220), primary_key=True)
    pref_type: Mapped[str] = mapped_column(String(16), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class LotGoneVote(Base):
    __tablename__ = "lot_gone_votes"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    lot_id: Mapped[int] = mapped_column(Integer, ForeignKey("market_lots.id", ondelete="CASCADE"), primary_key=True)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    voted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RaidBossStatus(Base):
    __tablename__ = "raid_boss_status"

    boss_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    boss_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="unknown")
    killed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    respawn_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    respawn_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    updated_by: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    target: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    detail: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
