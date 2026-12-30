import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, PackageOpen, Search, Sparkles, X, ChevronLeft, ChevronRight } from "lucide-react";
import { resolveAssetUrl, v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { fmtAdena, safeHttpsUrl } from "../utils/format";

const RACES = ["Людина", "Ельф", "Темний Ельф", "Орк", "Гном"] as const;
const EQUIP_CLASSES: Array<{ id: string; label: string }> = [
  { id: "weapon", label: "⚔️ Зброя" },
  { id: "armor", label: "🛡️ Броня" },
  { id: "accessory", label: "💍 Біжутерія" },
];
const EQUIP_GRADES = ["D", "C", "B", "A", "S"] as const;
const ENCHANT_LEVELS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12] as const;

const RACE_CHIBI_MAP: Record<string, string> = {
  "людина": "0",
  "human": "0",
  "ельф": "1",
  "світлий ельф": "1",
  "elf": "1",
  "темний ельф": "2",
  "dark elf": "2",
  "орк": "3",
  "orc": "3",
  "гном": "4",
  "dwarf": "4",
};

const MAGE_CHIBI_RE = /маг|чарод|некромант|чорнокниж|єпископ|пророк|півець|оракул|старійшина|заклинач|мудрец|шаман|верховн|віщун|призивач|елементаль|повелитель|духівник|послушник|mage|wizard|sorcerer|necromancer|warlock|bishop|prophet|cleric|oracle|elder|spellsinger|spellhowler|overlord|warcryer|shaman|mystic|summoner/i;

function resolveLotAvatarUrl(lot: {
  avatarUrl?: string;
  chibi?: string;
  race?: string;
  mainClass?: string;
  title?: string;
  gender?: string;
}): string {
  if (lot.avatarUrl) return resolveAssetUrl(lot.avatarUrl);
  const rawC = String(lot.chibi || "").trim();
  const cm = rawC.match(/(\d+_\d+_\d+\.(?:jpg|jpeg|png|webp))$/i);
  if (cm) return resolveAssetUrl(`/assets/chibi/${cm[1]}`);
  const rLow = String(lot.race || "").trim().toLowerCase();
  let rCode = RACE_CHIBI_MAP[rLow] || "";
  if (!rCode) {
    const tLow = String(lot.title || "").toLowerCase();
    for (const [k, v] of Object.entries(RACE_CHIBI_MAP)) {
      if (tLow.includes(k)) {
        rCode = v;
        break;
      }
    }
  }
  if (!rCode) return "";
  const mCode = MAGE_CHIBI_RE.test(`${lot.mainClass || ""} ${lot.title || ""}`) ? "1" : "0";
  const sCode = lot.gender === "female" ? "1" : "0";
  return resolveAssetUrl(`/assets/chibi/${rCode}_${mCode}_${sCode}.jpg`);
}

export function TavernTab({ initialQuery = "" }: { initialQuery?: string }) {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "sold">("active");
  const [sortBy, setSortBy] = useState<string>("verdict");
  const [searchText, setSearchText] = useState(initialQuery);
  const [scope, setScope] = useState<"all" | "inventory" | "skills">("all");
  const [hasSkillsOnly, setHasSkillsOnly] = useState(false);
  const [hasSubclass, setHasSubclass] = useState(false);
  const [hasEnchanted, setHasEnchanted] = useState(false);
  const [hasRare, setHasRare] = useState(false);
  const [onlyDeals, setOnlyDeals] = useState(false);
  const [selectedGenders, setSelectedGenders] = useState<string[]>([]);
  const [selectedRaces, setSelectedRaces] = useState<string[]>([]);
  const [selectedClasses, setSelectedClasses] = useState<string[]>([]);
  const [selectedEquipTabs, setSelectedEquipTabs] = useState<string[]>([]);
  const [selectedEquipGrades, setSelectedEquipGrades] = useState<string[]>([]);
  const [minEnchant, setMinEnchant] = useState<number>(0);
  const [minLvl, setMinLvl] = useState("");
  const [maxMc, setMaxMc] = useState("");
  const [page, setPage] = useState(1);
  const [openShopId, setOpenShopId] = useState<number | null>(null);
  const [detailMode, setDetailMode] = useState<"inventory" | "skills">("inventory");
  const [showMobileFilters, setShowMobileFilters] = useState(false);

  useEffect(() => {
    if (initialQuery) {
      setSearchText(initialQuery);
      setScope("all");
      setPage(1);
    }
  }, [initialQuery]);

  const debouncedQ = useDebouncedValue(searchText.trim(), 180);

  const { data } = useQuery({
    queryKey: [
      "tavern-lots",
      statusFilter,
      sortBy,
      debouncedQ,
      scope,
      hasSkillsOnly,
      hasSubclass,
      hasEnchanted,
      hasRare,
      onlyDeals,
      selectedGenders,
      selectedRaces,
      selectedClasses,
      selectedEquipTabs,
      selectedEquipGrades,
      minEnchant,
      minLvl,
      maxMc,
      page,
    ],
    queryFn: () =>
      v2Api.getTavernLots({
        status: statusFilter,
        sort: sortBy,
        q: debouncedQ,
        scope,
        has_skills: hasSkillsOnly,
        has_subclass: hasSubclass,
        has_enchanted: hasEnchanted,
        has_rare: hasRare,
        only_deals: onlyDeals,
        genders: selectedGenders,
        races: selectedRaces,
        classes: selectedClasses,
        equip_tabs: selectedEquipTabs,
        equip_grades: selectedEquipGrades,
        min_enchant: minEnchant,
        min_lvl: parseInt(minLvl, 10) || 0,
        max_mc: parseFloat(maxMc) || 0,
        page,
        page_size: 40,
      }),
    placeholderData: (prev) => prev,
  });

  const detailQ = useQuery({
    queryKey: ["tavern-detail", openShopId],
    queryFn: () => v2Api.getTavernDetail(openShopId as number),
    enabled: openShopId !== null,
  });

  const markSoldMut = useMutation({
    mutationFn: (shopId: number) => v2Api.markTavernLotSold(shopId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tavern-lots"] });
    },
  });

  const lots = data?.items || [];
  const total = data?.total || 0;
  const withSkillsCount = data?.withSkillsCount ?? 0;
  const withGenderCount = data?.withGenderCount ?? 0;
  const availableClasses = data?.availableClasses || [];
  const maxPage = Math.max(1, Math.ceil(total / 40));

  const toggleArr = (list: string[], val: string, setter: (next: string[]) => void) => {
    setter(list.includes(val) ? list.filter((x) => x !== val) : [...list, val]);
    setPage(1);
  };

  const resetAll = () => {
    setStatusFilter("active");
    setSortBy("verdict");
    setSearchText("");
    setScope("all");
    setHasSkillsOnly(false);
    setHasSubclass(false);
    setHasEnchanted(false);
    setHasRare(false);
    setOnlyDeals(false);
    setSelectedGenders([]);
    setSelectedRaces([]);
    setSelectedClasses([]);
    setSelectedEquipTabs([]);
    setSelectedEquipGrades([]);
    setMinEnchant(0);
    setMinLvl("");
    setMaxMc("");
    setPage(1);
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-3">
          <div className="relative w-full">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--gold)" }} />
            <input
              type="text"
              value={searchText}
              onChange={(e) => {
                setSearchText(e.target.value);
                setPage(1);
              }}
              placeholder="Пошук по всій Таверні: зброя, броня, ресурси, Spellbook, скіли, клас або #ID (АБО через «|»)..."
              className="w-full rounded-xl border py-2.5 pl-10 pr-9 text-sm font-medium outline-none"
              style={{
                backgroundColor: "var(--bg-subtle)",
                color: "var(--text-main)",
                borderColor: "var(--border)",
              }}
            />
            {searchText && (
              <button
                type="button"
                aria-label="Очистити пошук"
                onClick={() => {
                  setSearchText("");
                  setPage(1);
                }}
                className="absolute right-3 top-1/2 -translate-y-1/2"
              >
                <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
              </button>
            )}
          </div>
        </div>

        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {(["active", "sold", "all"] as const).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => {
                  setStatusFilter(st);
                  setPage(1);
                }}
                className="rounded-lg border px-2.5 py-1.5 font-semibold"
                style={{
                  backgroundColor: statusFilter === st ? "var(--gold)" : "var(--bg-subtle)",
                  color: statusFilter === st ? "#0b0e14" : "var(--text-main)",
                  borderColor: "var(--border)",
                }}
              >
                {st === "active" ? "Активні" : st === "sold" ? "Продані" : "Усі лоти"}
              </button>
            ))}
            <select
              value={scope}
              onChange={(e) => {
                setScope(e.target.value as "all" | "inventory" | "skills");
                setPage(1);
              }}
              className="rounded-lg border px-2.5 py-1.5 text-xs"
              style={{
                backgroundColor: "var(--bg-subtle)",
                color: "var(--text-main)",
                borderColor: "var(--border)",
              }}
            >
              <option value="all">Усе (інвентар + скіли + клас)</option>
              <option value="inventory">📦 Тільки інвентар</option>
              <option value="skills">⚡ Тільки скіли</option>
            </select>
            <select
              value={sortBy}
              onChange={(e) => {
                setSortBy(e.target.value);
                setPage(1);
              }}
              className="rounded-lg border px-2.5 py-1.5 text-xs"
              style={{
                backgroundColor: "var(--bg-subtle)",
                color: "var(--text-main)",
                borderColor: "var(--border)",
              }}
            >
              <option value="verdict">🏆 За вигідністю</option>
              <option value="price_asc">💎 Найдешевші (MC ↑)</option>
              <option value="price_desc">💰 Найдорожчі (MC ↓)</option>
              <option value="body_asc">🪙 Найдешевша тушка (↑)</option>
              <option value="body_desc">🪙 Найдорожча тушка (↓)</option>
              <option value="profit_desc">📈 Макс. профіт (↓)</option>
              <option value="lvl_desc">⬆️ Рівень (Lv ↓)</option>
              <option value="lvl_asc">⬇️ Рівень (Lv ↑)</option>
              <option value="newest">🆕 Найновіші (#ID ↓)</option>
            </select>
            <input
              type="number"
              min={1}
              max={85}
              value={minLvl}
              onChange={(e) => {
                setMinLvl(e.target.value);
                setPage(1);
              }}
              placeholder="Мін. Lv"
              className="w-20 rounded-lg border px-2 py-1.5 text-xs"
              style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-main)", borderColor: "var(--border)" }}
            />
            <input
              type="number"
              min={1}
              value={maxMc}
              onChange={(e) => {
                setMaxMc(e.target.value);
                setPage(1);
              }}
              placeholder="Макс MC"
              className="w-24 rounded-lg border px-2 py-1.5 text-xs"
              style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-main)", borderColor: "var(--border)" }}
            />
          </div>
          <div className="flex flex-wrap items-center gap-3" style={{ color: "var(--text-muted)" }}>
            <span>⚡ Зі скілами: {fmtAdena(withSkillsCount)}</span>
            <span>♀/♂ Стать: {fmtAdena(withGenderCount)}</span>
            <span>Знайдено: <b style={{ color: "var(--text-main)" }}>{fmtAdena(total)}</b></span>
          </div>
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-1.5 md:hidden text-xs">
          <button
            type="button"
            onClick={() => setShowMobileFilters((v) => !v)}
            className="rounded-lg border px-3 py-1.5 font-bold"
            style={{
              backgroundColor: showMobileFilters ? "var(--gold)" : "var(--bg-subtle)",
              color: showMobileFilters ? "#0b0e14" : "var(--text-main)",
              borderColor: showMobileFilters ? "var(--gold)" : "var(--border)",
            }}
          >
            {showMobileFilters ? "▴ Сховати фільтри" : "🎛️ Фільтри"}
          </button>
          <button
            type="button"
            onClick={() => { resetAll(); setHasRare(true); }}
            className="rounded-lg border px-2.5 py-1.5 font-semibold"
            style={{ borderColor: "#c084fc", color: "#e9d5ff", backgroundColor: "rgba(168,85,247,0.16)" }}
          >
            💎 Усі Rare
          </button>
          <button
            type="button"
            onClick={() => { resetAll(); setHasSubclass(true); setSortBy("price_asc"); }}
            className="rounded-lg border px-2.5 py-1.5 font-semibold"
            style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
          >
            🔀 Саб
          </button>
          <button
            type="button"
            onClick={() => { resetAll(); setOnlyDeals(true); }}
            className="rounded-lg border px-2.5 py-1.5 font-semibold"
            style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
          >
            🔥 Вигідні
          </button>
          <button
            type="button"
            onClick={resetAll}
            className="rounded-lg border px-2.5 py-1.5 font-semibold"
            style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
          >
            ✕ Скинути
          </button>
        </div>

        <div
          className={`${showMobileFilters ? "block" : "hidden"} md:block mb-3 space-y-2 rounded-xl border p-3 text-xs`}
          style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}
        >
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-bold" style={{ color: "var(--gold)" }}>Ознаки:</span>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={hasSubclass} onChange={(e) => { setHasSubclass(e.target.checked); setPage(1); }} />
              <span>🔀 Є сабклас</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={hasSkillsOnly} onChange={(e) => { setHasSkillsOnly(e.target.checked); setPage(1); }} />
              <span>⚡ Є скіли</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={hasEnchanted} onChange={(e) => { setHasEnchanted(e.target.checked); setPage(1); }} />
              <span>✨ Заточений еквіп</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5 font-semibold" style={{ color: "#c084fc" }}>
              <input type="checkbox" checked={hasRare} onChange={(e) => { setHasRare(e.target.checked); setPage(1); }} />
              <span>💎 Тільки Rare</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={onlyDeals} onChange={(e) => { setOnlyDeals(e.target.checked); setPage(1); }} />
              <span>🔥 Тільки вигідні</span>
            </label>
            <span style={{ color: "var(--border)" }}>|</span>
            <span className="font-bold" style={{ color: "var(--gold)" }}>Стать:</span>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={selectedGenders.includes("male")} onChange={() => toggleArr(selectedGenders, "male", setSelectedGenders)} />
              <span>♂ Чоловік</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={selectedGenders.includes("female")} onChange={() => toggleArr(selectedGenders, "female", setSelectedGenders)} />
              <span>♀ Жінка</span>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <span className="font-bold" style={{ color: "var(--gold)" }}>Раса:</span>
            {RACES.map((r) => (
              <label key={r} className="inline-flex cursor-pointer items-center gap-1.5">
                <input type="checkbox" checked={selectedRaces.includes(r)} onChange={() => toggleArr(selectedRaces, r, setSelectedRaces)} />
                <span>{r}</span>
              </label>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <span className="font-bold" style={{ color: "var(--gold)" }}>Амуніція:</span>
            {EQUIP_CLASSES.map((ec) => (
              <label key={ec.id} className="inline-flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={selectedEquipTabs.includes(ec.id)}
                  onChange={() => toggleArr(selectedEquipTabs, ec.id, setSelectedEquipTabs)}
                />
                <span>{ec.label}</span>
              </label>
            ))}
            <span style={{ color: "var(--border)" }}>|</span>
            <span className="font-bold" style={{ color: "var(--gold)" }}>Грейд:</span>
            {EQUIP_GRADES.map((gr) => (
              <label
                key={gr}
                className="inline-flex cursor-pointer items-center gap-1 rounded border px-1.5 py-0.5 font-bold"
                style={{
                  borderColor: selectedEquipGrades.includes(gr) ? "var(--gold)" : "var(--border)",
                  backgroundColor: selectedEquipGrades.includes(gr) ? "rgba(250,204,21,0.12)" : "transparent",
                }}
              >
                <input
                  type="checkbox"
                  checked={selectedEquipGrades.includes(gr)}
                  onChange={() => toggleArr(selectedEquipGrades, gr, setSelectedEquipGrades)}
                />
                <span>{gr}</span>
              </label>
            ))}
            <span style={{ color: "var(--border)" }}>|</span>
            <span className="font-bold" style={{ color: "var(--gold)" }}>Заточка:</span>
            <select
              aria-label="Рівень заточки амуніції"
              value={minEnchant}
              onChange={(e) => {
                setMinEnchant(parseInt(e.target.value, 10) || 0);
                setPage(1);
              }}
              className="rounded-lg border px-2 py-0.5 text-xs font-semibold"
              style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-main)", borderColor: "var(--border)" }}
            >
              {ENCHANT_LEVELS.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl === 0 ? "Будь-яка" : `+${lvl} і вище`}
                </option>
              ))}
            </select>
          </div>

          {availableClasses.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="font-bold" style={{ color: "var(--gold)" }}>Професії:</span>
              {selectedClasses.length > 0 && (
                <button
                  type="button"
                  onClick={() => { setSelectedClasses([]); setPage(1); }}
                  className="rounded border px-2 py-0.5"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                >
                  Усі професії
                </button>
              )}
              {availableClasses.map((cls) => {
                const active = selectedClasses.includes(cls);
                return (
                  <label
                    key={cls}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-0.5"
                    style={{
                      borderColor: active ? "var(--gold)" : "var(--border)",
                      backgroundColor: active ? "rgba(250,204,21,0.12)" : "transparent",
                    }}
                  >
                    <input type="checkbox" checked={active} onChange={() => toggleArr(selectedClasses, cls, setSelectedClasses)} />
                    <span>{cls}</span>
                  </label>
                );
              })}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[11px]">
            <span style={{ color: "var(--text-muted)" }}>Швидкі комбінації:</span>
            <button
              type="button"
              onClick={() => { resetAll(); setHasRare(true); }}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "#c084fc", color: "#e9d5ff", backgroundColor: "rgba(168,85,247,0.16)" }}
            >
              💎 Усі Rare
            </button>
            <button
              type="button"
              onClick={() => { resetAll(); setSearchText("Archer's Will | Fighter's Will | Magician's Will"); }}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
            >
              🎯 Will (скіли + книги)
            </button>
            <button
              type="button"
              onClick={() => { resetAll(); setHasSubclass(true); setSortBy("price_asc"); }}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
            >
              🔀 Найдешевші з сабом
            </button>
            <button
              type="button"
              onClick={() => { resetAll(); setSelectedGenders(["male"]); setSortBy("price_asc"); }}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
            >
              ♂ Чоловіки
            </button>
            <button
              type="button"
              onClick={() => { resetAll(); setSelectedGenders(["female"]); setSortBy("price_asc"); }}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
            >
              ♀ Жінки
            </button>
            <button
              type="button"
              onClick={resetAll}
              className="rounded-md border px-2 py-1 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              ✕ Скинути все
            </button>
          </div>
        </div>

        <div className="space-y-2.5 md:hidden">
          {lots.length === 0 ? (
            <div
              className="rounded-xl border px-4 py-8 text-center text-sm"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)", color: "var(--text-muted)" }}
            >
              Нічого не знайдено за поточними фільтрами.
            </div>
          ) : (
            lots.map((lot) => {
              const safeUrl = safeHttpsUrl(lot.purchaseUrl);
              const ev = lot.evaluation;
              const skCount = lot.skillsCount ?? 0;
              const matchedItems = lot.matchedItems || [];
              const matchedSkills = lot.matchedSkills || [];
              const avatarSrc = resolveLotAvatarUrl(lot);
              const bodyMc = ev?.netBodyMc ?? ev?.netBodyMcEst;
              const gBadge =
                lot.gender === "female"
                  ? { text: "♀ Жінка", color: "#f472b6" }
                  : lot.gender === "male"
                    ? { text: "♂ Чоловік", color: "#38bdf8" }
                    : null;
              return (
                <div
                  key={`m-${lot.shopId}`}
                  className="rounded-xl border p-3 text-xs"
                  style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}
                >
                  <div className="flex items-start gap-2.5">
                    {avatarSrc ? (
                      <img
                        src={avatarSrc}
                        alt={lot.race || "Персонаж"}
                        loading="lazy"
                        className="h-12 w-12 shrink-0 rounded-lg border object-cover"
                        style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
                      />
                    ) : null}
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1 font-bold text-sm leading-snug">
                        <span>{lot.title}</span>
                        {ev?.hasRareGear && (
                          <span
                            className="rounded border px-1.5 py-0.5 text-[10px] font-extrabold"
                            style={{ borderColor: "#c084fc", color: "#f3e8ff", backgroundColor: "rgba(168,85,247,0.28)" }}
                          >
                            💎 RARE
                          </span>
                        )}
                        {ev?.hasWillSkillOrBook && (
                          <span
                            className="rounded border px-1.5 py-0.5 text-[10px] font-extrabold"
                            style={{ borderColor: "#38bdf8", color: "#e0f2fe", backgroundColor: "rgba(14,165,233,0.24)" }}
                          >
                            ⚡ WILL
                          </span>
                        )}
                        {ev?.hasEnchantedGear && (
                          <span className="text-sm font-black" style={{ color: "#fbbf24" }}>+</span>
                        )}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                        <span>#{lot.shopId} · {lot.race || "—"} · Lv.{lot.lvl}</span>
                        {gBadge && (
                          <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: gBadge.color }}>
                            {gBadge.text}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="mt-2.5 grid grid-cols-3 gap-1.5 rounded-lg border p-2 text-center" style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--text-muted)" }}>Ціна</div>
                      <div className="font-extrabold" style={{ color: "var(--gold)" }}>{lot.mcPrice} MC</div>
                    </div>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--text-muted)" }}>Тушка</div>
                      <div
                        className="font-bold"
                        style={{ color: typeof bodyMc === "number" && Number(bodyMc) <= 0 ? "var(--green)" : "var(--text-main)" }}
                      >
                        {typeof bodyMc === "number" ? `${Number(bodyMc).toFixed(0)} MC` : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px]" style={{ color: "var(--text-muted)" }}>Оцінка</div>
                      <div
                        className="truncate text-[11px] font-semibold"
                        style={{ color: ev?.verdictCode === "jackpot" ? "#4ade80" : "var(--text-main)" }}
                      >
                        {ev?.verdictLabel || ev?.verdict || "—"}
                      </div>
                    </div>
                  </div>

                  {(matchedItems.length > 0 || matchedSkills.length > 0) && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {matchedItems.slice(0, 4).map((mi, idx) => {
                        const isRare = mi.rarity === "Rare" || mi.rarity === "Epic";
                        return (
                          <span
                            key={`mmi-${idx}`}
                            className="rounded border px-1.5 py-0.5 text-[11px] font-semibold"
                            style={{
                              borderColor: isRare ? "#c084fc" : "var(--green)",
                              color: isRare ? "#f3e8ff" : "var(--green)",
                              backgroundColor: isRare ? "rgba(168,85,247,0.22)" : "rgba(61,220,132,0.08)",
                            }}
                          >
                            {isRare ? "💎 " : "📦 "}
                            {mi.enchant > 0 ? `+${mi.enchant} ` : ""}
                            {mi.name}
                            {mi.qty > 1 ? ` ×${fmtAdena(mi.qty)}` : ""}
                          </span>
                        );
                      })}
                      {matchedSkills.slice(0, 4).map((ms, idx) => (
                        <span
                          key={`mms-${idx}`}
                          className="rounded border px-1.5 py-0.5 text-[11px] font-semibold"
                          style={{ borderColor: "var(--blue)", color: "var(--blue)", backgroundColor: "rgba(56,189,248,0.1)" }}
                        >
                          ⚡ {ms.name} Lv.{ms.lvl}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="mt-2.5 grid grid-cols-3 gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setDetailMode("inventory");
                        setOpenShopId(lot.shopId);
                      }}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border py-2 font-semibold"
                      style={{ borderColor: "var(--border)", color: "var(--blue)", backgroundColor: "var(--bg-subtle)" }}
                    >
                      <PackageOpen className="h-3.5 w-3.5" /> {lot.itemsCount}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setDetailMode("skills");
                        setOpenShopId(lot.shopId);
                      }}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border py-2 font-semibold"
                      style={{ borderColor: "var(--border)", color: skCount > 0 ? "var(--green)" : "var(--text-muted)", backgroundColor: "var(--bg-subtle)" }}
                    >
                      <Sparkles className="h-3.5 w-3.5" /> {skCount}
                    </button>
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="inline-flex items-center justify-center gap-1 rounded-lg border py-2 font-bold"
                        style={{ borderColor: "var(--gold)", color: "#0b0e14", backgroundColor: "var(--gold)" }}
                      >
                        <ExternalLink className="h-3.5 w-3.5" /> Купити
                      </a>
                    ) : (
                      <button
                        type="button"
                        disabled
                        className="rounded-lg border py-2 opacity-40"
                        style={{ borderColor: "var(--border)" }}
                      >
                        —
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="hidden md:block overflow-x-auto rounded-xl border" style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b text-[11px] uppercase tracking-wide" style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)", color: "var(--text-muted)" }}>
                <th className="px-3 py-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      setSortBy(sortBy === "newest" ? "oldest" : "newest");
                      setPage(1);
                    }}
                    className="inline-flex items-center gap-1 font-bold hover:opacity-80"
                    style={{ color: sortBy === "newest" || sortBy === "oldest" ? "var(--gold)" : "inherit" }}
                  >
                    Персонаж / Професія / Знайдено {sortBy === "newest" ? "↓" : sortBy === "oldest" ? "↑" : ""}
                  </button>
                </th>
                <th className="px-2.5 py-2.5 text-center">
                  <button
                    type="button"
                    onClick={() => {
                      setSortBy(sortBy === "lvl_desc" ? "lvl_asc" : "lvl_desc");
                      setPage(1);
                    }}
                    className="inline-flex items-center gap-1 font-bold hover:opacity-80"
                    style={{ color: sortBy === "lvl_desc" || sortBy === "lvl_asc" ? "var(--gold)" : "inherit" }}
                  >
                    Lv {sortBy === "lvl_desc" ? "↓" : sortBy === "lvl_asc" ? "↑" : "↕"}
                  </button>
                </th>
                <th className="px-2.5 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => {
                      setSortBy(sortBy === "price_asc" ? "price_desc" : "price_asc");
                      setPage(1);
                    }}
                    className="inline-flex items-center gap-1 font-bold hover:opacity-80"
                    style={{ color: sortBy === "price_asc" || sortBy === "price_desc" ? "var(--gold)" : "inherit" }}
                  >
                    Ціна MC {sortBy === "price_asc" ? "↑" : sortBy === "price_desc" ? "↓" : "↕"}
                  </button>
                </th>
                <th className="px-2.5 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => {
                      setSortBy(sortBy === "body_asc" ? "body_desc" : "body_asc");
                      setPage(1);
                    }}
                    className="inline-flex items-center gap-1 font-bold hover:opacity-80"
                    style={{ color: sortBy === "body_asc" || sortBy === "body_desc" ? "var(--gold)" : "inherit" }}
                  >
                    Тушка {sortBy === "body_asc" ? "↑" : sortBy === "body_desc" ? "↓" : "↕"}
                  </button>
                </th>
                <th className="px-2.5 py-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      setSortBy(sortBy === "profit_desc" ? "verdict" : "profit_desc");
                      setPage(1);
                    }}
                    className="inline-flex items-center gap-1 font-bold hover:opacity-80"
                    style={{ color: sortBy === "verdict" || sortBy === "profit_desc" ? "var(--gold)" : "inherit" }}
                  >
                    Оцінка / Профіт {sortBy === "profit_desc" ? "↓" : sortBy === "verdict" ? "🏆" : "↕"}
                  </button>
                </th>
                <th className="px-2.5 py-2.5 text-center font-bold">Інв. / Скіли</th>
                <th className="px-3 py-2.5 text-right font-bold">Дії</th>
              </tr>
            </thead>
            <tbody>
              {lots.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                    Нічого не знайдено за поточними фільтрами.
                  </td>
                </tr>
              ) : (
                lots.map((lot) => {
                  const safeUrl = safeHttpsUrl(lot.purchaseUrl);
                  const ev = lot.evaluation;
                  const skCount = lot.skillsCount ?? 0;
                  const matchedItems = lot.matchedItems || [];
                  const matchedSkills = lot.matchedSkills || [];
                  const avatarSrc = resolveLotAvatarUrl(lot);
                  const gBadge =
                    lot.gender === "female"
                      ? { text: "♀ Жінка", color: "#f472b6" }
                      : lot.gender === "male"
                        ? { text: "♂ Чоловік", color: "#38bdf8" }
                        : null;
                  return (
                    <tr
                      key={lot.shopId}
                      className="border-b last:border-b-0 transition-colors hover:bg-white/[0.03]"
                      style={{ borderColor: "var(--border)" }}
                    >
                      <td className="px-3 py-2.5 align-top">
                        <div className="flex items-start gap-2.5">
                          {avatarSrc ? (
                            <img
                              src={avatarSrc}
                              alt={lot.race || "Персонаж"}
                              loading="lazy"
                              className="h-11 w-11 shrink-0 rounded-lg border object-cover"
                              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
                            />
                          ) : null}
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 font-bold text-xs sm:text-sm">
                              <span>{lot.title}</span>
                              {ev?.hasRareGear && (
                                <span
                                  title={ev.rareGearPreview || "Рідкісний (Rare) бойовий еквіп"}
                                  className="rounded border px-1.5 py-0.5 text-[10px] font-extrabold"
                                  style={{ borderColor: "#c084fc", color: "#f3e8ff", backgroundColor: "rgba(168,85,247,0.28)" }}
                                >
                                  💎 RARE
                                </span>
                              )}
                              {ev?.hasWillSkillOrBook && (
                                <span
                                  title={ev.willPreview || "Archer's / Fighter's / Magician's Will"}
                                  className="rounded border px-1.5 py-0.5 text-[10px] font-extrabold"
                                  style={{ borderColor: "#38bdf8", color: "#e0f2fe", backgroundColor: "rgba(14,165,233,0.24)" }}
                                >
                                  ⚡ WILL
                                </span>
                              )}
                              {ev?.hasEnchantedGear && (
                                <span
                                  title={`Заточений еквіп (${ev.enchantedGearCount || 1} шт.): ${ev.enchantedGearPreview || ""}`}
                                  className="cursor-help text-base font-black leading-none"
                                  style={{ color: "#fbbf24" }}
                                >
                                  +
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                              <span>#{lot.shopId} · {lot.race || "—"}</span>
                              {gBadge && (
                                <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: gBadge.color }}>
                                  {gBadge.text}
                                </span>
                              )}
                              <b style={{ color: lot.status === "active" ? "var(--green)" : "var(--text-muted)" }}>
                                · {lot.status === "active" ? "Активний" : "Продано"}
                              </b>
                            </div>
                        {(matchedItems.length > 0 || matchedSkills.length > 0) && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {matchedItems.slice(0, 6).map((mi, idx) => {
                              const isRare = mi.rarity === "Rare" || mi.rarity === "Epic";
                              return (
                                <span
                                  key={`mi-${idx}`}
                                  className="rounded border px-1.5 py-0.5 text-[11px] font-semibold"
                                  style={{
                                    borderColor: isRare ? "#c084fc" : "var(--green)",
                                    color: isRare ? "#f3e8ff" : "var(--green)",
                                    backgroundColor: isRare ? "rgba(168,85,247,0.22)" : "rgba(61,220,132,0.08)",
                                  }}
                                >
                                  {isRare ? "💎 " : "📦 "}
                                  {mi.enchant > 0 ? `+${mi.enchant} ` : ""}
                                  {mi.name}
                                  {mi.rarity ? ` [${mi.rarity}]` : ""}
                                  {mi.sa ? ` [${mi.sa}]` : ""}
                                  {mi.grade && mi.grade !== "NG" ? ` [${mi.grade}]` : ""}
                                  {mi.qty > 1 ? ` ×${fmtAdena(mi.qty)}` : ""}
                                </span>
                              );
                            })}
                            {matchedSkills.slice(0, 6).map((ms, idx) => (
                              <span
                                key={`ms-${idx}`}
                                className="rounded border px-1.5 py-0.5 text-[11px] font-semibold"
                                style={{ borderColor: "var(--blue)", color: "var(--blue)", backgroundColor: "rgba(56,189,248,0.1)" }}
                              >
                                ⚡ {ms.name}
                                {ms.enchant > 0 ? ` +${ms.enchant}` : ""} Lv.{ms.lvl}
                                {ms.subjob ? ` · ${ms.subjob}` : ""}
                              </span>
                            ))}
                          </div>
                        )}
                          </div>
                        </div>
                      </td>
                      <td className="px-2.5 py-2.5 text-center align-top font-extrabold whitespace-nowrap" style={{ color: "var(--gold)" }}>
                        {lot.lvl}
                      </td>
                      <td className="px-2.5 py-2.5 text-right align-top font-extrabold whitespace-nowrap" style={{ color: "var(--gold)" }}>
                        {lot.mcPrice} MC
                      </td>
                      <td className="px-2.5 py-2.5 text-right align-top font-bold whitespace-nowrap" style={{ color: typeof (ev?.netBodyMc ?? ev?.netBodyMcEst) === "number" && Number(ev?.netBodyMc ?? ev?.netBodyMcEst) <= 0 ? "var(--green)" : "var(--text-main)" }}>
                        {typeof (ev?.netBodyMc ?? ev?.netBodyMcEst) === "number" ? `${Number(ev?.netBodyMc ?? ev?.netBodyMcEst).toFixed(0)} MC` : "—"}
                      </td>
                      <td className="px-2.5 py-2.5 align-top">
                        {(ev?.verdictLabel || ev?.verdict) ? (
                          <span
                            className="inline-block rounded-md px-2 py-0.5 font-semibold"
                            style={{
                              backgroundColor: ev.verdictCode === "jackpot" ? "rgba(16,185,129,0.22)" : "var(--bg-subtle)",
                              color: ev.verdictCode === "jackpot" ? "#4ade80" : "inherit",
                            }}
                          >
                            {ev.verdictLabel || ev.verdict}
                            {ev.hasEnchantedGear ? " · +екіп" : ""}
                          </span>
                        ) : (
                          <span style={{ color: "var(--text-muted)" }}>—</span>
                        )}
                      </td>
                      <td className="px-2.5 py-2.5 align-top whitespace-nowrap">
                        <div className="flex items-center justify-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setDetailMode("inventory");
                              setOpenShopId(lot.shopId);
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85"
                            style={{ borderColor: "var(--border)", color: "var(--blue)" }}
                          >
                            <PackageOpen className="h-3.5 w-3.5" /> {lot.itemsCount}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setDetailMode("skills");
                              setOpenShopId(lot.shopId);
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85"
                            style={{ borderColor: "var(--border)", color: skCount > 0 ? "var(--green)" : "var(--text-muted)" }}
                          >
                            <Sparkles className="h-3.5 w-3.5" /> {skCount}
                          </button>
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right align-top whitespace-nowrap">
                        <div className="inline-flex items-center justify-end gap-1.5">
                          {safeUrl && (
                            <a
                              href={safeUrl}
                              target="_blank"
                              rel="noreferrer noopener"
                              className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85"
                              style={{ borderColor: "var(--border)", color: "var(--gold)" }}
                            >
                              <ExternalLink className="h-3.5 w-3.5" /> lu4.org
                            </a>
                          )}
                          {lot.status === "active" && (
                            <button
                              type="button"
                              disabled={markSoldMut.isPending}
                              onClick={() => markSoldMut.mutate(lot.shopId)}
                              title="Якщо посилання на lu4.org відкриває 404 — позначити персонажа як проданого"
                              className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85 disabled:opacity-50"
                              style={{ borderColor: "var(--border)", color: "var(--red)" }}
                            >
                              404
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-3 flex items-center justify-between text-xs">
          <span style={{ color: "var(--text-muted)" }}>Сторінка {page} із {maxPage}</span>
          <div className="flex gap-2">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 disabled:opacity-40" style={{ borderColor: "var(--border)" }}>
              <ChevronLeft className="h-3.5 w-3.5" /> Назад
            </button>
            <button type="button" disabled={page >= maxPage} onClick={() => setPage((p) => Math.min(maxPage, p + 1))} className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 disabled:opacity-40" style={{ borderColor: "var(--border)" }}>
              Далі <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {openShopId !== null && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-3" onClick={() => setOpenShopId(null)}>
          <div
            className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-2xl border p-5 shadow-2xl"
            style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 flex items-center justify-between border-b pb-2" style={{ borderColor: "var(--border)" }}>
              <h3 className="text-base font-bold">
                {detailQ.data?.title || `Лот #${openShopId}`}
              </h3>
              <button type="button" onClick={() => setOpenShopId(null)} className="rounded-lg border p-1" style={{ borderColor: "var(--border)" }}>
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mb-3 flex gap-2 text-xs">
              <button
                type="button"
                onClick={() => setDetailMode("inventory")}
                className="rounded-lg border px-3 py-1 font-semibold"
                style={{
                  backgroundColor: detailMode === "inventory" ? "var(--gold)" : "var(--bg-subtle)",
                  color: detailMode === "inventory" ? "#0b0e14" : "var(--text-main)",
                  borderColor: "var(--border)",
                }}
              >
                📦 Інвентар ({detailQ.data?.inventoryItems?.length || 0})
              </button>
              <button
                type="button"
                onClick={() => setDetailMode("skills")}
                className="rounded-lg border px-3 py-1 font-semibold"
                style={{
                  backgroundColor: detailMode === "skills" ? "var(--gold)" : "var(--bg-subtle)",
                  color: detailMode === "skills" ? "#0b0e14" : "var(--text-main)",
                  borderColor: "var(--border)",
                }}
              >
                ⚡ Скіли ({detailQ.data?.skills?.length || 0})
              </button>
            </div>
            {detailQ.isLoading ? (
              <div className="py-8 text-center text-sm">Завантаження даних персонажа...</div>
            ) : detailMode === "inventory" ? (
              <div className="space-y-1 text-xs">
                {(detailQ.data?.inventoryItems || []).map((it, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between rounded-lg px-2.5 py-1.5"
                    style={{ backgroundColor: "var(--bg-card)" }}
                  >
                    <span>
                      {it.enchant > 0 ? `+${it.enchant} ` : ""}
                      <b>{it.name}</b>
                      {it.sa ? ` [${it.sa}]` : ""}
                      {it.isPersonal && <span className="ml-1.5 text-rose-400">(Персональний)</span>}
                    </span>
                    <span className="font-semibold">× {fmtAdena(it.qty)}</span>
                  </div>
                ))}
              </div>
            ) : (detailQ.data?.skills || []).length === 0 ? (
              <div className="py-6 text-center text-xs" style={{ color: "var(--text-muted)" }}>
                Скіли цього персонажа ще не відскановано. Оновіть розширення Таверни до v1.8.0 та відкрийте Таверну.
              </div>
            ) : (
              <div className="space-y-1 text-xs">
                {(detailQ.data?.skills || []).map((sk, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between rounded-lg px-2.5 py-1.5"
                    style={{ backgroundColor: "var(--bg-card)" }}
                  >
                    <span>
                      <span className="mr-1.5 rounded px-1.5 py-0.5 text-[10px] font-semibold" style={{ backgroundColor: "var(--bg-subtle)", color: sk.kind === "passive" ? "var(--gold)" : "var(--blue)" }}>
                        {sk.kind === "passive" ? "Пас." : "Акт."}
                      </span>
                      <b>{sk.name}</b>
                      {sk.enchant > 0 ? <span style={{ color: "var(--gold)" }}> +{sk.enchant}</span> : null}
                      {sk.subjob ? <span className="ml-1.5" style={{ color: "var(--text-muted)" }}>({sk.subjob})</span> : null}
                    </span>
                    <span className="font-semibold" style={{ color: "var(--gold)" }}>Lv.{sk.lvl}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
