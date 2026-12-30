import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Bot, Search, X, ChevronLeft, ChevronRight, Crosshair, Zap } from "lucide-react";
import { DashboardStats, v2Api } from "../api/client";
import { useDebouncedValue } from "../hooks/useDebouncedValue";
import { copyTargetCmd, fmtAdena, fmtAgeUk } from "../utils/format";

interface MarketTabProps {
  stats?: DashboardStats;
  onOpenItem: (itemId: number) => void;
  onToast: (msg: string) => void;
}

const CATEGORIES = ["all", "Crafting", "Alchemy", "Supplies", "Recipe", "Keys", "Enchant", "Weapon", "Armor", "Accessory", "Currency"];
const GRADES = ["all", "NG", "D", "C", "B", "A", "S"];

export function MarketTab({ stats, onOpenItem, onToast }: MarketTabProps) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<"catalog" | "lots">("catalog");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 150);
  const [cat, setCat] = useState("all");
  const [grade, setGrade] = useState("all");
  const [onlyPriced, setOnlyPriced] = useState(false);
  const [side, setSide] = useState<"all" | "sell" | "buy">("all");
  const [page, setPage] = useState(1);
  const [showBotModal, setShowBotModal] = useState(false);
  const [botPasteText, setBotPasteText] = useState("");
  const [botImportResult, setBotImportResult] = useState<{
    parsedCount: number;
    matchedCount: number;
    unmatchedItems: string[];
  } | null>(null);

  const importBotMut = useMutation({
    mutationFn: (rawText: string) => v2Api.importGiranBotPrices(rawText),
    onSuccess: (res) => {
      setBotImportResult({
        parsedCount: res.parsedCount,
        matchedCount: res.matchedCount,
        unmatchedItems: res.unmatchedItems || [],
      });
      queryClient.invalidateQueries({ queryKey: ["catalog"] });
      onToast(`🤖 Імпортовано цін з @GiranInfo_bot: ${res.matchedCount} із ${res.parsedCount}`);
    },
    onError: (err) => {
      onToast(`Помилка імпорту з бота: ${(err as Error).message}`);
    },
  });

  const catalogQ = useQuery({
    queryKey: ["catalog", debouncedSearch, cat, grade, onlyPriced, page],
    queryFn: () =>
      v2Api.getCatalog({
        q: debouncedSearch,
        cat,
        grade,
        only_priced: onlyPriced,
        page,
        page_size: 100,
      }),
    enabled: mode === "catalog",
    placeholderData: (prev) => prev,
  });

  const lotsQ = useQuery({
    queryKey: ["market-lots", debouncedSearch, side, page],
    queryFn: () =>
      v2Api.getMarketLots({
        q: debouncedSearch,
        side,
        page,
        page_size: 100,
      }),
    enabled: mode === "lots",
    placeholderData: (prev) => prev,
  });

  const signalsQ = useQuery({
    queryKey: ["signals"],
    queryFn: () => v2Api.getSignals(12),
  });

  const parentRef = useRef<HTMLDivElement>(null);
  const items = mode === "catalog" ? catalogQ.data?.items || [] : lotsQ.data?.items || [];
  const total = mode === "catalog" ? catalogQ.data?.total || 0 : lotsQ.data?.total || 0;
  const maxPage = Math.max(1, Math.ceil(total / 100));

  const rowVirtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 56,
    overscan: 8,
  });

  const hotFlips = (signalsQ.data?.items || []).filter(
    (s) => s.signalType === "INSTANT_FLIP" || s.signalType === "CRYSTAL_FLIP",
  );

  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="text-xs" style={{ color: "var(--text-muted)" }}>Курс MC (Master Coin)</div>
          <div className="mt-1 text-2xl font-extrabold" style={{ color: "var(--gold)" }}>
            {stats?.mcRate ? `${fmtAdena(stats.mcRate)} a` : "Очікую скан"}
          </div>
          <div className="text-xs" style={{ color: "var(--green)" }}>Із живих лотів Глудіо</div>
        </div>

        <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="text-xs" style={{ color: "var(--text-muted)" }}>Живих лотів у базі</div>
          <div className="mt-1 text-2xl font-extrabold">
            {fmtAdena(stats?.lotsCount || 0)}{" "}
            <span className="text-xs font-normal" style={{ color: "var(--text-muted)" }}>
              (відсіяно заглушок: {stats?.outlierLotsCount || 0})
            </span>
          </div>
          <div className="text-xs" style={{ color: "var(--text-muted)" }}>
            Предметів із цінами: {fmtAdena(stats?.pricedItemsCount || 0)} з {fmtAdena(stats?.catalogCount || 0)}
          </div>
        </div>

        <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="text-xs" style={{ color: "var(--text-muted)" }}>Сигнали навару &amp; Кристалізація (≤72г)</div>
          <div className="mt-1 text-2xl font-extrabold" style={{ color: "var(--green)" }}>
            {stats?.activeSignalsCount || 0}
          </div>
          <div className="text-xs" style={{ color: "var(--text-muted)" }}>
            Лише свіжі лоти до 3 діб та живі скупники
          </div>
        </div>
      </div>

      {hotFlips.length > 0 && (
        <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <div className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--gold)" }}>
            <Zap className="h-3.5 w-3.5" /> Топ-сигнали навару зараз
          </div>
          <div className="grid gap-2 md:grid-cols-2 lg:grid-cols-3">
            {hotFlips.slice(0, 6).map((sig) => (
              <div
                key={`${sig.baseItem}:${sig.variantKey}`}
                className="rounded-lg border p-2.5 text-xs"
                style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
              >
                <div className="flex items-center justify-between gap-2 font-bold">
                  <span>{sig.item}</span>
                  <span style={{ color: "var(--green)" }}>+{fmtAdena(sig.flipProfit)} a</span>
                </div>
                <div className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>{sig.action}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="relative flex-1 min-w-[240px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: "var(--text-muted)" }} />
            <input
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Пошук предмета, #ID або ніку продавця..."
              className="w-full rounded-xl border py-2 pl-9 pr-9 text-sm outline-none"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
            {search && (
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  setPage(1);
                }}
                className="absolute right-2.5 top-1/2 -translate-y-1/2"
              >
                <X className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
              </button>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => {
                setMode("catalog");
                setPage(1);
              }}
              className="rounded-lg border px-3 py-1.5 text-xs font-semibold"
              style={{
                backgroundColor: mode === "catalog" ? "var(--gold)" : "var(--bg-subtle)",
                color: mode === "catalog" ? "#0b0e14" : "var(--text-main)",
                borderColor: "var(--border)",
              }}
            >
              Каталог (Предмети)
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("lots");
                setPage(1);
              }}
              className="rounded-lg border px-3 py-1.5 text-xs font-semibold"
              style={{
                backgroundColor: mode === "lots" ? "var(--gold)" : "var(--bg-subtle)",
                color: mode === "lots" ? "#0b0e14" : "var(--text-main)",
                borderColor: "var(--border)",
              }}
            >
              Окремі лоти
            </button>
            <button
              type="button"
              onClick={() => setShowBotModal(true)}
              className="inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-xs font-semibold"
              style={{ borderColor: "var(--gold)", color: "var(--gold)", backgroundColor: "var(--bg-subtle)" }}
            >
              <Bot className="h-3.5 w-3.5" /> Імпорт @GiranInfo_bot
            </button>
          </div>
        </div>

        {mode === "catalog" ? (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1" style={{ borderColor: "var(--border)" }}>
              <input
                type="checkbox"
                checked={onlyPriced}
                onChange={(e) => {
                  setOnlyPriced(e.target.checked);
                  setPage(1);
                }}
              />
              <span>Лише з живими цінами</span>
            </label>
            <select
              value={cat}
              onChange={(e) => {
                setCat(e.target.value);
                setPage(1);
              }}
              className="rounded-lg border px-2.5 py-1"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c === "all" ? "Усі категорії" : c}</option>
              ))}
            </select>
            <select
              value={grade}
              onChange={(e) => {
                setGrade(e.target.value);
                setPage(1);
              }}
              className="rounded-lg border px-2.5 py-1"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            >
              {GRADES.map((g) => (
                <option key={g} value={g}>{g === "all" ? "Усі грейди" : g}</option>
              ))}
            </select>
            <span className="ml-auto" style={{ color: "var(--text-muted)" }}>Знайдено: {fmtAdena(total)}</span>
          </div>
        ) : (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
            {(["all", "sell", "buy"] as const).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => {
                  setSide(s);
                  setPage(1);
                }}
                className="rounded-lg border px-2.5 py-1 font-semibold"
                style={{
                  backgroundColor: side === s ? "var(--bg-hover)" : "var(--bg-subtle)",
                  borderColor: side === s ? "var(--gold)" : "var(--border)",
                }}
              >
                {s === "all" ? "Усі сторони" : s === "sell" ? "🔵 Продаж (Sell)" : "🟢 Скупка (Buy)"}
              </button>
            ))}
            <span className="ml-auto" style={{ color: "var(--text-muted)" }}>Лотів: {fmtAdena(total)}</span>
          </div>
        )}

        <div
          ref={parentRef}
          className="h-[520px] overflow-auto rounded-xl border"
          style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
        >
          {items.length === 0 ? (
            <div className="py-16 text-center text-sm" style={{ color: "var(--text-muted)" }}>
              Нічого не знайдено за поточними фільтрами.
            </div>
          ) : (
            <div style={{ height: `${rowVirtualizer.getTotalSize()}px`, position: "relative", width: "100%" }}>
              {rowVirtualizer.getVirtualItems().map((vRow) => {
                if (mode === "catalog") {
                  const row = catalogQ.data!.items[vRow.index];
                  return (
                    <div
                      key={row.itemId}
                      onClick={() => onOpenItem(row.itemId)}
                      className="flex cursor-pointer items-center justify-between gap-3 border-b px-3 transition-colors hover:opacity-95"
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
                        {row.icon ? (
                          <img src={row.icon} alt="" className="h-8 w-8 shrink-0 rounded object-contain" loading="lazy" />
                        ) : (
                          <div className="h-8 w-8 shrink-0 rounded bg-slate-700/40" />
                        )}
                        <div className="min-w-0">
                          <div className="truncate text-sm font-semibold">{row.name}</div>
                          <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                            {row.cat} · {row.grade} {row.id ? `· #${row.id}` : ""} {row.lotsCount > 0 ? `· лотів: ${row.lotsCount}` : ""}
                          </div>
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-4 text-right text-xs">
                        {Number(row.giranInfoPrice || 0) > 0 && (
                          <div
                            className="rounded-lg border px-2 py-0.5 text-[11px] font-bold"
                            style={{ borderColor: "var(--border)", color: "var(--gold)", backgroundColor: "var(--bg-subtle)" }}
                            title={`Орієнтир з @GiranInfo_bot${row.giranInfoMeta?.dateStr ? ` (${row.giranInfoMeta.dateStr})` : ""}`}
                          >
                            🤖 {fmtAdena(row.giranInfoPrice)} a
                          </div>
                        )}
                        <div>
                          <div style={{ color: "var(--text-muted)" }}>Мін. Sell</div>
                          <div className="font-bold" style={{ color: row.minSell > 0 ? "var(--blue)" : "var(--text-muted)" }}>
                            {row.minSell > 0 ? `${fmtAdena(row.minSell)} a` : "—"}
                          </div>
                        </div>
                        <div>
                          <div style={{ color: "var(--text-muted)" }}>Макс. Buy</div>
                          <div className="font-bold" style={{ color: row.maxBuy > 0 ? "var(--green)" : "var(--text-muted)" }}>
                            {row.maxBuy > 0 ? `${fmtAdena(row.maxBuy)} a` : "—"}
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                }

                const lot = lotsQ.data!.items[vRow.index];
                return (
                  <div
                    key={lot.id}
                    className="flex items-center justify-between gap-3 border-b px-3 text-xs"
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
                    <div className="min-w-0">
                      <div className="truncate text-sm font-semibold">
                        <span className="mr-1.5" style={{ color: lot.type === "Buy" ? "var(--green)" : "var(--blue)" }}>
                          [{lot.type}]
                        </span>
                        {lot.item}
                      </div>
                      <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                        {lot.city} · ⏱ {fmtAgeUk(lot.ts)} · {lot.source}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <div className="text-right">
                        <div className="font-bold">{fmtAdena(lot.price)} a</div>
                        <div style={{ color: "var(--text-muted)" }}>× {lot.qty}</div>
                      </div>
                      <button
                        type="button"
                        onClick={() => copyTargetCmd(lot.seller, onToast)}
                        className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 hover:opacity-80"
                        style={{ borderColor: "var(--border)", color: "var(--gold)" }}
                      >
                        <Crosshair className="h-3 w-3" /> {lot.seller}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="mt-3 flex items-center justify-between text-xs">
          <span style={{ color: "var(--text-muted)" }}>
            Сторінка {page} із {maxPage}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 disabled:opacity-40"
              style={{ borderColor: "var(--border)" }}
            >
              <ChevronLeft className="h-3.5 w-3.5" /> Назад
            </button>
            <button
              type="button"
              disabled={page >= maxPage}
              onClick={() => setPage((p) => Math.min(maxPage, p + 1))}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 disabled:opacity-40"
              style={{ borderColor: "var(--border)" }}
            >
              Далі <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {showBotModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ backgroundColor: "rgba(0,0,0,0.7)" }}
          onClick={() => setShowBotModal(false)}
        >
          <div
            className="w-full max-w-xl rounded-2xl border p-5 space-y-3 shadow-2xl"
            style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-extrabold">🤖 Імпорт орієнтирів із @GiranInfo_bot</h3>
              <button type="button" onClick={() => setShowBotModal(false)} className="rounded-lg p-1">
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>
              Вставте одне або кілька скопійованих повідомлень з Telegram-бота @GiranInfo_bot. Ціни збережуться виключно як довідковий орієнтир (з приміткою 🤖) і не змінюватимуть живі лоти чи сигнали навару.
            </p>
            <textarea
              rows={7}
              value={botPasteText}
              onChange={(e) => setBotPasteText(e.target.value)}
              placeholder={"🏷️ Blessed Enchant Armor (C): ⚫ Black (на 13.12.2026)\n1 087 500 аден — медіанна ціна продажу\n1 073 000 аден — найкращий реальний продаж (з урахуванням обсягу)"}
              className="w-full rounded-xl border p-3 text-xs outline-none"
              style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-main)" }}
            />
            {botImportResult && (
              <div className="rounded-xl border p-2.5 text-xs" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                Розібрано карток: <strong>{botImportResult.parsedCount}</strong> · Оновлено в каталозі:{" "}
                <strong style={{ color: "var(--green)" }}>{botImportResult.matchedCount}</strong>
                {botImportResult.unmatchedItems.length > 0 && (
                  <div className="mt-1 text-[11px]" style={{ color: "var(--gold)" }}>
                    Не знайдено в каталозі: {botImportResult.unmatchedItems.join(", ")}
                  </div>
                )}
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowBotModal(false)}
                className="rounded-xl border px-3 py-1.5 text-xs font-semibold"
                style={{ borderColor: "var(--border)" }}
              >
                Закрити
              </button>
              <button
                type="button"
                disabled={importBotMut.isPending || !botPasteText.trim()}
                onClick={() => importBotMut.mutate(botPasteText)}
                className="rounded-xl px-4 py-1.5 text-xs font-extrabold disabled:opacity-50"
                style={{ backgroundColor: "var(--gold)", color: "#0b0e14" }}
              >
                {importBotMut.isPending ? "Імпортую..." : "Зберегти орієнтири"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
