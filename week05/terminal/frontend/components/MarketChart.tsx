'use client';
import {
  CandlestickSeries,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { useEffect, useMemo, useRef, useState } from 'react';
import { KST_OFFSET_S, px } from '@/lib/format';
import { candleBus, useTerminal, type Candle } from '@/lib/store';
import { Pill, Seg } from './ui';

export type MarkerKind = 'quant' | 'llm' | 'llm_exit' | 'order' | 'fill_buy' | 'fill_sell' | 'exit_fill';
export interface ChartMarker {
  time: string; // ISO
  kind: MarkerKind;
  side?: 'LONG' | 'SHORT' | null;
  text: string;
}
export interface VLine {
  time: string; // ISO
  label: string;
  dashed?: boolean;
}
export interface PriceLevel {
  price: number;
  label: string;
  tone: 'pos' | 'neg' | 'ai' | 'mute';
}

const C = { bg: '#1B2530', line: '#2C3743', ink: '#E8EEF5', mute: '#91A0AF', pos: '#35C9A5', neg: '#E4777D', event: '#E3B96D', ai: '#62A8FF', posDeep: '#1F9E80', negDeep: '#C9545B' };
const RANGES = { '30m': 30, '2h': 120, '6h': 360, All: 0 } as const;
type RangeKey = keyof typeof RANGES;

const shift = (sec: number) => (sec + KST_OFFSET_S) as UTCTimestamp; // axis shows KST
const toSec = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);

/** Signals, model decisions, order submissions and fills are separate facts: each gets its own marker. */
function toSeriesMarker(m: ChartMarker, step: number): SeriesMarker<Time> {
  const t = shift(Math.floor(toSec(m.time) / step) * step);
  switch (m.kind) {
    case 'quant':
      return { time: t, position: m.side === 'SHORT' ? 'aboveBar' : 'belowBar', shape: 'circle', color: m.side === 'SHORT' ? C.neg : C.pos, text: m.text, size: 0.6 };
    case 'llm':
      return { time: t, position: m.side === 'SHORT' ? 'aboveBar' : 'belowBar', shape: 'square', color: C.ai, text: m.text, size: 1 };
    case 'llm_exit':
      return { time: t, position: 'aboveBar', shape: 'circle', color: C.ai, text: m.text, size: 1 };
    case 'order':
      return { time: t, position: 'inBar', shape: 'circle', color: C.mute, text: m.text, size: 0.8 };
    case 'fill_buy':
      return { time: t, position: 'belowBar', shape: 'arrowUp', color: C.posDeep, text: m.text, size: 1.6 };
    case 'fill_sell':
      return { time: t, position: 'aboveBar', shape: 'arrowDown', color: C.negDeep, text: m.text, size: 1.6 };
    default:
      return { time: t, position: 'aboveBar', shape: 'arrowDown', color: C.mute, text: m.text, size: 1.4 };
  }
}

export function MarketChart({
  instrument,
  interval,
  candles,
  quoteLine,
  markers = [],
  vlines = [],
  levels = [],
  live = false,
  status,
  sourceNote,
  onInterval,
}: {
  instrument: string;
  interval: '1m' | '5m' | '15m';
  candles: Candle[];
  quoteLine?: { time: number; mid: number }[];
  markers?: ChartMarker[];
  vlines?: VLine[];
  levels?: PriceLevel[];
  live?: boolean;
  status?: string;
  sourceNote?: string;
  onInterval?: (i: '1m' | '5m' | '15m') => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<{ c: ISeriesApi<'Candlestick'>; v: ISeriesApi<'Histogram'>; q: ISeriesApi<'Line'> } | null>(null);
  const markerApi = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const lastTimes = useRef<{ c: number; q: number }>({ c: 0, q: 0 });
  const [range, setRange] = useState<RangeKey>('2h');
  const [hover, setHover] = useState<Candle | null>(null);
  const [lines, setLines] = useState<{ x: number; label: string; dashed?: boolean }[]>([]);
  const step = parseInt(interval, 10) * 60;
  const byTime = useMemo(() => new Map(candles.map((c) => [c.time + KST_OFFSET_S, c])), [candles]);
  const quote = useTerminal((s) => s.quotes[instrument]);
  const trade = useTerminal((s) => s.trades[instrument]);

  // chart lifecycle
  useEffect(() => {
    if (!host.current) return;
    const ch = createChart(host.current, {
      autoSize: true,
      layout: { background: { color: C.bg }, textColor: C.mute, fontFamily: 'var(--font-plex-mono), monospace', fontSize: 10.5, panes: { separatorColor: C.line, enableResize: true } },
      grid: { vertLines: { color: 'rgba(44,55,67,0.45)' }, horzLines: { color: 'rgba(44,55,67,0.45)' } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: C.mute, labelBackgroundColor: C.line }, horzLine: { color: C.mute, labelBackgroundColor: C.line } },
      rightPriceScale: { borderColor: C.line },
      timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false, rightOffset: 6 },
    });
    const c = ch.addSeries(CandlestickSeries, {
      upColor: C.pos, downColor: C.neg, borderUpColor: C.pos, borderDownColor: C.neg, wickUpColor: C.pos, wickDownColor: C.neg,
      priceFormat: { type: 'price', precision: instrument.startsWith('MGC') ? 1 : 4, minMove: instrument.startsWith('MGC') ? 0.1 : 0.0001 },
    });
    const q = ch.addSeries(LineSeries, { color: 'rgba(145,160,175,0.55)', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const v = ch.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, color: C.line, priceLineVisible: false, lastValueVisible: false }, 1);
    ch.panes()[1]?.setHeight(64);
    chart.current = ch;
    series.current = { c, v, q };
    markerApi.current = null;
    ch.subscribeCrosshairMove((p) => {
      const t = typeof p.time === 'number' ? p.time : null;
      setHover(t !== null ? (byTimeRef.current.get(t) ?? null) : null);
    });
    return () => {
      ch.remove();
      chart.current = null;
      series.current = null;
      markerApi.current = null;
    };
  }, [instrument]);

  const byTimeRef = useRef(byTime);
  byTimeRef.current = byTime;

  // data
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    s.c.setData(candles.map((c) => ({ time: shift(c.time), open: c.open, high: c.high, low: c.low, close: c.close })));
    s.v.setData(candles.map((c) => ({ time: shift(c.time), value: c.volume ?? 0, color: c.close >= c.open ? 'rgba(53,201,165,0.45)' : 'rgba(228,119,125,0.45)' })));
    const ql = (quoteLine ?? []).filter((p) => p.mid != null).map((p) => ({ time: shift(Math.floor(p.time / step) * step), value: p.mid }));
    const dedup = ql.filter((p, i) => i === ql.length - 1 || ql[i + 1].time !== p.time);
    s.q.setData(dedup);
    lastTimes.current = { c: candles.length ? candles[candles.length - 1].time : 0, q: dedup.length ? (dedup[dedup.length - 1].time as number) - KST_OFFSET_S : 0 };
  }, [candles, quoteLine, step]);

  // markers attach to whichever series has data at more timestamps
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    const target = (quoteLine?.length ?? 0) > candles.length ? s.q : s.c;
    const list = markers.map((m) => toSeriesMarker(m, step)).sort((a, b) => (a.time as number) - (b.time as number));
    markerApi.current?.detach();
    markerApi.current = createSeriesMarkers(target, list);
  }, [markers, candles.length, quoteLine?.length, step]);

  // price levels (entry / stop / target)
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    const created = levels.map((l) =>
      s.c.createPriceLine({ price: l.price, title: l.label, color: { pos: C.pos, neg: C.neg, ai: C.ai, mute: C.mute }[l.tone], lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true }),
    );
    return () => created.forEach((pl) => s.c.removePriceLine(pl));
  }, [levels, candles.length]);

  // visible range
  useEffect(() => {
    const ch = chart.current;
    if (!ch) return;
    const last = Math.max(lastTimes.current.c, lastTimes.current.q);
    if (!last) return;
    if (RANGES[range] === 0) ch.timeScale().fitContent();
    else ch.timeScale().setVisibleRange({ from: shift(last - RANGES[range] * 60), to: shift(last + step) });
  }, [range, step, candles.length === 0, instrument]);

  // vertical event lines, positioned on the nearest plotted time at or after the event
  useEffect(() => {
    const ch = chart.current;
    if (!ch) return;
    const times = [...new Set([...candles.map((c) => c.time), ...(quoteLine ?? []).map((p) => Math.floor(p.time / step) * step)])].sort((a, b) => a - b);
    const place = () => {
      const out: { x: number; label: string; dashed?: boolean }[] = [];
      for (const vl of vlines) {
        const t = toSec(vl.time);
        const at = times.find((x) => x + step > t);
        if (at === undefined) continue; // event is after the last plotted bar
        const x = ch.timeScale().timeToCoordinate(shift(at));
        if (x !== null && x >= 0) out.push({ x, label: vl.label, dashed: vl.dashed });
      }
      setLines(out);
    };
    place();
    ch.timeScale().subscribeVisibleLogicalRangeChange(place);
    const ro = new ResizeObserver(place);
    if (host.current) ro.observe(host.current);
    return () => {
      ch.timeScale().unsubscribeVisibleLogicalRangeChange(place);
      ro.disconnect();
    };
  }, [vlines, candles, quoteLine, step]);

  // live increments (1m only; coarser intervals are re-fetched by the parent)
  useEffect(() => {
    if (!live || interval !== '1m') return;
    return candleBus.subscribe((c) => {
      const s = series.current;
      if (!s || c.instrument !== instrument || c.time < lastTimes.current.c) return;
      s.c.update({ time: shift(c.time), open: c.open, high: c.high, low: c.low, close: c.close });
      s.v.update({ time: shift(c.time), value: c.volume ?? 0, color: c.close >= c.open ? 'rgba(53,201,165,0.45)' : 'rgba(228,119,125,0.45)' });
      lastTimes.current.c = c.time;
      byTimeRef.current.set(c.time + KST_OFFSET_S, c);
    });
  }, [live, interval, instrument]);

  useEffect(() => {
    const s = series.current;
    if (!live || !s || !quote || quote.bid == null || quote.ask == null) return;
    const t = Math.floor(new Date(quote.received_at_utc).getTime() / 1000 / step) * step;
    if (t < lastTimes.current.q) return;
    s.q.update({ time: shift(t), value: (quote.bid + quote.ask) / 2 });
    lastTimes.current.q = t;
  }, [quote, live, step]);

  const empty = candles.length === 0 && (quoteLine?.length ?? 0) === 0;
  const shown = hover ?? (candles.length ? candles[candles.length - 1] : null);
  const futureEvents = vlines.filter((v) => toSec(v.time) > Math.max(lastTimes.current.c, lastTimes.current.q) + step);

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="market-chart" data-candles={candles.length} data-markers={markers.length} data-interval={interval}>
      <div className="flex min-h-7 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-2.5 py-1">
        <span className="num text-[12.5px] font-semibold">{instrument}</span>
        {live && (
          <span className="num flex items-center gap-2 text-[11.5px]">
            <span title="last trade">{px(trade?.last, instrument)}</span>
            <span className="text-pos" title="bid">{px(quote?.bid, instrument)}</span>
            <span className="text-mute">×</span>
            <span className="text-neg" title="ask">{px(quote?.ask, instrument)}</span>
          </span>
        )}
        {shown && (
          <span className="num hidden text-[10.5px] text-mute md:inline">
            O {px(shown.open, instrument)} H {px(shown.high, instrument)} L {px(shown.low, instrument)} C {px(shown.close, instrument)} V {shown.volume ?? 0}
            {shown.engine_invalidated ? ' · engine: INVALIDATED' : shown.engine_confirmed ? ' · engine: confirmed' : ''}
          </span>
        )}
        <div className="flex-1" />
        {status && <Pill>{status}</Pill>}
        <Seg label="Visible range" options={Object.keys(RANGES) as RangeKey[]} value={range} onChange={setRange} />
        {onInterval && <Seg label="Interval" options={['1m', '5m', '15m']} value={interval} onChange={onInterval} />}
      </div>
      <div className="relative min-h-0 flex-1">
        <div ref={host} className="absolute inset-0" />
        {lines.map((l, i) => (
          <div key={i} className="pointer-events-none absolute bottom-6 top-0" style={{ left: l.x }} data-testid="event-line">
            <div className="h-full border-l border-event" style={{ borderLeftStyle: l.dashed ? 'dashed' : 'solid' }} />
            <span className="num absolute left-1 top-1 whitespace-nowrap bg-panel/90 px-1 text-[10px] text-event">{l.label}</span>
          </div>
        ))}
        {futureEvents.length > 0 && !empty && (
          <div className="num pointer-events-none absolute right-16 top-1 bg-panel/90 px-1 text-[10px] text-event">{futureEvents.map((f) => f.label).join(' · ')} →</div>
        )}
        {empty && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 bg-panel">
            <Pill>{status && status !== 'OK' ? status : 'NO_DATA'}</Pill>
            <span className="text-[11.5px] text-mute">No trade or quote received for {instrument} in this window. Nothing is interpolated.</span>
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-line px-2.5 py-1 text-[10px] text-mute">
        <span><span className="text-event">┆</span> event</span>
        <span><span className="text-pos">●</span> quant signal</span>
        <span><span className="text-ai">■</span> LLM decision</span>
        <span><span className="text-mute">●</span> order submitted</span>
        <span><span style={{ color: C.posDeep }}>▲</span>/<span style={{ color: C.negDeep }}>▼</span> fill</span>
        <span>— quote mid</span>
        <span className="num">time axis: KST</span>
        {sourceNote && <span className="ml-auto truncate" title={sourceNote}>{sourceNote}</span>}
      </div>
    </div>
  );
}
