import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Crosshair, Map, Search, X } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena } from "../utils/format";

interface SpoilTabProps {
  onOpenMobOnMap: (mobName: string) => void;
  onToast: (msg: string) => void;
}

const LVL_PRESETS: Array<{ label: string; min: number; max: number }> = [
  { label: "20–39", min: 20, max: 39 },
  { label: "40–46", min: 40, max: 46 },
  { label: "40–52", min: 40, max: 52 },
  { label: "52–60", min: 52, max: 60 },
  { label: "60–75", min: 60, max: 75 },
  { label: "Усі 1–85", min: 1, max: 85 },
];

export function SpoilTab({ onOpenMobOnMap, onToast }: SpoilTabProps) {
  const [search, setSearch] = useState("");
  const [locationSlug, setLocationSlug] = useState("all");
  const [minLvl, setMinLvl] = useState(40);
  const [maxLvl, setMaxLvl] = useState(52);
  const [mode, setMode] = useState<"spoil" | "drop" | "all">("spoil");
  const [sortBy, setSortBy] = useState<"profit" | "chance" | "level" | "level_desc">("profit");

  const debouncedQ = useDebouncedValue(search.trim(), 180);

  const { data, isFetching } = useQuery({
    queryKey: ["spoil", debouncedQ, locationSlug, minLvl, maxLvl, mode, sortBy],
    queryFn: () =>
      v2Api.getSpoil({
        q: debouncedQ,
        location: locationSlug,
        min_lvl: minLvl,
        max_lvl: maxLvl,
        mode,
        sort: sortBy,
        limit: 150,
      }),
    placeholderData: (prev) => prev,
  });

  const mobs = data?.mobs || [];
  const locations = data?.locations || [];

  return (
    <div className="space-y-4">
      <div className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Пошук ресурсу, рецепту, шматка або моба (CBP, Varnish, Oriharukon, Metal Hardener)..."
              className="w-full rounded-xl border py-2 pl-9 pr-9 text-sm outline-none"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
            {search && (
              <button type="button" onClick={() => setSearch("")} className="absolute right-2.5 top-1/2 -translate-y-1/2">
                <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
              </button>
            )}
          </div>

          <div className="flex items-center gap-1.5 text-xs">
            <span className="font-semibold" style={{ color: "var(--text-muted)" }}>Рівень:</span>
            <input
              type="number"
              min={1}
              max={85}
              value={minLvl}
              onChange={(e) => setMinLvl(Math.max(1, Math.min(85, Number(e.target.value) || 1)))}
              className="w-16 rounded-xl border px-2 py-2 text-center font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
            <span>—</span>
            <input
              type="number"
              min={1}
              max={85}
              value={maxLvl}
              onChange={(e) => setMaxLvl(Math.max(1, Math.min(85, Number(e.target.value) || 85)))}
              className="w-16 rounded-xl border px-2 py-2 text-center font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
          </div>

          <select
            value={locationSlug}
            onChange={(e) => setLocationSlug(e.target.value)}
            className="max-w-[230px] rounded-xl border px-3 py-2 text-xs font-semibold"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
          >
            <option value="all">Усі локації ({locations.length})</option>
            {locations.map((l) => (
              <option key={l.slug} value={l.slug}>
                {l.isDungeon ? "🗺️ " : ""}
                {l.name}
              </option>
            ))}
          </select>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {LVL_PRESETS.map((p) => {
              const active = minLvl === p.min && maxLvl === p.max;
              return (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => {
                    setMinLvl(p.min);
                    setMaxLvl(p.max);
                  }}
                  className="rounded-lg border px-2.5 py-1 font-bold"
                  style={{
                    backgroundColor: active ? "var(--gold)" : "var(--bg-subtle)",
                    color: active ? "#0b0e14" : "var(--text-main)",
                    borderColor: "var(--border)",
                  }}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-xl border p-0.5" style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}>
              {([
                ["spoil", "⛏️ Спойл"],
                ["drop", "📦 Дроп"],
                ["all", "Дроп + Спойл"],
              ] as const).map(([mVal, mLbl]) => (
                <button
                  key={mVal}
                  type="button"
                  onClick={() => setMode(mVal)}
                  className="rounded-lg px-2.5 py-1 font-semibold"
                  style={{
                    backgroundColor: mode === mVal ? "var(--gold)" : "transparent",
                    color: mode === mVal ? "#0b0e14" : "var(--text-main)",
                  }}
                >
                  {mLbl}
                </button>
              ))}
            </div>

            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as typeof sortBy)}
              className="rounded-xl border px-3 py-1.5 font-semibold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              <option value="profit">Сортування: За вигодою (адена/моб)</option>
              <option value="chance">Сортування: За шансом %</option>
              <option value="level">Сортування: За рівнем ↑</option>
              <option value="level_desc">Сортування: За рівнем ↓</option>
            </select>
          </div>
        </div>

        <div className="text-xs" style={{ color: "var(--text-muted)" }}>
          Знайдено спотів/мобів: <strong style={{ color: "var(--text-main)" }}>{data?.totalMatched || 0}</strong> ·
          Вигода рахується за живими цінами нашого ринку (Buy / Sell / @GiranInfo_bot). {isFetching && "Оновлення..."}
        </div>
      </div>

      <div className="space-y-2.5">
        {mobs.length === 0 ? (
          <div className="rounded-xl border py-12 text-center text-sm" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-muted)" }}>
            Немає мобів у вибраному діапазоні рівнів. Спробуйте розширити діапазон або змінити пошук.
          </div>
        ) : (
          mobs.map((m) => (
            <div key={m.id} className="rounded-xl border p-3.5" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-md px-2 py-0.5 text-xs font-black" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                      Lv.{m.level}
                    </span>
                    <span className="text-base font-extrabold">{m.name}</span>
                    {m.locations.map((l) => (
                      <span
                        key={l.slug}
                        className="rounded-md border px-2 py-0.5 text-[11px]"
                        style={{ borderColor: "var(--border)", color: l.isDungeon ? "var(--gold)" : "var(--text-muted)" }}
                      >
                        {l.isDungeon ? "🗺️ " : ""}
                        {l.name}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <div className="rounded-xl border px-3 py-1 text-right" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                    <div className="text-[10px]" style={{ color: "var(--text-muted)" }}>Середня вигода / моб</div>
                    <div className="text-sm font-black" style={{ color: m.expectedProfitAdena > 0 ? "var(--green)" : "var(--text-muted)" }}>
                      {m.expectedProfitAdena > 0 ? `~${fmtAdena(m.expectedProfitAdena)} a` : "Немає цін"}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => onOpenMobOnMap(m.name)}
                    className="inline-flex items-center gap-1 rounded-xl border px-3 py-2 text-xs font-bold"
                    style={{ borderColor: "var(--gold)", color: "var(--gold)" }}
                  >
                    <Map className="h-3.5 w-3.5" /> На карті
                  </button>
                  <button
                    type="button"
                    onClick={() => copyTargetCmd(m.name, onToast)}
                    className="inline-flex items-center gap-1 rounded-xl border px-3 py-2 text-xs font-bold"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <Crosshair className="h-3.5 w-3.5" /> /target
                  </button>
                </div>
              </div>

              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {m.spoils.map((s, idx) => (
                  <div
                    key={`sp-${m.id}-${idx}`}
                    className="rounded-lg border px-2.5 py-1 text-xs"
                    style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
                  >
                    <span className="font-semibold">⛏️ {s.name}</span>{" "}
                    <span className="font-bold" style={{ color: "var(--green)" }}>{s.chance}%</span>
                    {(s.refPrice || 0) > 0 && (
                      <span className="ml-1.5 text-[11px]" style={{ color: "var(--gold)" }}>
                        · {fmtAdena(s.refPrice)} a
                      </span>
                    )}
                  </div>
                ))}
                {mode !== "spoil" &&
                  m.drops.slice(0, 6).map((d, idx) => (
                    <div
                      key={`dr-${m.id}-${idx}`}
                      className="rounded-lg border px-2.5 py-1 text-xs"
                      style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
                    >
                      <span className="font-semibold">📦 {d.name}</span>{" "}
                      <span className="font-bold">{d.chance}%</span>
                      {(d.refPrice || 0) > 0 && (
                        <span className="ml-1.5 text-[11px]" style={{ color: "var(--gold)" }}>
                          · {fmtAdena(d.refPrice)} a
                        </span>
                      )}
                    </div>
                  ))}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
