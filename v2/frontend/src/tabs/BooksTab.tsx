import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, Map, Search, Users, X } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { fmtAdena } from "../utils/format";

interface BooksTabProps {
  onOpenMobOnMap: (mobName: string) => void;
  onSearchTavern: (query: string) => void;
}

export function BooksTab({ onOpenMobOnMap, onSearchTavern }: BooksTabProps) {
  const [search, setSearch] = useState("");
  const [classSlug, setClassSlug] = useState("all");

  const debouncedQ = useDebouncedValue(search.trim(), 160);

  const { data, isFetching } = useQuery({
    queryKey: ["books", debouncedQ, classSlug],
    queryFn: () => v2Api.getBooks({ q: debouncedQ, class_slug: classSlug }),
    placeholderData: (prev) => prev,
  });

  const classes = data?.classes || [];
  const books = data?.books || [];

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
              placeholder="Пошук книги скілу, моба, локації або класу (Archer's Will, Fighter's Will, Bounty Hunter)..."
              className="w-full rounded-xl border py-2 pl-9 pr-9 text-sm outline-none"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
            {search && (
              <button type="button" onClick={() => setSearch("")} className="absolute right-2.5 top-1/2 -translate-y-1/2">
                <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
              </button>
            )}
          </div>
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>
            Знайдено книг: <strong style={{ color: "var(--text-main)" }}>{data?.totalMatched || 0}</strong> {isFetching && "· Оновлення..."}
          </span>
        </div>

        <div className="flex flex-wrap gap-1.5 max-h-36 overflow-auto pt-1">
          <button
            type="button"
            onClick={() => setClassSlug("all")}
            className="rounded-lg border px-2.5 py-1 text-xs font-bold"
            style={{
              backgroundColor: classSlug === "all" ? "var(--gold)" : "var(--bg-subtle)",
              color: classSlug === "all" ? "#0b0e14" : "var(--text-main)",
              borderColor: "var(--border)",
            }}
          >
            Усі професії ({classes.length})
          </button>
          {classes.map((c) => {
            const active = classSlug === c.slug;
            return (
              <button
                key={c.slug}
                type="button"
                onClick={() => setClassSlug(c.slug)}
                className="rounded-lg border px-2.5 py-1 text-xs font-semibold"
                style={{
                  backgroundColor: active ? "var(--gold)" : "var(--bg-subtle)",
                  color: active ? "#0b0e14" : "var(--text-main)",
                  borderColor: "var(--border)",
                }}
              >
                {c.name}
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {books.length === 0 ? (
          <div className="col-span-full rounded-xl border py-12 text-center text-sm" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)", color: "var(--text-muted)" }}>
            Книг за цим запитом не знайдено.
          </div>
        ) : (
          books.map((bk) => (
            <div key={bk.name} className="rounded-xl border p-3.5 space-y-2.5" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  {bk.icon ? (
                    <img src={bk.icon} alt="" className="h-8 w-8 shrink-0 rounded object-contain" loading="lazy" />
                  ) : (
                    <BookOpen className="h-7 w-7 shrink-0" style={{ color: "var(--gold)" }} />
                  )}
                  <div className="min-w-0">
                    <div className="truncate text-sm font-extrabold">{bk.name}</div>
                    <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                      Скіл з Lv.{bk.minSkillLevel || "?"} · Класи: {bk.classes.map((c) => c.name).slice(0, 3).join(", ")}
                      {bk.classes.length > 3 ? ` +${bk.classes.length - 3}` : ""}
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 flex-col items-end gap-1">
                  {bk.market?.refPrice > 0 && (
                    <span className="rounded-md px-2 py-0.5 text-[11px] font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                      💰 {fmtAdena(bk.market.refPrice)} a
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => onSearchTavern(bk.name)}
                    className="inline-flex items-center gap-1 rounded-lg border px-2 py-0.5 text-[11px] font-bold"
                    style={{
                      borderColor: bk.tavernMatchesCount > 0 ? "var(--green)" : "var(--border)",
                      color: bk.tavernMatchesCount > 0 ? "var(--green)" : "var(--text-muted)",
                    }}
                  >
                    <Users className="h-3 w-3" /> Таверна ({bk.tavernMatchesCount})
                  </button>
                </div>
              </div>

              <div className="space-y-1.5">
                {bk.drops.slice(0, 6).map((d, idx) => (
                  <div
                    key={`${bk.name}-${d.mobId}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs"
                    style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
                  >
                    <div className="min-w-0">
                      <span className="font-bold">{d.mobName}</span>{" "}
                      <span className="text-[11px]" style={{ color: "var(--gold)" }}>Lv.{d.mobLevel}</span>
                      <div className="text-[11px] truncate" style={{ color: "var(--text-muted)" }}>
                        {d.locations.map((l) => l.name).join(", ") || "LU4"}
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <div className="text-right text-[11px]">
                        <div className="font-bold">{d.chance || "—"}</div>
                        {d.paChance && <div style={{ color: "var(--green)" }}>PA: {d.paChance}</div>}
                      </div>
                      <button
                        type="button"
                        onClick={() => onOpenMobOnMap(d.mobName)}
                        className="rounded-lg border px-2 py-1 text-[11px] font-semibold"
                        style={{ borderColor: "var(--border)" }}
                        title="Показати моба на мапі"
                      >
                        <Map className="h-3.5 w-3.5" />
                      </button>
                    </div>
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
