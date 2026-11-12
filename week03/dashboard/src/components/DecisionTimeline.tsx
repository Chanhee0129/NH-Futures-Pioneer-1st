import { useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, RotateCcw, SkipBack, SkipForward } from "lucide-react";
import { useStore } from "../state/store";
import { replayProgress, tradeEvents, type Speed } from "../state/replay";
import type { ReplayEvent, Session, Trade } from "../data/schema";
import { TONE_HEX, dayLabel, decisionTone, delta, kstHm, kstTimeMs, usd, type Tone } from "../lib/format";
import { Panel, ProvBadge } from "./ui";

/* ------------------------------------------------------------------ replay controls */
export function ReplayControls() {
  const { index, state, dispatch } = useStore();
  const { position, total } = replayProgress(index, state);
  return (
    <div className="flex items-center gap-1" role="group" aria-label="Replay controls" data-testid="replay-controls">
      <button className="btn !px-1.5" aria-label="Restart" onClick={() => dispatch({ type: "RESTART" })}>
        <RotateCcw size={13} />
      </button>
      <button className="btn !px-1.5" aria-label="Previous event" onClick={() => dispatch({ type: "STEP", dir: -1 })}>
        <SkipBack size={13} />
      </button>
      <button
        className={`btn ${state.playing ? "on" : ""}`}
        aria-label={state.playing ? "Pause" : "Play"}
        onClick={() => dispatch({ type: state.playing ? "PAUSE" : "PLAY" })}
      >
        {state.playing ? <Pause size={13} /> : <Play size={13} />}
        {state.playing ? "PAUSE" : "PLAY"}
      </button>
      <button className="btn !px-1.5" aria-label="Next event" onClick={() => dispatch({ type: "STEP", dir: 1 })}>
        <SkipForward size={13} />
      </button>
      {([1, 2, 4] as Speed[]).map((s) => (
        <button key={s} className="btn mono !px-1.5" aria-pressed={state.speed === s} onClick={() => dispatch({ type: "SPEED", speed: s })}>
          {s}x
        </button>
      ))}
      <span className="mono ml-1 text-[11.5px] text-mute" data-testid="replay-progress">
        {position}/{total}
      </span>
    </div>
  );
}

/* ------------------------------------------------------------------ two-lane sequence */
const SHORT: Record<string, string> = {
  QUANT_SIGNAL: "SIGNAL",
  LLM_REQUEST: "LLM REQ",
  LLM_RESPONSE: "LLM",
  ENTRY_ASSESSMENT: "ENTRY CHECK",
  ORDER_SUBMITTED: "ORDER",
  FILL: "FILL",
  EXIT_TRIGGER: "EXIT RULE",
  CLOSE: "CLOSE",
  RECONCILIATION: "RECONCILE",
  SHADOW_POLICY: "SHADOW",
  LLM_REPLAY: "POST-HOC",
  SCREENING_COMPLETED: "SCREENING",
  DECISION_FROZEN: "FROZEN",
};
const isLlmLane = (e: ReplayEvent) => e.component.startsWith("LLM") || e.component === "SHADOW";

function eventTone(e: ReplayEvent): Tone {
  if (["LLM_RESPONSE", "LLM_REPLAY", "SCREENING_COMPLETED", "DECISION_FROZEN"].includes(e.type)) return decisionTone(e.status);
  if (e.type === "LLM_REQUEST") return e.status === "PENDING" ? "purple" : "gray";
  if (e.type === "SHADOW_POLICY") return e.status === "AFTER_ORDER" ? "amber" : e.status === "BEFORE_ORDER" ? "purple" : "gray";
  if (e.type === "RECONCILIATION") return "blue";
  return "cyan";
}

/** 시퀀스 칸에 함께 적는 짧은 상태 (전체 값은 툴팁·로그에 있음) */
function eventStatus(e: ReplayEvent) {
  const s = e.status ?? "";
  switch (e.type) {
    case "ORDER_SUBMITTED":
      return s === "EXIT" ? "EXIT" : "ENTRY";
    case "SHADOW_POLICY":
      return s === "NOT_AVAILABLE" ? "N/A" : s.replace("_ORDER", "");
    case "EXIT_TRIGGER":
      return s === "STOP_LOSS" ? "SL" : s === "TAKE_PROFIT" ? "TP" : "OUTAGE";
    case "LLM_REQUEST":
      return s === "PENDING" ? "" : "SKIP";
    case "QUANT_SIGNAL":
    case "LLM_RESPONSE":
    case "LLM_REPLAY":
    case "SCREENING_COMPLETED":
    case "DECISION_FROZEN":
      return s;
    default:
      return "";
  }
}

function Sequence() {
  const { index, state, dispatch, trade, judgment, data } = useStore();
  const events = useMemo(() => {
    if (trade) return tradeEvents(index, trade.id);
    if (judgment?.kind === "FROZEN_SCREENING")
      return data.events.filter((e) => e.key && e.component === "LLM_FROZEN").sort((a, b) => a.ts_ms - b.ts_ms);
    return [];
  }, [index, trade, judgment, data]);
  const origin = trade ? trade.signal.created_ms : events[0]?.ts_ms;
  const cursorMs = state.cursorId ? (index.events.get(state.cursorId)?.ts_ms ?? Infinity) : Infinity;

  if (!events.length)
    return <div className="mono flex h-[92px] items-center justify-center text-[12px] text-dim">NO EVENT SELECTED — 거래 또는 판단을 선택하세요</div>;

  const Lane = ({ llm }: { llm: boolean }) => (
    <div className="relative flex h-[40px] items-stretch">
      <div className="absolute top-1/2 right-0 left-[78px] h-px" style={{ background: llm ? "rgba(172,141,255,0.3)" : "rgba(0,216,255,0.3)" }} />
      <div className="flex w-[78px] shrink-0 flex-col justify-center">
        <span className="label !text-[10px]" style={{ color: llm ? "#AC8DFF" : "#00D8FF" }}>
          {llm ? "LLM / SHADOW" : "QUANT / ACTUAL"}
        </span>
      </div>
      {events.map((e) => {
        const mine = isLlmLane(e) === llm;
        const tone = TONE_HEX[eventTone(e)];
        const selected = state.cursorId === e.id;
        const future = e.ts_ms > cursorMs;
        return (
          <div key={e.id} className="relative min-w-0 flex-1 px-[2px]">
            {mine ? (
              <button
                data-testid={`seq-${e.type}`}
                onClick={() => dispatch({ type: "SELECT_EVENT", id: e.id })}
                className="relative z-10 flex h-full w-full flex-col items-center justify-center rounded-[5px] border bg-surface px-0.5 text-center transition-colors"
                style={{
                  borderColor: selected ? tone : `${tone}55`,
                  borderStyle: e.provenance === "RETROSPECTIVE" ? "dashed" : "solid",
                  boxShadow: selected ? `0 0 12px ${tone}66` : undefined,
                  opacity: future ? 0.45 : 1,
                }}
                title={`${e.type} · ${e.status ?? ""}${origin != null && e.ts_ms !== origin ? ` · ${delta(e.ts_ms - origin)} from signal` : ""}\n${e.summary}\n${e.source_file ?? ""}${e.source_line ? ":" + e.source_line : ""}`}
              >
                <span className="clamp-1 w-full text-[10px] leading-tight font-bold tracking-tight" style={{ color: tone }}>
                  {SHORT[e.type] ?? e.type} <span className="text-ink/90">{eventStatus(e)}</span>
                </span>
                <span className="mono clamp-1 w-full text-[10.5px] leading-tight text-mute">{kstTimeMs(e.ts_ms)}</span>
              </button>
            ) : (
              <div className="absolute top-1/2 left-1/2 h-[5px] w-[5px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-line" />
            )}
          </div>
        );
      })}
    </div>
  );

  return (
    <div className="flex flex-col gap-1 px-2.5 pt-2 pb-1" data-testid="sequence">
      <Lane llm={false} />
      <Lane llm />
    </div>
  );
}

/* ------------------------------------------------------------------ charts */
function useWidth<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => el.clientWidth > 0 && setWidth(el.clientWidth);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

const ML = 46;
const MR = 10;
const CH = 62; // 각 차트 높이
const TITLE = 17; // 차트 제목 영역
const GAP = 8;
const AXIS = 16;

function tickStep(span: number) {
  const m = 60_000;
  if (span > 8 * 60 * m) return 120 * m;
  if (span > 3 * 60 * m) return 60 * m;
  if (span > 80 * m) return 20 * m;
  if (span > 30 * m) return 10 * m;
  if (span > 12 * m) return 5 * m;
  return 2 * m;
}

function DayChart({ day, sessions, trades, domain }: { day: string; sessions: Session[]; trades: Trade[]; domain: [number, number] }) {
  const { data, index, state, dispatch, cursor } = useStore();
  const [ref, width] = useWidth<HTMLDivElement>();
  const [t0, t1] = domain;
  const x = (ms: number) => ML + ((ms - t0) / (t1 - t0)) * (width - ML - MR);
  const inDomain = (ms: number) => ms >= t0 && ms <= t1;

  const model = useMemo(() => {
    const probSegs: [number, number][][] = [];
    const priceSegs: [number, number][][] = [];
    let pMin = Infinity, pMax = -Infinity, qMin = Infinity, qMax = -Infinity;
    for (const s of sessions) {
      const sr = data.series[s.id];
      if (!sr) continue;
      const prob = sr.prob.filter(([ms]) => ms >= t0 - 300_000 && ms <= t1 + 300_000);
      const quotes = sr.quotes.filter(([ms]) => ms >= t0 && ms <= t1);
      const stride = Math.max(1, Math.floor(quotes.length / 900));
      const mids = quotes.filter((_, i) => i % stride === 0).map(([ms, bid, ask]) => [ms, (bid + ask) / 2] as [number, number]);
      for (const [, p] of prob) (pMin = Math.min(pMin, p)), (pMax = Math.max(pMax, p));
      for (const [, v] of mids) (qMin = Math.min(qMin, v)), (qMax = Math.max(qMax, v));
      if (prob.length) probSegs.push([...prob, [Math.min(s.end_ms, t1), prob[prob.length - 1][1]]]);
      if (mids.length) priceSegs.push(mids);
    }
    for (const t of trades) {
      qMin = Math.min(qMin, t.entry_price, t.exit_price);
      qMax = Math.max(qMax, t.entry_price, t.exit_price);
    }
    const span = (lo: number, hi: number) => (hi - lo > 0 ? [lo, hi] : [lo - 0.005, hi + 0.005]);
    const [pLo, pHi] = span(pMin, pMax);
    const [qLo, qHi] = span(qMin, qMax);
    return { probSegs, priceSegs, pLo, pHi, qLo, qHi, hasProb: probSegs.length > 0, hasPrice: priceSegs.length > 0 };
  }, [data, sessions, trades, t0, t1]);

  const yP = (p: number) => TITLE + 4 + ((model.pHi - p) / (model.pHi - model.pLo)) * (CH - TITLE - 10);
  const yQ0 = CH + GAP;
  const yQ = (v: number) => yQ0 + TITLE + 4 + ((model.qHi - v) / (model.qHi - model.qLo)) * (CH - TITLE - 10);
  const height = CH * 2 + GAP + AXIS;

  const stepPath = (seg: [number, number][]) =>
    seg.map(([ms, p], i) => (i ? `H${x(ms).toFixed(1)} V${yP(p).toFixed(1)}` : `M${x(ms).toFixed(1)},${yP(p).toFixed(1)}`)).join(" ");
  const linePath = (seg: [number, number][]) => seg.map(([ms, v], i) => `${i ? "L" : "M"}${x(ms).toFixed(1)},${yQ(v).toFixed(1)}`).join(" ");

  const step = tickStep(t1 - t0);
  const ticks: number[] = [];
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) ticks.push(t);
  const selected = trades.find((t) => t.id === state.tradeId);

  return (
    <div ref={ref} className="min-w-0 flex-1" data-testid={`chart-${day}`}>
      <svg width={width} height={height} className="block">
        <clipPath id={`clip-${day}`}>
          <rect x={ML} y="0" width={Math.max(0, width - ML - MR)} height={height - AXIS} />
        </clipPath>
        {/* frames */}
        <rect x={ML} y="0" width={width - ML - MR} height={CH} fill="rgba(5,10,19,0.55)" stroke="#24445F" strokeWidth="0.8" />
        <rect x={ML} y={yQ0} width={width - ML - MR} height={CH} fill="rgba(5,10,19,0.55)" stroke="#24445F" strokeWidth="0.8" />
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1="0" y2={height - AXIS} stroke="#24445F" strokeWidth="0.6" strokeDasharray="2 4" />
            <text x={x(t)} y={height - 4} textAnchor="middle" className="mono" fontSize="10.5" fill="#91A7BC">
              {kstHm(t)}
            </text>
          </g>
        ))}
        <text x={ML + 6} y="13" fontSize="10" fontWeight="700" letterSpacing="1" fill="#00D8FF">
          {dayLabel(day)} · POLYMARKET P(DEM SENATE)
        </text>
        <text x={ML + 6} y={yQ0 + 13} fontSize="10" fontWeight="700" letterSpacing="1" fill="#EDF6FF">
          MCLZ26 MID · USD/bbl
        </text>
        {model.hasProb && (
          <g className="mono" fontSize="10" fill="#91A7BC" textAnchor="end">
            <text x={ML - 5} y={yP(model.pHi) + 4}>{(model.pHi * 100).toFixed(1)}%</text>
            <text x={ML - 5} y={yP(model.pLo) + 3}>{(model.pLo * 100).toFixed(1)}%</text>
          </g>
        )}
        {model.hasPrice && (
          <g className="mono" fontSize="10" fill="#91A7BC" textAnchor="end">
            <text x={ML - 5} y={yQ(model.qHi) + 4}>{model.qHi.toFixed(2)}</text>
            <text x={ML - 5} y={yQ(model.qLo) + 3}>{model.qLo.toFixed(2)}</text>
          </g>
        )}
        {!model.hasProb && (
          <text x={(width + ML) / 2} y={CH / 2 + 4} textAnchor="middle" className="mono" fontSize="11" fill="#5F7890">
            NOT RECORDED
          </text>
        )}

        <g clipPath={`url(#clip-${day})`}>
          {selected && (
            <rect
              x={x(selected.signal.created_ms)}
              y="0"
              width={Math.max(2, x(selected.completed_ms) - x(selected.signal.created_ms))}
              height={height - AXIS}
              fill="rgba(0,216,255,0.10)"
              stroke="rgba(0,216,255,0.45)"
              strokeWidth="0.8"
            />
          )}
          {model.probSegs.map((seg, i) => (
            <path key={i} d={stepPath(seg)} fill="none" stroke="#00D8FF" strokeWidth="1.5" />
          ))}
          {model.priceSegs.map((seg, i) => (
            <path key={i} d={linePath(seg)} fill="none" stroke="#C9D9E8" strokeWidth="1.1" />
          ))}

          {/* trade markers */}
          {trades.map((t) => {
            const sel = t.id === state.tradeId;
            const j = t.judgment_id ? index.judgments.get(t.judgment_id) : null;
            const buy = t.side === "LONG";
            const ex = x(t.entry.fill_ms), ey = yQ(t.entry_price), cx = x(t.exit.fill_ms), cy = yQ(t.exit_price);
            const pnlHex = t.net_usd >= 0 ? "#2FE3AC" : "#FF6075";
            return (
              <g key={t.id} style={{ cursor: "pointer" }} onClick={() => dispatch({ type: "SELECT_TRADE", id: t.id })} data-marker={t.label}>
                <title>{`${t.label} ${buy ? "BUY" : "SELL"} ${t.entry_price.toFixed(2)} → CLOSE ${t.exit_price.toFixed(2)} · ${usd(t.net_usd)}`}</title>
                {/* signal on probability */}
                <circle cx={x(t.signal.created_ms)} cy={yP(t.signal.p)} r={sel ? 5 : 3.5} fill="#00D8FF" stroke="#050A13" strokeWidth="1" />
                <text x={x(t.signal.created_ms)} y={Math.max(TITLE + 9, yP(t.signal.p) - 7)} textAnchor="middle" className="mono" fontSize="10" fontWeight="700" fill={sel ? "#EDF6FF" : "#91A7BC"} stroke="#050A13" strokeWidth="3" paintOrder="stroke">
                  {t.label}
                </text>
                {/* entry → close on price */}
                <line x1={ex} y1={ey} x2={cx} y2={cy} stroke={pnlHex} strokeWidth={sel ? 2 : 1.2} />
                <path
                  d={buy ? `M${ex},${ey - 6} L${ex + 5},${ey + 4} L${ex - 5},${ey + 4} Z` : `M${ex},${ey + 6} L${ex + 5},${ey - 4} L${ex - 5},${ey - 4} Z`}
                  fill={buy ? "#2FE3AC" : "#FF6075"}
                  stroke="#050A13"
                  strokeWidth="0.8"
                />
                <path d={`M${cx - 4},${cy - 4} L${cx + 4},${cy + 4} M${cx + 4},${cy - 4} L${cx - 4},${cy + 4}`} stroke="#EDF6FF" strokeWidth="1.6" />
                {/* LLM marker */}
                {j && (
                  <g
                    transform={`translate(${x(j.completed_ms ?? t.signal.created_ms)},${CH - 7})`}
                    onClick={(ev) => {
                      ev.stopPropagation();
                      dispatch({ type: "SELECT_JUDGMENT", id: j.id });
                    }}
                  >
                    <title>{`LLM ${j.status === "OK" ? j.semantic_decision : j.status}`}</title>
                    <rect x="-4.5" y="-4.5" width="9" height="9" transform="rotate(45)" fill={TONE_HEX[j.status === "OK" ? decisionTone(j.semantic_decision) : "gray"]} stroke="#050A13" strokeWidth="1" />
                  </g>
                )}
              </g>
            );
          })}
          {cursor && inDomain(cursor.ts_ms) && (
            <line x1={x(cursor.ts_ms)} x2={x(cursor.ts_ms)} y1="0" y2={height - AXIS} stroke="#EDF6FF" strokeWidth="1" strokeDasharray="3 3" data-testid="cursor-line" />
          )}
        </g>
      </svg>
    </div>
  );
}

export function DecisionTimeline() {
  const { data, state, dispatch, trade, index, cursor } = useStore();
  const zoomTrade = state.zoom === "TRADE" && !!trade;
  const days = zoomTrade ? [trade!.day] : state.day === "ALL" ? index.days : [state.day];

  return (
    <Panel
      title="Decision Timeline"
      testId="timeline"
      className="shrink-0"
      bodyClass="flex flex-col"
      right={
        <>
          {cursor && <ProvBadge p={cursor.provenance} />}
          <div className="flex items-center gap-1" role="group" aria-label="Chart zoom">
            {(["DAY", "TRADE"] as const).map((z) => (
              <button key={z} className="btn mono" aria-pressed={state.zoom === z} disabled={z === "TRADE" && !trade} onClick={() => dispatch({ type: "ZOOM", zoom: z })}>
                {z}
              </button>
            ))}
          </div>
          <span className="mx-1 h-4 w-px bg-line" />
          <ReplayControls />
        </>
      }
    >
      <Sequence />
      <div className="flex items-end gap-2 px-2.5 pb-1.5">
        {days.map((day) => {
          const sessions = data.sessions.filter((s) => s.day === day);
          const trades = data.trades.filter((t) => t.day === day);
          const domain: [number, number] = zoomTrade
            ? [trade!.signal.created_ms - 180_000, trade!.completed_ms + 180_000]
            : [Math.min(...sessions.map((s) => s.start_ms)), Math.max(...sessions.map((s) => s.end_ms))];
          return <DayChart key={`${day}-${state.zoom}`} day={day} sessions={sessions} trades={trades} domain={domain} />;
        })}
      </div>
      <div className="mono flex items-center gap-3 border-t border-line/60 px-2.5 py-1 text-[10.5px] text-mute">
        <span><span className="text-cyan">●</span> SIGNAL</span>
        <span><span className="text-green">▲</span> BUY</span>
        <span><span className="text-red">▼</span> SELL</span>
        <span>✕ CLOSE</span>
        <span><span style={{ color: TONE_HEX.green }}>◆</span> ALLOW</span>
        <span><span style={{ color: TONE_HEX.amber }}>◆</span> ABSTAIN</span>
        <span><span style={{ color: TONE_HEX.red }}>◆</span> VETO</span>
        <span><span style={{ color: TONE_HEX.gray }}>◆</span> SKIPPED</span>
        <span className="ml-auto text-dim">source: probabilities.csv · quotes.csv · events.jsonl — KST</span>
      </div>
    </Panel>
  );
}
