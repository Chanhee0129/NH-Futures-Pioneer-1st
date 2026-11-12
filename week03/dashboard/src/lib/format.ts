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

/** 원본 UTC 기록을 KST(+9h)로 표시 */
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

export const pct = (p: number) => `${(p * 100).toFixed(2).replace(/\.?0+$/, "")}%`;
export const pp = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}%p`;
export const price = (v: number) => v.toFixed(2);
export const usd = (v: number | null | undefined) => {
  if (v == null) return "N/A";
  const sign = v > 0 ? "+" : v < 0 ? "−" : "";
  return `${sign}${Math.abs(v).toFixed(0)} USD`;
};
export const signedTicks = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v)}틱`;

/** 한국식 손익 색: 이익 빨강, 손실 파랑 */
export const pnlClass = (v: number) => (v > 0 ? "text-up" : v < 0 ? "text-down" : "text-mute");

export function delta(ms: number) {
  const sign = ms < 0 ? "−" : "+";
  const a = Math.abs(ms);
  if (a < 1000) return `${sign}${a}ms`;
  if (a < 60_000) return `${sign}${(a / 1000).toFixed(1)}초`;
  if (a < 3_600_000) return `${sign}${Math.floor(a / 60_000)}분 ${Math.round((a % 60_000) / 1000)}초`;
  return `${sign}${Math.floor(a / 3_600_000)}시간 ${Math.round((a % 3_600_000) / 60_000)}분`;
}
export const duration = (ms: number) => delta(ms).slice(1);

export const shortHash = (h: string | null | undefined, n = 10) => (h ? h.slice(0, n) : "N/A");
export const dayLabel = (day: string) => day.slice(5).replace("-", ".");
