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
const RANGES = { '30분': 30, '2시간': 120, '6시간': 360, 전체: 0 } as const;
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
  shadeAfter,
  defaultRange,
  hideControls = false,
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
  /** ISO time: bars after it are dimmed and labelled post-hoc (report view). */
  shadeAfter?: string;
  defaultRange?: '30분' | '2시간' | '6시간' | '전체';
  hideControls?: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<{ c: ISeriesApi<'Candlestick'>; v: ISeriesApi<'Histogram'>; q: ISeriesApi<'Line'> } | null>(null);
  const markerApi = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const lastTimes = useRef<{ c: number; q: number }>({ c: 0, q: 0 });
  const [range, setRange] = useState<RangeKey>(defaultRange ?? '2시간');
  const [hover, setHover] = useState<Candle | null>(null);
  const [lines, setLines] = useState<{ x: number; label: string; dashed?: boolean }[]>([]);
  const [shadeX, setShadeX] = useState<number | null>(null);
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
      if (shadeAfter) {
        const t = toSec(shadeAfter);
        const at = times.find((x) => x + step > t);
        const x = at === undefined ? null : ch.timeScale().timeToCoordinate(shift(at));
        setShadeX(x === null ? null : x);
      } else setShadeX(null);
    };
    place();
    // the chart lays out asynchronously after setData / fitContent; re-measure a few times
    const timers = [50, 250, 800, 1600].map((d) => setTimeout(place, d));
    ch.timeScale().subscribeVisibleLogicalRangeChange(place);
    const ro = new ResizeObserver(place);
    if (host.current) ro.observe(host.current);
    return () => {
      timers.forEach(clearTimeout);
      ch.timeScale().unsubscribeVisibleLogicalRangeChange(place);
      ro.disconnect();
    };
  }, [vlines, candles, quoteLine, step, shadeAfter]);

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
      <div className={`flex min-h-7 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-2.5 py-1 ${hideControls ? 'hidden' : ''}`}>
        <span className="num text-[12.5px] font-semibold">{instrument}</span>
        {live && (
          <span className="num flex items-center gap-2 text-[11.5px]">
            <span title="최근 체결가">{px(trade?.last, instrument)}</span>
            <span className="text-pos" title="매수호가">{px(quote?.bid, instrument)}</span>
            <span className="text-mute">×</span>
            <span className="text-neg" title="매도호가">{px(quote?.ask, instrument)}</span>
          </span>
        )}
        {shown && (
          <span className="num hidden text-[10.5px] text-mute md:inline">
            시 {px(shown.open, instrument)} 고 {px(shown.high, instrument)} 저 {px(shown.low, instrument)} 종 {px(shown.close, instrument)} 량 {shown.volume ?? 0}
            {shown.engine_invalidated ? ' · 엔진: 무효 봉' : shown.engine_confirmed ? ' · 엔진: 확정 봉' : ''}
          </span>
        )}
        <div className="flex-1" />
        {status && <Pill>{status}</Pill>}
        <Seg label="표시 범위" options={Object.keys(RANGES) as RangeKey[]} value={range} onChange={setRange} />
        {onInterval && <Seg label="봉 간격" options={['1m', '5m', '15m']} value={interval} onChange={onInterval} />}
      </div>
      <div className="relative min-h-0 flex-1">
        <div ref={host} className="absolute inset-0" />
        {shadeX !== null && (
          <div
            className="pointer-events-none absolute bottom-6 right-[62px] top-0 z-10"
            style={{ left: shadeX, background: 'repeating-linear-gradient(135deg, rgba(11,17,24,0.62) 0 7px, rgba(11,17,24,0.48) 7px 14px)' }}
            data-testid="post-hoc-shade"
          >
            <div className="h-full border-l-2 border-ink" />
            <span className="num absolute bottom-7 left-1.5 whitespace-nowrap rounded-sm bg-ink px-1.5 text-[11px] font-semibold text-bg">t 판단 시점</span>
            <span className="num absolute bottom-1 left-1.5 whitespace-nowrap bg-panel/90 px-1 text-[10.5px] text-mute">이후 = 사후 데이터 (판단에 쓰이지 않음)</span>
          </div>
        )}
        {lines.map((l, i) => (
          <div key={i} className="pointer-events-none absolute bottom-6 top-0 z-10" style={{ left: l.x }} data-testid="event-line">
            <div className="h-full border-l border-event" style={{ borderLeftStyle: l.dashed ? 'dashed' : 'solid' }} />
            <span className="num absolute left-1 whitespace-nowrap bg-panel/90 px-1 text-[10px] text-event" style={{ top: 4 + i * 16 }}>{l.label}</span>
          </div>
        ))}
        {futureEvents.length > 0 && !empty && (
          <div className="num pointer-events-none absolute right-16 top-1 z-10 bg-panel/90 px-1 text-[10px] text-event">{futureEvents.map((f) => f.label).join(' · ')} →</div>
        )}
        {empty && (
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-1.5 bg-panel">
            <Pill>{status && status !== 'OK' ? status : 'NO_DATA'}</Pill>
            <span className="text-[11.5px] text-mute">이 구간에는 {instrument}의 체결·호가가 없습니다. 빈 구간을 임의로 채우지 않습니다.</span>
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-line px-2.5 py-1 text-[10px] text-mute">
        <span><span className="text-event">┆</span> 이벤트</span>
        <span><span className="text-pos">●</span> Quant 신호</span>
        <span><span className="text-ai">■</span> LLM 결정</span>
        <span><span className="text-mute">●</span> 주문 제출</span>
        <span><span style={{ color: C.posDeep }}>▲</span>/<span style={{ color: C.negDeep }}>▼</span> 체결</span>
        <span>— 호가 중간값</span>
        <span className="num">시간축: KST</span>
        {sourceNote && <span className="ml-auto truncate" title={sourceNote}>{sourceNote}</span>}
      </div>
    </div>
  );
}
