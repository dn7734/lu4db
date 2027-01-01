import { tryStaticFallback } from "./staticFallback";

export interface DashboardStats {
  catalogCount: number;
  lotsCount: number;
  outlierLotsCount: number;
  pricedItemsCount: number;
  activeSignalsCount: number;
  mcRate: number;
  tavernActiveCount: number;
  tavernTotalCount: number;
  mobsCount: number;
  questsCount: number;
  seq: number;
}

export interface TradeSignalItem {
  baseItem: string;
  variantKey: string;
  item: string;
  icon: string;
  signalType: string;
  interestScore: number;
  interestTier: string;
  fairPrice: number;
  bankBuyoutPrice: number;
  minSell: number;
  maxBuy: number;
  avgSell: number;
  buyPoolQty: number;
  buyPoolAdena: number;
  bestSeller: string | null;
  bestBuyer: string | null;
  flipProfit: number;
  dumpDiscountPct: number;
  action: string;
  score: number;
  crystalMeta?: {
    crystals: number;
    grade: string;
    price: number;
    seller: string;
    buyer: string;
    revenue: number;
    profit: number;
  } | null;
  computedAt: number;
}

export interface CatalogListItem {
  id: number;
  itemId: number;
  name: string;
  baseItem: string;
  variantKey: string;
  cat: string;
  grade: string;
  icon: string;
  npcPrice: number;
  npcPriceVerified: boolean;
  lu4dbPrice: number;
  giranInfoPrice?: number;
  giranInfoMeta?: {
    source?: string;
    server?: string;
    dateStr?: string;
    medianSell?: number;
    weightedMedianSell?: number;
    bestRealSell?: number;
    outlierNote?: string;
    importedAt?: string;
  } | null;
  crystals: number;
  minSell: number;
  maxBuy: number;
  lotsCount: number;
  signal: TradeSignalItem | null;
}

export interface MarketLotItem {
  id: number;
  item: string;
  baseItem: string;
  variantKey: string;
  enchant: number;
  sa: string;
  augment: string;
  rarity: string;
  rareEffect: string;
  cat: string;
  type: "Buy" | "Sell";
  price: number;
  qty: number;
  seller: string;
  city: string;
  note: string;
  source: string;
  crystals: number;
  crystalGrade: string;
  npcPrice: number;
  backendPriceFlag: "ok" | "outlier";
  isBroken: boolean;
  ts: number;
}

export interface CatalogItemDetail {
  id: number;
  itemId: number;
  name: string;
  baseItem: string;
  variantKey: string;
  cat: string;
  grade: string;
  icon: string;
  npcPrice: number;
  npcPriceVerified: boolean;
  lu4dbPrice: number;
  giranInfoPrice?: number;
  giranInfoMeta?: {
    source?: string;
    server?: string;
    dateStr?: string;
    medianSell?: number;
    weightedMedianSell?: number;
    bestRealSell?: number;
    outlierNote?: string;
    importedAt?: string;
  } | null;
  crystals: number;
  craftChance: string;
  craftOutputQty: number;
  armorSetMeta?: Record<string, unknown> | null;
  craftIngredients: Array<{ name: string; nameNorm: string; qty: number }>;
  craftSummary?: CraftSummaryData | null;
  rareInfo?: RareInfoData | null;
  lots: MarketLotItem[];
  spoilMobs: Array<{ mobId: number; mob: string; lvl: number; loc: string; hp: number; chance: number; avgQty: number; icon: string }>;
  dropMobs: Array<{ mobId: number; mob: string; lvl: number; loc: string; hp: number; chance: number; avgQty: number; icon: string }>;
  signal: TradeSignalItem | null;
}

export interface TavernSkillItem {
  name: string;
  lvl: number;
  enchant: number;
  kind: "active" | "passive" | string;
  subjob: string;
  isMain: boolean;
  skillId: number;
  iconFile?: string;
}

export interface TavernMatchedItem {
  name: string;
  qty: number;
  enchant: number;
  sa: string;
  rarity: string;
  grade: string;
  tab: string;
  isPersonal: boolean;
}

export interface TavernLotSummary {
  shopId: number;
  server: string;
  race: string;
  gender?: "male" | "female" | string;
  chibi?: string;
  avatarUrl?: string;
  title: string;
  mainClass: string;
  role: string;
  lvl: number;
  subclasses: Array<{ cls?: string; lvl?: number } | string>;
  mcPrice: number;
  purchaseUrl: string;
  status: "active" | "sold";
  itemsCount: number;
  skillsCount?: number;
  matchedItems?: TavernMatchedItem[];
  matchedSkills?: TavernSkillItem[];
  evaluation?: {
    verdict?: string;
    verdictCode?: string;
    verdictLabel?: string;
    netBodyMc?: number;
    netBodyMcEst?: number;
    estimatedTotalAdena?: number;
    confirmedAdena?: number;
    estimatedAdena?: number;
    hasEnchantedGear?: boolean;
    enchantedGearCount?: number;
    enchantedGearPreview?: string;
    hasRareGear?: boolean;
    rareGearCount?: number;
    rareGearPreview?: string;
    hasWillSkillOrBook?: boolean;
    willPreview?: string;
    maxGearEnchant?: number;
  } | null;
}

export interface TavernLotDetail extends TavernLotSummary {
  inventoryItems: Array<{
    name: string;
    qty: number;
    grade: string;
    tab: string;
    enchant: number;
    sa: string;
    augment: string;
    rarity: string;
    isPersonal: boolean;
    iconFile: string;
  }>;
  skills?: TavernSkillItem[];
}

export interface CraftSummaryData {
  ingredients: Array<{
    name: string;
    nameNorm: string;
    qty: number;
    unitPrice: number;
    subtotal: number;
    priceSource: string;
  }>;
  craftCostAdena: number;
  expectedCraftCostAdena: number;
  pricedIngredients: number;
  totalIngredients: number;
  craftChance: string;
  craftChancePct: number;
  craftOutputQty: number;
}

export interface RareInfoData {
  hasRareOption: boolean;
  hasSetRare: boolean;
  isExplicitRare: boolean;
  rareItemName: string;
  rareBonus: string;
  rareLiveSell: number;
  rareLiveBuy: number;
  rareApproxPrice: number;
  rarePriceSource: string;
}

export interface UnifiedBaseItem {
  id: number;
  itemId: number;
  name: string;
  baseItem: string;
  variantKey: string;
  cat: string;
  grade: string;
  icon: string;
  npcPrice: number;
  lu4dbPrice: number;
  giranInfoPrice: number;
  crystals: number;
  minSell: number;
  maxBuy: number;
  spoilMobsCount: number;
  dropMobsCount: number;
  armorSetMeta?: Record<string, unknown> | null;
  craftSummary?: CraftSummaryData | null;
  rareInfo?: RareInfoData | null;
  hasSignal: boolean;
}

export interface UnifiedBaseMob {
  id: number;
  name: string;
  level: number;
  locations: KnowledgeLocationItem[];
  dungeonSlugs: string[];
  pointsCount: number;
  spoils: EnrichedLootEntry[];
  drops: EnrichedLootEntry[];
  expectedSpoilAdena: number;
  matchedInSpoil: boolean;
  matchedInDrop: boolean;
}

export interface UnifiedBaseSearchResponse {
  ok: boolean;
  query: string;
  mode: "all" | "items" | "rare" | "craft" | "mobs";
  totalItems: number;
  totalMobs: number;
  items: UnifiedBaseItem[];
  mobs: UnifiedBaseMob[];
}

export interface WidgetConfigResponse {
  ok: boolean;
  tavernWidgetEnabled: boolean;
  enabledModules: Record<string, boolean>;
}

export interface MobItem {
  id: number;
  mob: string;
  lvl: number;
  race: string;
  region: string;
  loc: string;
  hp: number;
  exp: number;
  sp: number;
  pAtk: number;
  pDef: number;
  aggressive: boolean;
  respawnSec: number;
  baseKillsPerHour: number;
  icon: string;
  spoil: Array<{ item: string; grade: string; chance: number; avgQty: number; icon: string }>;
  drop: Array<{ item: string; grade: string; chance: number; avgQty: number; icon: string }>;
  meta?: Record<string, unknown>;
}

export interface QuestItem {
  id: number;
  name: string;
  minLvl: number;
  maxLvl: number;
  lvl: string;
  town: string;
  startNpc: string;
  isRepeatable: boolean;
  bountyHunterAllowed: boolean;
  type: string;
  reward: string;
  url: string;
}

export interface UserSettingsData {
  market_city: string;
  market_only_city: boolean;
  market_max_age_hours: number;
  new_seller_hours: number;
  min_signal_profit: number;
  min_signal_pct: number;
  craft_hints_enabled: boolean;
  hud_prefs: Record<string, unknown>;
  tg_enabled: boolean;
  tg_chat_linked: boolean;
  tg_prefs: Record<string, unknown>;
}

export interface DungeonOverlay {
  slug: string;
  name: string;
  file: string;
  imageUrl: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface KnowledgeLocationItem {
  slug: string;
  name: string;
  isDungeon?: boolean;
  mobCount?: number;
}

export interface EnrichedLootEntry {
  name: string;
  chance: number;
  min: number;
  max: number;
  icon: string;
  minSell?: number;
  maxBuy?: number;
  giranInfoPrice?: number;
  refPrice?: number;
  expectedAdena?: number;
}

export interface MobMapEntry {
  id: number;
  name: string;
  level: number;
  slug: string;
  locations: KnowledgeLocationItem[];
  dungeonSlugs: string[];
  points: Array<[number, number]>;
  probablePoints: Array<[number, number]>;
  drops: EnrichedLootEntry[];
  spoils: EnrichedLootEntry[];
}

export interface SpoilMobEntry {
  id: number;
  name: string;
  level: number;
  slug: string;
  locations: KnowledgeLocationItem[];
  dungeonSlugs: string[];
  points: Array<[number, number]>;
  spoils: EnrichedLootEntry[];
  drops: EnrichedLootEntry[];
  expectedSpoilAdena: number;
  expectedDropAdena: number;
  expectedProfitAdena: number;
  bestChance: number;
}

export interface RaidBossTracker {
  status: "alive" | "killed" | "window" | "unknown";
  killedAt: string | null;
  respawnStartAt: string | null;
  respawnEndAt: string | null;
  note: string;
  updatedBy: string;
  updatedAt: string | null;
}

export interface RaidBossRoute {
  townUk: string;
  townEn: string;
  tpNumber: number | null;
  tpNameEn: string;
  tpNameUk: string;
  directionUk: string;
  distanceLabel: string;
  distanceUnits: number;
  verified: boolean;
  summaryUk: string;
}

export interface RaidBossEntry {
  id: number;
  name: string;
  level: number;
  slug: string;
  epic: boolean;
  race: string;
  respawn: string;
  x: number | null;
  y: number | null;
  locations: KnowledgeLocationItem[];
  stats: Record<string, unknown>;
  drops: EnrichedLootEntry[];
  tracker: RaidBossTracker;
  route?: RaidBossRoute | null;
}

export interface BookDropInfo {
  mobId: number;
  mobName: string;
  mobLevel: number;
  locations: Array<{ slug: string; name: string }>;
  chance: string;
  paChance: string;
}

export interface BookItemEntry {
  name: string;
  icon: string;
  minSkillLevel: number;
  classes: Array<{ slug: string; name: string; skillLevel: number }>;
  drops: BookDropInfo[];
  tavernMatchesCount: number;
  market: { minSell: number; maxBuy: number; giranInfoPrice: number; refPrice: number };
}

export interface AlchemyCacheItem {
  slug: string;
  shortName: string;
  name: string;
  grade: string;
  meta: string;
  icon: string;
  href: string;
  market: { minSell: number; maxBuy: number; giranInfoPrice: number; refPrice: number };
}

export interface AlchemyTileItem {
  id: number;
  name: string;
  slug: string;
  grade: string;
  isRecipe: boolean;
  icon: string;
  chance?: string;
  href?: string;
  market: { minSell: number; maxBuy: number; giranInfoPrice: number; refPrice: number };
}

export interface AlchemyGroupEntry {
  name: string;
  itemsCount: number;
  families: Array<{
    name: string;
    description: string;
    items: AlchemyTileItem[];
  }>;
}

export interface GuideItem {
  id: string;
  category: string;
  title: string;
  levelRange: string;
  updatedAt: string;
  summary: string;
  tags: string[];
  sections: Array<{ heading: string; bullets: string[] }>;
}

const API_KEY_STORAGE = "lu4_v2_api_key";
const API_BASE_STORAGE = "lu4_api_base_url";

export function normalizeApiBase(raw: string): string {
  const s = String(raw || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  try {
    const u = new URL(s);
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return `${u.origin}${u.pathname.replace(/\/+$/, "")}`;
  } catch {
    return "";
  }
}

export function getApiBaseUrl(): string {
  try {
    if (typeof window !== "undefined") {
      const sp = new URLSearchParams(window.location.search);
      const fromQuery = sp.get("api");
      if (fromQuery) {
        const cleanQ = normalizeApiBase(fromQuery);
        if (cleanQ) {
          localStorage.setItem(API_BASE_STORAGE, cleanQ);
          return cleanQ;
        }
      }
      const saved = normalizeApiBase(localStorage.getItem(API_BASE_STORAGE) || "");
      if (saved) return saved;
    }
  } catch {
    // ignore storage errors
  }
  const envBase = (import.meta as unknown as { env?: { VITE_API_BASE?: string } }).env?.VITE_API_BASE || "";
  return normalizeApiBase(envBase);
}

export function saveApiBaseUrl(raw: string): string {
  const clean = normalizeApiBase(raw);
  try {
    if (clean) localStorage.setItem(API_BASE_STORAGE, clean);
    else localStorage.removeItem(API_BASE_STORAGE);
  } catch {
    // ignore storage errors
  }
  return clean;
}

export function resolveApiUrl(path: string): string {
  if (!path.startsWith("/")) return path;
  const base = getApiBaseUrl();
  return base ? `${base}${path}` : path;
}

export function resolveAssetUrl(path: string): string {
  if (!path || /^https?:\/\//i.test(path) || path.startsWith("./")) return path;
  if (!path.startsWith("/")) return path;
  const base = getApiBaseUrl();
  if (base) return `${base}${path}`;
  if (typeof window !== "undefined" && window.location.hostname.endsWith("github.io")) {
    return `.${path}`;
  }
  return path;
}

export function getSavedApiKey(): string {
  try {
    return localStorage.getItem(API_KEY_STORAGE) || "";
  } catch {
    return "";
  }
}

export function saveApiKey(key: string): void {
  try {
    const clean = key.trim();
    if (clean) localStorage.setItem(API_KEY_STORAGE, clean);
    else localStorage.removeItem(API_KEY_STORAGE);
  } catch {
    // ignore storage quota errors
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const apiKey = getSavedApiKey();
  const headers = new Headers(init?.headers || {});
  if (apiKey && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${apiKey}`);
  }
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const method = (init?.method || "GET").toUpperCase();
  const canFallback = method === "GET" && !getApiBaseUrl();
  try {
    const resp = await fetch(resolveApiUrl(path), { ...init, headers });
    const ct = resp.headers.get("content-type") || "";
    if (!resp.ok || (canFallback && !ct.includes("application/json"))) {
      if (canFallback) {
        const snap = await tryStaticFallback<T>(path);
        if (snap !== null) return snap;
      }
      let msg = `HTTP ${resp.status}`;
      try {
        const errBody = await resp.json();
        if (errBody && typeof errBody.detail === "string") msg = errBody.detail;
      } catch {
        // ignore non-json error
      }
      throw new Error(msg);
    }
    return (await resp.json()) as T;
  } catch (err) {
    if (canFallback) {
      const snap = await tryStaticFallback<T>(path);
      if (snap !== null) return snap;
    }
    throw err;
  }
}

export const v2Api = {
  getStats: () => apiFetch<DashboardStats>("/api/v2/stats"),

  getCatalog: (params: { q?: string; cat?: string; grade?: string; only_priced?: boolean; page?: number; page_size?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.cat && params.cat !== "all") qs.set("cat", params.cat);
    if (params.grade && params.grade !== "all") qs.set("grade", params.grade);
    if (params.only_priced) qs.set("only_priced", "true");
    qs.set("page", String(params.page || 1));
    qs.set("page_size", String(params.page_size || 50));
    return apiFetch<{ total: number; page: number; pageSize: number; items: CatalogListItem[] }>(`/api/v2/catalog?${qs.toString()}`);
  },

  getCatalogDetail: (itemId: number) => apiFetch<CatalogItemDetail>(`/api/v2/catalog/${itemId}`),

  getMarketLots: (params: { q?: string; side?: string; include_outliers?: boolean; page?: number; page_size?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.side && params.side !== "all") qs.set("side", params.side);
    if (params.include_outliers) qs.set("include_outliers", "true");
    qs.set("page", String(params.page || 1));
    qs.set("page_size", String(params.page_size || 50));
    return apiFetch<{ total: number; page: number; pageSize: number; items: MarketLotItem[] }>(`/api/v2/market/lots?${qs.toString()}`);
  },

  voteLotGone: (lotId: number) =>
    apiFetch<{ ok: boolean; lotId: number; globalDeleted: boolean; hiddenForMe: boolean; votes: number }>(
      `/api/v2/market/lots/${lotId}/vote-gone`,
      { method: "POST" },
    ),

  getSignals: (limit = 120) => apiFetch<{ total: number; items: TradeSignalItem[] }>(`/api/v2/signals?limit=${limit}`),

  getTavernLots: (params: {
    status?: string;
    q?: string;
    scope?: string;
    has_skills?: boolean;
    races?: string[];
    classes?: string[];
    genders?: string[];
    has_subclass?: boolean;
    has_enchanted?: boolean;
    has_rare?: boolean;
    only_deals?: boolean;
    min_lvl?: number;
    max_lvl?: number;
    max_mc?: number;
    sort?: string;
    equip_tabs?: string[];
    equip_grades?: string[];
    min_enchant?: number;
    page?: number;
    page_size?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.status && params.status !== "all") qs.set("status", params.status);
    if (params.q) qs.set("q", params.q);
    if (params.scope && params.scope !== "all") qs.set("scope", params.scope);
    if (params.has_skills) qs.set("has_skills", "true");
    if (params.races && params.races.length) qs.set("races", params.races.join(","));
    if (params.classes && params.classes.length) qs.set("classes", params.classes.join(","));
    if (params.genders && params.genders.length) qs.set("genders", params.genders.join(","));
    if (params.has_subclass) qs.set("has_subclass", "true");
    if (params.has_enchanted) qs.set("has_enchanted", "true");
    if (params.has_rare) qs.set("has_rare", "true");
    if (params.only_deals) qs.set("only_deals", "true");
    if (params.min_lvl && params.min_lvl > 0) qs.set("min_lvl", String(params.min_lvl));
    if (params.max_lvl && params.max_lvl > 0) qs.set("max_lvl", String(params.max_lvl));
    if (params.max_mc && params.max_mc > 0) qs.set("max_mc", String(params.max_mc));
    if (params.sort) qs.set("sort", params.sort);
    if (params.equip_tabs && params.equip_tabs.length) qs.set("equip_tabs", params.equip_tabs.join(","));
    if (params.equip_grades && params.equip_grades.length) qs.set("equip_grades", params.equip_grades.join(","));
    if (params.min_enchant && params.min_enchant > 0) qs.set("min_enchant", String(params.min_enchant));
    qs.set("page", String(params.page || 1));
    qs.set("page_size", String(params.page_size || 50));
    return apiFetch<{
      total: number;
      withSkillsCount?: number;
      withGenderCount?: number;
      availableClasses?: string[];
      page: number;
      pageSize: number;
      items: TavernLotSummary[];
    }>(`/api/v2/tavern/lots?${qs.toString()}`);
  },

  getTavernDetail: (shopId: number) => apiFetch<TavernLotDetail>(`/api/v2/tavern/lots/${shopId}`),

  markTavernLotSold: (shopId: number) =>
    apiFetch<{ ok: boolean; shopId: number; status: string }>(`/api/v2/tavern/lots/${shopId}/mark-sold`, {
      method: "POST",
    }),

  getMobs: (params: { q?: string; min_lvl?: number; max_lvl?: number; page?: number; page_size?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    qs.set("min_lvl", String(params.min_lvl ?? 1));
    qs.set("max_lvl", String(params.max_lvl ?? 85));
    qs.set("page", String(params.page || 1));
    qs.set("page_size", String(params.page_size || 50));
    return apiFetch<{ total: number; page: number; pageSize: number; items: MobItem[] }>(`/api/v2/mobs?${qs.toString()}`);
  },

  getQuests: (params: { q?: string; bh_only?: boolean; repeatable_only?: boolean; page?: number; page_size?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.bh_only) qs.set("bh_only", "true");
    if (params.repeatable_only) qs.set("repeatable_only", "true");
    qs.set("page", String(params.page || 1));
    qs.set("page_size", String(params.page_size || 50));
    return apiFetch<{ total: number; page: number; pageSize: number; items: QuestItem[] }>(`/api/v2/quests?${qs.toString()}`);
  },

  getSpawns: (mobId: number) =>
    apiFetch<{ map: { url: string; width: number; height: number }; spawns: Record<string, Array<[number, number]>> }>(
      `/api/v2/spawns?mob_id=${mobId}`,
    ),

  getMySettings: () => apiFetch<{ ok: boolean; settings: UserSettingsData }>("/api/v2/me/settings"),

  updateMySettings: (patch: Partial<UserSettingsData>) =>
    apiFetch<{ ok: boolean; settings: UserSettingsData }>("/api/v2/me/settings", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),

  createApiKey: (payload: { name: string; prefix: "lu4_hud" | "lu4_ext"; device_id: string; scopes: string[] }) =>
    apiFetch<{ ok: boolean; apiKey: string; prefix: string; scopes: string[] }>("/api/v2/me/api-keys", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getMobMap: (params: { q?: string; location?: string; min_lvl?: number; max_lvl?: number; dungeon_only?: boolean; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.location && params.location !== "all") qs.set("location", params.location);
    qs.set("min_lvl", String(params.min_lvl ?? 1));
    qs.set("max_lvl", String(params.max_lvl ?? 85));
    if (params.dungeon_only) qs.set("dungeon_only", "true");
    qs.set("limit", String(params.limit ?? 250));
    return apiFetch<{
      mapWidth: number;
      mapHeight: number;
      mapImageUrl: string;
      dungeons: Record<string, DungeonOverlay>;
      locations: KnowledgeLocationItem[];
      totalMatched: number;
      mobs: MobMapEntry[];
    }>(`/api/v2/mobmap?${qs.toString()}`);
  },

  getSpoil: (params: { q?: string; location?: string; min_lvl?: number; max_lvl?: number; mode?: string; sort?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.location && params.location !== "all") qs.set("location", params.location);
    qs.set("min_lvl", String(params.min_lvl ?? 40));
    qs.set("max_lvl", String(params.max_lvl ?? 58));
    if (params.mode) qs.set("mode", params.mode);
    if (params.sort) qs.set("sort", params.sort);
    qs.set("limit", String(params.limit ?? 150));
    return apiFetch<{
      totalMatched: number;
      locations: KnowledgeLocationItem[];
      mobs: SpoilMobEntry[];
    }>(`/api/v2/spoil?${qs.toString()}`);
  },

  getRaidBosses: (params: { q?: string; status?: string; min_lvl?: number; max_lvl?: number; epic_only?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.status && params.status !== "all") qs.set("status", params.status);
    qs.set("min_lvl", String(params.min_lvl ?? 1));
    qs.set("max_lvl", String(params.max_lvl ?? 90));
    if (params.epic_only) qs.set("epic_only", "true");
    return apiFetch<{
      mapWidth: number;
      mapHeight: number;
      mapImageUrl: string;
      dungeons: Record<string, DungeonOverlay>;
      stats: { total: number; alive: number; killed: number; window: number; unknown: number };
      totalMatched: number;
      bosses: RaidBossEntry[];
    }>(`/api/v2/raidbosses?${qs.toString()}`);
  },

  updateRaidBossStatus: (bossId: number, payload: { status: "alive" | "killed" | "unknown"; killed_at?: string; note?: string }) =>
    apiFetch<{ ok: boolean; bossId: number; bossName: string; tracker: RaidBossTracker }>(`/api/v2/raidbosses/${bossId}/status`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getBooks: (params: { q?: string; class_slug?: string }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.class_slug && params.class_slug !== "all") qs.set("class_slug", params.class_slug);
    return apiFetch<{
      classes: Array<{ slug: string; name: string; entriesCount: number }>;
      totalMatched: number;
      books: BookItemEntry[];
    }>(`/api/v2/books?${qs.toString()}`);
  },

  getAlchemy: (params: { q?: string; grade?: string; group?: string; only_recipes?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.grade && params.grade !== "all") qs.set("grade", params.grade);
    if (params.group && params.group !== "all") qs.set("group", params.group);
    if (params.only_recipes) qs.set("only_recipes", "true");
    return apiFetch<{
      caches: AlchemyCacheItem[];
      reagentForks: Array<{ cacheName: string; grade: string; icon: string; reagents: AlchemyTileItem[] }>;
      availableGroups: string[];
      matchedItemsCount: number;
      groups: AlchemyGroupEntry[];
    }>(`/api/v2/alchemy?${qs.toString()}`);
  },

  getGuides: (params: { q?: string; category?: string }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.category && params.category !== "all") qs.set("category", params.category);
    return apiFetch<{ categories: string[]; totalMatched: number; guides: GuideItem[] }>(`/api/v2/guides?${qs.toString()}`);
  },

  searchBase: (params: {
    q?: string;
    mode?: "all" | "items" | "rare" | "craft" | "mobs";
    grade?: string;
    min_lvl?: number;
    max_lvl?: number;
    only_priced?: boolean;
    limit_items?: number;
    limit_mobs?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.mode) qs.set("mode", params.mode);
    if (params.grade && params.grade !== "all") qs.set("grade", params.grade);
    if (params.min_lvl) qs.set("min_lvl", String(params.min_lvl));
    if (params.max_lvl) qs.set("max_lvl", String(params.max_lvl));
    if (params.only_priced) qs.set("only_priced", "true");
    qs.set("limit_items", String(params.limit_items ?? 60));
    qs.set("limit_mobs", String(params.limit_mobs ?? 40));
    return apiFetch<UnifiedBaseSearchResponse>(`/api/v2/base/search?${qs.toString()}`);
  },

  getNetworkInfo: () =>
    apiFetch<{ ok: boolean; lanIp: string; port: number; lanUrl: string }>("/api/v2/network-info"),

  getWidgetConfig: () => apiFetch<WidgetConfigResponse>("/api/v2/widget/config"),

  updateWidgetConfig: (payload: { tavern_widget_enabled?: boolean; enabled_modules?: Record<string, boolean> }) =>
    apiFetch<WidgetConfigResponse>("/api/v2/widget/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  importGiranBotPrices: (rawText: string) =>
    apiFetch<{
      ok: boolean;
      parsedCount: number;
      matchedCount: number;
      updatedItems: Array<{ itemId: number; name: string; botName: string; giranInfoPrice: number }>;
      unmatchedItems: string[];
    }>("/api/v2/market/import-giran-bot", {
      method: "POST",
      body: JSON.stringify({ raw_text: rawText }),
    }),
};
