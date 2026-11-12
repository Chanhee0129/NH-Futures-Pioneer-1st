import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useStore } from "../state/store";
import type { Judgment, Trade } from "../data/schema";
import type { Hypothesis } from "../state/replay";
import { TONE_HEX, decisionTone, delta, kstDateTime, kstTimeMs, pct, pp, shortHash } from "../lib/format";
import { assessmentTone } from "./StrategyThesis";
import { Chip, NA, Panel, ProvBadge } from "./ui";

const KIND_LABEL: Record<Judgment["kind"], string> = {
  LIVE_CANDIDATE: "LIVE CANDIDATE REVIEW",
  FROZEN_SCREENING: "PRE-TRADE FROZEN SCREENING",
  RETROSPECTIVE_REPLAY: "POST-HOC RE-EVALUATION",
};

function dig(obj: unknown, ...path: string[]): unknown {
  let cur = obj;
  for (const key of path) {
    if (cur == null || typeof cur !== "object") return undefined;
    cur = (cur as Record<string, unknown>)[key];
  }
  return cur;
}

function Section({
  code,
  title,
  summary,
  children,
  open,
  onToggle,
  highlight,
}: {
  code: string;
  title: string;
  summary: ReactNode;
  children?: ReactNode;
  open: boolean;
  onToggle: () => void;
  highlight?: boolean;
}) {
  return (
    <div className="card" style={highlight ? { borderColor: "#AC8DFF" } : undefined}>
      <button className="flex w-full items-center gap-2 px-2 py-[3px] text-left" onClick={onToggle} aria-expanded={open} data-testid={`section-${code}`}>
        <span className="mono flex h-[17px] w-[17px] shrink-0 items-center justify-center rounded-[3px] bg-purple/20 text-[10.5px] font-bold text-purple">{code}</span>
        <span className="label shrink-0 !text-[10.5px] !text-ink/90">{title}</span>
        <span className="ml-auto flex min-w-0 items-center gap-1">{summary}</span>
        {children ? open ? <ChevronDown size={13} className="shrink-0 text-dim" /> : <ChevronRight size={13} className="shrink-0 text-dim" /> : null}
      </button>
      {open && children && <div className="border-t border-line/60 px-2 py-1.5 text-[12px]">{children}</div>}
    </div>
  );
}

function Row({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-[1.5px]">
      <span className="label shrink-0 !text-[10px]">{k}</span>
      <span className="mono min-w-0 text-right text-[11.5px] break-all text-ink">{children}</span>
    </div>
  );
}

function JudgmentTabs({ trade, current }: { trade: Trade | null; current: Judgment | null }) {
  const { data, index, dispatch } = useStore();
  const tabs: { id: string; label: string; dashed?: boolean }[] = [];
  if (trade?.judgment_id && index.judgments.has(trade.judgment_id)) tabs.push({ id: trade.judgment_id, label: `LIVE · ${trade.label}` });
  if (trade?.retro_judgment_id) tabs.push({ id: trade.retro_judgment_id, label: "◐ POST-HOC", dashed: true });
  for (const f of data.judgments.filter((j) => j.kind === "FROZEN_SCREENING"))
    tabs.push({ id: f.id, label: `FROZEN ${f.proposed_hypothesis === "H_PLUS" ? "H+" : "H−"}` });
  return (
    <div className="flex items-center gap-1" role="tablist" aria-label="Judgment records">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={current?.id === t.id}
          data-testid={`jtab-${t.id}`}
          className={`btn mono !h-[22px] !px-1.5 !text-[10.5px] ${t.dashed ? "!border-dashed" : ""} ${current?.id === t.id ? "on" : ""}`}
          onClick={() => dispatch({ type: "SELECT_JUDGMENT", id: t.id })}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function ReasoningInspector() {
  const { data, index, state, dispatch, trade, judgment: j, presentation } = useStore();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const toggle = (k: string) => setOpen((o) => ({ ...o, [k]: !o[k] }));
  const session = j?.session_id ? data.sessions.find((s) => s.id === j.session_id) : null;

  /* ---------- empty state ---------- */
  if (!j) {
    return (
      <Panel title="LLM Decision Inspector" accent="purple" testId="inspector" className="min-h-0 flex-1" right={<Chip tone="gray" dashed>NO RECORD</Chip>} bodyClass="flex flex-col items-center justify-center gap-2 p-4 text-center">
        <JudgmentTabs trade={trade} current={null} />
        <Chip tone="gray" dashed>
          ○ NOT RECORDED
        </Chip>
        <div className="text-[14px] font-bold text-ink" data-testid="inspector-empty">
          NO LLM JUDGMENT FOR {trade ? trade.label : "THIS SELECTION"}
        </div>
        <div className="mono max-w-[330px] text-[11.5px] text-mute">
          {trade
            ? `${trade.day.slice(5).replace("-", ".")} 실행 manifest에 llm_policy 없음 — 거래별 LLM 평가가 수행되지 않았습니다. 주문은 S1 규칙으로만 실행.`
            : "거래 또는 판단을 선택하세요."}
        </div>
        {trade?.frozen && (
          <div className="card mt-1 w-full p-2 text-left">
            <div className="label mb-1 !text-[10px]">PRE-TRADE FROZEN SCREENING vs {trade.label}</div>
            <div className="flex items-center justify-between">
              <Chip tone={trade.frozen.temporal === "ELIGIBLE_IN_TIME" ? "purple" : "gray"} dashed>
                {trade.frozen.temporal === "ELIGIBLE_IN_TIME" ? "IN TIME · NOT MAPPED" : "POST-HOC / NOT APPLICABLE"}
              </Chip>
              <ProvBadge p="RETROSPECTIVE" />
            </div>
            <div className="mono mt-1 text-[10.5px] text-dim">{trade.frozen.basis} · mapping {trade.frozen.mapping}</div>
          </div>
        )}
      </Panel>
    );
  }

  const ok = j.status === "OK";
  const tone = ok ? decisionTone(j.semantic_decision) : "gray";
  const linked = j.linked_trade_id ? index.trades.get(j.linked_trade_id) : null;
  const lag = ok && linked && j.completed_ms != null ? j.completed_ms - linked.entry.submitted_ms : null;
  const political = dig(j.input, "political") as { current?: number; reference?: number; delta_pp?: number } | undefined;
  const election = dig(j.input, "election") as Record<string, unknown> | undefined;
  const counts = dig(election, "counts", "state_counts") as Record<string, number> | undefined;
  const isOpen = (k: string) => (presentation ? false : (open[k] ?? false));

  const drawer = (title: string, body: unknown, text?: string) =>
    dispatch({
      type: "DRAWER",
      content: { title, subtitle: `${KIND_LABEL[j.kind]} · ${j.id}`, provenance: j.provenance, source: j.source_file, refId: j.id, body, text },
    });

  return (
    <Panel title="LLM Decision Inspector" accent="purple" testId="inspector" className="min-h-0 flex-1" right={<span className="mono text-[10.5px] text-dim">{KIND_LABEL[j.kind]}</span>} bodyClass="scroll flex flex-col gap-[4px] p-2">
      <div className="flex items-center justify-between gap-2">
        <JudgmentTabs trade={trade} current={j} />
        <ProvBadge p={j.provenance} short={!!trade?.retro_judgment_id} />
      </div>
      {/* header */}
      <div className="card flex items-stretch gap-3 px-2.5 py-1.5" style={{ borderColor: `${TONE_HEX[tone]}88`, boxShadow: `inset 0 0 28px ${TONE_HEX[tone]}14` }}>
        <div className="min-w-0 flex-1">
          <div className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-[2px]">
            <span className="label !text-[10px]">MODEL</span>
            <span className="mono text-[12px] text-ink" data-tip={`digest ${shortHash(j.model_digest, 20)}…\n${j.quantization ?? ""} · Ollama ${j.runtime_version ?? "N/A"}\ntemperature ${j.options?.temperature ?? "N/A"} · seed ${j.options?.seed ?? "N/A"} · think ${String(j.think)}\nprompt ${j.prompt_version}`}>
              {j.model ?? session?.llm?.model_digest?.slice(0, 12) ?? "qwen3:8b-q4_K_M"}
            </span>
            <span className="label !text-[10px]">TIMESTAMP</span>
            <span className="mono text-[12px] text-ink" data-testid="judgment-time">
              {j.completed_ms != null ? `${kstDateTime(j.completed_ms)} KST` : j.captured_at ? `${kstDateTime(Date.parse(j.captured_at))} KST (captured)` : "N/A"}
            </span>
            <span className="label !text-[10px]">LATENCY</span>
            <span className="mono text-[12px] text-ink">
              {j.latency_ms != null ? `${(j.latency_ms / 1000).toFixed(2)}s` : "N/A"}
              {j.usage ? <span className="text-dim"> · {j.usage.input_tokens}→{j.usage.output_tokens} tok</span> : null}
            </span>
            <span className="label !text-[10px]">{j.kind === "LIVE_CANDIDATE" ? "VS ORDER" : j.kind === "FROZEN_SCREENING" ? "APPLIES" : "ORIGINAL"}</span>
            <span className="mono flex items-center gap-1.5 text-[12px] text-ink" data-testid="judgment-timing">
              {j.kind === "LIVE_CANDIDATE" ? (
                linked?.link ? (
                  <>
                    {lag != null ? delta(lag) : "N/A"}
                    <Chip
                      tone={linked.link.decision_timing === "BEFORE_ORDER" ? "purple" : linked.link.decision_timing === "AFTER_ORDER" ? "amber" : "gray"}
                      tip={`trade_links.json 기록값 (재계산: ${linked.link.decision_timing_recomputed ?? "N/A"})\n주문 제출 ${kstTimeMs(linked.entry.submitted_ms)} KST\n주문은 판단과 무관하게 S1 규칙으로 제출됨`}
                    >
                      {linked.link.decision_timing.replace("_", " ")}
                    </Chip>
                  </>
                ) : (
                  <NA />
                )
              ) : j.kind === "FROZEN_SCREENING" ? (
                <>
                  {kstTimeMs(Date.parse(j.applicable_from!)).slice(0, 8)}
                  <Chip tone="purple" tip={"동일 입력·seed 3회 요청. 독립 표본 아님.\n실거래와 매핑된 기록 없음."}>
                    {j.consistency?.status} {j.replicates?.length}/{j.replicates?.length}
                  </Chip>
                </>
              ) : (
                <>
                  {j.retro?.original_status}
                  <Chip tone="amber" dashed tip={`거래 당시 자료만 사용한 사후 평가. orders_generated=${j.retro?.orders_generated}\n당시 판단·승인 기록으로 취급하지 않음.`}>
                    ◐ NOT ORIGINAL
                  </Chip>
                </>
              )}
            </span>
          </div>
        </div>
        <div className="flex w-[116px] shrink-0 flex-col items-center justify-center rounded-md border" style={{ borderColor: TONE_HEX[tone], background: `${TONE_HEX[tone]}18` }}>
          <span className="label !text-[9.5px]">DECISION</span>
          <span className="mono text-[20px] leading-tight font-bold" style={{ color: TONE_HEX[tone], textShadow: `0 0 14px ${TONE_HEX[tone]}66` }} data-testid="judgment-decision">
            {ok ? j.semantic_decision : j.status.replace("_DATA", "")}
          </span>
          <span className="mono text-[9.5px] whitespace-nowrap text-mute">{ok ? "no order authority" : "no inference"}</span>
        </div>
      </div>

      {/* A. input */}
      <Section
        code="A"
        title="INPUT"
        open={isOpen("A")}
        onToggle={() => toggle("A")}
        summary={
          <span className="mono clamp-1 text-[11.5px] text-ink">
            {political ? `${j.proposed_side ?? ""} · ${pct(political.reference ?? 0)}→${pct(political.current ?? 0)} (${pp(political.delta_pp ?? 0)})` : j.relationship_id} · {j.horizon_minutes}m
          </span>
        }
      >
        <Row k="RELATIONSHIP">{j.relationship_id ?? <NA />}</Row>
        <Row k="HORIZON">{j.horizon_minutes != null ? `${j.horizon_minutes} min` : <NA />}</Row>
        {counts && (
          <Row k="ELECTION RELAY">
            {counts.PROVIDER_CALLED} called · {counts.LEADING} leading · {counts.UNREPORTED} unreported · usable={String(election?.usable)}
          </Row>
        )}
        <Row k="NEWS IN INPUT">{j.news_in_input ? "YES" : "NONE (not provided)"}</Row>
        <Row k="INPUT HASH">
          {shortHash(j.input_hash, 16)}… {j.input_hash_verified ? <span className="text-green">✓ recomputed</span> : null}
        </Row>
        <Row k="PROMPT">{j.prompt_version ?? <NA />}</Row>
      </Section>

      {/* B. mechanism */}
      <Section
        code="B"
        title="MECHANISM"
        open={false}
        onToggle={() => undefined}
        summary={
          ok ? (
            <>
              <Chip tone={assessmentTone(j.economic_plausibility)} tip="economic_plausibility">{j.economic_plausibility}</Chip>
              <Chip tone={assessmentTone(j.transmission_direction)} tip="transmission_direction">{j.transmission_direction}</Chip>
              <Chip tone={assessmentTone(j.horizon_assessment)} tip="horizon_assessment">{j.horizon_assessment}</Chip>
            </>
          ) : (
            <NA />
          )
        }
      />

      {/* C. hypotheses */}
      <div className="card px-2 py-[4px]" style={state.hypothesis ? { borderColor: "#AC8DFF" } : undefined}>
        <div className="mb-0.5 flex items-center gap-2">
          <span className="mono flex h-[17px] w-[17px] items-center justify-center rounded-[3px] bg-purple/20 text-[10.5px] font-bold text-purple">C</span>
          <span className="label !text-[10.5px] !text-ink/90">COMPETING HYPOTHESES</span>
        </div>
        {(["H_PLUS", "H_MINUS", "H_ZERO"] as Hypothesis[]).map((h, i) => {
          const view = j.hypotheses?.[h];
          const on = state.hypothesis === h;
          return (
            <button
              key={h}
              onClick={() => dispatch({ type: "HYPOTHESIS", id: h })}
              className="flex w-full items-center gap-2 rounded-[4px] px-1 py-[1px] text-left"
              style={{ background: on ? "rgba(172,141,255,0.14)" : undefined }}
            >
              <span className="mono w-[22px] shrink-0 text-[12px] font-bold text-mute">{["H+", "H−", "H0"][i]}</span>
              <span className="w-[104px] shrink-0">{view ? <Chip tone={assessmentTone(view.assessment)}>{view.assessment}</Chip> : <NA />}</span>
              <span className={`min-w-0 flex-1 text-[11.5px] text-ink/85 ${on ? "" : "clamp-1"}`}>{view?.reason ?? ""}</span>
            </button>
          );
        })}
      </div>

      {/* D. uncertainty */}
      <div className="card px-2 py-[5px]">
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
          <span className="mono flex h-[17px] w-[17px] items-center justify-center rounded-[3px] bg-purple/20 text-[10.5px] font-bold text-purple">D</span>
          <span className="label mr-1 !text-[10.5px] !text-ink/90">UNCERTAINTY</span>
          {j.main_uncertainties ? (
            j.main_uncertainties.map((u) => (
              <span key={u} className="mono rounded-[3px] border border-line/80 px-1.5 text-[10.5px] leading-[16px] text-ink/80">
                {u.replace(/_/g, " ")}
              </span>
            ))
          ) : (
            <NA />
          )}
        </div>
      </div>

      {/* E. final */}
      <div className="card px-2 py-[5px]">
        <div className="flex items-center gap-2">
          <span className="mono flex h-[17px] w-[17px] items-center justify-center rounded-[3px] bg-purple/20 text-[10.5px] font-bold text-purple">E</span>
          <span className="label !text-[10.5px] !text-ink/90">FINAL DECISION</span>
          <span className="ml-auto">
            <Chip tone={tone} solid={ok}>
              {ok ? j.semantic_decision : j.status}
            </Chip>
          </span>
        </div>
        <div className="mt-1 text-[12px] leading-snug text-ink" data-testid="judgment-reason">
          {ok ? j.reason : `추론 미실행 — ${j.error ?? j.status}`}
        </div>
      </div>

      {/* trace + raw */}
      <div className="mt-auto flex flex-col gap-[5px]">
        <div className="flex items-center justify-between gap-2">
          <span className="label !text-[10px] whitespace-nowrap !text-purple" data-tip={"모델 출력에 reasoning/thinking 텍스트가 저장되지 않았습니다 (think=false).\n구조화된 판단 근거만 표시합니다. 숨겨진 CoT를 복원·생성하지 않습니다."}>
            STRUCTURED DECISION EXPLANATION
          </span>
          <Chip tone="gray" dashed tip={"RECORDED REASONING: 없음 (think=false)"}>
            TRACE NOT RECORDED
          </Chip>
        </div>
        <div className="flex items-center gap-1">
          <button className="btn" disabled={!j.raw_response} onClick={() => drawer("RAW MODEL RESPONSE", null, j.raw_response ?? "")} data-testid="open-raw">
            RAW RESPONSE
          </button>
          <button className="btn" onClick={() => drawer("LLM INPUT (structured)", j.input)} data-testid="open-input">
            INPUT JSON
          </button>
          <button className="btn" disabled={!session?.llm?.prompt} onClick={() => drawer("SYSTEM PROMPT", null, session?.llm?.prompt ?? "")}>
            PROMPT
          </button>
          <span className="mono clamp-1 ml-auto min-w-0 text-[10px] text-dim" title={j.source_file}>
            {j.source_file.split("/").slice(-2).join("/")}
          </span>
        </div>
      </div>
    </Panel>
  );
}
