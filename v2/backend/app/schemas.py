"""Strict Pydantic v2 request/response schemas (Python 3.9+ typing compatible)."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clip_str(value: Any, limit: int, default: str = "") -> str:
    txt = str(value if value is not None else "").strip()
    if not txt:
        return default
    return txt[:limit]


def _clamp_int(value: Any, lo: int, hi: int, default: int = 0) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return default
    if n < lo:
        return lo
    if n > hi:
        return hi
    return n


class MarketLotIngestEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=4, max_length=128)
    item: str = Field(..., min_length=1, max_length=220)
    base_item: Optional[str] = Field(default=None, max_length=220)
    type: Literal["Buy", "Sell", "buy", "sell"] = "Sell"
    price: int = Field(..., gt=0, lt=10_000_000_000)
    qty: int = Field(default=1, gt=0, le=100_000_000)
    seller: str = Field(..., min_length=1, max_length=80)
    city: str = Field(default="Глудіо", min_length=1, max_length=64)
    note: str = Field(default="", max_length=300)
    source: str = Field(default="tooltip", max_length=32)
    enchant: int = Field(default=0, ge=0, le=25)
    sa: str = Field(default="", max_length=64)
    augment: str = Field(default="", max_length=120)
    rarity: str = Field(default="", max_length=24)
    rare_effect: str = Field(default="", max_length=255)
    cat: str = Field(default="", max_length=48)
    grade: str = Field(default="", max_length=8)
    crystals: int = Field(default=0, ge=0, le=1_000_000)
    crystal_grade: str = Field(default="", max_length=8)
    npc_price: int = Field(default=0, ge=0, lt=10_000_000_000)
    item_id: int = Field(default=0, ge=0)
    observed_ts: Optional[int] = Field(default=None, gt=0)


class MarketBatchIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(default="default", min_length=1, max_length=64)
    server_name: str = Field(default="Lu4 - Grey", max_length=64)
    events: List[MarketLotIngestEvent] = Field(..., min_length=1, max_length=200)


class TavernClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop_ids: List[int] = Field(..., min_length=1, max_length=100)
    max_claim: int = Field(default=4, ge=1, le=20)
    ttl_sec: int = Field(default=30, ge=5, le=120)


class TavernSyncItemInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(..., min_length=1, max_length=220)
    qty: int = Field(default=1, ge=1)
    grade: str = Field(default="NG", max_length=8)
    tab: str = Field(default="other", max_length=32)
    enchant: int = Field(default=0, ge=0, le=25)
    sa: str = Field(default="", max_length=64)
    augment: str = Field(default="", max_length=120)
    rarity: str = Field(default="", max_length=24)
    isPersonal: bool = False
    iconFile: str = Field(default="", max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def _v_name(cls, v: Any) -> str:
        return _clip_str(v, 220)

    @field_validator("qty", mode="before")
    @classmethod
    def _v_qty(cls, v: Any) -> int:
        return _clamp_int(v, 1, 10_000_000_000, 1)

    @field_validator("grade", mode="before")
    @classmethod
    def _v_grade(cls, v: Any) -> str:
        return _clip_str(v, 8, "NG")

    @field_validator("tab", mode="before")
    @classmethod
    def _v_tab(cls, v: Any) -> str:
        return _clip_str(v, 32, "other")

    @field_validator("enchant", mode="before")
    @classmethod
    def _v_enchant(cls, v: Any) -> int:
        return _clamp_int(v, 0, 25, 0)

    @field_validator("sa", mode="before")
    @classmethod
    def _v_sa(cls, v: Any) -> str:
        return _clip_str(v, 64)

    @field_validator("augment", mode="before")
    @classmethod
    def _v_augment(cls, v: Any) -> str:
        return _clip_str(v, 120)

    @field_validator("rarity", mode="before")
    @classmethod
    def _v_rarity(cls, v: Any) -> str:
        return _clip_str(v, 24)

    @field_validator("iconFile", mode="before")
    @classmethod
    def _v_icon(cls, v: Any) -> str:
        return _clip_str(v, 255)


class TavernSkillInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(..., min_length=1, max_length=160)
    lvl: int = Field(default=1, ge=1, le=999)
    enchant: int = Field(default=0, ge=0, le=99)
    kind: Literal["active", "passive", "Active", "Passive"] = "active"
    subjob: str = Field(default="", max_length=80)
    isMain: bool = True
    skillId: int = Field(default=0, ge=0)
    iconFile: str = Field(default="", max_length=120)

    @field_validator("name", mode="before")
    @classmethod
    def _v_sk_name(cls, v: Any) -> str:
        return _clip_str(v, 160)

    @field_validator("lvl", mode="before")
    @classmethod
    def _v_sk_lvl(cls, v: Any) -> int:
        return _clamp_int(v, 1, 999, 1)

    @field_validator("enchant", mode="before")
    @classmethod
    def _v_sk_enchant(cls, v: Any) -> int:
        return _clamp_int(v, 0, 99, 0)

    @field_validator("kind", mode="before")
    @classmethod
    def _v_sk_kind(cls, v: Any) -> str:
        low = str(v or "").strip().lower()
        return "passive" if low == "passive" else "active"

    @field_validator("subjob", mode="before")
    @classmethod
    def _v_sk_subjob(cls, v: Any) -> str:
        return _clip_str(v, 80)

    @field_validator("skillId", mode="before")
    @classmethod
    def _v_sk_id(cls, v: Any) -> int:
        return _clamp_int(v, 0, 10_000_000, 0)

    @field_validator("iconFile", mode="before")
    @classmethod
    def _v_sk_icon(cls, v: Any) -> str:
        return _clip_str(v, 120)


class TavernLotInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    shopId: int = Field(..., gt=0)
    title: str = Field(..., min_length=1, max_length=220)
    mcPrice: float = Field(..., gt=0, le=1_000_000)
    lvl: int = Field(default=0, ge=0, le=99)
    race: str = Field(default="", max_length=48)
    gender: str = Field(default="", max_length=16)
    chibi: str = Field(default="", max_length=64)
    mainClass: str = Field(default="", max_length=64)
    subclasses: List[Any] = Field(default_factory=list)
    server: str = Field(default="Lu4 - Grey", max_length=64)
    status: Literal["active", "sold"] = "active"
    inventoryItems: List[TavernSyncItemInput] = Field(default_factory=list)
    skills: List[TavernSkillInput] = Field(default_factory=list)

    @field_validator("title", mode="before")
    @classmethod
    def _v_title(cls, v: Any) -> str:
        return _clip_str(v, 220)

    @field_validator("lvl", mode="before")
    @classmethod
    def _v_lvl(cls, v: Any) -> int:
        return _clamp_int(v, 0, 99, 0)

    @field_validator("race", mode="before")
    @classmethod
    def _v_race(cls, v: Any) -> str:
        return _clip_str(v, 48)

    @field_validator("gender", mode="before")
    @classmethod
    def _v_gender(cls, v: Any) -> str:
        return _clip_str(v, 16)

    @field_validator("chibi", mode="before")
    @classmethod
    def _v_chibi(cls, v: Any) -> str:
        return _clip_str(v, 64)

    @field_validator("mainClass", mode="before")
    @classmethod
    def _v_main_class(cls, v: Any) -> str:
        return _clip_str(v, 64)

    @field_validator("server", mode="before")
    @classmethod
    def _v_server(cls, v: Any) -> str:
        return _clip_str(v, 64, "Lu4 - Grey")

    @field_validator("inventoryItems", mode="before")
    @classmethod
    def _v_items_drop_empty(cls, v: Any) -> List[Any]:
        if not isinstance(v, list):
            return []
        return [it for it in v if isinstance(it, dict) and str(it.get("name") or "").strip()]

    @field_validator("skills", mode="before")
    @classmethod
    def _v_skills_drop_empty(cls, v: Any) -> List[Any]:
        if not isinstance(v, list):
            return []
        return [sk for sk in v if isinstance(sk, dict) and str(sk.get("name") or "").strip()]


class TavernSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lots: List[TavernLotInput] = Field(default_factory=list, max_length=100)
    visible_ids: List[int] = Field(default_factory=list, max_length=500)
    visible_meta: List[Dict[str, Any]] = Field(default_factory=list, max_length=500)
    sold_ids: List[int] = Field(default_factory=list, max_length=200)
    is_default_page1: bool = False
    is_unfiltered_list: bool = False


class UserSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_city: Optional[str] = Field(default=None, max_length=64)
    market_only_city: Optional[bool] = None
    market_max_age_hours: Optional[int] = Field(default=None, ge=1, le=72)
    new_seller_hours: Optional[int] = Field(default=None, ge=1, le=72)
    min_signal_profit: Optional[int] = Field(default=None, ge=0, lt=1_000_000_000)
    min_signal_pct: Optional[float] = Field(default=None, ge=0.0, le=500.0)
    craft_hints_enabled: Optional[bool] = None
    hud_prefs: Optional[Dict[str, Any]] = None
    tg_enabled: Optional[bool] = None
    tg_prefs: Optional[Dict[str, Any]] = None


class SignalHistoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success", "missed"] = "success"
    kind: Literal["flip", "crystal"] = "flip"
    item_name: str = Field(..., min_length=1, max_length=220)
    buy_price: int = Field(default=0, ge=0)
    sell_price: int = Field(default=0, ge=0)
    qty: int = Field(default=1, ge=1)
    profit_unit: int = 0
    total_profit: int = 0
    buy_seller: str = Field(default="", max_length=80)
    sell_buyer: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=300)


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="hud-device", min_length=1, max_length=80)
    prefix: Literal["lu4_hud", "lu4_ext"] = "lu4_hud"
    device_id: str = Field(default="default", min_length=1, max_length=64)
    scopes: List[str] = Field(default_factory=lambda: ["market:ingest"])


class RaidBossStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["alive", "killed", "unknown"]
    killed_at: Optional[str] = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=300)


class GiranBotImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_text: str = Field(..., min_length=3, max_length=24_000)


class WidgetConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tavern_widget_enabled: Optional[bool] = None
    enabled_modules: Optional[Dict[str, bool]] = None
