import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { X, Crosshair, Hammer, Pickaxe, Package, Ban } from "lucide-react";
import { v2Api } from "../api/client";
import { copyTargetCmd, fmtAdena, fmtAgeUk, fmtPct } from "../utils/format";

interface ItemDetailModalProps {
  itemId: number | null;
  onClose: () => void;
  onToast: (msg: string) => void;
}

export function ItemDetailModal({ itemId, onClose, onToast }: ItemDetailModalProps) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["catalog-detail", itemId],
    queryFn: () => v2Api.getCatalogDetail(itemId as number),
    enabled: itemId !== null,
  });

  const voteMut = useMutation({
    mutationFn: (lotId: number) => v2Api.voteLotGone(lotId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["catalog-detail", itemId] });
      qc.invalidateQueries({ queryKey: ["catalog"] });
      qc.invalidateQueries({ queryKey: ["market-lots"] });
      onToast(res.globalDeleted ? "🗑️ Лот видалено кворумом" : "👁️ Лот приховано для вас (голос зараховано)");
    },
    onError: (err: Error) => {
      onToast(`⚠️ Потрібен API-ключ у Налаштуваннях (${err.message})`);
    },
  });

  if (itemId === null) return null;

  const buys = (data?.lots || []).filter((l) => l.type === "Buy");
  const sells = (data?.lots || []).filter((l) => l.type === "Sell");

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-3"
      onClick={onClose}
    >
      <div
        className="max-h-[90vh] w-full max-w-4xl overflow-y-auto rounded-2xl border p-5 shadow-2xl"
        style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between border-b pb-3" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-3">
            {data?.icon && <img src={data.icon} alt="" className="h-9 w-9 rounded-md object-contain" />}
            <div>
              <h2 className="text-lg font-bold">{data ? data.name : "Завантаження..."}</h2>
              {data && (
                <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                  {data.cat} · {data.grade} · ID: {data.id || "-"}
                  {data.npcPrice > 0 && ` · NPC: ${fmtAdena(data.npcPrice)} a${data.npcPriceVerified ? " ✓" : ""}`}
                  {data.lu4dbPrice > 0 && ` · lu4db: ${fmtAdena(data.lu4dbPrice)} a`}
                  {data.crystals > 0 && ` · Кристали: ${data.crystals}`}
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border p-1.5 hover:opacity-80"
            style={{ borderColor: "var(--border)" }}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {isLoading && <div className="py-8 text-center text-sm">Завантаження деталей...</div>}
        {error && <div className="py-6 text-center text-sm text-rose-400">Помилка: {(error as Error).message}</div>}

        {data && (
          <div className="space-y-4">
            {data.signal && (
              <div
                className="rounded-xl border p-3 text-sm"
                style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--gold)" }}
              >
                <div className="font-bold" style={{ color: "var(--gold)" }}>
                  {data.signal.interestTier} ({data.signal.interestScore}/100)
                </div>
                <div className="mt-1">{data.signal.action}</div>
              </div>
            )}

            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <h3 className="mb-2 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--blue)" }}>
                  🔵 Продають гравці ({sells.length})
                </h3>
                {sells.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>Немає активних Sell-лотів</p>
                ) : (
                  <div className="space-y-1.5 text-xs">
                    {sells.map((l) => (
                      <div
                        key={l.id}
                        className="flex items-center justify-between gap-2 rounded-lg px-2 py-1"
                        style={{ backgroundColor: "var(--bg-subtle)", opacity: l.backendPriceFlag === "outlier" ? 0.55 : 1 }}
                      >
                        <div>
                          <span className="font-bold">{fmtAdena(l.price)} a</span> × {l.qty}{" "}
                          <span style={{ color: "var(--text-muted)" }}>({fmtAgeUk(l.ts)})</span>
                          {l.backendPriceFlag === "outlier" && (
                            <span className="ml-1 rounded bg-rose-500/20 px-1 text-[10px] text-rose-400">заглушка</span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => copyTargetCmd(l.seller, onToast)}
                            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 hover:opacity-80"
                            style={{ borderColor: "var(--border)", color: "var(--blue)" }}
                            title="Копіювати /target"
                          >
                            <Crosshair className="h-3 w-3" /> {l.seller}
                          </button>
                          <button
                            type="button"
                            onClick={() => voteMut.mutate(l.id)}
                            className="rounded p-1 text-rose-400 hover:bg-rose-500/15"
                            title="Нема у продавця (голос кворуму)"
                          >
                            <Ban className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <h3 className="mb-2 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--green)" }}>
                  🟢 Скуповують гравці ({buys.length})
                </h3>
                {buys.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>Немає активних Buy-лотів</p>
                ) : (
                  <div className="space-y-1.5 text-xs">
                    {buys.map((l) => (
                      <div
                        key={l.id}
                        className="flex items-center justify-between gap-2 rounded-lg px-2 py-1"
                        style={{ backgroundColor: "var(--bg-subtle)", opacity: l.backendPriceFlag === "outlier" ? 0.55 : 1 }}
                      >
                        <div>
                          <span className="font-bold">{fmtAdena(l.price)} a</span> × {l.qty}{" "}
                          <span style={{ color: "var(--text-muted)" }}>({fmtAgeUk(l.ts)})</span>
                          {l.backendPriceFlag === "outlier" && (
                            <span className="ml-1 rounded bg-rose-500/20 px-1 text-[10px] text-rose-400">заглушка</span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => copyTargetCmd(l.seller, onToast)}
                            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 hover:opacity-80"
                            style={{ borderColor: "var(--border)", color: "var(--green)" }}
                          >
                            <Crosshair className="h-3 w-3" /> {l.seller}
                          </button>
                          <button
                            type="button"
                            onClick={() => voteMut.mutate(l.id)}
                            className="rounded p-1 text-rose-400 hover:bg-rose-500/15"
                            title="Нема у скупника (голос кворуму)"
                          >
                            <Ban className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {data.rareInfo?.hasRareOption && (
              <div
                className="rounded-xl border p-3 text-xs"
                style={{ backgroundColor: "rgba(168,85,247,0.12)", borderColor: "#c084fc" }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-extrabold" style={{ color: "#f3e8ff" }}>
                    💎 {data.rareInfo.rareItemName}
                  </span>
                  {data.rareInfo.rareApproxPrice > 0 && (
                    <span className="text-sm font-extrabold" style={{ color: "#e9d5ff" }}>
                      {fmtAdena(data.rareInfo.rareApproxPrice)} a
                    </span>
                  )}
                </div>
                {data.rareInfo.rareBonus && (
                  <p className="mt-1" style={{ color: "#f3e8ff" }}>
                    Бонус: <b>{data.rareInfo.rareBonus}</b>
                  </p>
                )}
                <p className="mt-1 text-[11px]" style={{ color: "#d8b4fe" }}>
                  {data.rareInfo.rarePriceSource || "Оцінка стане доступною після появи ціни бази або крафту."}
                  {data.rareInfo.rareLiveSell > 0 && ` · Живий Sell Rare: ${fmtAdena(data.rareInfo.rareLiveSell)} a`}
                  {data.rareInfo.rareLiveBuy > 0 && ` · Живий Buy Rare: ${fmtAdena(data.rareInfo.rareLiveBuy)} a`}
                </p>
              </div>
            )}

            {data.craftIngredients.length > 0 && (
              <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--gold)" }}>
                    <Hammer className="h-3.5 w-3.5" /> Рецепт крафту ({data.craftChance || "100%"} · вихід ×{data.craftOutputQty})
                  </h3>
                  {data.craftSummary && data.craftSummary.craftCostAdena > 0 && (
                    <span className="text-xs font-bold">
                      Собівартість: {fmtAdena(data.craftSummary.craftCostAdena)} a
                      {data.craftSummary.craftChancePct < 100 && (
                        <span className="ml-2" style={{ color: "var(--gold)" }}>
                          (з шансом: ~{fmtAdena(data.craftSummary.expectedCraftCostAdena)} a)
                        </span>
                      )}
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap gap-2 text-xs">
                  {(data.craftSummary?.ingredients || data.craftIngredients.map((g) => ({ ...g, unitPrice: 0, subtotal: 0, priceSource: "" }))).map((g) => (
                    <span
                      key={g.nameNorm}
                      className="rounded-lg border px-2 py-1"
                      style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
                    >
                      {g.name} × <b>{g.qty}</b>
                      {g.unitPrice > 0 && (
                        <span className="ml-1.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                          = {fmtAdena(g.subtotal)} a ({g.priceSource})
                        </span>
                      )}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--green)" }}>
                  <Pickaxe className="h-3.5 w-3.5" /> Звідки спойлиться ({data.spoilMobs.length})
                </h3>
                {data.spoilMobs.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>Немає в базі спойлу</p>
                ) : (
                  <div className="space-y-1 text-xs">
                    {data.spoilMobs.slice(0, 12).map((m) => (
                      <div key={m.mobId} className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => copyTargetCmd(m.mob, onToast)}
                          className="text-left hover:underline"
                        >
                          <b>{m.mob}</b> <span style={{ color: "var(--text-muted)" }}>[Lv.{m.lvl}] · {m.loc || "—"}</span>
                        </button>
                        <span className="shrink-0 font-semibold" style={{ color: "var(--green)" }}>
                          {fmtPct(m.chance)} {m.avgQty > 1 ? `×${m.avgQty.toFixed(1)}` : ""}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
                <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--blue)" }}>
                  <Package className="h-3.5 w-3.5" /> Звідки дропається ({data.dropMobs.length})
                </h3>
                {data.dropMobs.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>Немає в базі дропу</p>
                ) : (
                  <div className="space-y-1 text-xs">
                    {data.dropMobs.slice(0, 12).map((m) => (
                      <div key={m.mobId} className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => copyTargetCmd(m.mob, onToast)}
                          className="text-left hover:underline"
                        >
                          <b>{m.mob}</b> <span style={{ color: "var(--text-muted)" }}>[Lv.{m.lvl}] · {m.loc || "—"}</span>
                        </button>
                        <span className="shrink-0 font-semibold" style={{ color: "var(--blue)" }}>
                          {fmtPct(m.chance)} {m.avgQty > 1 ? `×${m.avgQty.toFixed(1)}` : ""}
                        </span>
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
  );
}
