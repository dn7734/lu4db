import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Crosshair, Gem, Hammer, MapPin, Package, Pickaxe, Search, X } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena, fmtPct } from "../utils/format";

type BaseMode = "all" | "items" | "rare" | "craft" | "mobs";
const GRADES = ["all", "NG", "D", "C", "B", "A", "S"] as const;

interface BaseTabProps {
  onOpenItem: (itemId: number) => void;
  onOpenMobMap: (mobName: string) => void;
  onToast: (msg: string) => void;
}

export function BaseTab({ onOpenItem, onOpenMobMap, onToast }: BaseTabProps) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<BaseMode>("all");
  const [grade, setGrade] = useState<string>("all");
  const [minLvl, setMinLvl] = useState(1);
  const [maxLvl, setMaxLvl] = useState(85);
  const [onlyPriced, setOnlyPriced] = useState(false);

  const debouncedQ = useDebouncedValue(query.trim(), 180);

  const { data, isFetching } = useQuery({
    queryKey: ["unified-base", debouncedQ, mode, grade, minLvl, maxLvl, onlyPriced],
    queryFn: () =>
      v2Api.searchBase({
        q: debouncedQ,
        mode,
        grade,
        min_lvl: minLvl,
        max_lvl: maxLvl,
        only_priced: onlyPriced,
        limit_items: mode === "items" || mode === "rare" || mode === "craft" ? 100 : 45,
        limit_mobs: mode === "mobs" ? 80 : 30,
      }),
    placeholderData: (prev) => prev,
  });

  const items = data?.items || [];
  const mobs = data?.mobs || [];

  const modes: Array<{ id: BaseMode; label: string }> = [
    { id: "all", label: "🔎 Усе разом" },
    { id: "items", label: "📦 Предмети & Ресурси" },
    { id: "rare", label: "💎 Рідкі (Rare)" },
    { id: "craft", label: "🔨 Крафт" },
    { id: "mobs", label: "⛏️ Моби & Спойл" },
  ];

  const quickQueries = [
    { label: "Blue Wolf", q: "Blue Wolf", m: "all" as BaseMode },
    { label: "💎 Рідкі B-A", q: "", m: "rare" as BaseMode, gr: "B" },
    { label: "Stone of Purity", q: "Stone of Purity", m: "all" as BaseMode },
    { label: "Coarse Bone Powder", q: "Coarse Bone Powder", m: "all" as BaseMode },
    { label: "Adamantite", q: "Adamantite", m: "all" as BaseMode },
    { label: "Homunkulus", q: "Homunkulus", m: "all" as BaseMode },
  ];

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="relative w-full">
          <Search className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2" style={{ color: "var(--gold)" }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Пошук по всій базі: предмет, ресурс, крафт, рідкий (Rare), моб або спойл..."
            className="w-full rounded-xl border py-3 pl-12 pr-10 text-sm font-medium outline-none"
            style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-main)", borderColor: "var(--border)" }}
          />
          {query && (
            <button
              type="button"
              aria-label="Очистити пошук"
              onClick={() => setQuery("")}
              className="absolute right-3.5 top-1/2 -translate-y-1/2"
            >
              <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
            </button>
          )}
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
          {modes.map((m) => {
            const active = mode === m.id;
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => setMode(m.id)}
                className="rounded-xl border px-3 py-1.5 font-bold transition-opacity hover:opacity-90"
                style={{
                  backgroundColor: active ? (m.id === "rare" ? "rgba(168,85,247,0.28)" : "var(--gold)") : "var(--bg-subtle)",
                  color: active ? (m.id === "rare" ? "#f3e8ff" : "#0b0e14") : "var(--text-main)",
                  borderColor: active ? (m.id === "rare" ? "#c084fc" : "var(--gold)") : "var(--border)",
                }}
              >
                {m.label}
              </button>
            );
          })}
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            {mode !== "mobs" && (
              <>
                <span style={{ color: "var(--text-muted)" }}>Грейд:</span>
                {GRADES.map((gr) => (
                  <button
                    key={gr}
                    type="button"
                    onClick={() => setGrade(gr)}
                    className="rounded-lg border px-2 py-1 font-bold"
                    style={{
                      borderColor: grade === gr ? "var(--gold)" : "var(--border)",
                      backgroundColor: grade === gr ? "rgba(250,204,21,0.14)" : "transparent",
                    }}
                  >
                    {gr === "all" ? "Усі" : gr}
                  </button>
                ))}
                <label className="ml-1 inline-flex cursor-pointer items-center gap-1.5">
                  <input type="checkbox" checked={onlyPriced} onChange={(e) => setOnlyPriced(e.target.checked)} />
                  <span>Тільки з цінами</span>
                </label>
              </>
            )}
            {(mode === "all" || mode === "mobs") && (
              <div className="flex items-center gap-1.5">
                <span style={{ color: "var(--text-muted)" }}>Рівні мобів:</span>
                <input
                  type="number"
                  min={1}
                  max={85}
                  value={minLvl}
                  onChange={(e) => setMinLvl(Math.max(1, Math.min(85, Number(e.target.value) || 1)))}
                  className="w-16 rounded-lg border px-2 py-1"
                  style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
                />
                <span>–</span>
                <input
                  type="number"
                  min={1}
                  max={85}
                  value={maxLvl}
                  onChange={(e) => setMaxLvl(Math.max(1, Math.min(85, Number(e.target.value) || 85)))}
                  className="w-16 rounded-lg border px-2 py-1"
                  style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
                />
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2" style={{ color: "var(--text-muted)" }}>
            {isFetching && <span>Оновлення...</span>}
            {mode !== "mobs" && (
              <span>Предметів: <b style={{ color: "var(--text-main)" }}>{fmtAdena(data?.totalItems || 0)}</b></span>
            )}
            {(mode === "all" || mode === "mobs") && (
              <span>Мобів: <b style={{ color: "var(--text-main)" }}>{fmtAdena(data?.totalMobs || 0)}</b></span>
            )}
          </div>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11px]">
          <span style={{ color: "var(--text-muted)" }}>Швидко:</span>
          {quickQueries.map((qq) => (
            <button
              key={qq.label}
              type="button"
              onClick={() => {
                setQuery(qq.q);
                setMode(qq.m);
                setGrade(qq.gr || "all");
              }}
              className="rounded-md border px-2 py-0.5 font-semibold hover:opacity-85"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
            >
              {qq.label}
            </button>
          ))}
        </div>
      </div>

      {mode !== "mobs" && (
        <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-extrabold">
              <Package className="h-4 w-4" style={{ color: "var(--gold)" }} />
              Предмети, ресурси, крафт та Rare ({fmtAdena(data?.totalItems || 0)})
            </h2>
          </div>
          {items.length === 0 ? (
            <p className="py-6 text-center text-xs" style={{ color: "var(--text-muted)" }}>
              За вашим запитом предметів не знайдено.
            </p>
          ) : (
            <div className="grid gap-2.5 md:grid-cols-2">
              {items.map((it) => {
                const rare = it.rareInfo;
                const craft = it.craftSummary;
                const showRare = Boolean(rare?.hasRareOption && (mode === "rare" || rare.hasSetRare || rare.isExplicitRare || rare.rareApproxPrice > 0));
                return (
                  <button
                    key={it.itemId}
                    type="button"
                    onClick={() => onOpenItem(it.itemId)}
                    className="flex flex-col gap-2 rounded-xl border p-3 text-left transition-colors hover:bg-white/[0.04]"
                    style={{
                      borderColor: rare?.hasSetRare || rare?.isExplicitRare ? "#a855f766" : "var(--border)",
                      backgroundColor: "var(--bg-card)",
                    }}
                  >
                    <div className="flex items-start gap-2.5">
                      {it.icon ? (
                        <img src={it.icon} alt="" loading="lazy" className="h-9 w-9 shrink-0 rounded-md object-contain" />
                      ) : (
                        <div className="h-9 w-9 shrink-0 rounded-md" style={{ backgroundColor: "var(--bg-subtle)" }} />
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-bold text-sm">{it.name}</span>
                          <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-muted)" }}>
                            {it.grade} · {it.cat}
                          </span>
                          {it.hasSignal && (
                            <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "rgba(61,220,132,0.18)", color: "var(--green)" }}>
                              🔥 Навар
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
                          <span>Sell: <b style={{ color: "var(--blue)" }}>{it.minSell > 0 ? `${fmtAdena(it.minSell)} a` : "—"}</b></span>
                          <span>Buy: <b style={{ color: "var(--green)" }}>{it.maxBuy > 0 ? `${fmtAdena(it.maxBuy)} a` : "—"}</b></span>
                          {it.giranInfoPrice > 0 && (
                            <span style={{ color: "var(--text-muted)" }}>Бот: {fmtAdena(it.giranInfoPrice)} a</span>
                          )}
                          {it.spoilMobsCount > 0 && (
                            <span style={{ color: "var(--green)" }}>⛏️ Спойл: {it.spoilMobsCount} моб.</span>
                          )}
                        </div>
                      </div>
                    </div>

                    {showRare && rare && (
                      <div
                        className="rounded-lg border px-2.5 py-1.5 text-[11px]"
                        style={{ borderColor: "#c084fc66", backgroundColor: "rgba(168,85,247,0.12)" }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1 font-bold" style={{ color: "#e9d5ff" }}>
                            <Gem className="h-3 w-3" /> {rare.rareItemName}
                          </span>
                          {rare.rareApproxPrice > 0 && (
                            <span className="font-extrabold" style={{ color: "#f3e8ff" }}>
                              {fmtAdena(rare.rareApproxPrice)} a
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center justify-between gap-2 text-[10px]" style={{ color: "#d8b4fe" }}>
                          <span>{rare.rareBonus || rare.rarePriceSource}</span>
                          {rare.rareBonus && <span>{rare.rarePriceSource}</span>}
                        </div>
                      </div>
                    )}

                    {craft && (
                      <div
                        className="rounded-lg border px-2.5 py-1.5 text-[11px]"
                        style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1 font-semibold" style={{ color: "var(--gold)" }}>
                            <Hammer className="h-3 w-3" /> Крафт ({craft.craftChance} · {craft.pricedIngredients}/{craft.totalIngredients} з ціною)
                          </span>
                          {craft.craftCostAdena > 0 && (
                            <span className="font-bold">
                              ~{fmtAdena(craft.expectedCraftCostAdena)} a
                              {craft.craftChancePct < 100 && (
                                <span className="ml-1 font-normal" style={{ color: "var(--text-muted)" }}>
                                  (1 спроба: {fmtAdena(craft.craftCostAdena)} a)
                                </span>
                              )}
                            </span>
                          )}
                        </div>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {(mode === "all" || mode === "mobs") && (
        <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-extrabold">
              <Pickaxe className="h-4 w-4" style={{ color: "var(--green)" }} />
              Моби та спойл ({fmtAdena(data?.totalMobs || 0)})
            </h2>
          </div>
          {mobs.length === 0 ? (
            <p className="py-6 text-center text-xs" style={{ color: "var(--text-muted)" }}>
              За вашим запитом мобів не знайдено.
            </p>
          ) : (
            <div className="grid gap-2.5 md:grid-cols-2">
              {mobs.map((m) => (
                <div
                  key={`${m.id}-${m.name}`}
                  className="rounded-xl border p-3 text-xs"
                  style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm font-bold">{m.name}</span>
                        <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                          Lv.{m.level}
                        </span>
                        {m.matchedInSpoil && (
                          <span className="rounded px-1.5 py-0.5 text-[10px] font-bold" style={{ backgroundColor: "rgba(61,220,132,0.18)", color: "var(--green)" }}>
                            Спойл збіг
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                        {m.locations.map((lc) => lc.name).filter(Boolean).join(", ") || "Локація уточнюється"}
                        {m.expectedSpoilAdena > 0 && (
                          <span className="ml-2 font-semibold" style={{ color: "var(--green)" }}>
                            ~{fmtAdena(m.expectedSpoilAdena)} a/моб
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => copyTargetCmd(m.name, onToast)}
                        className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85"
                        style={{ borderColor: "var(--border)", color: "var(--blue)" }}
                      >
                        <Crosshair className="h-3 w-3" /> /target
                      </button>
                      {m.pointsCount > 0 && (
                        <button
                          type="button"
                          onClick={() => onOpenMobMap(m.name)}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-85"
                          style={{ borderColor: "var(--border)", color: "var(--gold)" }}
                        >
                          <MapPin className="h-3 w-3" /> Мапа
                        </button>
                      )}
                    </div>
                  </div>
                  {m.spoils.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {m.spoils.slice(0, 6).map((sp, idx) => (
                        <span
                          key={`sp-${idx}`}
                          className="rounded border px-1.5 py-0.5 text-[10px]"
                          style={{ borderColor: "rgba(61,220,132,0.35)", backgroundColor: "rgba(61,220,132,0.08)" }}
                        >
                          ⛏️ {sp.name} <b>{fmtPct(sp.chance)}</b>
                          {sp.refPrice ? ` (~${fmtAdena(sp.refPrice)}a)` : ""}
                        </span>
                      ))}
                    </div>
                  )}
                  {m.drops.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {m.drops.slice(0, 4).map((dr, idx) => (
                        <span
                          key={`dr-${idx}`}
                          className="rounded border px-1.5 py-0.5 text-[10px]"
                          style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                        >
                          📦 {dr.name} {fmtPct(dr.chance)}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
