import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Clock, Compass, Crosshair, RotateCcw, Search, Skull, X } from "lucide-react";
import { RaidBossEntry, resolveAssetUrl, v2Api } from "../api/client";
import { Lu4CanvasMap, MapRaidMarker } from "../components/Lu4CanvasMap";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena } from "../utils/format";

interface RaidBossesTabProps {
  onToast: (msg: string) => void;
}

function formatCountdown(targetIso: string | null, nowMs: number): string {
  if (!targetIso) return "—";
  const ts = Date.parse(targetIso);
  if (Number.isNaN(ts)) return "—";
  const diffSec = Math.max(0, Math.floor((ts - nowMs) / 1000));
  const h = Math.floor(diffSec / 3600);
  const m = Math.floor((diffSec % 3600) / 60);
  const s = diffSec % 60;
  return `${h}г ${String(m).padStart(2, "0")}хв ${String(s).padStart(2, "0")}с`;
}

function formatLocalTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("uk-UA", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function RaidBossesTab({ onToast }: RaidBossesTabProps) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "alive" | "window" | "killed" | "unknown">("all");
  const [minLvl, setMinLvl] = useState(1);
  const [maxLvl, setMaxLvl] = useState(90);
  const [epicOnly, setEpicOnly] = useState(false);
  const [selectedBossId, setSelectedBossId] = useState<number | null>(null);
  const [focusSeq, setFocusSeq] = useState(0);
  const [noteInput, setNoteInput] = useState("");
  const [killedAtInput, setKilledAtInput] = useState("");
  const [nowMs, setNowMs] = useState(() => Date.now());
  const detailPanelRef = useRef<HTMLDivElement | null>(null);

  const selectBoss = (bossId: number) => {
    setSelectedBossId(bossId);
    setFocusSeq((n) => n + 1);
    if (typeof window !== "undefined" && window.innerWidth < 1024) {
      window.setTimeout(() => {
        detailPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    }
  };

  useEffect(() => {
    const t = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);

  const debouncedQ = useDebouncedValue(search.trim(), 160);

  const { data } = useQuery({
    queryKey: ["raidbosses", debouncedQ, statusFilter, minLvl, maxLvl, epicOnly],
    queryFn: () =>
      v2Api.getRaidBosses({
        q: debouncedQ,
        status: statusFilter,
        min_lvl: minLvl,
        max_lvl: maxLvl,
        epic_only: epicOnly,
      }),
    placeholderData: (prev) => prev,
  });

  const mut = useMutation({
    mutationFn: (args: { bossId: number; status: "alive" | "killed" | "unknown"; killed_at?: string; note?: string }) =>
      v2Api.updateRaidBossStatus(args.bossId, {
        status: args.status,
        killed_at: args.killed_at,
        note: args.note,
      }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["raidbosses"] });
      onToast(`🐉 Статус ${res.bossName} оновлено!`);
    },
    onError: (err) => {
      onToast(`Помилка оновлення: ${(err as Error).message}`);
    },
  });

  const bosses = data?.bosses || [];
  const dungeons = data?.dungeons || {};
  const stats = data?.stats || { total: 0, alive: 0, killed: 0, window: 0, unknown: 0 };

  const selectedBoss: RaidBossEntry | null = useMemo(() => {
    if (!bosses.length) return null;
    if (selectedBossId !== null) {
      const hit = bosses.find((b) => b.id === selectedBossId);
      if (hit) return hit;
    }
    return bosses[0];
  }, [bosses, selectedBossId]);

  const raidMarkers: MapRaidMarker[] = useMemo(
    () =>
      bosses
        .filter((b) => typeof b.x === "number" && typeof b.y === "number")
        .map((b) => ({
          id: b.id,
          name: b.name,
          level: b.level,
          x: b.x as number,
          y: b.y as number,
          epic: b.epic,
          status: b.tracker.status,
        })),
    [bosses],
  );

  const activeDungeonSlugs = useMemo(() => {
    if (!selectedBoss) return [];
    return (selectedBoss.locations || []).map((l) => l.slug).filter((s) => Boolean(dungeons[s]));
  }, [dungeons, selectedBoss]);

  const focusTarget = useMemo(() => {
    if (!selectedBoss || selectedBoss.x == null || selectedBoss.y == null) return null;
    return { x: selectedBoss.x, y: selectedBoss.y, zoom: 1.05, seq: focusSeq };
  }, [focusSeq, selectedBoss]);

  const statusBadge = (st: string) => {
    if (st === "alive") return { text: "🟢 Живий (онлайн)", color: "var(--green)" };
    if (st === "window") return { text: "🟠 Вікно респавну", color: "var(--gold)" };
    if (st === "killed") return { text: "🔴 Вбитий (відкат)", color: "var(--red)" };
    return { text: "⚪ Невідомо", color: "var(--text-muted)" };
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {([
          ["all", "Усі РБ", stats.total, "var(--text-main)"],
          ["alive", "🟢 Живі", stats.alive, "var(--green)"],
          ["window", "🟠 У вікні", stats.window, "var(--gold)"],
          ["killed", "🔴 Вбиті", stats.killed, "var(--red)"],
          ["unknown", "⚪ Невідомо", stats.unknown, "var(--text-muted)"],
        ] as const).map(([key, label, count, color]) => (
          <button
            key={key}
            type="button"
            onClick={() => setStatusFilter(key)}
            className="rounded-xl border p-3 text-left transition-colors"
            style={{
              backgroundColor: statusFilter === key ? "var(--bg-hover)" : "var(--bg-panel)",
              borderColor: statusFilter === key ? "var(--gold)" : "var(--border)",
            }}
          >
            <div className="text-xs" style={{ color: "var(--text-muted)" }}>{label}</div>
            <div className="mt-1 text-xl font-black" style={{ color }}>{count}</div>
          </button>
        ))}
      </div>

      <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Пошук РБ, локації, міста ТП або дропу (Zaken, Хейн, Aden, Recipe)..."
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
            <span style={{ color: "var(--text-muted)" }}>Рів.:</span>
            <input
              type="number"
              min={1}
              max={90}
              value={minLvl}
              onChange={(e) => setMinLvl(Math.max(1, Math.min(90, Number(e.target.value) || 1)))}
              className="w-14 rounded-lg border px-2 py-1.5 text-center font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
            <span>–</span>
            <input
              type="number"
              min={1}
              max={90}
              value={maxLvl}
              onChange={(e) => setMaxLvl(Math.max(1, Math.min(90, Number(e.target.value) || 90)))}
              className="w-14 rounded-lg border px-2 py-1.5 text-center font-bold"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
            />
          </div>

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold" style={{ borderColor: epicOnly ? "var(--gold)" : "var(--border)", backgroundColor: "var(--bg-subtle)" }}>
            <input type="checkbox" checked={epicOnly} onChange={(e) => setEpicOnly(e.target.checked)} className="accent-amber-400" />
            Тільки Епік РБ
          </label>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <div className="max-h-[420px] lg:h-[580px] lg:max-h-none overflow-auto rounded-xl border p-2 space-y-1.5" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
            {bosses.map((rb) => {
              const active = selectedBoss?.id === rb.id;
              const badge = statusBadge(rb.tracker.status);
              return (
                <div
                  key={rb.id}
                  onClick={() => selectBoss(rb.id)}
                  className="cursor-pointer rounded-xl border p-2.5 transition-colors"
                  style={{
                    backgroundColor: active ? "var(--bg-hover)" : "var(--bg-card)",
                    borderColor: active ? "var(--gold)" : "var(--border)",
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-bold text-sm">
                      <span className="mr-1.5 rounded px-1.5 py-0.5 text-[11px] font-black" style={{ backgroundColor: "var(--bg-subtle)", color: "var(--gold)" }}>
                        Lv.{rb.level}
                      </span>
                      {rb.epic && <span className="mr-1 text-[11px]">👑</span>}
                      {rb.name}
                    </div>
                    <span className="text-[11px] font-bold" style={{ color: badge.color }}>{badge.text}</span>
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                    <span className="truncate">{rb.locations.map((l) => l.name).join(", ") || rb.race}</span>
                    <span className="shrink-0">{rb.respawn}</span>
                  </div>
                  {rb.route?.summaryUk && (
                    <div
                      className="mt-1.5 inline-flex max-w-full items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold"
                      style={{
                        borderColor: rb.route.verified ? "var(--green)" : "var(--border)",
                        backgroundColor: "var(--bg-subtle)",
                        color: rb.route.verified ? "var(--green)" : "var(--gold)",
                      }}
                    >
                      <Compass className="h-3 w-3 shrink-0" />
                      <span className="truncate">{rb.route.summaryUk}</span>
                    </div>
                  )}
                  {rb.tracker.status === "killed" && rb.tracker.respawnStartAt && (
                    <div className="mt-1 text-[11px] font-semibold" style={{ color: "var(--gold)" }}>
                      ⏳ До вікна: {formatCountdown(rb.tracker.respawnStartAt, nowMs)}
                    </div>
                  )}
                  {rb.tracker.status === "window" && rb.tracker.respawnEndAt && (
                    <div className="mt-1 text-[11px] font-semibold" style={{ color: "var(--green)" }}>
                      🔥 Вікно активне! Кінець через: {formatCountdown(rb.tracker.respawnEndAt, nowMs)}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        <div ref={detailPanelRef} className="space-y-4 lg:col-span-7 scroll-mt-24">
          <Lu4CanvasMap
            mapImageUrl={resolveAssetUrl(data?.mapImageUrl || "/maps/map-lu4.webp")}
            mapWidth={data?.mapWidth || 3072}
            mapHeight={data?.mapHeight || 4096}
            dungeons={dungeons}
            activeDungeonSlugs={activeDungeonSlugs}
            raidMarkers={raidMarkers}
            selectedBossId={selectedBoss?.id || null}
            focusTarget={focusTarget}
            onSelectBoss={(id) => selectBoss(id)}
            heightClass="h-[320px] sm:h-[380px]"
          />

          {selectedBoss && (
            <div className="rounded-xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-extrabold">
                    {selectedBoss.epic ? "👑 " : ""}
                    {selectedBoss.name} <span style={{ color: "var(--gold)" }}>· Lv.{selectedBoss.level}</span>
                  </h3>
                  <div className="text-xs" style={{ color: "var(--text-muted)" }}>
                    {selectedBoss.race} · Респавн: <strong>{selectedBoss.respawn}</strong> ·{" "}
                    {selectedBoss.locations.map((l) => l.name).join(", ")}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => copyTargetCmd(selectedBoss.name, onToast)}
                  className="inline-flex items-center gap-1 rounded-xl border px-3 py-1.5 text-xs font-bold"
                  style={{ borderColor: "var(--gold)", color: "var(--gold)" }}
                >
                  <Crosshair className="h-3.5 w-3.5" /> /target
                </button>
              </div>

              {selectedBoss.route && (
                <div
                  className="rounded-xl border p-3 text-xs"
                  style={{
                    backgroundColor: selectedBoss.route.verified ? "rgba(16,185,129,0.12)" : "rgba(250,204,21,0.08)",
                    borderColor: selectedBoss.route.verified ? "var(--green)" : "var(--gold)",
                  }}
                >
                  <div className="flex flex-wrap items-center gap-2 font-extrabold">
                    <Compass className="h-4 w-4 shrink-0" style={{ color: selectedBoss.route.verified ? "var(--green)" : "var(--gold)" }} />
                    <span>Як добігти:</span>
                    {selectedBoss.route.tpNumber !== null && (
                      <span
                        className="rounded px-1.5 py-0.5 text-[11px] font-black"
                        style={{ backgroundColor: "var(--gold)", color: "#0b0e14" }}
                      >
                        №{selectedBoss.route.tpNumber}
                      </span>
                    )}
                    <span style={{ color: selectedBoss.route.verified ? "var(--green)" : "var(--gold)" }}>
                      {selectedBoss.route.summaryUk}
                    </span>
                  </div>
                  {!selectedBoss.route.verified && (
                    <div className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                      Точні номери рядків у Gatekeeper (№1, №2, №8...) додамо після скріншотів ТП із клієнта LU4 Grey.
                    </div>
                  )}
                </div>
              )}

              <div className="rounded-xl border p-3 space-y-2.5" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2 font-bold">
                    <Clock className="h-4 w-4" style={{ color: "var(--gold)" }} />
                    <span>Поточний статус:</span>
                    <span style={{ color: statusBadge(selectedBoss.tracker.status).color }}>
                      {statusBadge(selectedBoss.tracker.status).text}
                    </span>
                  </div>
                  {selectedBoss.tracker.killedAt && (
                    <span style={{ color: "var(--text-muted)" }}>
                      Вбито: {formatLocalTime(selectedBoss.tracker.killedAt)} · Вікно:{" "}
                      {formatLocalTime(selectedBoss.tracker.respawnStartAt)} – {formatLocalTime(selectedBoss.tracker.respawnEndAt)}
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="datetime-local"
                    value={killedAtInput}
                    onChange={(e) => setKilledAtInput(e.target.value)}
                    className="rounded-lg border px-2.5 py-1.5 text-xs"
                    style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
                    title="Необов'язково: точний час смерті (за замовчуванням зараз)"
                  />
                  <input
                    type="text"
                    value={noteInput}
                    onChange={(e) => setNoteInput(e.target.value)}
                    placeholder="Нотатка (хто забрав / телепорт)..."
                    className="min-w-[160px] flex-1 rounded-lg border px-2.5 py-1.5 text-xs"
                    style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
                  />
                  <button
                    type="button"
                    disabled={mut.isPending}
                    onClick={() => {
                      const iso = killedAtInput ? new Date(killedAtInput).toISOString() : undefined;
                      mut.mutate({ bossId: selectedBoss.id, status: "killed", killed_at: iso, note: noteInput });
                    }}
                    className="inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-extrabold"
                    style={{ backgroundColor: "var(--red)", color: "#ffffff" }}
                  >
                    <Skull className="h-3.5 w-3.5" /> Вбито зараз
                  </button>
                  <button
                    type="button"
                    disabled={mut.isPending}
                    onClick={() => mut.mutate({ bossId: selectedBoss.id, status: "alive", note: noteInput })}
                    className="inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-extrabold"
                    style={{ backgroundColor: "var(--green)", color: "#0b0e14" }}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Живий
                  </button>
                  <button
                    type="button"
                    disabled={mut.isPending}
                    onClick={() => mut.mutate({ bossId: selectedBoss.id, status: "unknown", note: "" })}
                    className="inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-semibold"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Скинути
                  </button>
                </div>
              </div>

              <div>
                <div className="mb-1.5 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--gold)" }}>
                  🎁 Дроп Рейд-Боса ({selectedBoss.drops.length})
                </div>
                <div className="grid max-h-40 gap-1.5 overflow-auto sm:grid-cols-2">
                  {selectedBoss.drops.map((d, idx) => (
                    <div
                      key={`${d.name}-${idx}`}
                      className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-1 text-xs"
                      style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
                    >
                      <span className="truncate font-semibold">{d.name}</span>
                      <span className="shrink-0 font-bold" style={{ color: "var(--green)" }}>
                        {d.chance}%{(d.refPrice || 0) > 0 ? ` · ${fmtAdena(d.refPrice)} a` : ""}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
