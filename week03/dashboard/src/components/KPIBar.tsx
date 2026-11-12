import type { ReactNode } from "react";
import { useStore } from "../state/store";
import { dayLabel, usd, TONE_HEX, type Tone } from "../lib/format";

function Kpi({
  label,
  value,
  tone,
  sub,
  tip,
  extra,
  testId,
}: {
  label: string;
  value: string;
  tone: Tone;
  sub: ReactNode;
  tip: string;
  extra?: ReactNode;
  testId: string;
}) {
  return (
    <div className="panel flex h-[70px] items-center gap-4 px-4" data-tip={tip} data-testid={testId}>
      <div className="min-w-0 flex-1">
        <div className="label">{label}</div>
        <div className="mono mt-0.5 text-[12px] text-mute">{sub}</div>
      </div>
      {extra}
      <div
        className="mono shrink-0 text-[34px] leading-none font-bold tracking-tight"
        style={{ color: TONE_HEX[tone], textShadow: `0 0 18px ${TONE_HEX[tone]}55` }}
      >
        {value}
      </div>
    </div>
  );
}

/** 거래별 누적 순손익 (실제 9거래) */
function CumulativeSpark() {
  const { data, state, dispatch } = useStore();
  const w = 150;
  const h = 40;
  let cum = 0;
  const points = data.trades.map((t) => ({ t, cum: (cum += t.net_usd) }));
  const min = Math.min(0, ...points.map((p) => p.cum));
  const max = Math.max(0, ...points.map((p) => p.cum));
  const x = (i: number) => 6 + (i * (w - 12)) / (points.length - 1);
  const y = (v: number) => 5 + ((max - v) / (max - min || 1)) * (h - 10);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.cum).toFixed(1)}`).join(" ");
  return (
    <svg width={w} height={h} className="shrink-0" role="img" aria-label="Cumulative net P&L by trade">
      <line x1="4" x2={w - 4} y1={y(0)} y2={y(0)} stroke="#24445F" strokeDasharray="2 3" />
      <path d={path} fill="none" stroke="#FF6075" strokeWidth="1.5" />
      {points.map((p, i) => (
        <circle
          key={p.t.id}
          cx={x(i)}
          cy={y(p.cum)}
          r={state.tradeId === p.t.id ? 4 : 2.5}
          fill={p.t.net_usd >= 0 ? "#2FE3AC" : "#FF6075"}
          stroke={state.tradeId === p.t.id ? "#EDF6FF" : "none"}
          strokeWidth="1.2"
          style={{ cursor: "pointer" }}
          onClick={() => dispatch({ type: "SELECT_TRADE", id: p.t.id })}
        >
          <title>{`${p.t.label} ${usd(p.t.net_usd)} → 누적 ${usd(p.cum)}`}</title>
        </circle>
      ))}
    </svg>
  );
}

export function KPIBar() {
  const { data } = useStore();
  const { totals, llm, order_control: oc } = data.meta;
  const days = Object.keys(totals.trades_by_day).sort();
  const decisions = Object.entries(llm.live_decisions)
    .sort()
    .map(([k, v]) => `${k} ${v}`)
    .join(" · ");
  const frozen = llm.frozen_decisions
    ? Object.entries(llm.frozen_decisions)
        .map(([k, v]) => `${k} ×${v}`)
        .join(", ")
    : "N/A";
  const nov3 = data.trades.filter((t) => !t.link).length;

  return (
    <div className="grid grid-cols-4 gap-2" data-testid="kpi">
      <Kpi
        testId="kpi-trades"
        label="TRADES"
        value={String(totals.round_trips)}
        tone="cyan"
        sub={days.map((d) => `${dayLabel(d)} ×${totals.trades_by_day[d]}`).join(" · ") + " · MCLZ26 1 lot"}
        tip={"NH 해외 모의계좌 왕복 거래 (trade_completed 원장)\n체결·수수료 검증 9/9"}
      />
      <Kpi
        testId="kpi-pnl"
        label="NET P&L"
        value={usd(totals.net_usd)}
        tone={totals.net_usd < 0 ? "red" : "green"}
        sub={`GROSS ${usd(totals.gross_usd)} · FEES $${totals.fees_usd}`}
        tip={days.map((d) => `${dayLabel(d)}  ${usd(totals.net_by_day[d])}`).join("\n") + "\n실제 체결가·확인된 수수료 기준 (USD)"}
        extra={<CumulativeSpark />}
      />
      <Kpi
        testId="kpi-llm"
        label="LLM JUDGMENTS"
        value={String(llm.live_judgments)}
        tone="purple"
        sub={`${decisions} · SKIPPED ${llm.live_skipped}`}
        tip={`11/04 실시간 후보 평가 ${llm.live_candidates}건 중 유효 판단 ${llm.live_judgments}건\n11/03 거래별 LLM 평가: 없음\n사전 Frozen Screening (11/03): ${frozen} · 유효 반복 ${llm.frozen_valid_replicates ?? "N/A"}회 — 거래 매핑 기록 없음\n사후 재평가(RETROSPECTIVE): ${llm.retrospective}건 — 판단 수에 미포함`}
      />
      <Kpi
        testId="kpi-control"
        label="ORDER CONTROL"
        value="QUANT ONLY"
        tone="cyan"
        sub={`LLM→ORDER ${oc.llm_allowed_order_count}/${oc.linked_trades} · ${dayLabel(days[0])} LLM OFF`}
        tip={`모든 주문은 S1 규칙 경로(${oc.route})에서 실행 · LLM 미실행 거래 ${nov3}건\nLLM 판단은 주문을 승인·거절하지 않음 (policy=shadow)\n${oc.gate_rule}`}
      />
    </div>
  );
}
