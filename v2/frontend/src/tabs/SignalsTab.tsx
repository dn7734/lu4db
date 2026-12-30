import { useQuery } from "@tanstack/react-query";
import { Crosshair, Zap } from "lucide-react";
import { v2Api } from "../api/client";
import { copyTargetCmd, fmtAdena, fmtAgeUk } from "../utils/format";

interface SignalsTabProps {
  onToast: (msg: string) => void;
}

export function SignalsTab({ onToast }: SignalsTabProps) {
  const { data, isLoading } = useQuery({
    queryKey: ["signals"],
    queryFn: () => v2Api.getSignals(200),
  });

  const signals = data?.items || [];

  return (
    <div className="space-y-4">
      <div className="rounded-xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Zap className="h-4 w-4" style={{ color: "var(--gold)" }} />
            <h2 className="text-base font-bold">Активні торгові сигнали (лише лоти ≤ 72 год)</h2>
          </div>
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>Усього: {signals.length}</span>
        </div>

        {isLoading ? (
          <div className="py-10 text-center text-sm">Завантаження сигналів...</div>
        ) : signals.length === 0 ? (
          <div className="py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
            Немає свіжих сигналів за останні 72 години. Відскануйте Глудіо через HUD-оверлей.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {signals.map((s) => (
              <div
                key={`${s.baseItem}:${s.variantKey}`}
                className="rounded-xl border p-3.5"
                style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {s.icon && <img src={s.icon} alt="" className="h-7 w-7 rounded object-contain" />}
                    <div>
                      <div className="font-bold">{s.item}</div>
                      <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                        {s.interestTier} · Індекс {s.interestScore}/100 · {fmtAgeUk(s.computedAt)}
                      </div>
                    </div>
                  </div>
                  {s.flipProfit > 0 && (
                    <span className="rounded-lg bg-emerald-500/15 px-2 py-1 text-xs font-extrabold text-emerald-400">
                      +{fmtAdena(s.flipProfit)} a
                    </span>
                  )}
                </div>

                <div className="mt-2 text-xs">{s.action}</div>

                <div className="mt-2.5 flex flex-wrap gap-2 text-xs">
                  {s.bestSeller && (
                    <button
                      type="button"
                      onClick={() => copyTargetCmd(s.bestSeller, onToast)}
                      className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 hover:opacity-80"
                      style={{ borderColor: "var(--border)", color: "var(--blue)" }}
                    >
                      <Crosshair className="h-3 w-3" /> Купити: {s.bestSeller}
                    </button>
                  )}
                  {s.bestBuyer && (
                    <button
                      type="button"
                      onClick={() => copyTargetCmd(s.bestBuyer, onToast)}
                      className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 hover:opacity-80"
                      style={{ borderColor: "var(--border)", color: "var(--green)" }}
                    >
                      <Crosshair className="h-3 w-3" /> Здати: {s.bestBuyer}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
