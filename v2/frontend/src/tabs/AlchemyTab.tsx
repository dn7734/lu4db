import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FlaskConical, Search, X } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { fmtAdena } from "../utils/format";

const GRADES = ["all", "D", "C", "B", "A", "S"] as const;

export function AlchemyTab() {
  const [search, setSearch] = useState("");
  const [grade, setGrade] = useState("all");
  const [group, setGroup] = useState("all");
  const [onlyRecipes, setOnlyRecipes] = useState(false);

  const debouncedQ = useDebouncedValue(search.trim(), 160);

  const { data, isFetching } = useQuery({
    queryKey: ["alchemy", debouncedQ, grade, group, onlyRecipes],
    queryFn: () => v2Api.getAlchemy({ q: debouncedQ, grade, group, only_recipes: onlyRecipes }),
    placeholderData: (prev) => prev,
  });

  const caches = data?.caches || [];
  const forks = data?.reagentForks || [];
  const groups = data?.groups || [];
  const availableGroups = data?.availableGroups || [];

  return (
    <div className="space-y-4">
      <div className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="text-xs font-bold uppercase tracking-wide" style={{ color: "var(--gold)" }}>
          🧰 Скрині реагентів (Reagent Caches) за рівнями зон
        </div>
        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          {caches.map((c) => (
            <div key={c.slug} className="rounded-xl border p-3 flex items-center gap-2.5" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
              {c.icon && <img src={c.icon} alt="" className="h-8 w-8 shrink-0 rounded object-contain" loading="lazy" />}
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold text-sm truncate">{c.shortName}</span>
                  <span className="rounded px-1.5 py-0.5 text-[10px] font-black" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                    {c.grade}
                  </span>
                </div>
                <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>{c.meta}</div>
                {c.market?.refPrice > 0 && (
                  <div className="text-[11px] font-bold" style={{ color: "var(--green)" }}>
                    Ринок: {fmtAdena(c.market.refPrice)} a
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>

        <details className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
          <summary className="cursor-pointer text-xs font-bold">
            ⚗️ Розкриття реагентів зі скринь (натисніть, щоб розгорнути й подивитися шанси)
          </summary>
          <div className="mt-3 space-y-3">
            {forks.map((fk) => (
              <div key={fk.cacheName} className="rounded-lg border p-2.5" style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}>
                <div className="mb-2 flex items-center gap-2 text-xs font-extrabold">
                  {fk.icon && <img src={fk.icon} alt="" className="h-5 w-5 rounded" loading="lazy" />}
                  <span>{fk.cacheName}</span>
                  <span className="rounded px-1.5 py-0.5 text-[10px]" style={{ backgroundColor: "var(--bg-panel)", color: "var(--gold)" }}>
                    {fk.grade}
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {fk.reagents.map((r) => (
                    <div key={`${fk.cacheName}-${r.name}`} className="flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
                      {r.icon && <img src={r.icon} alt="" className="h-5 w-5 rounded" loading="lazy" />}
                      <span className="font-semibold">{r.name}</span>
                      {r.chance && <span className="font-bold" style={{ color: "var(--green)" }}>{r.chance}</span>}
                      {r.market?.refPrice > 0 && (
                        <span className="text-[11px]" style={{ color: "var(--gold)" }}>· {fmtAdena(r.market.refPrice)} a</span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </details>
      </div>

      <div className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Пошук зілля, еліксиру, олії або рецепта (Magical Draught, Essence, Tonic)..."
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
            value={group}
            onChange={(e) => setGroup(e.target.value)}
            className="rounded-xl border px-3 py-2 text-xs font-semibold"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
          >
            <option value="all">Усі категорії алхімії</option>
            {availableGroups.map((g) => (
              <option key={g} value={g}>{g}</option>
            ))}
          </select>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold" style={{ borderColor: onlyRecipes ? "var(--gold)" : "var(--border)", backgroundColor: "var(--bg-subtle)" }}>
            <input type="checkbox" checked={onlyRecipes} onChange={(e) => setOnlyRecipes(e.target.checked)} className="accent-amber-400" />
            Тільки рецепти
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap gap-1">
            {GRADES.map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => setGrade(g)}
                className="rounded-lg border px-2.5 py-1 font-bold"
                style={{
                  backgroundColor: grade === g ? "var(--gold)" : "var(--bg-subtle)",
                  color: grade === g ? "#0b0e14" : "var(--text-main)",
                  borderColor: "var(--border)",
                }}
              >
                {g === "all" ? "Усі грейди" : `Грейд ${g}`}
              </button>
            ))}
          </div>
          <span style={{ color: "var(--text-muted)" }}>
            Позицій знайдено: <strong style={{ color: "var(--text-main)" }}>{data?.matchedItemsCount || 0}</strong> {isFetching && "· Оновлення..."}
          </span>
        </div>
      </div>

      <div className="space-y-4">
        {groups.map((grp) => (
          <div key={grp.name} className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-extrabold" style={{ color: "var(--gold)" }}>
                <FlaskConical className="mr-1.5 inline h-4 w-4" />
                {grp.name}
              </h3>
              <span className="text-xs" style={{ color: "var(--text-muted)" }}>{grp.itemsCount} поз.</span>
            </div>

            <div className="grid gap-3 md:grid-cols-2">
              {grp.families.map((fam) => (
                <div key={`${grp.name}-${fam.name}`} className="rounded-xl border p-3 space-y-2" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                  <div>
                    <div className="text-xs font-extrabold">{fam.name}</div>
                    {fam.description && (
                      <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>{fam.description}</div>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {fam.items.map((it) => (
                      <div
                        key={`${it.id}-${it.name}`}
                        className="flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs"
                        style={{
                          backgroundColor: "var(--bg-subtle)",
                          borderColor: it.isRecipe ? "var(--gold)" : "var(--border)",
                        }}
                      >
                        {it.icon && <img src={it.icon} alt="" className="h-5 w-5 rounded" loading="lazy" />}
                        <span className="font-semibold">{it.name}</span>
                        {it.grade && (
                          <span className="rounded px-1 text-[10px] font-black" style={{ backgroundColor: "var(--bg-panel)", color: "var(--gold)" }}>
                            {it.grade}
                          </span>
                        )}
                        {it.market?.refPrice > 0 && (
                          <span className="text-[11px] font-bold" style={{ color: "var(--green)" }}>
                            {fmtAdena(it.market.refPrice)} a
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
