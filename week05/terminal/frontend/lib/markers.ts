import type { ChartMarker, PriceLevel, VLine } from '@/components/MarketChart';

/** Chart annotations built 1:1 from server records. A signal, a model decision, an order and a fill
 *  are never merged into one marker, because they can disagree. */
export function buildMarkers(decisions: any[] = [], signals: any[] = [], orders: any[] = [], fills: any[] = []): ChartMarker[] {
  const out: ChartMarker[] = [];
  for (const s of signals) {
    if (s.signal_time) out.push({ time: s.signal_time, kind: 'quant', side: s.side, text: `Q ${s.strategy?.slice(0, 4)} ${s.side}` });
  }
  for (const d of decisions) {
    if (!d.timestamp) continue;
    const a = d.action ?? (d.llm_status === 'VALID' ? 'NO_ACTION' : 'LLM_FAIL');
    out.push({
      time: d.timestamp,
      kind: a === 'EXIT' ? 'llm_exit' : 'llm',
      side: a === 'LONG' ? 'LONG' : a === 'SHORT' ? 'SHORT' : null,
      text: a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : String(a),
    });
  }
  for (const o of orders) {
    if (o.submitted_at) out.push({ time: o.submitted_at, kind: 'order', side: o.side, text: `ORD ${o.side === 'LONG' ? 'BUY' : 'SELL'} ${o.quantity}` });
  }
  for (const f of fills) {
    // FakeBroker stores no fill time: the marker sits on the order's bar and says so.
    const t = f.filled_at ?? f.order_submitted_at;
    if (t) out.push({ time: t, kind: f.side === 'LONG' ? 'fill_buy' : 'fill_sell', side: f.side, text: `FILL ${f.price}${f.filled_at ? '' : ' (time n/r)'}` });
  }
  return out;
}

export function buildEventLines(events: any[] = []): VLine[] {
  const out: VLine[] = [];
  for (const e of events) {
    const label = e.kind === 'CPI' ? 'UK CPI' : e.kind ?? 'EVENT';
    if (e.scheduled_utc) out.push({ time: e.scheduled_utc, label: `${label} release`, dashed: true });
    if (e.actual_received_at) out.push({ time: e.actual_received_at, label: `${label} actual received` });
  }
  return out;
}

export function buildLevels(position: any, tick = 0.0001, signal?: any): PriceLevel[] {
  if (!position?.position || position.average_entry == null) return [];
  const dir = position.position > 0 ? 1 : -1;
  const out: PriceLevel[] = [{ price: position.average_entry, label: 'avg entry', tone: 'ai' }];
  if (signal?.stop_ticks) out.push({ price: position.average_entry - dir * signal.stop_ticks * tick, label: 'stop', tone: 'neg' });
  if (signal?.target_ticks) out.push({ price: position.average_entry + dir * signal.target_ticks * tick, label: 'target', tone: 'pos' });
  return out;
}
