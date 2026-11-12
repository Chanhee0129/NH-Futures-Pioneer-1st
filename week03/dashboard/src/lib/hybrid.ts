/**
 * Hybrid Review: 거래(T1–T9)마다 Quant 신호와 LLM 병행 검토를 한 행으로 묶는다.
 * 새 데이터를 만들지 않고 replay.json 의 trades / judgments / events 와 같은 ID 를 쓴다.
 */
import type { Judgment, ReplayData, Trade } from "../data/schema";
import type { Audit, LogRow } from "./events";

export type ReviewStatus = "REVIEWED" | "SKIPPED" | "NOT_RUN";
export type Timing = "BEFORE_ORDER" | "AFTER_ORDER" | "NO_MODEL_OUTPUT" | "NOT_RUN";

export interface HybridRow {
  trade: Trade;
  judgment: Judgment | null;
  status: ReviewStatus;
  decision: string | null;
  completedMs: number | null;
  timing: Timing;
  /** LLM 응답 완료 − 주문 제출 (ms). 음수면 주문 전 */
  lagMs: number | null;
  audit: Audit | null;
  /** 이 거래를 선택할 때 여는 실제 이벤트 ID */
  anchorEventId: string;
  signalEventId: string;
  llmEventId: string | null;
}

export function buildHybridRows(data: ReplayData, rows: LogRow[]): HybridRow[] {
  return data.trades.map((t) => {
    const j = t.judgment_id ? (data.judgments.find((x) => x.id === t.judgment_id) ?? null) : null;
    const signal = rows.find((r) => r.tradeId === t.id && r.event.type === "QUANT_SIGNAL")!;
    const llmRow =
      rows.find((r) => r.tradeId === t.id && r.llmKind === "live") ?? rows.find((r) => r.tradeId === t.id && r.llmKind === "skipped") ?? null;
    const status: ReviewStatus = !j ? "NOT_RUN" : j.status === "OK" ? "REVIEWED" : "SKIPPED";
    const lag = status === "REVIEWED" && j!.completed_ms != null ? j!.completed_ms - t.entry.submitted_ms : null;
    // 시점은 trade_links.json 에 기록된 값을 쓴다 (테스트에서 재계산 값과 일치 확인)
    const recorded = t.link?.decision_timing;
    const timing: Timing =
      status === "NOT_RUN" ? "NOT_RUN" : status === "SKIPPED" ? "NO_MODEL_OUTPUT" : recorded === "BEFORE_ORDER" ? "BEFORE_ORDER" : "AFTER_ORDER";
    return {
      trade: t,
      judgment: j,
      status,
      decision: status === "REVIEWED" ? j!.semantic_decision : null,
      completedMs: status === "REVIEWED" ? j!.completed_ms : null,
      timing,
      lagMs: lag,
      audit: llmRow?.audit ?? null,
      anchorEventId: (status === "NOT_RUN" ? signal : (llmRow ?? signal)).id,
      signalEventId: signal.id,
      llmEventId: llmRow?.id ?? null,
    };
  });
}

export const TIMING_LABEL: Record<Timing, string> = {
  BEFORE_ORDER: "Reviewed Before Order",
  AFTER_ORDER: "Reviewed After Order",
  NO_MODEL_OUTPUT: "No Model Output",
  NOT_RUN: "LLM Not Run",
};

/** Integration Status 문구 (주문 통제 주장 없음) */
export function integrationStatus(h: HybridRow): string[] {
  const first =
    h.timing === "BEFORE_ORDER"
      ? "LLM REVIEWED BEFORE ORDER · SHADOW ONLY"
      : h.timing === "AFTER_ORDER"
        ? "LLM REVIEWED AFTER ORDER · SHADOW ONLY"
        : h.timing === "NO_MODEL_OUTPUT"
          ? "LLM NOT EXECUTED (SKIPPED_DATA) · NO MODEL OUTPUT"
          : "NO LLM REVIEW IN THIS RUN";
  return [first, "ORDER CONTROLLED BY QUANT"];
}
