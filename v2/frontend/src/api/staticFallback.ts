/* Read-only static snapshot fallback for standalone GitHub Pages (before a live backend API URL is attached). */

const _cache = new Map<string, Promise<unknown>>();

async function loadSnap<T>(file: string): Promise<T> {
  if (!_cache.has(file)) {
    const p = fetch(`./snapshot/${file}`).then((r) => {
      if (!r.ok) throw new Error(`Snapshot ${file}: HTTP ${r.status}`);
      return r.json() as Promise<T>;
    });
    _cache.set(file, p);
  }
  return _cache.get(file) as Promise<T>;
}

function splitCsv(val: string | null): string[] {
  return String(val || "")
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

export async function tryStaticFallback<T>(path: string): Promise<T | null> {
  const [pathname, rawQuery = ""] = path.split("?", 2);
  const qs = new URLSearchParams(rawQuery);
  const q = (qs.get("q") || "").trim().toLowerCase();

  try {
    if (pathname === "/api/v2/stats") {
      return await loadSnap<T>("stats.json");
    }

    if (pathname === "/api/v2/widget/config") {
      return {
        ok: true,
        tavernWidgetEnabled: true,
        enabledModules: {
          tavern: true,
          maps_spoil: true,
          market_signals: true,
          raidbosses: true,
          guides_extra: false,
        },
      } as T;
    }

    if (pathname === "/api/v2/network-info") {
      return { ok: true, lanIp: "", port: 8000, lanUrl: "" } as T;
    }

    if (pathname === "/api/v2/raidbosses") {
      const data = await loadSnap<{
        mapWidth: number;
        mapHeight: number;
        mapImageUrl: string;
        dungeons: Record<string, unknown>;
        stats: Record<string, number>;
        bosses: Array<{
          name?: string;
          level?: number;
          epic?: boolean;
          tracker?: { status?: string };
          locations?: Array<{ name?: string }>;
          drops?: Array<{ name?: string }>;
          route?: {
            townUk?: string;
            townEn?: string;
            tpNameEn?: string;
            tpNameUk?: string;
            summaryUk?: string;
          } | null;
        }>;
      }>("raidbosses.json");
      const status = (qs.get("status") || "all").toLowerCase();
      const minLvl = Number(qs.get("min_lvl") || 1);
      const maxLvl = Number(qs.get("max_lvl") || 90);
      const epicOnly = qs.get("epic_only") === "true";
      const bosses = (data.bosses || []).filter((rb) => {
        const lvl = Number(rb.level || 0);
        if (lvl < minLvl || lvl > maxLvl) return false;
        if (epicOnly && !rb.epic) return false;
        if (status !== "all" && (rb.tracker?.status || "unknown") !== status) return false;
        if (q) {
          const hit =
            String(rb.name || "").toLowerCase().includes(q) ||
            (rb.locations || []).some((l) => String(l.name || "").toLowerCase().includes(q)) ||
            (rb.drops || []).some((d) => String(d.name || "").toLowerCase().includes(q)) ||
            String(rb.route?.summaryUk || "").toLowerCase().includes(q) ||
            String(rb.route?.townEn || "").toLowerCase().includes(q);
          if (!hit) return false;
        }
        return true;
      });
      return {
        ...data,
        mapImageUrl: "./maps/map-lu4.webp",
        totalMatched: bosses.length,
        bosses,
      } as T;
    }

    if (pathname === "/api/v2/base/search") {
      const data = await loadSnap<{
        items: Array<{
          name?: string;
          baseItem?: string;
          grade?: string;
          minSell?: number;
          maxBuy?: number;
          giranInfoPrice?: number;
          craftSummary?: unknown;
          rareInfo?: { hasRareOption?: boolean; hasSetRare?: boolean; isExplicitRare?: boolean };
        }>;
        mobs: Array<{
          name?: string;
          mob?: string;
          lvl?: number;
          loc?: string;
          spoil?: Array<{ item?: string }>;
          drops?: Array<{ item?: string }>;
        }>;
      }>("base.json");
      const mode = (qs.get("mode") || "all").toLowerCase();
      const grade = (qs.get("grade") || "all").toUpperCase();
      const onlyPriced = qs.get("only_priced") === "true";
      const minLvl = Number(qs.get("min_lvl") || 1);
      const maxLvl = Number(qs.get("max_lvl") || 85);
      const limitItems = Number(qs.get("limit_items") || 60);
      const limitMobs = Number(qs.get("limit_mobs") || 40);

      let items = data.items || [];
      if (mode === "mobs") {
        items = [];
      } else {
        items = items.filter((it) => {
          if (grade !== "ALL" && String(it.grade || "").toUpperCase() !== grade) return false;
          if (onlyPriced && !(it.minSell || it.maxBuy || it.giranInfoPrice)) return false;
          if (mode === "rare" && !(it.rareInfo?.hasRareOption || it.rareInfo?.hasSetRare || it.rareInfo?.isExplicitRare)) return false;
          if (mode === "craft" && !it.craftSummary) return false;
          if (q && !`${it.name || ""} ${it.baseItem || ""}`.toLowerCase().includes(q)) return false;
          return true;
        });
      }

      let mobs = data.mobs || [];
      if (mode !== "all" && mode !== "mobs") {
        mobs = [];
      } else {
        mobs = mobs.filter((m) => {
          const lvl = Number(m.lvl || 0);
          if (lvl < minLvl || lvl > maxLvl) return false;
          if (q) {
            const hay = [
              m.name || "",
              m.mob || "",
              m.loc || "",
              ...(m.spoil || []).map((s) => s.item || ""),
              ...(m.drops || []).map((d) => d.item || ""),
            ]
              .join(" ")
              .toLowerCase();
            if (!hay.includes(q)) return false;
          }
          return true;
        });
      }

      return {
        items: items.slice(0, limitItems),
        mobs: mobs.slice(0, limitMobs),
        totalItems: items.length,
        totalMobs: mobs.length,
      } as T;
    }

    if (pathname === "/api/v2/tavern/lots") {
      const data = await loadSnap<{
        items: Array<{
          shopId: number;
          title?: string;
          race?: string;
          gender?: string;
          mainClass?: string;
          lvl?: number;
          mcPrice?: number;
          subclasses?: unknown[];
          skillsCount?: number;
          avatarUrl?: string;
          evaluation?: {
            verdictCode?: string;
            hasRareGear?: boolean;
            hasEnchantedGear?: boolean;
            netBodyMc?: number;
            netBodyMcEst?: number;
            rareGearPreview?: string;
            willPreview?: string;
            enchantedGearPreview?: string;
          };
        }>;
        withSkillsCount?: number;
        withGenderCount?: number;
        availableClasses?: string[];
      }>("tavern_lots.json");
      const races = splitCsv(qs.get("races"));
      const genders = splitCsv(qs.get("genders"));
      const classes = splitCsv(qs.get("classes"));
      const hasSub = qs.get("has_subclass") === "true";
      const hasSkills = qs.get("has_skills") === "true";
      const hasRare = qs.get("has_rare") === "true";
      const hasEnch = qs.get("has_enchanted") === "true";
      const onlyDeals = qs.get("only_deals") === "true";
      const minLvl = Number(qs.get("min_lvl") || 0);
      const maxMc = Number(qs.get("max_mc") || 0);
      const sortBy = (qs.get("sort") || "verdict").toLowerCase();
      const page = Math.max(1, Number(qs.get("page") || 1));
      const pageSize = Math.max(1, Number(qs.get("page_size") || 40));

      const filtered = (data.items || []).filter((lot) => {
        if (minLvl > 0 && Number(lot.lvl || 0) < minLvl) return false;
        if (maxMc > 0 && Number(lot.mcPrice || 0) > maxMc) return false;
        if (hasSub && !(lot.subclasses && lot.subclasses.length > 0)) return false;
        if (hasSkills && !(lot.skillsCount && lot.skillsCount > 0)) return false;
        if (hasRare && !lot.evaluation?.hasRareGear) return false;
        if (hasEnch && !lot.evaluation?.hasEnchantedGear) return false;
        if (onlyDeals && lot.evaluation?.verdictCode !== "jackpot" && lot.evaluation?.verdictCode !== "profit") return false;
        if (races.length && !races.includes(String(lot.race || "").toLowerCase())) return false;
        if (genders.length && !genders.includes(String(lot.gender || "").toLowerCase())) return false;
        if (classes.length && !classes.some((c) => String(lot.title || "").toLowerCase().includes(c))) return false;
        if (q) {
          const hay = [
            lot.title || "",
            String(lot.shopId),
            lot.evaluation?.rareGearPreview || "",
            lot.evaluation?.willPreview || "",
            lot.evaluation?.enchantedGearPreview || "",
          ]
            .join(" ")
            .toLowerCase();
          if (!q.split("|").some((part) => hay.includes(part.trim()))) return false;
        }
        return true;
      });

      if (sortBy === "price_asc") filtered.sort((a, b) => Number(a.mcPrice || 0) - Number(b.mcPrice || 0));
      else if (sortBy === "price_desc") filtered.sort((a, b) => Number(b.mcPrice || 0) - Number(a.mcPrice || 0));
      else if (sortBy === "lvl_desc") filtered.sort((a, b) => Number(b.lvl || 0) - Number(a.lvl || 0));
      else if (sortBy === "lvl_asc") filtered.sort((a, b) => Number(a.lvl || 0) - Number(b.lvl || 0));
      else if (sortBy === "newest") filtered.sort((a, b) => Number(b.shopId || 0) - Number(a.shopId || 0));
      else if (sortBy === "oldest") filtered.sort((a, b) => Number(a.shopId || 0) - Number(b.shopId || 0));

      const start = (page - 1) * pageSize;
      const items = filtered.slice(start, start + pageSize).map((lot) => ({
        ...lot,
        avatarUrl: lot.avatarUrl ? `.${lot.avatarUrl}` : lot.avatarUrl,
      }));
      return {
        items,
        total: filtered.length,
        page,
        pageSize,
        withSkillsCount: data.withSkillsCount || 0,
        withGenderCount: data.withGenderCount || 0,
        availableClasses: data.availableClasses || [],
      } as T;
    }

    if (pathname === "/api/v2/spoil") return await loadSnap<T>("spoil.json");
    if (pathname === "/api/v2/mobmap") return await loadSnap<T>("mobmap.json");
    if (pathname === "/api/v2/books") return await loadSnap<T>("books.json");
    if (pathname === "/api/v2/alchemy") return await loadSnap<T>("alchemy.json");
    if (pathname === "/api/v2/guides") return await loadSnap<T>("guides.json");
    if (pathname === "/api/v2/signals") return await loadSnap<T>("signals.json");
    if (pathname === "/api/v2/catalog") return await loadSnap<T>("catalog.json");
    if (pathname === "/api/v2/market/lots") return await loadSnap<T>("market_lots.json");
  } catch {
    return null;
  }
  return null;
}
