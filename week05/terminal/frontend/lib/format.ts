const KST = 'Asia/Seoul';

export const KST_OFFSET_S = 9 * 3600;

export function kstTime(iso?: string | null, withMs = false): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const s = d.toLocaleTimeString('en-GB', { timeZone: KST, hour12: false });
  return withMs ? `${s}.${String(d.getMilliseconds()).padStart(3, '0')}` : s;
}

export function kstDateTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const date = d.toLocaleDateString('en-CA', { timeZone: KST });
  return `${date} ${kstTime(iso)}`;
}

export function utcTime(d: Date): string {
  return d.toLocaleTimeString('en-GB', { timeZone: 'UTC', hour12: false });
}

export function px(v: number | null | undefined, symbol?: string): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return v.toFixed(symbol?.startsWith('MGC') ? 1 : 4);
}

export function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function usd(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return `${v < 0 ? '−' : v > 0 ? '+' : ''}$${Math.abs(v).toFixed(2)}`;
}

export function ms(v: number | null | undefined): string {
  if (v === null || v === undefined) return 'not measured';
  return v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`;
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  const s = Math.abs(Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : m ? `${m}m ${String(r).padStart(2, '0')}s` : `${r}s`;
}

export function shortId(id?: string | null, n = 8): string {
  return id ? (id.length > n ? id.slice(0, n) : id) : '—';
}

export type Tone = 'pos' | 'neg' | 'warn' | 'ai' | 'event' | 'mute';

const POS = /^(LIVE|OK|OPEN|CONNECTED|READY|PASSED|RECONCILED|VALID|FILLED|GO|RELEASED|VALID_AT_T|LONG|ENTER_LONG|PASS)$/;
const NEG = /(DISCONNECTED|ERROR|REJECTED|FAILED|MISMATCH|UNREACHABLE|DOWN|NO_GO|SHORT|INVALID|UNAUTHENTICATED|REVISION)/;
const WARN = /(STALE|BLOCKED|AWAITING|RECONNECTING|CONNECTING|NOT_RECONCILED|PARTIAL|UNKNOWN|INSUFFICIENT|UNVERIFIED|NOT_VERIFIED|PENDING|ACCEPTED|ACKNOWLEDGED|REQUESTED|NOT_CONNECTED|NO_VERSION)/;

/** Colour carries meaning only: green positive/buy, red negative/sell, amber warning, grey neutral/no data. */
export function tone(status?: string | null): Tone {
  if (!status) return 'mute';
  const s = status.toUpperCase();
  if (POS.test(s)) return 'pos';
  if (NEG.test(s)) return 'neg';
  if (WARN.test(s)) return 'warn';
  return 'mute';
}

export const toneText: Record<Tone, string> = {
  pos: 'text-pos',
  neg: 'text-neg',
  warn: 'text-warn',
  ai: 'text-ai',
  event: 'text-event',
  mute: 'text-mute',
};
