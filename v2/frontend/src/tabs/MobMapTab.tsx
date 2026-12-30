import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Crosshair, MapPin, Search, X } from "lucide-react";
import { MobMapEntry, v2Api } from "../api/client";
import { Lu4CanvasMap } from "../components/Lu4CanvasMap";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena } from "../utils/format";

interface MobMapTabProps {
  initialQuery?: string;
  onToast: (msg: string) => void;
}

export function MobMapTab({ initialQuery = "", onToast }: MobMapTabProps) {
  const [search, setSearch] = useState(initialQuery);
  const [locationSlug, setLocationSlug] = useState("all");
  const [minLvl, setMinLvl] = useState(1);
  const [maxLvl, setMaxLvl] = useState(85);
  const [dungeonOnly, setDungeonOnly] = useState(false);
  const [selectedMobId, setSelectedMobId] = useState<number | null>(null);
  const [focusSeq, setFocusSeq] = useState(0);

  useEffect(() => {
    if (initialQuery) {
      setSearch(initialQuery);
      setSelectedMobId(null);
    }
  }, [initialQuery]);

  const debouncedQ = useDebouncedValue(search.trim(), 180);

  const { data, isFetching } = useQuery({
    queryKey: ["mobmap", debouncedQ, locationSlug, minLvl, maxLvl, dungeonOnly],
    queryFn: () =>
      v2Api.getMobMap({
        q: debouncedQ,
        location: locationSlug,
        min_lvl: minLvl,
        max_lvl: maxLvl,
        dungeon_only: dungeonOnly,
        limit: 250,
      }),
    placeholderData: (prev) => prev,
  });

  const mobs = data?.mobs || [];
  const dungeons = data?.dungeons || {};
  const locations = data?.locations || [];

  const selectedMob: MobMapEntry | null = useMemo(() => {
    if (!mobs.length) return null;
    if (selectedMobId !== null) {
      const hit = mobs.find((m) => m.id === selectedMobId);
      if (hit) return hit;
    }
    return mobs[0];
  }, [mobs, selectedMobId]);

  // Determine which dungeon floorplan overlays should be rendered
  const activeDungeonSlugs = useMemo(() => {
    const out = new Set<string>();
    if (locationSlug !== "all" && dungeons[locationSlug]) {
      out.add(locationSlug);
    }
    if (selectedMob) {
      for (const s of selectedMob.dungeonSlugs || []) {
        if (dungeons[s]) out.add(s);
      }
    }
    return Array.from(out);
  }, [dungeons, locationSlug, selectedMob]);

  const focusTarget = useMemo(() => {
    if (selectedMob && (selectedMob.points.length > 0 || selectedMob.probablePoints.length > 0)) {
      const pts = selectedMob.points.length > 0 ? selectedMob.points : selectedMob.probablePoints;
      const avgX = pts.reduce((acc, p) => acc + p[0], 0) / pts.length;
      const avgY = pts.reduce((acc, p) => acc + p[1], 0) / pts.length;
      const isDungeon = (selectedMob.dungeonSlugs || []).length > 0;
      return { x: avgX, y: avgY, zoom: isDungeon ? 1.55 : 0.9, seq: focusSeq };
    }
    if (locationSlug !== "all" && dungeons[locationSlug]) {
      const d = dungeons[locationSlug];
      return { x: d.x + d.w / 2, y: d.y + d.h / 2, zoom: 1.65, seq: focusSeq };
    }
    return null;
  }, [dungeons, focusSeq, locationSlug, selectedMob]);

  const dungeonLocations = useMemo(() => locations.filter((l) => l.isDungeon), [locations]);

  return (
    <div className="space-y-4">
      <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Пошук моба, ресурсу, книги або локації (напр. Zaken's Pikeman, Cruma, Steel)..."
              className="w-full rounded-xl border py-2 pl-9 pr-9 text-sm outline-none"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
            {search && (
              <button type="button" onClick={() => setSearch("")} className="absolute right-2.5 top-1/2 -translate-y-1/2">
                <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
              </button>
            )}
          </div>

          <select
            value={locationSlug}
            onChange={(e) => {
              setLocationSlug(e.target.value);
              setFocusSeq((n) => n + 1);
            }}
            className="max-w-[260px] rounded-xl border px-3 py-2 text-xs font-semibold"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
          >
            <option value="all">Усі локації ({locations.length})</option>
            {dungeonLocations.length > 0 && (
              <optgroup label="Підземелля та поверхи (з планами)">
                {dungeonLocations.map((l) => (
                  <option key={l.slug} value={l.slug}>
                    🗺️ {l.name} ({l.mobCount || 0})
                  </option>
                ))}
              </optgroup>
            )}
            <optgroup label="Наземні території">
              {locations
                .filter((l) => !l.isDungeon)
                .map((l) => (
                  <option key={l.slug} value={l.slug}>
                    {l.name} ({l.mobCount || 0})
                  </option>
                ))}
            </optgroup>
          </select>

          <div className="flex items-center gap-1.5 text-xs">
            <span style={{ color: "var(--text-muted)" }}>Рів.:</span>
            <input
              type="number"
              min={1}
              max={85}
              value={minLvl}
              onChange={(e) => setMinLvl(Math.max(1, Math.min(85, Number(e.target.value) || 1)))}
              className="w-14 rounded-lg border px-2 py-1.5 text-center text-xs font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
            <span>–</span>
            <input
              type="number"
              min={1}
              max={85}
              value={maxLvl}
              onChange={(e) => setMaxLvl(Math.max(1, Math.min(85, Number(e.target.value) || 85)))}
              className="w-14 rounded-lg border px-2 py-1.5 text-center text-xs font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
          </div>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold" style={{ borderColor: dungeonOnly ? "var(--gold)" : "var(--border)", backgroundColor: "var(--bg-subtle)" }}>
            <input
              type="checkbox"
              checked={dungeonOnly}
              onChange={(e) => setDungeonOnly(e.target.checked)}
              className="accent-amber-400"
            />
            Тільки підземелля
          </label>
        </div>

        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs" style={{ color: "var(--text-muted)" }}>
          <span>
            Знайдено мобів: <strong style={{ color: "var(--text-main)" }}>{data?.totalMatched || 0}</strong>{" "}
            {isFetching && "· Оновлення..."}
          </span>
          <div className="flex flex-wrap gap-1.5">
            {["devil-s-isle", "cruma-tower-1st-floor", "cruma-tower-2nd-floor", "tower-of-insolence-floor-1"].map(
              (slug) =>
                dungeons[slug] && (
                  <button
                    key={slug}
                    type="button"
                    onClick={() => {
                      setLocationSlug(slug);
                      setFocusSeq((n) => n + 1);
                    }}
                    className="rounded-lg border px-2 py-0.5 text-[11px] font-semibold"
                    style={{
                      backgroundColor: locationSlug === slug ? "var(--gold)" : "var(--bg-subtle)",
                      color: locationSlug === slug ? "#0b0e14" : "var(--text-main)",
                      borderColor: "var(--border)",
                    }}
                  >
                    {dungeons[slug].name}
                  </button>
                ),
            )}
          </div>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="space-y-2 lg:col-span-5">
          <div
            className="h-[560px] overflow-auto rounded-xl border p-2 space-y-1.5"
            style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
          >
            {mobs.length === 0 ? (
              <div className="py-16 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                Мобів за цим фільтром не знайдено.
              </div>
            ) : (
              mobs.map((mob) => {
                const active = selectedMob?.id === mob.id;
                return (
                  <div
                    key={mob.id}
                    onClick={() => {
                      setSelectedMobId(mob.id);
                      setFocusSeq((n) => n + 1);
                    }}
                    className="cursor-pointer rounded-xl border p-2.5 transition-colors"
                    style={{
                      backgroundColor: active ? "var(--bg-hover)" : "var(--bg-card)",
                      borderColor: active ? "var(--gold)" : "var(--border)",
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-bold text-sm">
                        <span className="mr-1.5 rounded px-1.5 py-0.5 text-[11px] font-black" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                          Lv.{mob.level}
                        </span>
                        {mob.name}
                      </div>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          copyTargetCmd(mob.name, onToast);
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-semibold"
                        style={{ borderColor: "var(--border)" }}
                      >
                        <Crosshair className="h-3 w-3" /> /target
                      </button>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                      <MapPin className="h-3 w-3 shrink-0" />
                      <span>{mob.locations.map((l) => l.name).join(", ") || "Світ LU4"}</span>
                      <span className="ml-auto">
                        🔴 {mob.points.length} тчк · ⛏️ {mob.spoils.length} · 📦 {mob.drops.length}
                      </span>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="space-y-4 lg:col-span-7">
          <Lu4CanvasMap
            mapImageUrl={data?.mapImageUrl || "/maps/map-lu4.webp"}
            mapWidth={data?.mapWidth || 3072}
            mapHeight={data?.mapHeight || 4096}
            dungeons={dungeons}
            activeDungeonSlugs={activeDungeonSlugs}
            points={selectedMob?.points || []}
            probablePoints={selectedMob?.probablePoints || []}
            focusTarget={focusTarget}
            heightClass="h-[420px]"
          />

          {selectedMob && (
            <div className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-base font-extrabold">
                    {selectedMob.name} <span style={{ color: "var(--gold)" }}>· Рівень {selectedMob.level}</span>
                  </h3>
                  <div className="text-xs" style={{ color: "var(--text-muted)" }}>
                    {selectedMob.locations.map((l) => l.name).join(" · ")}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => copyTargetCmd(selectedMob.name, onToast)}
                  className="inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-bold"
                  style={{ borderColor: "var(--gold)", color: "var(--gold)" }}
                >
                  <Crosshair className="h-3.5 w-3.5" /> Копіювати /target
                </button>
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                  <div className="mb-2 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--gold)" }}>
                    ⛏️ Спойл ({selectedMob.spoils.length})
                  </div>
                  {selectedMob.spoils.length === 0 ? (
                    <div className="text-xs" style={{ color: "var(--text-muted)" }}>Спойл відсутній</div>
                  ) : (
                    <div className="max-h-52 space-y-1.5 overflow-auto text-xs">
                      {selectedMob.spoils.map((s, idx) => (
                        <div key={`${s.name}-${idx}`} className="flex items-center justify-between gap-2 border-b pb-1 last:border-b-0" style={{ borderColor: "var(--border)" }}>
                          <span className="truncate font-semibold">{s.name}</span>
                          <div className="shrink-0 text-right">
                            <span className="font-bold" style={{ color: "var(--green)" }}>{s.chance}%</span>
                            {(s.refPrice || 0) > 0 && (
                              <span className="ml-2 text-[11px]" style={{ color: "var(--gold)" }}>
                                {fmtAdena(s.refPrice)} a
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                  <div className="mb-2 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--blue)" }}>
                    📦 Дроп ({selectedMob.drops.length})
                  </div>
                  {selectedMob.drops.length === 0 ? (
                    <div className="text-xs" style={{ color: "var(--text-muted)" }}>Дроп відсутній</div>
                  ) : (
                    <div className="max-h-52 space-y-1.5 overflow-auto text-xs">
                      {selectedMob.drops.map((d, idx) => (
                        <div key={`${d.name}-${idx}`} className="flex items-center justify-between gap-2 border-b pb-1 last:border-b-0" style={{ borderColor: "var(--border)" }}>
                          <span className="truncate font-semibold">
                            {d.name} {d.max > 1 ? `(${d.min}–${d.max})` : ""}
                          </span>
                          <div className="shrink-0 text-right">
                            <span className="font-bold">{d.chance}%</span>
                            {(d.refPrice || 0) > 0 && (
                              <span className="ml-2 text-[11px]" style={{ color: "var(--gold)" }}>
                                {fmtAdena(d.refPrice)} a
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
