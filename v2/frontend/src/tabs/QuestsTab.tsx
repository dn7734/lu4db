import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Crosshair, Search, ChevronLeft, ChevronRight, ExternalLink } from "lucide-react";
import { v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena, safeHttpsUrl } from "../utils/format";

interface QuestsTabProps {
  onToast: (msg: string) => void;
}

export function QuestsTab({ onToast }: QuestsTabProps) {
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 150);
  const [bhOnly, setBhOnly] = useState(true);
  const [repeatableOnly, setRepeatableOnly] = useState(true);
  const [page, setPage] = useState(1);

  const { data } = useQuery({
    queryKey: ["quests", debouncedSearch, bhOnly, repeatableOnly, page],
    queryFn: () =>
      v2Api.getQuests({
        q: debouncedSearch,
        bh_only: bhOnly,
        repeatable_only: repeatableOnly,
        page,
        page_size: 50,
      }),
    placeholderData: (prev) => prev,
  });

  const quests = data?.items || [];
  const total = data?.total || 0;
  const maxPage = Math.max(1, Math.ceil(total / 50));

  return (
    <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
          <input
            type="text"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Пошук квесту або NPC..."
            className="w-full rounded-xl border py-2 pl-9 pr-3 text-sm outline-none"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
        </div>
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5" style={{ borderColor: "var(--border)" }}>
          <input
            type="checkbox"
            checked={bhOnly}
            onChange={(e) => {
              setBhOnly(e.target.checked);
              setPage(1);
            }}
          />
          <span>Лише Bounty Hunter</span>
        </label>
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5" style={{ borderColor: "var(--border)" }}>
          <input
            type="checkbox"
            checked={repeatableOnly}
            onChange={(e) => {
              setRepeatableOnly(e.target.checked);
              setPage(1);
            }}
          />
          <span>Лише повторювані</span>
        </label>
        <span style={{ color: "var(--text-muted)" }}>Усього: {fmtAdena(total)}</span>
      </div>

      <div className="space-y-2">
        {quests.map((q) => {
          const safeLink = safeHttpsUrl(q.url);
          return (
            <div
              key={q.id}
              className="rounded-xl border p-3 text-xs"
              style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded px-1.5 py-0.5 font-bold" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                    {q.lvl || `${q.minLvl}–${q.maxLvl}`}
                  </span>
                  <span className="text-sm font-bold">{q.name}</span>
                  {q.isRepeatable && (
                    <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-400">
                      Повторюваний
                    </span>
                  )}
                  {!q.bountyHunterAllowed && (
                    <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-rose-400">
                      Не для BH
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {q.startNpc && (
                    <button
                      type="button"
                      onClick={() => copyTargetCmd(q.startNpc, onToast)}
                      className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-semibold hover:opacity-80"
                      style={{ borderColor: "var(--border)", color: "var(--blue)" }}
                    >
                      <Crosshair className="h-3 w-3" /> /target {q.startNpc}
                    </button>
                  )}
                  {safeLink && (
                    <a
                      href={safeLink}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="rounded-lg border p-1.5 hover:opacity-80"
                      style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                      title="Відкрити джерело"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                </div>
              </div>
              <div className="mt-1.5" style={{ color: "var(--text-muted)" }}>
                Місто: <b style={{ color: "var(--text-main)" }}>{q.town || "—"}</b>
                {q.reward ? ` · Нагорода: ${q.reward}` : ""}
              </div>
            </div>
          );
        })}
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
