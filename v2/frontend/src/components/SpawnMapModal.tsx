import { useQuery } from "@tanstack/react-query";
import { Crosshair, MapPin, X } from "lucide-react";
import { MobItem, v2Api } from "../api/client";
import { copyTargetCmd, fmtAdena, fmtPct } from "../utils/format";

interface SpawnMapModalProps {
  mob: MobItem | null;
  onClose: () => void;
  onToast: (msg: string) => void;
}

export function SpawnMapModal({ mob, onClose, onToast }: SpawnMapModalProps) {
  const { data } = useQuery({
    queryKey: ["spawns", mob?.id],
    queryFn: () => v2Api.getSpawns(mob!.id),
    enabled: mob !== null,
  });

  if (!mob) return null;
  const pts = data?.spawns?.[String(mob.id)] || [];
  const mapW = data?.map?.width || 3004;
  const mapH = data?.map?.height || 3004;
  const mapUrl = data?.map?.url || "/assets/detail_map.webp";

  // Center viewport box around centroid of spawn points
  let cx = mapW / 2;
  let cy = mapH / 2;
  if (pts.length > 0) {
    cx = pts.reduce((a, p) => a + p[0], 0) / pts.length;
    cy = pts.reduce((a, p) => a + p[1], 0) / pts.length;
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-3" onClick={onClose}>
      <div
        className="max-h-[92vh] w-full max-w-4xl overflow-y-auto rounded-2xl border p-5 shadow-2xl"
        style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between border-b pb-3" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center gap-3">
            {mob.icon && <img src={mob.icon} alt="" className="h-9 w-9 rounded-md object-cover" />}
            <div>
              <h2 className="text-lg font-bold">
                {mob.mob} <span className="text-sm font-semibold" style={{ color: "var(--gold)" }}>Lv. {mob.lvl}</span>
              </h2>
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                {mob.loc || mob.region || "Невідома локація"} · HP {fmtAdena(mob.hp)} · EXP {fmtAdena(mob.exp)} · Респ {mob.respawnSec}с
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => copyTargetCmd(mob.mob, onToast)}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold"
              style={{ borderColor: "var(--border)", color: "var(--blue)" }}
            >
              <Crosshair className="h-3.5 w-3.5" /> /target
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border p-1.5 hover:opacity-80"
              style={{ borderColor: "var(--border)" }}
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <div className="mb-1 flex items-center justify-between text-xs" style={{ color: "var(--text-muted)" }}>
              <span className="inline-flex items-center gap-1 font-semibold">
                <MapPin className="h-3.5 w-3.5 text-rose-400" /> Точок спавну: {pts.length}
              </span>
              <span>Центр: {Math.round(cx)}, {Math.round(cy)}</span>
            </div>
            <div className="relative aspect-square w-full overflow-hidden rounded-xl border" style={{ borderColor: "var(--border)" }}>
              <img src={mapUrl} alt="Мапа LU4" className="h-full w-full object-cover" />
              {pts.map((pt, idx) => (
                <span
                  key={idx}
                  className="absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-white bg-rose-500 shadow"
                  style={{
                    left: `${(pt[0] / mapW) * 100}%`,
                    top: `${(pt[1] / mapH) * 100}%`,
                  }}
                />
              ))}
            </div>
          </div>

          <div className="space-y-3 text-xs">
            <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
              <div className="mb-1.5 font-bold" style={{ color: "var(--green)" }}>⛏ Спойл ({mob.spoil.length})</div>
              {mob.spoil.length === 0 ? (
                <div style={{ color: "var(--text-muted)" }}>Немає спойлу</div>
              ) : (
                <div className="space-y-1">
                  {mob.spoil.map((s, i) => (
                    <div key={i} className="flex justify-between">
                      <span>{s.item}</span>
                      <span className="font-semibold" style={{ color: "var(--green)" }}>
                        {fmtPct(s.chance)} {s.avgQty > 1 ? `×${s.avgQty.toFixed(1)}` : ""}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border p-3" style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border)" }}>
              <div className="mb-1.5 font-bold" style={{ color: "var(--blue)" }}>📦 Дроп ({mob.drop.length})</div>
              {mob.drop.length === 0 ? (
                <div style={{ color: "var(--text-muted)" }}>Немає дропу</div>
              ) : (
                <div className="space-y-1">
                  {mob.drop.slice(0, 14).map((d, i) => (
                    <div key={i} className="flex justify-between">
                      <span>{d.item}</span>
                      <span className="font-semibold" style={{ color: "var(--blue)" }}>
                        {fmtPct(d.chance)} {d.avgQty > 1 ? `×${d.avgQty.toFixed(1)}` : ""}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
