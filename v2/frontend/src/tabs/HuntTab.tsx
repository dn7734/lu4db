import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { MapPin, Search, ChevronLeft, ChevronRight } from "lucide-react";
import { MobItem, v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { fmtAdena, fmtPct } from "../utils/format";

interface HuntTabProps {
  onOpenMobMap: (mob: MobItem) => void;
}

export function HuntTab({ onOpenMobMap }: HuntTabProps) {
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 150);
  const [minLvl, setMinLvl] = useState(40);
  const [maxLvl, setMaxLvl] = useState(52);
  const [page, setPage] = useState(1);

  const { data } = useQuery({
    queryKey: ["mobs", debouncedSearch, minLvl, maxLvl, page],
    queryFn: () => v2Api.getMobs({ q: debouncedSearch, min_lvl: minLvl, max_lvl: maxLvl, page, page_size: 100 }),
    placeholderData: (prev) => prev,
  });

  const parentRef = useRef<HTMLDivElement>(null);
  const mobs = data?.items || [];
  const total = data?.total || 0;
  const maxPage = Math.max(1, Math.ceil(total / 100));

  const rowVirtualizer = useVirtualizer({
    count: mobs.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 62,
    overscan: 8,
  });

  return (
    <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1.5 text-xs">
          <span>Рівні:</span>
          <input
            type="number"
            min={1}
            max={85}
            value={minLvl}
            onChange={(e) => {
              setMinLvl(Math.max(1, Number(e.target.value) || 1));
              setPage(1);
            }}
            className="w-16 rounded-lg border px-2 py-1.5 text-center"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
          <span>—</span>
          <input
            type="number"
            min={1}
            max={85}
            value={maxLvl}
            onChange={(e) => {
              setMaxLvl(Math.max(minLvl, Number(e.target.value) || 85));
              setPage(1);
            }}
            className="w-16 rounded-lg border px-2 py-1.5 text-center"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
        </div>

        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
          <input
            type="text"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Пошук моба або локації..."
            className="w-full rounded-xl border py-2 pl-9 pr-3 text-sm outline-none"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
        </div>

        <span className="text-xs" style={{ color: "var(--text-muted)" }}>Мобів: {fmtAdena(total)}</span>
      </div>

      <div ref={parentRef} className="h-[520px] overflow-auto rounded-xl border" style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}>
        <div style={{ height: `${rowVirtualizer.getTotalSize()}px`, position: "relative", width: "100%" }}>
          {rowVirtualizer.getVirtualItems().map((vRow) => {
            const m = mobs[vRow.index];
            return (
              <div
                key={m.id}
                onClick={() => onOpenMobMap(m)}
                className="flex cursor-pointer items-center justify-between gap-3 border-b px-3 hover:opacity-95"
                style={{
                  position: "absolute",
                  top: 0,
                  left: 0,
                  width: "100%",
                  height: `${vRow.size}px`,
                  transform: `translateY(${vRow.start}px)`,
                  borderColor: "var(--border)",
                  backgroundColor: vRow.index % 2 === 0 ? "var(--bg-panel)" : "var(--bg-card)",
                }}
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  {m.icon && <img src={m.icon} alt="" className="h-8 w-8 shrink-0 rounded object-cover" loading="lazy" />}
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold">
                      <span className="mr-1.5" style={{ color: "var(--gold)" }}>Lv.{m.lvl}</span>
                      {m.mob}
                    </div>
                    <div className="truncate text-[11px]" style={{ color: "var(--text-muted)" }}>
                      {m.loc || m.region || "—"} · HP {fmtAdena(m.hp)} · EXP {fmtAdena(m.exp)} · Респ {m.respawnSec}с
                    </div>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-3 text-xs">
                  <div className="hidden max-w-[280px] truncate md:block" style={{ color: "var(--green)" }}>
                    {m.spoil.slice(0, 2).map((s) => `${s.item} (${fmtPct(s.chance)})`).join(" · ") || "Без спойлу"}
                  </div>
                  <span className="inline-flex items-center gap-1 rounded-lg border px-2 py-1" style={{ borderColor: "var(--border)", color: "var(--gold)" }}>
                    <MapPin className="h-3.5 w-3.5" /> Мапа
                  </span>
                </div>
              </div>
            );
          })}
        </div>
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
  );
}
