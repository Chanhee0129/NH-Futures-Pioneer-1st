import type { ReactNode } from "react";
import { useStore } from "../state/store";
import { EXIT_LABEL, decisionTone, pp, price, usd } from "../lib/format";
import { Chip, NA, Panel } from "./ui";

function Cell({ children, tip }: { children: ReactNode; tip?: string }) {
  return (
    <div className="mono flex min-w-0 items-center justify-end gap-1 px-2 text-right text-[11.5px] text-ink" data-tip={tip} data-tip-right>
      {children}
    </div>
  );
}

/** S1(실제 주문) 과 S2(LLM Shadow 의견) 비교. S2 는 두 번째 계좌·체결 시스템이 아니다. */
export function OutcomeComparison() {
  const { index, trade, data } = useStore();
  const live = trade?.judgment_id ? (index.judgments.get(trade.judgment_id) ?? null) : null;
  const ok = live?.status === "OK";
  const link = trade?.link ?? null;
  const session = trade ? data.sessions.find((s) => s.id === trade.session_id) : null;
  const note = session?.llm?.comparison_note ?? "S2 가상 체결·손익은 기록되지 않았습니다.";
  // run.py gate 규칙(ALLOW 만 주문)을 기록된 판단에 적용한 사후 계산. 실제로 실행된 적 없음.
  const gate = !live ? null : ok && live.semantic_decision === "ALLOW" ? "PASS" : "BLOCK";

  const rows: { k: string; s1: ReactNode; s2: ReactNode; tip1?: string; tip2?: string }[] = trade
    ? [
        {
          k: "QUANT SIGNAL",
          s1: (
            <>
              {trade.side} <span className="text-cyan">{pp(trade.signal.delta_pp)}</span>
            </>
          ),
          s2: live ? <span className="text-mute">same candidate</span> : <NA />,
          tip2: "S1 후보의 사본을 그대로 평가 (독립 신호 아님)",
        },
        {
          k: "LLM JUDGMENT",
          s1: <span className="text-mute">NOT CONSULTED</span>,
          s2: live ? <Chip tone={ok ? decisionTone(live.semantic_decision) : "gray"}>{ok ? live.semantic_decision : live.status}</Chip> : <NA text="NOT RECORDED" />,
          tip1: "S1 주문 경로는 LLM 결과를 읽지 않음 (policy=shadow)",
        },
        {
          k: "POLICY MAPPING",
          s1: <span className="text-cyan">{link?.entry_route ?? "S1 RULE"}</span>,
          s2: link ? <span>{link.decision_timing.replace("_", " ")}</span> : <NA text="NOT RECORDED" />,
          tip2: link ? `trade_links.json: llm_allowed_order=${link.llm_allowed_order}, llm_approved_entry=${link.llm_approved_entry}` : undefined,
        },
        {
          k: "EXECUTION",
          s1: (
            <>
              {price(trade.entry_price)}→{price(trade.exit_price)}
            </>
          ),
          s2: <span className="text-mute">NO ORDERS</span>,
          tip1: `NH DEMO 체결 · ${EXIT_LABEL[trade.exit_reason] ?? trade.exit_reason}`,
          tip2: "S2는 의견 기록이며 주문·체결이 없음",
        },
        {
          k: "SHADOW ACTION",
          s1: <span className="text-mute">—</span>,
          s2: gate ? (
            <Chip tone="gray" dashed>
              ◐ IF GATE: {gate}
            </Chip>
          ) : (
            <NA />
          ),
          tip2: "RETROSPECTIVE — run.py gate 규칙(ALLOW만 주문)을 기록된 판단에 적용한 계산.\n실제로 실행되지 않았음. gate는 판단 완료 후 새 호가로만 주문.",
        },
        {
          k: "REALIZED P&L",
          s1: <span style={{ color: trade.net_usd >= 0 ? "#2FE3AC" : "#FF6075" }} className="font-bold">{usd(trade.net_usd)}</span>,
          s2: <span className="text-mute">—</span>,
          tip1: `gross ${usd(trade.gross_usd)} − fees $${trade.fees_usd} (fees_verified=${trade.fees_verified})`,
        },
        {
          k: "COUNTERFACTUAL P&L",
          s1: <span className="text-mute">—</span>,
          s2: (
            <Chip tone="gray" dashed>
              NOT ESTIMABLE
            </Chip>
          ),
          tip2: note,
        },
      ]
    : [];

  return (
    <Panel title="Actual vs Shadow" accent="blue" testId="comparison" className="shrink-0">
      <div className="grid grid-cols-[150px_1fr_1fr] border-b border-line/60 py-[4px]">
        <span />
        <div className="px-2 text-right leading-tight" data-tip="Rule-Based Trading — NH 모의계좌 실제 주문" data-tip-right>
          <span className="label !text-[10.5px] whitespace-nowrap !text-cyan">S1 — ACTUAL</span>
        </div>
        <div className="px-2 text-right leading-tight" data-tip={"LLM Semantic Filter — 의견 기록.\n두 번째 계좌·체결 시스템이 아님."} data-tip-right>
          <span className="label !text-[10.5px] whitespace-nowrap !text-purple">S2 — SHADOW</span>
        </div>
      </div>
      {rows.length ? (
        rows.map((r, i) => (
          <div key={r.k} className={`grid h-[20px] grid-cols-[150px_1fr_1fr] items-center ${i % 2 ? "bg-bg/30" : ""}`}>
            <span className="label px-2.5 !text-[10px] whitespace-nowrap">{r.k}</span>
            <Cell tip={r.tip1}>{r.s1}</Cell>
            <Cell tip={r.tip2}>{r.s2}</Cell>
          </div>
        ))
      ) : (
        <div className="mono flex h-[120px] items-center justify-center text-[11.5px] text-dim">거래를 선택하면 비교가 표시됩니다 — 선택한 판단에 연결된 거래 없음</div>
      )}
    </Panel>
  );
}
