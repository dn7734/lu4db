import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookMarked, Search, X } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";

export function GuidesTab() {
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("all");

  const debouncedQ = useDebouncedValue(search.trim(), 150);

  const { data } = useQuery({
    queryKey: ["guides", debouncedQ, category],
    queryFn: () => v2Api.getGuides({ q: debouncedQ, category }),
    placeholderData: (prev) => prev,
  });

  const categories = data?.categories || [];
  const guides = data?.guides || [];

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
              placeholder="Пошук по гайдах LU4 (Спойл, Алхімія, Рейд-Боси, Книги, Підземелля, OCR)..."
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
            Матеріалів LU4: <strong style={{ color: "var(--text-main)" }}>{data?.totalMatched || 0}</strong>
          </span>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => setCategory("all")}
            className="rounded-lg border px-2.5 py-1 text-xs font-bold"
            style={{
              backgroundColor: category === "all" ? "var(--gold)" : "var(--bg-subtle)",
              color: category === "all" ? "#0b0e14" : "var(--text-main)",
              borderColor: "var(--border)",
            }}
          >
            Усі розділи
          </button>
          {categories.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategory(cat)}
              className="rounded-lg border px-2.5 py-1 text-xs font-semibold"
              style={{
                backgroundColor: category === cat ? "var(--gold)" : "var(--bg-subtle)",
                color: category === cat ? "#0b0e14" : "var(--text-main)",
                borderColor: "var(--border)",
              }}
            >
              {cat}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        {guides.map((g) => (
          <article key={g.id} className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2 text-[11px] font-bold" style={{ color: "var(--gold)" }}>
                  <BookMarked className="h-3.5 w-3.5" />
                  <span>{g.category}</span>
                  <span>·</span>
                  <span>Рівні: {g.levelRange}</span>
                </div>
                <h3 className="mt-1 text-base font-extrabold">{g.title}</h3>
              </div>
              <span className="rounded-md border px-2 py-0.5 text-[10px]" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                {g.updatedAt}
              </span>
            </div>

            <p className="text-xs leading-relaxed" style={{ color: "var(--text-muted)" }}>{g.summary}</p>

            <div className="space-y-2.5">
              {g.sections.map((sec) => (
                <div key={sec.heading} className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                  <div className="mb-1.5 text-xs font-extrabold">{sec.heading}</div>
                  <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed" style={{ color: "var(--text-main)" }}>
                    {sec.bullets.map((b, idx) => (
                      <li key={idx}>{b}</li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>

            <div className="flex flex-wrap gap-1.5 pt-1">
              {g.tags.map((t) => (
                <span key={t} className="rounded-md px-2 py-0.5 text-[10px] font-semibold" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--text-muted)" }}>
                  #{t}
                </span>
              ))}
            </div>
          </article>
        ))}
      </div>
    </div>
  );
}
