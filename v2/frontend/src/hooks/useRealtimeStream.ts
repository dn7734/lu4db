import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { getSavedApiKey, resolveApiUrl } from "../api/client";
import { fmtAdena } from "../utils/format";

export type StreamStatus = "live" | "connecting" | "offline";

export function useRealtimeStream(onToast?: (msg: string) => void) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const [seq, setSeq] = useState<number>(0);
  const seqRef = useRef<number>(0);

  useEffect(() => {
    let es: EventSource | null = null;
    let closed = false;
    let reconnectTimer = 0;

    const connect = () => {
      if (closed) return;
      setStatus("connecting");
      const token = getSavedApiKey();
      const qs = new URLSearchParams({ since_seq: String(seqRef.current) });
      if (token) qs.set("token", token);
      es = new EventSource(resolveApiUrl(`/api/v2/stream?${qs.toString()}`));

      es.addEventListener("hello", (ev) => {
        try {
          const data = JSON.parse((ev as MessageEvent).data) as { seq?: number };
          if (typeof data.seq === "number" && data.seq > seqRef.current) {
            seqRef.current = data.seq;
            setSeq(data.seq);
          }
        } catch {
          // ignore parse issue
        }
        setStatus("live");
      });

      const handleMsg = (rawEv: Event, kind: string) => {
        const mev = rawEv as MessageEvent;
        try {
          const parsed = JSON.parse(mev.data) as {
            seq?: number;
            data?: {
              upserted?: Array<{ signalType?: string; item?: string; flipProfit?: number }>;
              bossName?: string;
              tracker?: { status?: string };
            };
          };
          if (typeof parsed.seq === "number" && parsed.seq > seqRef.current) {
            seqRef.current = parsed.seq;
            setSeq(parsed.seq);
          }
          if (kind === "lot.batch_upsert" || kind === "lot.delete") {
            queryClient.invalidateQueries({ queryKey: ["catalog"] });
            queryClient.invalidateQueries({ queryKey: ["market-lots"] });
            queryClient.invalidateQueries({ queryKey: ["stats"] });
            queryClient.invalidateQueries({ queryKey: ["catalog-detail"] });
          } else if (kind === "signal.delta") {
            queryClient.invalidateQueries({ queryKey: ["signals"] });
            queryClient.invalidateQueries({ queryKey: ["stats"] });
            const flips = (parsed.data?.upserted || []).filter(
              (s) => s.signalType === "INSTANT_FLIP" || s.signalType === "CRYSTAL_FLIP",
            );
            if (flips.length > 0 && flips[0].item) {
              onToast?.(`⚡ Навар: ${flips[0].item} (+${fmtAdena(flips[0].flipProfit)} a)`);
            }
          } else if (kind === "tavern.sync") {
            queryClient.invalidateQueries({ queryKey: ["tavern-lots"] });
            queryClient.invalidateQueries({ queryKey: ["stats"] });
          } else if (kind === "settings.updated") {
            queryClient.invalidateQueries({ queryKey: ["my-settings"] });
          } else if (kind === "rb.status") {
            queryClient.invalidateQueries({ queryKey: ["raidbosses"] });
            if (parsed.data?.bossName) {
              const stLabel =
                parsed.data.tracker?.status === "killed"
                  ? "Вбито"
                  : parsed.data.tracker?.status === "alive"
                    ? "Живий"
                    : "Оновлено";
              onToast?.(`🐉 РБ ${parsed.data.bossName}: ${stLabel}`);
            }
          } else if (kind === "catalog.giran_info") {
            queryClient.invalidateQueries({ queryKey: ["catalog"] });
            queryClient.invalidateQueries({ queryKey: ["spoil"] });
            queryClient.invalidateQueries({ queryKey: ["alchemy"] });
            queryClient.invalidateQueries({ queryKey: ["books"] });
          }
        } catch {
          // ignore malformed payload
        }
      };

      for (const evtName of [
        "lot.batch_upsert",
        "lot.delete",
        "signal.delta",
        "tavern.sync",
        "settings.updated",
        "rb.status",
        "catalog.giran_info",
      ]) {
        es.addEventListener(evtName, (ev) => handleMsg(ev, evtName));
      }

      es.onerror = () => {
        setStatus("offline");
        es?.close();
        es = null;
        if (!closed) {
          const jitter = 1500 + Math.floor(Math.random() * 1500);
          reconnectTimer = window.setTimeout(connect, jitter);
        }
      };
    };

    connect();
    return () => {
      closed = true;
      window.clearTimeout(reconnectTimer);
      es?.close();
    };
  }, [queryClient, onToast]);

  return { status, seq };
}
