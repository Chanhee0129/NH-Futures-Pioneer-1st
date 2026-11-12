/**
 * replay.json 의 실제 이벤트(E#####)를 로그 테이블 행으로 분류한다.
 * 이벤트를 새로 만들지 않고, 기록된 이벤트에 표시용 라벨만 붙인다.
 */
import type { Judgment, ReplayData, ReplayEvent, Trade } from "../data/schema";
import { dig, exitWhy, kstDay, llmWhy, skipReason } from "./explain";

export type Source = "QUANT" | "LLM" | "SHADOW" | "NH_DEMO" | "SYSTEM";
export type Group = "signal" | "inference" | "decision" | "order" | "exit" | "system";
export type Tone = "allow" | "veto" | "abstain" | "skipped" | "error" | "long" | "short" | "neutral" | "up" | "down";
export type LlmResult = "ALLOW" | "VETO" | "ABSTAIN";
/**
 * LLM 기록의 종류. 판단 건수는 종류별로 따로 센다.
 * live = 거래 후보에 대한 실시간 모델 응답 · request = 요청 전송 · skipped = 실행 안 됨(시스템 상태)
 * screening = 사전심사 고정 판단 · screening_call = 사전심사 반복 호출 · screening_error = 사전심사 기술 오류
 * posthoc = 사후 재평가
 */
export type LlmKind = "live" | "request" | "skipped" | "screening" | "screening_call" | "screening_error" | "posthoc";
export type Audit = "MISMATCH" | "CONSISTENT" | "UNDETERMINED";

export interface LogRow {
  id: string;
  event: ReplayEvent;
  ts_ms: number;
  day: string;
  source: Source;
  kind: string;
  group: Group;
  result: string;
  tone: Tone;
  context: string;
  llmResult: LlmResult | null;
  llmKind: LlmKind | null;
  /** 프롬프트 규칙 재검증 결과 (대시보드 계산) */
  audit: Audit | null;
  /** 실제 모델 응답(사전심사·사후 포함)이 있는 행 */
  modelOutput: boolean;
  tradeId: string | null;
  tradeLabel: string | null;
  judgmentId: string | null;
  tag: "PRE-TRADE SCREENING" | "POST-HOC" | null;
  /** 세부 시스템 이벤트 (기본 화면에서 숨김) */
  system: boolean;
}

export const GROUP_LABEL: Record<Group, string> = {
  signal: "Signal",
  inference: "Inference",
  decision: "Decision",
  order: "Order",
  exit: "Exit",
  system: "System",
};

const hms = (ms: number) => new Date(ms + 9 * 3600 * 1000).toISOString().slice(11, 19);
const pct = (p: number) => `${(p * 100).toFixed(2).replace(/\.?0+$/, "")}%`;
const signed = (v: number, d = 2) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`;

function decisionTone(d: string | null | undefined): Tone {
  return d === "ALLOW" ? "allow" : d === "VETO" ? "veto" : d === "ABSTAIN" ? "abstain" : "skipped";
}

export function classify(e: ReplayEvent, data: ReplayData, trades: Map<string, Trade>, judgments: Map<string, Judgment>): LogRow {
  const trade = e.trade_id ? (trades.get(e.trade_id) ?? null) : null;
  const judgment = e.judgment_id ? (judgments.get(e.judgment_id) ?? null) : null;
  const base = {
    id: e.id,
    event: e,
    ts_ms: e.ts_ms,
    day: kstDay(e.ts_ms),
    tradeId: e.trade_id,
    tradeLabel: trade?.label ?? null,
    judgmentId: e.judgment_id,
    llmResult: null as LlmResult | null,
    llmKind: null as LlmKind | null,
    audit: null as Audit | null,
    modelOutput: false,
    tag: null as LogRow["tag"],
    system: false,
  };
  const row = (r: Partial<LogRow> & Pick<LogRow, "source" | "kind" | "group" | "result" | "tone" | "context">): LogRow => ({ ...base, ...r });

  switch (e.type) {
    case "QUANT_SIGNAL":
      return row({
        source: "QUANT",
        kind: "SIGNAL",
        group: "signal",
        result: e.status ?? "",
        tone: e.status === "LONG" ? "long" : "short",
        context: trade
          ? `${pct(trade.signal.reference)} → ${pct(trade.signal.p)} (${signed(trade.signal.delta_pp)}%p, 기준 ±${trade.signal.threshold_pp}%p)`
          : e.summary,
      });
    case "ENTRY_ASSESSMENT":
      return row({
        source: "QUANT",
        kind: "ENTRY_CHECK",
        group: "signal",
        result: e.status ?? "",
        tone: "neutral",
        context: e.status === "PASS" ? "진입 차단 사유 없음 → 주문 진행" : e.summary.replace("blockers: ", ""),
        system: e.status !== "PASS",
      });
    case "REFERENCE_SET":
    case "REFERENCE_RESET":
      return row({ source: "QUANT", kind: e.type === "REFERENCE_SET" ? "REFERENCE" : "REFERENCE_RESET", group: "system", result: e.status ?? "", tone: "neutral", context: e.summary, system: true });
    case "LLM_REQUEST":
      if (e.status === "PENDING")
        return row({ source: "LLM", kind: "LLM_REQUEST", group: "inference", result: "SENT", tone: "neutral", llmKind: "request", context: `후보 #${String(dig(e.payload, "candidate", "id") ?? "?")} 입력 고정 · Qwen 호출` });
      return row({
        source: "LLM",
        kind: "SKIPPED",
        group: "inference",
        result: e.status ?? "SKIPPED",
        tone: "skipped",
        llmKind: "skipped",
        context: `실행 안 됨 · ${judgment ? skipReason(judgment) : (e.status ?? "")}`,
      });
    case "LLM_RESPONSE": {
      const ok = judgment?.status === "OK";
      return row({
        source: "LLM",
        kind: "LLM_RESPONSE",
        group: "inference",
        result: ok ? (judgment!.semantic_decision ?? "") : (e.status ?? "ERROR"),
        tone: ok ? decisionTone(judgment!.semantic_decision) : "error",
        llmResult: ok ? (judgment!.semantic_decision as LlmResult) : null,
        llmKind: ok ? "live" : "screening_error",
        audit: ok ? audit(data, judgment!) : null,
        modelOutput: ok,
        context: ok ? (judgment!.reason ?? "") : e.summary,
      });
    }
    case "LLM_REPLAY":
      return row({
        source: "LLM",
        kind: "POST_HOC",
        group: "inference",
        result: e.status ?? "",
        tone: decisionTone(e.status),
        llmResult: e.status as LlmResult,
        llmKind: "posthoc",
        audit: judgment ? audit(data, judgment) : null,
        modelOutput: true,
        tag: "POST-HOC",
        context: `사후 재평가 · 주문 0건 · ${judgment?.reason ?? ""}`,
      });
    case "SCREENING_COMPLETED": {
      const hyp = judgment?.proposed_hypothesis ?? "";
      const idx = Number(dig(e.payload, "replicate_index") ?? 0) + 1;
      return row({
        source: "LLM",
        kind: "LLM_RESPONSE",
        group: "inference",
        result: e.status ?? "",
        tone: decisionTone(e.status),
        llmKind: "screening_call",
        modelOutput: true,
        tag: "PRE-TRADE SCREENING",
        context: `사전심사 ${hyp === "H_PLUS" ? "H+" : "H−"} 반복 ${idx}/3 · ${String(dig(e.payload, "response", "reason") ?? "")}`,
      });
    }
    case "SCREENING_INVALID":
      return row({
        source: "LLM",
        kind: "ERROR",
        group: "inference",
        result: e.status ?? "ERROR",
        tone: "error",
        llmKind: "screening_error",
        tag: "PRE-TRADE SCREENING",
        context: `사전심사 technical_v1 — ${String(dig(e.payload, "error_code") ?? "검증 실패")} (판단으로 사용 안 함)`,
      });
    case "DECISION_FROZEN":
      return row({
        source: "LLM",
        kind: "DECISION",
        group: "decision",
        result: e.status ?? "",
        tone: decisionTone(e.status),
        llmResult: e.status as LlmResult,
        llmKind: "screening",
        audit: judgment ? audit(data, judgment) : null,
        tag: "PRE-TRADE SCREENING",
        context: `사전심사 ${judgment?.proposed_hypothesis === "H_PLUS" ? "H+" : "H−"} 3/3 일치 · 판단 고정, 이 시각부터 적용 가능 · 실거래 연결 없음`,
      });
    case "SHADOW_POLICY": {
      const timing = e.status ?? "";
      return row({
        source: "SHADOW",
        kind: "POLICY_MAPPING",
        group: "decision",
        result: timing === "NOT_AVAILABLE" ? "NO JUDGMENT" : timing,
        tone: "neutral",
        context: `ORDER CONTROL: QUANT ONLY · llm_allowed_order=false · 세션 종료 시 trade_links 기록`,
      });
    }
    case "ORDER_SUBMITTED": {
      const exit = e.status === "EXIT";
      const side = Number(dig(e.payload, "side")) > 0 ? "BUY" : "SELL";
      return row({
        source: "NH_DEMO",
        kind: "ORDER",
        group: exit ? "exit" : "order",
        result: "SUBMITTED",
        tone: "neutral",
        context: `${exit ? "청산" : "진입"} 시장가 ${side} 1계약`,
      });
    }
    case "ORDER_ACK":
      return row({ source: "NH_DEMO", kind: "ORDER_ACK", group: "system", result: e.status ?? "", tone: "neutral", context: e.summary, system: true });
    case "FILL":
    case "CLOSE": {
      const p = Number(dig(e.payload, "price"));
      return row({
        source: "NH_DEMO",
        kind: "FILL",
        group: e.type === "CLOSE" ? "exit" : "order",
        result: "FILLED",
        tone: "neutral",
        context: `${e.type === "CLOSE" ? "청산" : "진입"} 체결 ${p.toFixed(2)} · 주문 ${String(dig(e.payload, "order_id") ?? "")}`,
      });
    }
    case "EXIT_TRIGGER": {
      const why = trade ? exitWhy(data, trade) : null;
      let context = `청산 규칙: ${String(dig(e.payload, "reason") ?? "")}`;
      if (why?.markTicks != null && (why.reason === "stop_loss" || why.reason === "take_profit"))
        context = `${why.markSide} ${why.markPrice!.toFixed(2)} → 진입 대비 ${signed(why.markTicks, 0)}틱 (기준 ${why.reason === "stop_loss" ? "−" + why.stopTicks : "+" + why.takeTicks}틱)`;
      else if (why && why.reason === "oil_quote_unavailable")
        context = [
          why.outageEvents.length ? `장애 기록 ${why.outageEvents.length}건 (quote_unavailable)` : "장애 이벤트 기록 없음",
          why.staleQuote && why.quote?.observedMs ? `호가 갱신 지연 관측 (${hms(why.quote.observedMs)} 반복)` : null,
          "기록된 사유 코드",
        ]
          .filter(Boolean)
          .join(" · ");
      return row({ source: "QUANT", kind: "EXIT", group: "exit", result: e.status ?? "", tone: "neutral", context });
    }
    case "RECONCILIATION": {
      const net = trade?.net_usd ?? 0;
      return row({
        source: "NH_DEMO",
        kind: "CLOSED",
        group: "exit",
        result: "CLOSED",
        tone: "neutral",
        context: trade ? `순손익 ${signed(net, 0)} USD (매매 ${signed(trade.gross_usd, 0)}, 수수료 ${trade.fees_usd})` : e.summary,
      });
    }
    case "QUOTE_UNAVAILABLE": {
      const during = data.trades.some((t) => t.entry.fill_ms <= e.ts_ms && t.exit.trigger_ms != null && e.ts_ms <= t.exit.trigger_ms);
      return row({ source: "SYSTEM", kind: "QUOTE_ERROR", group: "system", result: "QUOTE_UNAVAILABLE", tone: "error", context: `실행기 장애 기록 · ${e.summary}`, system: !during });
    }
    case "MARKET_DATA":
    case "ELECTION_DATA":
      return row({ source: "SYSTEM", kind: e.type === "MARKET_DATA" ? "POLYMARKET" : "ELECTION", group: "system", result: e.status ?? "", tone: "neutral", context: e.summary, system: true });
    default:
      return row({ source: "SYSTEM", kind: e.type, group: "system", result: e.status ?? "", tone: "neutral", context: e.summary, system: true });
  }
}

function audit(data: ReplayData, j: Judgment): Audit {
  const w = llmWhy(data, j);
  return w.consistent === false ? "MISMATCH" : w.consistent === true ? "CONSISTENT" : "UNDETERMINED";
}

/** LLM 기록 종류별 건수 — KPI 와 필터가 같은 함수를 쓴다 */
export function llmCounts(rows: LogRow[]) {
  const by = (k: LlmKind) => rows.filter((r) => r.llmKind === k);
  const results = (k: LlmKind) => {
    const out: Record<LlmResult, number> = { ALLOW: 0, VETO: 0, ABSTAIN: 0 };
    for (const r of by(k)) if (r.llmResult) out[r.llmResult]++;
    return out;
  };
  return {
    request: by("request").length,
    live: by("live").length,
    liveResults: results("live"),
    skipped: by("skipped").length,
    screening: by("screening").length,
    screeningCalls: by("screening_call").length,
    screeningErrors: by("screening_error").length,
    screeningResults: results("screening"),
    posthoc: by("posthoc").length,
    posthocResults: results("posthoc"),
    mismatch: rows.filter((r) => r.audit === "MISMATCH" && r.llmKind === "live").length,
  };
}

export function buildLogRows(data: ReplayData): LogRow[] {
  const trades = new Map(data.trades.map((t) => [t.id, t]));
  const judgments = new Map(data.judgments.map((j) => [j.id, j]));
  return data.events.map((e) => classify(e, data, trades, judgments));
}

/** 기본 선택: 대표 거래의 실제 LLM 응답 이벤트 (SKIPPED 는 대표로 고르지 않음) */
export function representativeEventId(data: ReplayData, rows: LogRow[]): string | null {
  const trade = data.trades.find((t) => t.id === data.meta.representative_trade_id);
  const preferred = rows.find((r) => r.event.type === "LLM_RESPONSE" && r.modelOutput && r.tradeId === trade?.id);
  return preferred?.id ?? rows.find((r) => r.modelOutput)?.id ?? rows.find((r) => !r.system)?.id ?? null;
}
