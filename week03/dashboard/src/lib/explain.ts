/**
 * 판단 로그의 행(row)과 "왜 이런 판단을 했나"를 기록에서 계산한다.
 *
 * 원칙
 * - 화면에 나오는 값은 모두 replay.json(원본 로그에서 파싱)에서 읽는다.
 * - "규칙 대조"는 프롬프트/코드에 적힌 규칙 문장을 기록된 출력값에 적용한 대시보드 계산이다.
 *   모델의 사고 과정이 아니며, 화면에도 그렇게 표기한다.
 */
import type { Judgment, ReplayData, ReplayEvent, Trade } from "../data/schema";


const KST = 9 * 3600 * 1000;
export const kstDay = (ms: number) => new Date(ms + KST).toISOString().slice(0, 10);

export function dig(obj: unknown, ...path: string[]): unknown {
  let cur = obj;
  for (const key of path) {
    if (cur == null || typeof cur !== "object") return undefined;
    cur = (cur as Record<string, unknown>)[key];
  }
  return cur;
}


export const EXIT_KO: Record<string, string> = {
  stop_loss: "손절",
  take_profit: "익절",
  oil_quote_unavailable: "호가 미확인 청산 (사유 코드)",
  maximum_holding: "최대 보유시간",
  political_probability_returned_to_reference: "확률 기준 복귀",
  session_end_or_stop: "종료·중단",
};

export function judgmentLabel(j: Judgment): string {
  return j.status === "OK" ? (j.semantic_decision ?? "N/A") : j.status === "SKIPPED_DATA" ? "생략" : j.status;
}

/* ------------------------------------------------------------------ quotes */

export interface QuotePoint {
  /** quotes.csv received_at (클라이언트 수신 시각) */
  ms: number;
  bid: number;
  ask: number;
  /** quotes.csv observed_at (호가 자체의 시각) */
  observedMs: number | null;
  /** 직전 기록의 observed_at — 같으면 호가가 갱신되지 않은 것 */
  prevObservedMs: number | null;
}

/** ms 시점까지 기록된 마지막 호가 (quotes.csv) */
export function quoteAt(data: ReplayData, sessionId: string, ms: number): QuotePoint | null {
  const quotes = data.series[sessionId]?.quotes;
  if (!quotes?.length) return null;
  let lo = 0;
  let hi = quotes.length - 1;
  if (quotes[0][0] > ms) return null;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (quotes[mid][0] <= ms) lo = mid;
    else hi = mid - 1;
  }
  const [qms, bid, ask, observed] = quotes[lo];
  return { ms: qms, bid, ask, observedMs: observed ?? null, prevObservedMs: lo > 0 ? (quotes[lo - 1][3] ?? null) : null };
}

const ticks = (v: number) => Math.round(v / 0.01);

/* ------------------------------------------------------------------ entry (S1) */

export interface EntryWhy {
  referenceP: number;
  referenceAtMs: number | null;
  referenceGeneration: number | null;
  observedP: number;
  observedAtMs: number;
  deltaPp: number;
  thresholdPp: number;
  side: "LONG" | "SHORT";
  gate: { ms: number; blockers: string[] } | null;
  quote: (QuotePoint & { spreadTicks: number }) | null;
  maxSpreadTicks: number | null;
  config: Record<string, unknown>;
}

export function entryWhy(data: ReplayData, trade: Trade): EntryWhy {
  const session = data.sessions.find((s) => s.id === trade.session_id);
  const gen = trade.signal.reference_generation ?? null;
  const refEvent = data.events.find(
    (e) => e.type === "REFERENCE_SET" && e.session_id === trade.session_id && dig(e.payload, "reference_generation") === gen,
  );
  const gateEvent = data.events.find((e) => e.type === "ENTRY_ASSESSMENT" && e.trade_id === trade.id && e.status === "PASS");
  const q = gateEvent ? quoteAt(data, trade.session_id, gateEvent.ts_ms) : null;
  return {
    referenceP: trade.signal.reference,
    referenceAtMs: refEvent ? Date.parse(String(dig(refEvent.payload, "reference_at") ?? refEvent.ts_utc)) : null,
    referenceGeneration: gen,
    observedP: trade.signal.p,
    observedAtMs: trade.signal.created_ms,
    deltaPp: trade.signal.delta_pp,
    thresholdPp: trade.signal.threshold_pp,
    side: trade.side,
    gate: gateEvent ? { ms: gateEvent.ts_ms, blockers: (dig(gateEvent.payload, "blockers") as string[]) ?? [] } : null,
    quote: q ? { ...q, spreadTicks: ticks(q.ask - q.bid) } : null,
    maxSpreadTicks: (session?.config.max_spread_ticks as number | undefined) ?? null,
    config: session?.config ?? {},
  };
}

/* ------------------------------------------------------------------ exit (S1) */

export interface ExitWhy {
  reason: string;
  triggerMs: number;
  /** run.py manage(): 롱은 bid, 숏은 ask 로 평가 */
  markSide: "bid" | "ask";
  quote: QuotePoint | null;
  markPrice: number | null;
  markTicks: number | null;
  stopTicks: number | null;
  takeTicks: number | null;
  realizedTicks: number;
  outageEvents: ReplayEvent[];
  /** 트리거 직전 호가의 observed_at 이 그 전 기록과 같음 (갱신 없음) */
  staleQuote: boolean;
  /** 트리거 시점 기준 직전 호가 observed_at 경과 초 */
  staleAgeSec: number | null;
  holdMs: number;
}

export function exitWhy(data: ReplayData, trade: Trade): ExitWhy | null {
  const triggerMs = trade.exit.trigger_ms;
  if (triggerMs == null) return null;
  const session = data.sessions.find((s) => s.id === trade.session_id);
  const sideSign = trade.side === "LONG" ? 1 : -1;
  const markSide = trade.side === "LONG" ? "bid" : "ask";
  const q = quoteAt(data, trade.session_id, triggerMs);
  const markPrice = q ? q[markSide] : null;
  const outageEvents = data.events.filter(
    (e) => e.type === "QUOTE_UNAVAILABLE" && e.session_id === trade.session_id && e.ts_ms >= trade.entry.fill_ms && e.ts_ms <= triggerMs,
  );
  return {
    reason: trade.exit_reason,
    triggerMs,
    markSide,
    quote: q,
    markPrice,
    markTicks: markPrice == null ? null : ticks((markPrice - trade.entry_price) * sideSign),
    stopTicks: (session?.config.stop_ticks as number | undefined) ?? null,
    takeTicks: (session?.config.take_ticks as number | undefined) ?? null,
    realizedTicks: ticks((trade.exit_price - trade.entry_price) * sideSign),
    outageEvents,
    staleQuote: !!q && q.observedMs != null && q.observedMs === q.prevObservedMs,
    staleAgeSec: q?.observedMs != null ? (triggerMs - q.observedMs) / 1000 : null,
    holdMs: trade.exit.fill_ms - trade.entry.fill_ms,
  };
}

/* ------------------------------------------------------------------ LLM */

export interface Check {
  label: string;
  want: string;
  got: string;
  pass: boolean;
}

export interface LlmWhy {
  promptText: string | null;
  promptSource: string | null;
  promptVerified: boolean | null;
  ruleSentences: string[];
  proposedDirection: string | null;
  allow: Check[];
  veto: Check[];
  abstain: Check[];
  vetoComputable: boolean;
  expected: "ALLOW" | "VETO" | "ABSTAIN" | "NOT_DETERMINED" | null;
  expectedNote: string;
  consistent: boolean | null;
  flags: string[];
}

function sentences(text: string): string[] {
  return text
    .replace(/\n+/g, " ")
    .split(/(?<=\.)\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

const norm = (s: string) => s.toLowerCase().replace(/[_\-]+/g, " ").replace(/[^a-z0-9 ]+/g, " ").replace(/\s+/g, " ").trim();

function promptFor(data: ReplayData, j: Judgment) {
  if (j.kind === "FROZEN_SCREENING") {
    return { text: data.frozen.prompt ?? null, source: data.frozen.prompt_source ?? null, verified: data.frozen.prompt_hash_verified ?? null };
  }
  const session = data.sessions.find((s) => s.id === j.session_id);
  const llm = session?.llm;
  return {
    text: llm?.prompt ?? null,
    source: session ? `${session.source_files.manifest} · llm_prompt` : null,
    verified: llm?.prompt_sha256 && j.prompt_sha256 ? llm.prompt_sha256 === j.prompt_sha256 : null,
  };
}

/** 프롬프트가 지정한 불확실성 5개 항목 ("in order: a; b; …" 또는 "a, b, …") */
function prescribedUncertainties(prompt: string): string[] {
  const m = prompt.match(/uncertainties in order:\s*([^.]+)\./i);
  if (!m) return [];
  return m[1].split(/;|,/).map((s) => norm(s)).filter(Boolean);
}

export function llmWhy(data: ReplayData, j: Judgment): LlmWhy {
  const prompt = promptFor(data, j);
  const text = prompt.text ?? "";
  const all = sentences(text);
  const ok = j.status === "OK";
  const h = j.hypotheses;
  const dir = j.transmission_direction ?? "N/A";
  const plaus = j.economic_plausibility ?? "N/A";
  const horizon = j.horizon_assessment ?? "N/A";
  const flags: string[] = [];
  let allow: Check[] = [];
  let veto: Check[] = [];
  let abstain: Check[] = [];
  let vetoComputable = true;
  let ruleSentences: string[] = [];
  let proposedDirection: string | null = null;
  let expected: LlmWhy["expected"] = null;
  let expectedNote = "";

  if (j.kind === "FROZEN_SCREENING") {
    ruleSentences = all.filter((s) => /=>\s*ABSTAIN|ALLOW requires|VETO needs/.test(s));
    proposedDirection = (dig(j.input, "proposed_direction") as string | undefined) ?? null;
    if (ok && h) {
      allow = [
        { label: "제안 방향이 명확", want: proposedDirection ?? "N/A", got: dir, pass: dir === proposedDirection },
        { label: "판단 기간 부합", want: "COMPATIBLE", got: horizon, pass: horizon === "COMPATIBLE" },
      ];
      abstain = [
        { label: "양쪽 경로 모두 가능", want: "H+·H− 모두 POSSIBLE", got: `${h.H_PLUS.assessment} · ${h.H_MINUS.assessment}`, pass: h.H_PLUS.assessment === "POSSIBLE" && h.H_MINUS.assessment === "POSSIBLE" },
        { label: "방향 모호", want: "AMBIGUOUS", got: dir, pass: dir === "AMBIGUOUS" },
        { label: "기간 미확립", want: "NOT_ESTABLISHED", got: horizon, pass: horizon === "NOT_ESTABLISHED" },
      ];
      vetoComputable = false;
      if (allow.every((c) => c.pass)) expected = "ALLOW";
      else if (abstain.some((c) => c.pass)) expected = "ABSTAIN";
      else {
        expected = "NOT_DETERMINED";
        expectedNote = "ALLOW 조건 미충족. ABSTAIN 문장의 조건에도 해당하지 않고, VETO(반대 메커니즘 우세·의미 모순)는 출력 필드로 판정할 수 없음";
      }
    }
  } else {
    ruleSentences = all.filter((s) => /^ALLOW (only|requires)|VETO (for|requires)|^Opposite-path VETO|^ABSTAIN if/.test(s));
    const side = (dig(j.input, "proposed_side") as string | undefined) ?? j.proposed_side ?? null;
    proposedDirection = side === "LONG" ? "POSITIVE" : side === "SHORT" ? "NEGATIVE" : null;
    const opposite = proposedDirection === "POSITIVE" ? "NEGATIVE" : proposedDirection === "NEGATIVE" ? "POSITIVE" : null;
    if (ok && h) {
      allow = [
        { label: "H+ 경로 가능", want: "POSSIBLE", got: h.H_PLUS.assessment, pass: h.H_PLUS.assessment === "POSSIBLE" },
        { label: `제안 방향 (${side ?? "N/A"})과 같은 반응`, want: proposedDirection ?? "N/A", got: dir, pass: dir === proposedDirection },
        { label: "경제적 개연성", want: "IMPLAUSIBLE 아님", got: plaus, pass: plaus !== "IMPLAUSIBLE" },
        { label: "판단 기간", want: "INCOMPATIBLE 아님", got: horizon, pass: horizon !== "INCOMPATIBLE" },
      ];
      veto = [
        { label: "관계 자체가 비개연적", want: "IMPLAUSIBLE", got: plaus, pass: plaus === "IMPLAUSIBLE" },
        { label: "기간이 명백히 맞지 않음", want: "INCOMPATIBLE", got: horizon, pass: horizon === "INCOMPATIBLE" },
        { label: "반대 경로 우세", want: `H− POSSIBLE · ${opposite ?? "N/A"}`, got: `${h.H_MINUS.assessment} · ${dir}`, pass: h.H_MINUS.assessment === "POSSIBLE" && dir === opposite },
      ];
      expected = allow.every((c) => c.pass) ? "ALLOW" : veto.some((c) => c.pass) ? "VETO" : "ABSTAIN";
      if (expected === "VETO" && j.semantic_decision === "ABSTAIN")
        expectedNote = "프롬프트는 '기간 불일치(INCOMPATIBLE)'를 VETO 사유로 적었지만 모델은 ABSTAIN을 반환";
      if (j.semantic_decision === "ALLOW" && h.H_PLUS.assessment === "POSSIBLE" && h.H_MINUS.assessment === "POSSIBLE")
        flags.push("H+·H− 모두 POSSIBLE — 프롬프트는 ALLOW에 '반대 경로보다 상대적으로 강할 것'을 요구하지만 출력에 비교 근거가 없음");
    }
  }

  if (ok && h) {
    // 입력 문장을 그대로 반복했는지
    const inputText = norm(JSON.stringify(dig(j.input, "oil") ?? dig(j.input, "hypotheses") ?? ""));
    const echoed = (["H_PLUS", "H_MINUS", "H_ZERO"] as const).filter((k) => {
      const reason = norm(h[k].reason);
      return reason.length > 12 && inputText.includes(reason);
    });
    if (echoed.length)
      flags.push(`${echoed.map((k) => ({ H_PLUS: "H+", H_MINUS: "H−", H_ZERO: "H0" })[k]).join("·")} 사유가 입력으로 준 가설 문장과 같음 — 새 근거 없음`);
    const same = j.hypotheses && new Set([h.H_PLUS.reason, h.H_MINUS.reason, h.H_ZERO.reason]).size === 1;
    if (same) flags.push("H+·H−·H0 사유가 모두 같은 한 문장");
    const prescribed = prescribedUncertainties(text);
    const got = (j.main_uncertainties ?? []).map(norm);
    if (prescribed.length && got.length === prescribed.length && got.every((u, i) => u === prescribed[i]))
      flags.push("불확실성 5개가 프롬프트가 지정한 항목명 그대로 — 구체적 내용 없음");
    if (/korean/i.test(text) && j.reason && !/[가-힣]/.test(j.reason)) flags.push("프롬프트는 한국어 사유를 요구했으나 영어로 응답");
  }

  const consistent = expected && expected !== "NOT_DETERMINED" && ok ? expected === j.semantic_decision : null;
  return {
    promptText: prompt.text,
    promptSource: prompt.source,
    promptVerified: prompt.verified,
    ruleSentences,
    proposedDirection,
    allow,
    veto,
    abstain,
    vetoComputable,
    expected,
    expectedNote,
    consistent,
    flags,
  };
}

export function skipReason(j: Judgment): string {
  if (j.error === "election_context_unusable") {
    const age = dig(j.input, "election", "relay_age_seconds");
    const max = dig(j.input, "election", "max_age_seconds");
    return `개표 자료가 오래됨 (${typeof age === "number" ? Math.round(age) : "?"}초 > 허용 ${max ?? "?"}초) → 추론 안 함`;
  }
  return j.error ?? j.status;
}

/** LLM 입력에 들어간 개표 상황 요약 (원본 값만) */
export function electionSummary(j: Judgment) {
  const e = dig(j.input, "election") as Record<string, unknown> | undefined;
  if (!e) return null;
  const counts = (dig(e, "counts", "state_counts") as Record<string, number> | undefined) ?? {};
  const changes = ((dig(e, "changes") as unknown[] | undefined) ?? []).map((c) => {
    const state = String(dig(c, "after", "state") ?? dig(c, "before", "state") ?? "?");
    const name = String(dig(c, "after", "leaders", "0", "name") ?? dig(c, "after", "leaders") ?? "");
    const leaders = dig(c, "after", "leaders") as Array<Record<string, unknown>> | undefined;
    const beforeLeaders = dig(c, "before", "leaders") as Array<Record<string, unknown>> | undefined;
    const lead = leaders?.[0];
    const prev = beforeLeaders?.[0];
    return {
      state,
      leader: lead ? `${lead.name} (${String(lead.group).toUpperCase().slice(0, 1)})` : name,
      before: typeof prev?.pct === "number" ? prev.pct : null,
      after: typeof lead?.pct === "number" ? lead.pct : null,
      status: String(dig(c, "after", "state_status") ?? ""),
    };
  });
  return {
    usable: e.usable === true,
    called: counts.PROVIDER_CALLED ?? 0,
    leading: counts.LEADING ?? 0,
    unreported: counts.UNREPORTED ?? 0,
    relayAgeSec: typeof e.relay_age_seconds === "number" ? e.relay_age_seconds : null,
    maxAgeSec: typeof e.max_age_seconds === "number" ? e.max_age_seconds : null,
    receivedAt: typeof e.received_at === "string" ? Date.parse(e.received_at) : null,
    chain: typeof e.source_chain === "string" ? e.source_chain : null,
    changes,
  };
}
