import { useMemo } from "react";
import { useStore } from "../state/store";
import { CORE_STATE, nodeOfEvent, reachedNodes, tradeEvents, type Hypothesis, type NodeId } from "../state/replay";
import type { Judgment, ReplayEvent, Trade } from "../data/schema";
import {
  EXIT_LABEL,
  TONE_HEX,
  dayLabel,
  decisionTone,
  delta,
  isoMs,
  kstDateTime,
  kstTime,
  kstTimeMs,
  pct,
  pp,
  price,
  usd,
  type Tone,
} from "../lib/format";
import { assessmentTone } from "./StrategyThesis";
import { Chip, Panel } from "./ui";

const W = 1100;
const H = 348;
const NW = 160;
const NH = 72;
const TOP = 24;
const BOT = 196;
const col = (i: number) => 10 + i * 182;
const CORE = { x: col(1) + NW / 2, y: BOT + NH / 2, r: 34 };

type NodeState = "active" | "pending" | "off";

interface NodeView {
  id: NodeId;
  x: number;
  y: number;
  w: number;
  title: string;
  tone: Tone;
  value: string;
  valueTone?: Tone;
  sub: string;
  time?: string;
  state: NodeState;
}

interface EdgeView {
  id: string;
  d: string;
  tone: Tone;
  dashed?: boolean;
  from: NodeId;
  to: NodeId;
  applicable: boolean;
  label?: { x: number; y: number; text: string; sub?: string; anchor?: "start" | "end" };
}

/** unknown JSON 안전 접근 */
function dig(obj: unknown, ...path: string[]): unknown {
  let cur = obj;
  for (const key of path) {
    if (cur == null || typeof cur !== "object") return undefined;
    cur = (cur as Record<string, unknown>)[key];
  }
  return cur;
}

function electionSummary(j: Judgment | null) {
  const election = dig(j?.input, "election");
  if (!election) return null;
  const counts = dig(election, "counts", "state_counts") as Record<string, number> | undefined;
  return {
    usable: dig(election, "usable") === true,
    called: counts?.PROVIDER_CALLED ?? 0,
    leading: counts?.LEADING ?? 0,
    unreported: counts?.UNREPORTED ?? 0,
    receivedMs: isoMs(dig(election, "received_at") as string | undefined),
    chain: (dig(election, "source_chain") as string | undefined) ?? "N/A",
  };
}

function buildNodes(
  trade: Trade | null,
  live: Judgment | null,
  retro: Judgment | null,
  events: ReplayEvent[],
  reached: Set<NodeId>,
): NodeView[] {
  const st = (id: NodeId, applicable: boolean): NodeState => (!applicable ? "off" : reached.has(id) ? "active" : "pending");
  const has = !!trade;
  const gate = events.find((e) => e.type === "ENTRY_ASSESSMENT" && e.status === "PASS");
  const election = electionSummary(live);
  const ok = live?.status === "OK";
  const link = trade?.link ?? null;
  const offText = has ? (trade!.day === "2026-11-03" ? `LLM OFF · ${dayLabel(trade!.day)} run` : "NOT RECORDED") : "—";

  const top: NodeView[] = [
    {
      id: "pm", x: col(0), y: TOP, w: NW, title: "POLYMARKET", tone: "cyan",
      value: has ? `${pct(trade!.signal.reference)} → ${pct(trade!.signal.p)}` : "—",
      sub: "Gamma display · Senate DEM", time: has ? kstTime(trade!.signal.created_ms) : undefined, state: st("pm", has),
    },
    {
      id: "rule", x: col(1), y: TOP, w: NW, title: "S1 RULE", tone: "cyan",
      value: has ? `${pp(trade!.signal.delta_pp)} ▸ ${trade!.side}` : "—",
      sub: has ? `|Δp| ≥ ±${trade!.signal.threshold_pp}pp · signal #${trade!.signal.id}` : "threshold rule",
      time: has ? kstTime(trade!.signal.created_ms) : undefined, state: st("rule", has),
    },
    {
      id: "gate", x: col(2), y: TOP, w: NW, title: "ENTRY CHECK", tone: "cyan",
      value: gate ? "PASS" : has ? "N/A" : "—", valueTone: gate ? "green" : undefined,
      sub: "quote · spread · position", time: gate ? kstTime(gate.ts_ms) : undefined, state: st("gate", has),
    },
    {
      id: "order", x: col(3), y: TOP, w: NW, title: "NH ORDER", tone: "cyan",
      value: has ? `${trade!.side === "LONG" ? "BUY" : "SELL"} ×${trade!.quantity} MKT` : "—",
      sub: has ? `order ${trade!.entry.broker_id} · S1 route` : "S1 route",
      time: has ? kstTime(trade!.entry.submitted_ms) : undefined, state: st("order", has),
    },
    {
      id: "fill", x: col(4), y: TOP, w: NW, title: "FILL · EXIT", tone: "cyan",
      value: has ? `${price(trade!.entry_price)} → ${price(trade!.exit_price)}` : "—",
      sub: has ? (EXIT_LABEL[trade!.exit_reason] ?? trade!.exit_reason.toUpperCase()) : "",
      time: has ? kstTime(trade!.exit.fill_ms) : undefined, state: st("fill", has),
    },
    {
      id: "pnl", x: col(5), y: TOP, w: NW, title: "REALIZED P&L", tone: "cyan",
      value: has ? usd(trade!.net_usd) : "—", valueTone: has ? (trade!.net_usd >= 0 ? "green" : "red") : undefined,
      sub: has ? `gross ${usd(trade!.gross_usd)} · fees $${trade!.fees_usd}` : "",
      time: has ? kstTime(trade!.completed_ms) : undefined, state: st("pnl", has),
    },
  ];

  const bottom: NodeView[] = [
    {
      id: "elec", x: col(0), y: BOT, w: NW, title: "ELECTION", tone: "purple",
      value: election ? (election.usable ? `${election.called} called · ${election.leading} lead` : "UNUSABLE") : offText,
      valueTone: election && !election.usable ? "amber" : undefined,
      sub: election ? (election.usable ? election.chain : "relay age > max_age 300s") : "",
      time: election?.receivedMs ? kstTime(election.receivedMs) : undefined,
      state: st("elec", !!election && election.usable),
    },
    {
      id: "judg", x: col(2), y: BOT, w: NW, title: "JUDGMENT", tone: "purple",
      value: live ? (ok ? (live.semantic_decision ?? "N/A") : live.status) : offText,
      valueTone: live ? (ok ? decisionTone(live.semantic_decision) : "gray") : undefined,
      sub: live ? (ok ? "" : retro ? `◐ retro ${retro.semantic_decision} ${kstTime(retro.completed_ms)}` : "no inference") : "",
      time: ok ? kstTime(live!.completed_ms) : undefined, state: st("judg", !!ok),
    },
    {
      id: "shadow", x: col(3), y: BOT, w: NW * 2 + 22, title: "SHADOW RECORD", tone: "purple",
      value: "", sub: "", time: link ? kstTime(isoMs(link.linked_at)) : undefined, state: st("shadow", !!link),
    },
    {
      id: "cmp", x: col(5), y: BOT, w: NW, title: "OUTCOME COMPARISON", tone: "blue",
      value: has ? "S2 · N/E" : "—", valueTone: "gray",
      sub: has ? "counterfactual not estimable" : "", state: st("cmp", has),
    },
  ];
  return [...top, ...bottom];
}

function buildEdges(trade: Trade | null, live: Judgment | null): EdgeView[] {
  const has = !!trade;
  const ok = live?.status === "OK";
  const usable = electionSummary(live)?.usable ?? false;
  const mid = (TOP + NH + BOT) / 2;
  const h = (i: number, y: number) => `M${col(i) + NW},${y} L${col(i + 1)},${y}`;
  return [
    { id: "pm-rule", d: h(0, TOP + NH / 2), tone: "cyan", from: "pm", to: "rule", applicable: has },
    { id: "rule-gate", d: h(1, TOP + NH / 2), tone: "cyan", from: "rule", to: "gate", applicable: has },
    { id: "gate-order", d: h(2, TOP + NH / 2), tone: "cyan", from: "gate", to: "order", applicable: has },
    { id: "order-fill", d: h(3, TOP + NH / 2), tone: "cyan", from: "order", to: "fill", applicable: has },
    { id: "fill-pnl", d: h(4, TOP + NH / 2), tone: "cyan", from: "fill", to: "pnl", applicable: has },
    {
      id: "rule-llm", d: `M${CORE.x},${TOP + NH} L${CORE.x},${CORE.y - CORE.r - 4}`, tone: "purple", from: "rule", to: "llm",
      applicable: !!live, label: { x: CORE.x + 9, y: mid - 3, text: "candidate copy", sub: "one-way · read-only" },
    },
    { id: "elec-llm", d: `M${col(0) + NW},${CORE.y} L${CORE.x - CORE.r - 4},${CORE.y}`, tone: "purple", from: "elec", to: "llm", applicable: usable },
    { id: "llm-judg", d: `M${CORE.x + CORE.r + 4},${CORE.y} L${col(2)},${CORE.y}`, tone: "purple", from: "llm", to: "judg", applicable: !!ok },
    { id: "judg-shadow", d: h(2, CORE.y), tone: "purple", from: "judg", to: "shadow", applicable: !!ok && !!trade?.link },
    {
      id: "judg-gate", d: `M${col(2) + NW / 2},${BOT} L${col(2) + NW / 2},${TOP + NH}`, tone: "gray", dashed: true, from: "judg", to: "gate",
      applicable: false, label: { x: col(2) + NW / 2 + 12, y: mid - 3, text: "GATE POLICY · NOT ACTIVE", sub: "llm_policy=shadow → no blocker" },
    },
    {
      id: "fill-shadow", d: `M${col(4) + NW / 2},${TOP + NH} L${col(4) + NW / 2},${BOT}`, tone: "blue", from: "fill", to: "shadow",
      applicable: !!trade?.link, label: { x: col(4) + NW / 2 + 9, y: mid - 3, text: "order · fill ledger", sub: "linked after the fact" },
    },
    {
      id: "pnl-cmp", d: `M${col(5) + NW / 2},${TOP + NH} L${col(5) + NW / 2},${BOT}`, tone: "blue", from: "pnl", to: "cmp",
      applicable: has, label: { x: col(5) + NW / 2 + 9, y: mid - 3, text: "realized", sub: "S1 only" },
    },
    { id: "shadow-cmp", d: h(4, CORE.y), tone: "gray", dashed: true, from: "shadow", to: "cmp", applicable: false },
    { id: "frozen-shadow", d: `M540,324 L${col(3) + 84},324 L${col(3) + 84},${BOT + NH}`, tone: "gray", dashed: true, from: "frozen", to: "shadow", applicable: false },
  ];
}

function TradeStrip() {
  const { data, state, dispatch, index } = useStore();
  let lastDay = "";
  return (
    <div className="flex items-center gap-1 border-b border-line/60 px-2.5 py-1.5" role="tablist" aria-label="Trades" data-testid="trade-strip">
      {data.trades.map((t) => {
        const j = t.judgment_id ? index.judgments.get(t.judgment_id) : null;
        const decision = j ? (j.status === "OK" ? j.semantic_decision : "SKIP") : null;
        const selected = state.tradeId === t.id;
        const dim = state.day !== "ALL" && state.day !== t.day;
        const head = t.day !== lastDay;
        lastDay = t.day;
        return (
          <div key={t.id} className="flex min-w-0 flex-1 items-center gap-1">
            {head && <span className="mono shrink-0 px-0.5 text-[10.5px] font-bold text-dim">{dayLabel(t.day)}</span>}
            <button
              role="tab"
              aria-selected={selected}
              data-testid={`trade-${t.label}`}
              onClick={() => dispatch({ type: "SELECT_TRADE", id: t.id })}
              className="mono flex h-[30px] min-w-0 flex-1 items-center justify-center gap-1.5 rounded-[5px] border px-1 text-[11.5px] font-bold transition-colors"
              style={{
                borderColor: selected ? "#00D8FF" : "#24445F",
                background: selected ? "rgba(0,216,255,0.13)" : "rgba(12,23,38,0.8)",
                boxShadow: selected ? "0 0 14px rgba(0,216,255,0.28)" : undefined,
                opacity: dim ? 0.38 : 1,
              }}
              title={`${t.label} · ${kstDateTime(t.signal.created_ms)} KST · ${t.side} · ${usd(t.net_usd)}${decision ? ` · LLM ${decision}` : " · LLM 기록 없음"}`}
            >
              <span className={selected ? "text-cyan" : "text-mute"}>{t.label}</span>
              <span className="text-ink/80">{t.side === "LONG" ? "▲" : "▼"}</span>
              <span style={{ color: t.net_usd >= 0 ? "#2FE3AC" : "#FF6075" }}>{usd(t.net_usd)}</span>
              {decision && (
                <span
                  className="h-[7px] w-[7px] shrink-0 rotate-45"
                  style={{ background: TONE_HEX[decision === "SKIP" ? "gray" : decisionTone(decision)] }}
                />
              )}
            </button>
          </div>
        );
      })}
    </div>
  );
}

export function HybridDecisionGraph() {
  const { index, state, dispatch, trade, judgment, cursor, data } = useStore();
  const live = trade?.judgment_id ? (index.judgments.get(trade.judgment_id) ?? null) : null;
  const retro = trade?.retro_judgment_id ? (index.judgments.get(trade.retro_judgment_id) ?? null) : null;
  const events = useMemo(() => (trade ? tradeEvents(index, trade.id) : []), [index, trade]);
  const reached = useMemo(() => reachedNodes(index, state), [index, state]);
  const nodes = useMemo(() => buildNodes(trade, live, retro, events, reached), [trade, live, retro, events, reached]);
  const edges = useMemo(() => buildEdges(trade, live), [trade, live]);
  const cursorNode = cursor ? nodeOfEvent(cursor) : null;
  const ok = live?.status === "OK";
  const llmReached = reached.has("llm");
  const coreTone: Tone = !live ? "gray" : !llmReached ? "gray" : ok && reached.has("judg") ? decisionTone(live.semantic_decision) : "purple";
  const coreText = !live ? "OFF" : !llmReached ? "IDLE" : !ok ? "SKIP" : reached.has("judg") ? (live.semantic_decision ?? "N/A") : "RUN";
  const frozenList = data.judgments.filter((j) => j.kind === "FROZEN_SCREENING");
  const frozenSelected = judgment?.kind === "FROZEN_SCREENING";
  const link = trade?.link ?? null;
  const lag = ok && trade ? live!.completed_ms! - trade.entry.submitted_ms : null;

  const selectNode = (id: NodeId) => {
    if (id === "frozen") {
      if (frozenList[0]) dispatch({ type: "SELECT_JUDGMENT", id: frozenList[0].id });
      return;
    }
    const target = events.find((e) => nodeOfEvent(e) === id && e.provenance === "RECORDED");
    if (target) dispatch({ type: "SELECT_EVENT", id: target.id });
  };

  const edgeActive = (e: EdgeView) => e.applicable && reached.has(e.from) && reached.has(e.to);
  const coreState = cursor ? (CORE_STATE[cursor.type] ?? cursor.type.replace(/_/g, " ")) : "NO EVENT";

  return (
    <Panel
      title="Hybrid Decision Graph"
      testId="graph"
      className="min-h-0 flex-1"
      bodyClass="flex flex-col"
      right={
        <>
          <span className="label !text-[10px]">CORE STATE</span>
          <Chip tone={cursor?.component.startsWith("LLM") || cursor?.component === "SHADOW" ? "purple" : "cyan"} solid>
            <span data-testid="core-state">{coreState}</span>
          </Chip>
          <span className="mono text-[11.5px] text-mute">{cursor ? `${kstDateTime(cursor.ts_ms)} KST` : ""}</span>
        </>
      }
    >
      <TradeStrip />
      <svg viewBox={`0 0 ${W} ${H}`} className="block min-h-0 w-full flex-1" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Quant and LLM decision flow">
        <defs>
          <filter id="glow" filterUnits="userSpaceOnUse" x="-20" y="-20" width={W + 40} height={H + 40}>
            <feGaussianBlur stdDeviation="3.2" result="b" />
            <feMerge>
              <feMergeNode in="b" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          {(["cyan", "purple", "blue", "gray"] as Tone[]).map((t) => (
            <marker key={t} id={`arrow-${t}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0,0.8 L7,4 L0,7.2 Z" fill={TONE_HEX[t]} />
            </marker>
          ))}
          <radialGradient id="core-fill">
            <stop offset="0%" stopColor="#12304f" />
            <stop offset="100%" stopColor="#071220" />
          </radialGradient>
        </defs>

        {/* lanes */}
        <rect x="2" y={TOP - 19} width={W - 4} height={NH + 27} rx="8" fill="rgba(0,216,255,0.035)" stroke="rgba(0,216,255,0.16)" />
        <rect x="2" y={BOT - 19} width={W - 4} height={NH + 27} rx="8" fill="rgba(172,141,255,0.04)" stroke="rgba(172,141,255,0.18)" />
        {/* edges */}
        {edges.map((e) => {
          const active = edgeActive(e);
          const hex = TONE_HEX[e.tone];
          return (
            <g key={e.id} data-edge={e.id} data-active={active}>
              <path
                d={e.d}
                fill="none"
                stroke={active ? hex : e.dashed ? "#5F7890" : e.applicable ? `${hex}66` : "#24445F"}
                strokeWidth={active ? 2 : 1.4}
                strokeDasharray={e.dashed ? "4 5" : undefined}
                markerEnd={`url(#arrow-${active ? e.tone : "gray"})`}
                filter={active ? "url(#glow)" : undefined}
                opacity={e.dashed ? 0.85 : 1}
              />
              {active && <path d={e.d} fill="none" stroke="#EDF6FF" strokeWidth="1" className="edge-flow" opacity="0.7" />}
              {e.id === "judg-gate" && (
                <g transform={`translate(${col(2) + NW / 2},${(TOP + NH + BOT) / 2})`}>
                  <circle r="8" fill="#050A13" stroke="#5F7890" />
                  <path d="M-3.5,-3.5 L3.5,3.5 M3.5,-3.5 L-3.5,3.5" stroke="#FF6075" strokeWidth="1.6" />
                </g>
              )}
              {e.label && (
                <g>
                  <text x={e.label.x} y={e.label.y} textAnchor={e.label.anchor ?? "start"} className="mono" fontSize="10.5" fontWeight="700" fill={active ? hex : "#91A7BC"}>
                    {e.label.text}
                  </text>
                  {e.label.sub && (
                    <text x={e.label.x} y={e.label.y + 13} textAnchor={e.label.anchor ?? "start"} className="mono" fontSize="10" fill="#5F7890">
                      {e.label.sub}
                    </text>
                  )}
                </g>
              )}
            </g>
          );
        })}

        {/* lane labels */}
        <text x="12" y={TOP - 7} className="mono" fontSize="10.5" fontWeight="700" fill="#00D8FF" letterSpacing="1.2" stroke="#07131f" strokeWidth="5" paintOrder="stroke">
          S1 · ACTUAL — RULE-BASED QUANT
        </text>
        <text x={W - 12} y={TOP - 7} textAnchor="end" className="mono" fontSize="10.5" fontWeight="700" fill="#00D8FF" letterSpacing="1.2" stroke="#07131f" strokeWidth="5" paintOrder="stroke">
          ORDER PATH · NH DEMO
        </text>
        <text x="12" y={BOT - 7} className="mono" fontSize="10.5" fontWeight="700" fill="#AC8DFF" letterSpacing="1.2" stroke="#07131f" strokeWidth="5" paintOrder="stroke">
          S2 · SHADOW — LLM SCREENING
        </text>
        <text x={W - 12} y={BOT - 7} textAnchor="end" className="mono" fontSize="10.5" fontWeight="700" fill="#AC8DFF" letterSpacing="1.2" stroke="#07131f" strokeWidth="5" paintOrder="stroke">
          OPINION PATH · NO ORDER AUTHORITY
        </text>

        {/* nodes */}
        {nodes.map((n) => {
          const hex = TONE_HEX[n.tone];
          const active = n.state === "active";
          const isCursor = cursorNode === n.id;
          return (
            <g
              key={n.id}
              data-node={n.id}
              data-state={n.state}
              transform={`translate(${n.x},${n.y})`}
              style={{ cursor: n.state === "off" ? "default" : "pointer" }}
              opacity={n.state === "off" ? 0.5 : n.state === "pending" ? 0.72 : 1}
              onClick={() => selectNode(n.id)}
            >
              {isCursor && <rect x="-4" y="-4" width={n.w + 8} height={NH + 8} rx="9" fill="none" stroke={hex} strokeWidth="1.5" className="pulse" />}
              <rect
                width={n.w}
                height={NH}
                rx="6"
                fill="#0C1726"
                stroke={active ? hex : "#24445F"}
                strokeWidth={isCursor ? 2 : active ? 1.4 : 1}
                strokeDasharray={n.state === "off" ? "4 4" : undefined}
                filter={isCursor ? "url(#glow)" : undefined}
              />
              <rect width="3" height={NH - 16} x="0" y="8" rx="1.5" fill={active ? hex : "#24445F"} />
              <text x="11" y="17" fontSize="10.5" fontWeight="700" letterSpacing="1.1" fill={active ? "#EDF6FF" : "#91A7BC"}>
                {n.title}
              </text>
              {n.time && (
                <text x={n.w - 9} y="17" textAnchor="end" className="mono" fontSize="10.5" fill="#91A7BC">
                  {n.time}
                </text>
              )}
              {n.id !== "shadow" && (
                <>
                  <text x="11" y="41" className="mono" fontSize={n.value.length > 14 ? 12.5 : 15.5} fontWeight="700" fill={n.valueTone ? TONE_HEX[n.valueTone] : "#EDF6FF"}>
                    {n.value}
                  </text>
                  <text x="11" y="59" fontSize="11" fill="#91A7BC">
                    {n.sub}
                  </text>
                </>
              )}
              {n.id === "judg" && ok && live?.hypotheses && (
                <g transform="translate(11,49)">
                  {(["H_PLUS", "H_MINUS", "H_ZERO"] as Hypothesis[]).map((hId, i) => {
                    const a = live.hypotheses![hId].assessment;
                    const t = TONE_HEX[assessmentTone(a)];
                    const on = state.hypothesis === hId;
                    return (
                      <g
                        key={hId}
                        transform={`translate(${i * 47},0)`}
                        onClick={(ev) => {
                          ev.stopPropagation();
                          dispatch({ type: "HYPOTHESIS", id: hId });
                        }}
                      >
                        <title>{`${hId}: ${a}`}</title>
                        <rect width="43" height="16" rx="3" fill={on ? t : `${t}22`} stroke={t} strokeWidth={on ? 1.5 : 0.8} />
                        <text x="21.5" y="11.5" textAnchor="middle" className="mono" fontSize="10" fontWeight="700" fill={on ? "#050A13" : t}>
                          {["H+", "H−", "H0"][i]} {a === "POSSIBLE" ? "✓" : a === "NOT_REJECTED" ? "∅" : a === "CONTRADICTED" ? "✕" : "?"}
                        </text>
                      </g>
                    );
                  })}
                </g>
              )}
              {n.id === "shadow" &&
                (link ? (
                  <g className="mono">
                    {[
                      { k: "TIMING", v: link.decision_timing.replace("_", " "), s: lag != null ? `LLM ${delta(lag)} vs order` : "no judgment", t: link.decision_timing === "BEFORE_ORDER" ? "#AC8DFF" : link.decision_timing === "AFTER_ORDER" ? "#FFB84D" : "#91A7BC" },
                      { k: "ENTRY ROUTE", v: link.entry_route, s: "rule-based", t: "#00D8FF" },
                      { k: "LLM → ORDER", v: String(link.llm_allowed_order).toUpperCase(), s: "llm_allowed_order", t: "#EDF6FF" },
                    ].map((f, i) => (
                      <g key={f.k} transform={`translate(${11 + i * 112},0)`}>
                        <text y="32" fontSize="9.5" fontWeight="700" letterSpacing="0.9" fill="#5F7890">
                          {f.k}
                        </text>
                        <text y="48" fontSize="13" fontWeight="700" fill={f.t}>
                          {f.v}
                        </text>
                        <text y="62" fontSize="9.5" fill="#91A7BC">
                          {f.s}
                        </text>
                      </g>
                    ))}
                  </g>
                ) : (
                  <text x="11" y="44" className="mono" fontSize="13" fontWeight="700" fill="#91A7BC">
                    {trade ? (trade.day === "2026-11-03" ? `NOT RECORDED · LLM OFF (${dayLabel(trade.day)})` : "NOT RECORDED") : "—"}
                  </text>
                ))}
            </g>
          );
        })}

        {/* AI core = LLM screening node */}
        <g
          data-node="llm"
          data-state={!live ? "off" : llmReached ? "active" : "pending"}
          transform={`translate(${CORE.x},${CORE.y})`}
          opacity={!live ? 0.5 : 1}
          style={{ cursor: live ? "pointer" : "default" }}
          onClick={() => selectNode("llm")}
        >
          {cursorNode === "llm" && <circle r={CORE.r + 4} fill="none" stroke={TONE_HEX.purple} strokeWidth="1.5" className="pulse" />}
          <circle r={CORE.r} fill="none" stroke={TONE_HEX[coreTone]} strokeWidth="1" opacity="0.35" />
          <g className={llmReached ? "core-ring-a" : undefined}>
            <circle r={CORE.r} fill="none" stroke={TONE_HEX[coreTone]} strokeWidth="2" strokeDasharray="38 18 8 18" strokeLinecap="round" />
          </g>
          <g className={llmReached ? "core-ring-b" : undefined}>
            <circle r={CORE.r - 7} fill="none" stroke="#00D8FF" strokeWidth="1.2" strokeDasharray="3 7" opacity="0.8" />
          </g>
          <circle r={CORE.r - 13} fill="url(#core-fill)" stroke={TONE_HEX[coreTone]} strokeWidth="1" filter={llmReached ? "url(#glow)" : undefined} />
          <text textAnchor="middle" y="4" className="mono" fontSize={coreText.length > 5 ? 8.5 : 10.5} fontWeight="700" fill={TONE_HEX[coreTone]}>
            {coreText}
          </text>
          <text textAnchor="middle" y={CORE.r + 15} fontSize="10.5" fontWeight="700" letterSpacing="1.1" fill={live ? "#EDF6FF" : "#91A7BC"}>
            LLM SCREENING
          </text>
          <text textAnchor="middle" y={CORE.r + 28} className="mono" fontSize="10" fill="#91A7BC">
            {live ? (ok ? `qwen3:8b · ${(live.latency_ms! / 1000).toFixed(2)}s · ${kstTimeMs(live.started_ms).slice(0, 8)}` : `qwen3:8b · ${live.status}`) : "qwen3:8b · not run"}
          </text>
        </g>

        {/* frozen pre-trade screening */}
        <g
          data-node="frozen"
          transform="translate(10,304)"
          style={{ cursor: "pointer" }}
          onClick={() => selectNode("frozen")}
          opacity={data.frozen.available ? 1 : 0.5}
        >
          <rect width="530" height="40" rx="6" fill="#0C1726" stroke={frozenSelected ? "#AC8DFF" : "#24445F"} strokeWidth={frozenSelected ? 1.6 : 1} strokeDasharray={frozenSelected ? undefined : "4 4"} filter={frozenSelected ? "url(#glow)" : undefined} />
          <text x="11" y="16" fontSize="10.5" fontWeight="700" letterSpacing="1.1" fill="#EDF6FF">
            PRE-TRADE FROZEN SCREENING
          </text>
          <text x="519" y="16" textAnchor="end" className="mono" fontSize="10.5" fill="#91A7BC">
            {data.frozen.available ? `applicable ${kstDateTime(data.frozen.applicable_ms)} KST` : "NOT AVAILABLE"}
          </text>
          <text x="11" y="32" className="mono" fontSize="11.5" fontWeight="700">
            {frozenList.map((f, i) => (
              <tspan key={f.id} fill={TONE_HEX[decisionTone(f.semantic_decision)]}>
                {i ? "  ·  " : ""}
                {f.proposed_hypothesis === "H_PLUS" ? "H+" : "H−"} {f.semantic_decision} 3/3
              </tspan>
            ))}
            <tspan fill="#91A7BC">
              {"   "}
              {trade?.frozen
                ? trade.frozen.temporal === "ELIGIBLE_IN_TIME"
                  ? `◐ ${trade.label}: IN TIME · NO RECORDED MAPPING`
                  : `◐ ${trade.label}: POST-HOC ONLY (signal before freeze)`
                : "separate experiment"}
            </tspan>
          </text>
        </g>
        <text x={col(3) + 92} y="320" className="mono" fontSize="10" fill="#5F7890">
          no recorded mapping
        </text>

        {/* legend */}
        <g transform="translate(832,316)" className="mono" fontSize="10" fill="#91A7BC">
          <line x1="0" x2="22" y1="0" y2="0" stroke="#00D8FF" strokeWidth="2" />
          <text x="27" y="3.5">recorded flow</text>
          <line x1="118" x2="140" y1="0" y2="0" stroke="#5F7890" strokeWidth="1.4" strokeDasharray="4 5" />
          <text x="145" y="3.5">shadow / inactive</text>
          <line x1="0" x2="22" y1="17" y2="17" stroke="#24445F" strokeWidth="1.4" />
          <text x="27" y="20.5">no record</text>
          <rect x="118" y="10" width="22" height="13" rx="3" fill="none" stroke="#EDF6FF" strokeWidth="1.4" />
          <text x="145" y="20.5">current event</text>
        </g>
      </svg>
    </Panel>
  );
}
