const KST_OFFSET_MS = 9 * 3600 * 1000;

function kstParts(ms: number) {
  const d = new Date(ms + KST_OFFSET_MS);
  const p = (n: number, w = 2) => String(n).padStart(w, "0");
  return {
    md: `${p(d.getUTCMonth() + 1)}.${p(d.getUTCDate())}`,
    hms: `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}`,
    hm: `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`,
    msec: p(d.getUTCMilliseconds(), 3),
  };
}

/** KST HH:MM:SS (원본 UTC 기록을 +9h 변환) */
export const kstTime = (ms: number | null | undefined) => (ms == null ? "N/A" : kstParts(ms).hms);
export const kstTimeMs = (ms: number | null | undefined) => {
  if (ms == null) return "N/A";
  const p = kstParts(ms);
  return `${p.hms}.${p.msec}`;
};
export const kstHm = (ms: number) => kstParts(ms).hm;
export const kstDate = (ms: number | null | undefined) => (ms == null ? "N/A" : kstParts(ms).md);
export const kstDateTime = (ms: number | null | undefined) => {
  if (ms == null) return "N/A";
  const p = kstParts(ms);
  return `${p.md} ${p.hms}`;
};
export const isoMs = (iso: string | null | undefined) => (iso ? Date.parse(iso) : null);

export const usd = (v: number | null | undefined) => {
  if (v == null) return "N/A";
  const sign = v > 0 ? "+" : v < 0 ? "−" : "";
  return `${sign}$${Math.abs(v).toFixed(0)}`;
};
export const pct = (p: number) => `${(p * 100).toFixed(2).replace(/\.?0+$/, "")}%`;
export const pp = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}pp`;
export const price = (v: number) => v.toFixed(2);

export function delta(ms: number) {
  const sign = ms < 0 ? "−" : "+";
  const a = Math.abs(ms);
  if (a < 1000) return `${sign}${a}ms`;
  if (a < 60_000) return `${sign}${(a / 1000).toFixed(1)}s`;
  if (a < 3_600_000) return `${sign}${Math.floor(a / 60_000)}m${String(Math.round((a % 60_000) / 1000)).padStart(2, "0")}s`;
  return `${sign}${Math.floor(a / 3_600_000)}h${String(Math.round((a % 3_600_000) / 60_000)).padStart(2, "0")}m`;
}

export const shortHash = (h: string | null | undefined, n = 10) => (h ? h.slice(0, n) : "N/A");

export const dayLabel = (day: string) => day.slice(5).replace("-", ".");

/** 판단 상태 → 색상 토큰. 색만으로 구분하지 않도록 항상 텍스트와 함께 쓴다. */
export function decisionTone(decision: string | null | undefined): Tone {
  switch (decision) {
    case "ALLOW":
      return "green";
    case "VETO":
      return "red";
    case "ABSTAIN":
      return "amber";
    default:
      return "gray";
  }
}

export type Tone = "cyan" | "blue" | "green" | "amber" | "red" | "purple" | "gray";

export const TONE_HEX: Record<Tone, string> = {
  cyan: "#00D8FF",
  blue: "#428CFF",
  green: "#2FE3AC",
  amber: "#FFB84D",
  red: "#FF6075",
  purple: "#AC8DFF",
  gray: "#5F7890",
};

export const EXIT_LABEL: Record<string, string> = {
  stop_loss: "STOP LOSS",
  take_profit: "TAKE PROFIT",
  oil_quote_unavailable: "QUOTE OUTAGE EXIT",
};
