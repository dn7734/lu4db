export function fmtAdena(n: number | undefined | null): string {
  const val = Math.round(Number(n || 0));
  return val.toLocaleString("uk-UA");
}

export function fmtPct(chance: number | undefined | null): string {
  const p = Number(chance || 0) * 100;
  if (p <= 0) return "0%";
  if (p >= 10) return `${p.toFixed(1)}%`;
  if (p >= 1) return `${p.toFixed(2)}%`;
  return `${p.toFixed(3)}%`;
}

export function fmtAgeUk(tsSec: number | undefined | null): string {
  const t = Number(tsSec || 0);
  if (t <= 0) return "—";
  const nowSec = Math.floor(Date.now() / 1000);
  const diff = Math.max(0, nowSec - t);
  if (diff < 60) return "щойно";
  const mins = Math.floor(diff / 60);
  if (mins < 60) return `${mins} хв`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 48) return `${hrs} год`;
  const days = Math.floor(hrs / 24);
  return `${days} д`;
}

export function isFresh72h(tsSec: number | undefined | null): boolean {
  const t = Number(tsSec || 0);
  if (t <= 0) return false;
  return Math.floor(Date.now() / 1000) - t <= 72 * 3600;
}

export function safeHttpsUrl(raw: string | undefined | null): string | null {
  const s = String(raw || "").trim();
  if (!s) return null;
  try {
    const u = new URL(s);
    if (u.protocol === "https:") return u.toString();
  } catch {
    return null;
  }
  return null;
}

export async function copyTargetCmd(
  name: string | undefined | null,
  onCopied?: (msg: string) => void,
): Promise<void> {
  const clean = String(name || "").trim();
  if (!clean) return;
  const cmd = `/target ${clean}`;
  try {
    await navigator.clipboard.writeText(cmd);
    onCopied?.(`🎯 Скопійовано: ${cmd}`);
  } catch {
    onCopied?.(cmd);
  }
}
