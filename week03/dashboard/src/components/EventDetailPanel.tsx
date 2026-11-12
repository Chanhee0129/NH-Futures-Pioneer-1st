import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, X } from "lucide-react";
import { useStore } from "../state/store";
import type { Judgment, Trade } from "../data/schema";
import type { LogRow, Tone } from "../lib/events";
import { EXIT_KO, dig, electionSummary, entryWhy, exitWhy, llmWhy, skipReason, type Check } from "../lib/explain";
import { delta, duration, kstDateTime, kstTimeMs, pct, pnlClass, pp, usd } from "../lib/format";
import { Badge, Card, CopyButton, JsonView, KV, NA, Prov, SourceChip } from "./ui";

/* ================================================================== helpers */

const decisionTone = (d: string | null | undefined): Tone => (d === "ALLOW" ? "allow" : d === "VETO" ? "veto" : d === "ABSTAIN" ? "abstain" : "skipped");
const assessTone = (v: string | null | undefined): Tone =>
  ["POSSIBLE", "COMPATIBLE", "POSITIVE"].includes(v ?? "")
    ? "allow"
    : ["CONTRADICTED", "IMPLAUSIBLE", "INCOMPATIBLE"].includes(v ?? "")
      ? "veto"
      : ["UNSUPPORTED", "UNCERTAIN", "AMBIGUOUS", "NOT_ESTABLISHED", "NONE_IDENTIFIED"].includes(v ?? "")
        ? "abstain"
        : "neutral";

type Ctx = { row: LogRow; trade: Trade | null; judgment: Judgment | null };

function useCtx(row: LogRow): Ctx {
  const { data } = useStore();
  const trade = row.tradeId ? (data.trades.find((t) => t.id === row.tradeId) ?? null) : null;
  // 거래 이벤트에서도 그 거래에 연결된 실제 판단을 함께 본다
  const jid = row.judgmentId ?? trade?.judgment_id ?? null;
  const judgment = jid ? (data.judgments.find((j) => j.id === jid) ?? null) : null;
  return { row, trade, judgment };
}

/** Input → Evidence → Assessment → Decision 흐름 (기록된 값만) */
function Flow({ steps }: { steps: { k: string; v: ReactNode; tone?: Tone }[] }) {
  return (
    <div className="flex items-stretch gap-1.5" data-testid="decision-flow">
      {steps.map((s, i) => (
        <div key={i} className="flex min-w-0 flex-1 items-center gap-1.5">
          <div className={`min-w-0 flex-1 rounded-lg border px-2.5 py-1.5 ${s.tone ? "border-line bg-surface" : "border-line bg-soft"}`}>
            <div className="eyebrow !text-[10.5px]">{s.k}</div>
            <div className="text-[13px] leading-snug font-semibold text-ink">{s.v}</div>
          </div>
          {i < steps.length - 1 && <ArrowRight size={14} className="shrink-0 text-dim" />}
        </div>
      ))}
    </div>
  );
}

function ChecksTable({ title, checks, mode }: { title: string; checks: Check[]; mode: "all" | "any" }) {
  if (!checks.length) return null;
  const met = checks.filter((c) => c.pass).length;
  const ok = mode === "all" ? met === checks.length : met > 0;
  return (
    <div className="mb-2">
      <div className="mb-1 flex items-center gap-2 text-[12.5px] font-semibold">
        {title}
        <span className={ok ? "text-allow" : "text-mute"}>
          {mode === "all" ? `${met}/${checks.length} 충족` : met ? `${met}개 해당` : "해당 없음"}
        </span>
      </div>
      <table className="w-full border-collapse text-[12.5px]">
        <tbody>
          {checks.map((c) => (
            <tr key={c.label} className="border-t border-line">
              <td className="py-1 pr-2 text-mute">{c.label}</td>
              <td className="mono py-1 pr-2 text-dim">필요 {c.want}</td>
              <td className="mono py-1 pr-2">출력 {c.got}</td>
              <td className={`py-1 text-right font-bold ${c.pass ? "text-allow" : "text-veto"}`}>{c.pass ? "✓" : "✗"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ================================================================== A. header */

function EventHeader({ row }: { row: LogRow }) {
  const e = row.event;
  return (
    <div className="card px-4 py-3" data-testid="detail-header">
      <div className="flex items-center gap-2">
        <span className="eyebrow">Selected Event</span>
        <span className="mono text-[12px] text-mute">{e.id}</span>
        <CopyButton text={e.id} label="ID" />
        <span className="ml-auto">
          <Prov p={e.provenance} />
        </span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <span className="mono text-[17px] font-bold">{kstDateTime(e.ts_ms)}.{kstTimeMs(e.ts_ms).slice(9)}</span>
        <span className="text-[12px] text-dim">KST · 원본 {e.ts_utc}</span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <SourceChip source={row.source} />
        <Badge tone="neutral" size="sm">
          {row.kind}
        </Badge>
        <Badge tone={row.tone} dashed={!!row.tag}>
          {row.result}
        </Badge>
        {row.tag && (
          <Badge tone="abstain" size="sm" dashed>
            {row.tag}
          </Badge>
        )}
      </div>
    </div>
  );
}

/* ================================================================== Quant */

function QuantDecisionDetail({ trade }: { trade: Trade }) {
  const { data } = useStore();
  const w = entryWhy(data, trade);
  const session = data.sessions.find((s) => s.id === trade.session_id);
  const ruleOk = Math.abs(w.deltaPp) >= w.thresholdPp - 1e-9;
  return (
    <>
      <Flow
        steps={[
          { k: "Input", v: `${pct(w.referenceP)} → ${pct(w.observedP)}` },
          { k: "Evidence", v: `Δ ${pp(w.deltaPp)}` },
          { k: "Rule", v: `|Δ| ≥ ${w.thresholdPp}%p ${ruleOk ? "✓" : "✗"}` },
          { k: "Decision", v: <Badge tone={trade.side === "LONG" ? "long" : "short"}>{trade.side}</Badge>, tone: "neutral" },
        ]}
      />
      <div className="grid grid-cols-2 gap-3">
        <Card title="Input Context" testId="input-context">
          <KV
            rows={[
              ["Polymarket 확률", <span className="mono">{pct(w.observedP)} <span className="text-[12px] text-dim">{kstTimeMs(w.observedAtMs).slice(0, 8)} 관측</span></span>],
              ["기준 확률", <span className="mono">{pct(w.referenceP)} <span className="text-[12px] text-dim">{w.referenceAtMs ? `${kstTimeMs(w.referenceAtMs).slice(0, 8)} 설정` : ""}</span></span>],
              ["변화", <span className="mono font-semibold">{pp(w.deltaPp)}</span>],
              ["임계값", <span className="mono">±{w.thresholdPp}%p</span>],
              ["방향", <span>{trade.side === "LONG" ? "상승 → 매수" : "하락 → 매도"}</span>],
              ["상품", <span className="mono">{String(w.config.symbol)} × {String(w.config.quantity)}</span>],
            ]}
          />
          <div className="mt-2 text-[11.5px] text-dim">
            기준 세대 {w.referenceGeneration ?? "N/A"} · {w.referenceGeneration === 1 ? "세션 시작 후 첫 정상 확률" : "직전 청산 후 새로 요청한 확률"}
          </div>
        </Card>
        <Card title="Why This Decision?" aside="규칙 S1 · run.py" testId="why">
          <ChecksTable
            title="진입 신호 규칙"
            mode="all"
            checks={[
              { label: "기준 대비 변화", want: `|Δ| ≥ ${w.thresholdPp}%p`, got: pp(w.deltaPp), pass: ruleOk },
              { label: "방향 (H+ 부호)", want: "상승=LONG / 하락=SHORT", got: trade.side, pass: (w.deltaPp > 0) === (trade.side === "LONG") },
            ]}
          />
          <ChecksTable
            title="진입 조건"
            mode="all"
            checks={[
              { label: "차단 사유", want: "없음", got: w.gate ? (w.gate.blockers.length ? w.gate.blockers.join(", ") : "없음") : "N/A", pass: !!w.gate && w.gate.blockers.length === 0 },
              {
                label: "호가 스프레드",
                want: `≤ ${w.maxSpreadTicks ?? "?"}틱`,
                got: w.quote ? `${w.quote.spreadTicks}틱 (${w.quote.bid.toFixed(2)}/${w.quote.ask.toFixed(2)})` : "N/A",
                pass: !!w.quote && w.maxSpreadTicks != null && w.quote.spreadTicks <= w.maxSpreadTicks,
              },
            ]}
          />
          <div className="text-[11.5px] text-dim">가설: {String(session?.config.hypothesis ?? "N/A")}</div>
        </Card>
      </div>
    </>
  );
}

/* ================================================================== Exit / execution */

function ExecutionDetail({ trade, row }: { trade: Trade; row: LogRow }) {
  const { data } = useStore();
  const x = exitWhy(data, trade);
  const isExit = row.group === "exit";
  const priceRule = x && (x.reason === "stop_loss" || x.reason === "take_profit");
  return (
    <>
      {isExit && x ? (
        <Flow
          steps={[
            { k: "Input", v: `진입 ${trade.entry_price.toFixed(2)} ${trade.side}` },
            { k: "Evidence", v: priceRule && x.markPrice != null ? `${x.markSide} ${x.markPrice.toFixed(2)} (${x.markTicks! > 0 ? "+" : ""}${x.markTicks}틱)` : x.staleQuote ? "호가 갱신 없음" : `호가 장애 ${x.outageEvents.length}건` },
            { k: "Rule", v: priceRule ? (x.reason === "stop_loss" ? `≤ −${x.stopTicks}틱 손절` : `≥ +${x.takeTicks}틱 익절`) : EXIT_KO[x.reason] ?? x.reason },
            { k: "Result", v: <span className={pnlClass(trade.net_usd)}>{trade.exit_price.toFixed(2)} · {usd(trade.net_usd)}</span>, tone: "neutral" },
          ]}
        />
      ) : (
        <Flow
          steps={[
            { k: "Signal", v: `${trade.side} ${pp(trade.signal.delta_pp)}` },
            { k: "Order", v: `시장가 1계약 ${kstTimeMs(trade.entry.submitted_ms).slice(0, 8)}` },
            { k: "Fill", v: `${trade.entry_price.toFixed(2)}` },
            { k: "Result", v: <span className={pnlClass(trade.net_usd)}>{usd(trade.net_usd)}</span>, tone: "neutral" },
          ]}
        />
      )}
      <div className="grid grid-cols-2 gap-3">
        <Card title="Input Context" testId="input-context">
          <KV
            rows={[
              ["거래", <span className="mono">{trade.label} · {trade.side} · {trade.symbol} × {trade.quantity}</span>],
              ["진입 주문", <span className="mono">{kstTimeMs(trade.entry.submitted_ms)} · #{trade.entry.broker_id}</span>],
              ["진입 체결", <span className="mono">{trade.entry_price.toFixed(2)} · {kstTimeMs(trade.entry.fill_ms).slice(0, 8)}</span>],
              ["청산 주문", <span className="mono">{kstTimeMs(trade.exit.submitted_ms)} · #{trade.exit.broker_id}</span>],
              ["청산 체결", <span className="mono">{trade.exit_price.toFixed(2)} · {kstTimeMs(trade.exit.fill_ms).slice(0, 8)}</span>],
              ["보유", <span className="mono">{duration(trade.exit.fill_ms - trade.entry.fill_ms)}</span>],
            ]}
          />
        </Card>
        <Card title="Why This Decision?" aside={isExit ? "청산 규칙 · run.py manage()" : "S1 주문 경로"} testId="why">
          {isExit && x ? (
            priceRule ? (
              <>
                <ChecksTable
                  title={x.reason === "stop_loss" ? "손절 규칙" : "익절 규칙"}
                  mode="all"
                  checks={[
                    {
                      label: `평가 호가 (${trade.side} → ${x.markSide})`,
                      want: x.reason === "stop_loss" ? `≤ −${x.stopTicks}틱` : `≥ +${x.takeTicks}틱`,
                      got: x.markPrice != null ? `${x.markPrice.toFixed(2)} (${x.markTicks}틱)` : "N/A",
                      pass: x.markTicks != null && (x.reason === "stop_loss" ? x.markTicks <= -(x.stopTicks ?? 0) : x.markTicks >= (x.takeTicks ?? 0)),
                    },
                  ]}
                />
                <div className="text-[12px] text-mute">
                  호가 기록 {x.quote ? kstTimeMs(x.quote.ms) : "N/A"} (트리거 {kstTimeMs(x.triggerMs)} 직전) · 실제 체결은 {x.realizedTicks}틱 — 시장가라 기준과 다를 수 있음
                </div>
              </>
            ) : (
              <>
                <div className="mb-1 text-[13px]">
                  기록된 청산 사유: <span className="mono font-semibold">{x.reason}</span>
                </div>
                {x.quote && (
                  <div className="mono text-[12px]">
                    직전 호가 수신 {kstTimeMs(x.quote.ms)} · 호가 시각 {x.quote.observedMs ? kstTimeMs(x.quote.observedMs) : "N/A"}
                    {x.staleQuote && <span className="text-veto"> — 그 전 기록과 같은 시각 (갱신 없음)</span>}
                  </div>
                )}
                {x.outageEvents.map((o) => (
                  <div key={o.id} className="mono text-[12px] text-veto">
                    {kstTimeMs(o.ts_ms)} quote_unavailable · {o.summary}
                  </div>
                ))}
                {!x.outageEvents.length && <div className="mono text-[12px] text-mute">quote_unavailable 이벤트 기록 없음</div>}
                <div className="mt-1 text-[11.5px] text-dim">당시 실행 코드는 현재 run.py와 해시가 다름 — 사유 코드와 장애 기록만 표시</div>
              </>
            )
          ) : (
            <div className="text-[13px] leading-relaxed">
              규칙 S1 신호 #{trade.signal.id}가 진입 조건을 통과해 주문이 제출되었습니다.
              <div className="mt-1.5">
                <Badge tone="neutral">ORDER CONTROL: QUANT ONLY</Badge>
              </div>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

/* ================================================================== LLM */

function InputContextLLM({ j }: { j: Judgment }) {
  const political = dig(j.input, "political") as { current?: number; reference?: number; delta_pp?: number } | undefined;
  const el = electionSummary(j);
  if (j.kind === "FROZEN_SCREENING") {
    return (
      <KV
        rows={[
          ["Relationship", <span className="mono">{j.relationship_id}</span>],
          ["평가 가설", <span>{j.proposed_hypothesis === "H_PLUS" ? "H+ (POSITIVE)" : "H− (NEGATIVE)"}</span>],
          ["시장 정의", <span className="text-[12.5px]">{String(dig(j.input, "market_definition", "question") ?? "N/A")}</span>],
          ["입력 데이터", <span className="text-[12.5px]">시장 정의 · 일반 가설 · 상품 정의 (현재 확률·가격·뉴스 없음)</span>],
          ["Horizon", <span className="mono">{j.horizon_minutes}분</span>],
          ["Model / Prompt", <span className="mono text-[12px]">{j.model} · {j.prompt_version}</span>],
        ]}
      />
    );
  }
  return (
    <KV
      rows={[
        ["확률 변화", political ? <span className="mono">{pct(political.reference ?? 0)} → {pct(political.current ?? 0)} ({pp(political.delta_pp ?? 0)})</span> : <NA />],
        ["제안 방향", <span className="mono">{String(dig(j.input, "leader_change") ?? "")} → {String(dig(j.input, "proposed_side") ?? "N/A")}</span>],
        [
          "개표 상황",
          el ? (
            <span>
              당선판정 {el.called} · 우세 {el.leading} · 미집계 {el.unreported}
              <span className="block text-[11.5px] text-dim">
                {el.chain} · 중계 데이터 {el.relayAgeSec != null ? `${Math.round(el.relayAgeSec)}초 전` : "N/A"} · usable={String(el.usable)}
                {el.changes.length ? ` · 변화 ${el.changes.map((c) => `${c.state} ${c.before ?? "?"}→${c.after ?? "?"}%`).join(", ")}` : ""}
              </span>
            </span>
          ) : (
            <NA />
          ),
        ],
        ["Horizon", <span className="mono">{j.horizon_minutes ?? "N/A"}분</span>],
        ["Model / Prompt", <span className="mono text-[12px]">{j.model ?? "qwen3:8b-q4_K_M"} · {j.prompt_version}</span>],
        ["입력에 없음", <span className="text-[12.5px] text-mute">뉴스 · 유가 · 과거 손익</span>],
      ]}
    />
  );
}

function LLMDecisionDetail({ j, trade }: { j: Judgment; trade: Trade | null }) {
  const { data } = useStore();
  const [openH, setOpenH] = useState<string | null>(null);
  const why = llmWhy(data, j);
  const ok = j.status === "OK";
  const h = j.hypotheses;

  if (!ok) {
    // Case 2: 실행되지 않음 — LLM 판단이 아니라 실행 진단
    const age = dig(j.input, "election", "relay_age_seconds");
    const max = dig(j.input, "election", "max_age_seconds");
    return (
      <>
        <Flow
          steps={[
            { k: "Input", v: `후보 #${String(dig(j.input, "relationship_id") ? (trade?.signal.id ?? "?") : "?")} ${String(dig(j.input, "proposed_side") ?? "")}` },
            { k: "Check", v: `개표 자료 ${typeof age === "number" ? Math.round(age) : "?"}초 > ${String(max)}초` },
            { k: "Model", v: "호출 안 함" },
            { k: "Status", v: <Badge tone="skipped">{j.status}</Badge>, tone: "neutral" },
          ]}
        />
        <div className="grid grid-cols-2 gap-3">
          <Card title="Input Context" testId="input-context">
            <InputContextLLM j={j} />
          </Card>
          <Card title="Execution Diagnostic" aside="LLM 판단 아님" testId="why">
            <KV
              rows={[
                ["Status", <Badge tone="skipped" size="sm">{j.status}</Badge>],
                ["Reason", <span className="mono text-[12.5px]">{j.error}</span>],
                ["설명", <span className="text-[13px]">{skipReason(j)}</span>],
                ["Model Output", <span className="text-mute">NOT AVAILABLE</span>],
                ["판단 집계", <span className="text-[12.5px]">유효 판단 수에 포함하지 않음</span>],
              ]}
            />
            <div className="mt-2 text-[11.5px] text-dim">run.py CandidateReviewer.submit(): context.usable이 false면 SKIPPED_DATA로 기록하고 추론을 요청하지 않음</div>
          </Card>
        </div>
      </>
    );
  }

  const expectedOk = why.consistent;
  return (
    <>
      <Flow
        steps={[
          {
            k: "Input",
            v:
              j.kind === "FROZEN_SCREENING"
                ? `${j.proposed_hypothesis === "H_PLUS" ? "H+" : "H−"} 관계 정의`
                : `${pp(Number(dig(j.input, "political", "delta_pp") ?? 0))} → ${String(dig(j.input, "proposed_side") ?? "")}`,
          },
          { k: "Evidence", v: `H+ ${h?.H_PLUS.assessment ?? "N/A"} · H− ${h?.H_MINUS.assessment ?? "N/A"}` },
          { k: "LLM Assessment", v: `${j.transmission_direction} · ${j.horizon_assessment}` },
          { k: "Decision", v: <Badge tone={decisionTone(j.semantic_decision)}>{j.semantic_decision}</Badge>, tone: "neutral" },
        ]}
      />
      <div className="grid grid-cols-2 gap-3">
        <Card title="Input Context" aside={j.input_hash_verified ? "입력 해시 재계산 ✓" : undefined} testId="input-context">
          <InputContextLLM j={j} />
        </Card>
        <Card title="Why This Decision?" aside="모델 출력 원문" testId="why">
          <div className="flex items-center gap-2">
            <span className="eyebrow">Decision</span>
            <Badge tone={decisionTone(j.semantic_decision)} size="lg">
              {j.semantic_decision}
            </Badge>
          </div>
          <div className="mt-2">
            <div className="eyebrow">Primary Reason</div>
            <p className="m-0 text-[13.5px] leading-snug" data-testid="primary-reason">
              “{j.reason}”
            </p>
          </div>
          <div className="mt-2">
            <div className="eyebrow">Economic Mechanism</div>
            <div className="mt-0.5 flex flex-wrap gap-1">
              <Badge tone={assessTone(j.economic_plausibility)} size="sm">
                plausibility {j.economic_plausibility}
              </Badge>
              <Badge tone={assessTone(j.transmission_direction)} size="sm">
                direction {j.transmission_direction}
              </Badge>
              <Badge tone={assessTone(j.horizon_assessment)} size="sm">
                horizon {j.horizon_assessment}
              </Badge>
            </div>
          </div>
          <div className="mt-2">
            <div className="eyebrow">Counterargument (H−)</div>
            <div className="text-[13px] text-[#334155]">{h?.H_MINUS.reason ?? <NA />}</div>
          </div>
          <div className="mt-2">
            <div className="eyebrow">Uncertainty</div>
            <div className="mt-0.5 flex flex-wrap gap-1">
              {(j.main_uncertainties ?? []).map((u) => (
                <span key={u} className="rounded-md bg-soft px-1.5 py-[1px] text-[12px] text-[#3e4c63]">
                  {u.replace(/_/g, " ")}
                </span>
              ))}
            </div>
          </div>
        </Card>
      </div>

      <Card
        title="Hypothesis Assessment"
        aside={<span>클릭하면 모델 근거 원문과 입력 가설을 비교</span>}
        testId="hypotheses"
      >
        <table className="w-full border-collapse text-[13px]">
          <tbody>
            {(["H_PLUS", "H_MINUS", "H_ZERO"] as const).map((k, i) => {
              const v = h?.[k];
              const open = openH === k;
              const inputHyp = j.kind === "FROZEN_SCREENING" ? String(dig(j.input, "hypotheses", k) ?? "") : String(dig(j.input, "oil", "hypothesis") ?? "");
              return (
                <tr key={k} className="cursor-pointer border-t border-line align-top first:border-0 hover:bg-soft" onClick={() => setOpenH(open ? null : k)} data-testid={`hyp-${k}`}>
                  <td className="mono w-[34px] py-1.5 font-bold text-mute">{["H+", "H−", "H0"][i]}</td>
                  <td className="w-[124px] py-1.5">{v ? <Badge tone={assessTone(v.assessment)} size="sm">{v.assessment}</Badge> : <NA />}</td>
                  <td className="py-1.5">
                    <div className={open ? "" : "clamp-1"}>{v?.reason ?? "N/A"}</div>
                    {open && (
                      <div className="mt-1 rounded-md bg-soft p-2 text-[12px] text-mute">
                        <span className="font-semibold">입력으로 준 가설 문장:</span> {inputHyp || "N/A"}
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className={`mt-2 rounded-lg px-3 py-2 text-[12.5px] ${expectedOk === false ? "bg-[#fff8e6] text-abstain" : "bg-soft text-[#334155]"}`} data-testid="rule-summary">
          <b>프롬프트 규칙 대조:</b>{" "}
          {why.expected === "NOT_DETERMINED"
            ? `규칙 문장만으로 결론이 정해지지 않음 — ${why.expectedNote}`
            : `규칙상 ${why.expected} · 모델 출력 ${j.semantic_decision} → ${expectedOk ? "일치" : "불일치"}${why.expectedNote ? ` (${why.expectedNote})` : ""}`}
          {why.flags.length > 0 && (
            <ul className="m-0 mt-1 pl-4 text-[12px] text-mute">
              {why.flags.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          )}
          <div className="mt-0.5 text-[11px] text-dim">대시보드가 프롬프트 문장을 출력 필드에 적용한 계산입니다. 모델의 사고 과정이 아니며, 추론 텍스트는 저장되지 않았습니다(think=false). 상세는 Raw Trace › Rule Evaluation.</div>
        </div>
      </Card>
    </>
  );
}

/* ================================================================== E. relation */

function RelationPanel({ ctx }: { ctx: Ctx }) {
  const { data, select, rows } = useStore();
  const { trade, judgment: j } = ctx;
  const live = trade?.judgment_id ? data.judgments.find((x) => x.id === trade.judgment_id) : null;
  const retro = trade?.retro_judgment_id ? data.judgments.find((x) => x.id === trade.retro_judgment_id) : null;

  let relation: { label: string; tone: Tone; note: string };
  if (j?.kind === "FROZEN_SCREENING")
    relation = { label: "NOT LINKED", tone: "skipped", note: "사전심사 결과는 고정됐지만 실행기(run.py)가 읽지 않음 — 실거래 매핑 기록 없음" };
  else if (j?.kind === "RETROSPECTIVE_REPLAY") relation = { label: "POST-HOC ASSESSMENT", tone: "abstain", note: "거래 이후 당시 자료로 다시 평가 — 당시 적용된 판단 아님, 주문 0건" };
  else if (trade && live) {
    const t = trade.link?.decision_timing;
    relation =
      t === "BEFORE_ORDER"
        ? { label: "PRE-ORDER · SHADOW", tone: "neutral", note: `판단이 주문보다 ${delta(trade.entry.submitted_ms - (live.completed_ms ?? 0)).slice(1)} 먼저 완료 — 주문 경로는 읽지 않음` }
        : t === "AFTER_ORDER"
          ? { label: "AFTER ORDER", tone: "abstain", note: `판단이 주문보다 ${delta((live.completed_ms ?? 0) - trade.entry.submitted_ms).slice(1)} 늦게 완료` }
          : { label: "NO JUDGMENT", tone: "skipped", note: "추론이 실행되지 않음 (SKIPPED_DATA)" };
  } else if (trade) relation = { label: "NOT LINKED", tone: "skipped", note: `${trade.day.slice(5).replace("-", ".")} 실행에는 LLM이 없었음 (manifest에 llm_policy 없음)` };
  else relation = { label: "NOT LINKED", tone: "skipped", note: "거래와 연결된 기록 없음" };

  const tradeEvents = trade ? rows.filter((r) => r.tradeId === trade.id && !r.system) : [];
  return (
    <Card title="Execution / Shadow Relation" aside={<Badge tone="neutral" size="sm">ORDER CONTROL: QUANT ONLY</Badge>} testId="relation">
      <div className="grid grid-cols-2 gap-3 text-[12.5px]">
        <div className="rounded-lg border border-line p-2.5">
          <div className="eyebrow">Quant Signal → Actual Execution</div>
          {trade ? (
            <div className="mt-1">
              <div className="mono">
                {trade.label} {trade.side} {pp(trade.signal.delta_pp)} · {kstTimeMs(trade.signal.created_ms).slice(0, 8)}
              </div>
              <div className="mono">
                {trade.entry_price.toFixed(2)} → {trade.exit_price.toFixed(2)} · {EXIT_KO[trade.exit_reason] ?? trade.exit_reason}
              </div>
              <div className={`mono font-semibold ${pnlClass(trade.net_usd)}`}>{usd(trade.net_usd)} (수수료 {trade.fees_usd})</div>
            </div>
          ) : (
            <div className="mt-1 text-mute">연결된 실제 거래 없음</div>
          )}
        </div>
        <div className="rounded-lg border border-line p-2.5">
          <div className="eyebrow">LLM Judgment → Shadow Policy</div>
          <div className="mt-1 flex items-center gap-1.5">
            <Badge tone={relation.tone} size="sm" dashed={relation.label !== "PRE-ORDER · SHADOW"}>
              {relation.label}
            </Badge>
            {(j ?? live) && (j ?? live)!.status === "OK" && <Badge tone={decisionTone((j ?? live)!.semantic_decision)} size="sm">{(j ?? live)!.semantic_decision}</Badge>}
          </div>
          <div className="mt-1 text-mute">{relation.note}</div>
          {trade?.link && <div className="mono mt-0.5 text-[11.5px] text-dim">entry_route={trade.link.entry_route} · llm_allowed_order={String(trade.link.llm_allowed_order)}</div>}
        </div>
      </div>
      {trade && (
        <div className="mt-3" data-testid="related-trade">
          <div className="mb-1 flex items-center gap-2">
            <span className="eyebrow">Related Trade · {trade.label} 이벤트</span>
            {retro && (
              <button className="text-[12px] text-primary underline" onClick={() => select(rows.find((r) => r.judgmentId === retro.id)!.id)}>
                사후 재평가 보기
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-1">
            {tradeEvents.map((r) => (
              <button
                key={r.id}
                onClick={() => select(r.id)}
                className={`rounded-md border px-2 py-[3px] text-left text-[11.5px] ${r.id === ctx.row.id ? "border-primary bg-primary-soft text-primary" : "border-line hover:bg-soft"}`}
                title={r.context}
              >
                <span className="mono text-dim">{kstTimeMs(r.ts_ms).slice(0, 8)}</span> <span className="font-semibold">{r.kind}</span> {r.result}
              </button>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}

/* ================================================================== F. raw trace */

type Tab = "input" | "model" | "rule" | "source";

function EvidenceTraceViewer({ ctx }: { ctx: Ctx }) {
  const { data } = useStore();
  const { row, trade, judgment: j } = ctx;
  const [tab, setTab] = useState<Tab>(row.modelOutput || row.event.type === "LLM_REQUEST" ? "model" : "source");
  const why = j ? llmWhy(data, j) : null;
  const signalPayload = trade ? data.events.find((e) => e.trade_id === trade.id && e.type === "QUANT_SIGNAL")?.payload : null;
  const inputValue = j ? j.input : signalPayload;
  const tabs: { id: Tab; label: string }[] = [
    { id: "input", label: "Input JSON" },
    { id: "model", label: "Model Response" },
    { id: "rule", label: "Rule Evaluation" },
    { id: "source", label: "Source Log" },
  ];

  let body: ReactNode;
  let copy = "";
  if (tab === "input") {
    copy = JSON.stringify(inputValue ?? null, null, 2);
    body = inputValue ? (
      <>
        <div className="mb-1 text-[12px] text-mute">{j ? `${j.source_file} · payload (input_sha256 ${j.input_hash?.slice(0, 12)}…)` : "QUANT_SIGNAL 이벤트 payload (political_signal_state)"}</div>
        <JsonView value={inputValue} highlight={["current", "reference", "delta_pp", "proposed_side", "leader_change", "usable", "relay_age_seconds", "max_age_seconds", "horizon_minutes", "candidate", "p"]} />
      </>
    ) : (
      <div className="text-mute">NOT AVAILABLE</div>
    );
  } else if (tab === "model") {
    copy = j?.raw_response ?? "";
    body = j?.raw_response ? (
      <>
        <div className="mb-1 text-[12px] text-mute">
          {j.source_file} · raw_text {j.raw_matches_decision ? "· 저장된 decision과 일치 ✓" : ""} · think={String(j.think ?? false)} (추론 텍스트 미저장)
        </div>
        <JsonView text={j.raw_response} highlight={["semantic_decision", "reason", "assessment", "transmission_direction", "horizon_assessment", "economic_plausibility"]} />
      </>
    ) : (
      <div className="rounded-lg bg-soft p-3 text-[13px] text-mute">
        Model Output: <b>NOT AVAILABLE</b> — {j ? `${j.status}${j.error ? ` (${j.error})` : ""}` : "이 이벤트에는 LLM 판단이 연결되지 않음"}
      </div>
    );
  } else if (tab === "rule") {
    if (why && j?.status === "OK") {
      copy = why.ruleSentences.join("\n");
      body = (
        <div>
          <div className="mb-1 text-[12px] text-mute">
            프롬프트 원문 {why.promptSource} {why.promptVerified ? "· 기록된 해시와 일치 ✓" : ""}
          </div>
          <blockquote className="mono m-0 mb-2 rounded-lg border-l-2 border-primary bg-soft px-3 py-2 text-[12px] leading-relaxed text-[#334155]">
            {why.ruleSentences.map((s) => (
              <div key={s}>{s}</div>
            ))}
          </blockquote>
          <ChecksTable title="ALLOW 조건" checks={why.allow} mode="all" />
          {why.veto.length > 0 && <ChecksTable title="VETO 조건" checks={why.veto} mode="any" />}
          {why.abstain.length > 0 && <ChecksTable title="ABSTAIN 조건" checks={why.abstain} mode="any" />}
          {!why.vetoComputable && <div className="text-[12px] text-dim">VETO(반대 메커니즘 우세·의미 모순)는 출력 필드로 판정할 수 없어 대조하지 않음</div>}
          <details className="mt-2">
            <summary className="text-[12.5px] text-primary">프롬프트 전문 보기</summary>
            <JsonView text={why.promptText ?? ""} maxHeight={200} />
          </details>
        </div>
      );
    } else if (trade) {
      const w = entryWhy(data, trade);
      const x = exitWhy(data, trade);
      copy = JSON.stringify({ entry: w, exit: x }, null, 2);
      body = (
        <div className="text-[12.5px]">
          <div className="mb-1 text-mute">규칙 S1 (run.py) — 기록된 값으로 다시 계산</div>
          <ChecksTable
            title="진입"
            mode="all"
            checks={[
              { label: "|Δp| ≥ 임계값", want: `${w.thresholdPp}%p`, got: pp(w.deltaPp), pass: Math.abs(w.deltaPp) >= w.thresholdPp - 1e-9 },
              { label: "진입 차단 사유", want: "없음", got: w.gate?.blockers.join(", ") || "없음", pass: !!w.gate && !w.gate.blockers.length },
            ]}
          />
          {x && (x.reason === "stop_loss" || x.reason === "take_profit") && (
            <ChecksTable
              title="청산"
              mode="all"
              checks={[{ label: `${x.markSide} 기준 틱 손익`, want: x.reason === "stop_loss" ? `≤ −${x.stopTicks}` : `≥ +${x.takeTicks}`, got: `${x.markTicks}`, pass: x.markTicks != null && (x.reason === "stop_loss" ? x.markTicks <= -(x.stopTicks ?? 0) : x.markTicks >= (x.takeTicks ?? 0)) }]}
            />
          )}
          {j && j.status !== "OK" && <div className="text-mute">LLM: {skipReason(j)}</div>}
        </div>
      );
    } else body = <div className="text-mute">이 이벤트에 적용할 규칙 기록 없음</div>;
  } else {
    copy = JSON.stringify(row.event.payload, null, 2);
    body = (
      <>
        <div className="mono mb-1 text-[12px] break-all text-primary">
          {row.event.source_file}
          {row.event.source_line ? `:${row.event.source_line}` : ""}
        </div>
        <JsonView value={row.event.payload} highlight={["semantic_decision", "reason", "status", "price", "decision_timing", "llm_allowed_order", "blockers", "candidate", "error"]} />
      </>
    );
  }

  return (
    <section className="card" data-testid="raw-trace">
      <header className="flex items-center gap-1 border-b border-line px-3 pt-2">
        <h3 className="m-0 mr-2 text-[13.5px] font-bold">Raw Trace</h3>
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => setTab(t.id)}
            className={`-mb-px border-b-2 px-2.5 py-1.5 text-[12.5px] ${tab === t.id ? "border-primary font-semibold text-primary" : "border-transparent text-mute hover:text-ink"}`}
            data-testid={`trace-${t.id}`}
          >
            {t.label}
          </button>
        ))}
        <span className="ml-auto pb-1.5">{copy && <CopyButton text={copy} />}</span>
      </header>
      <div className="p-3" data-testid="trace-body">
        {body}
      </div>
    </section>
  );
}

/* ================================================================== panel */

export function EventDetailPanel({ onClose }: { onClose?: () => void }) {
  const { selected } = useStore();
  if (!selected)
    return (
      <aside className="card flex items-center justify-center p-6 text-mute" data-testid="detail">
        이벤트를 선택하세요.
      </aside>
    );
  return <DetailBody row={selected} onClose={onClose} />;
}

function DetailBody({ row, onClose }: { row: LogRow; onClose?: () => void }) {
  const ctx = useCtx(row);
  const { trade, judgment } = ctx;
  const llmEvent = ["LLM", "SHADOW"].includes(row.source) && !!judgment;
  const e = row.event.type;

  let main: ReactNode;
  if (llmEvent && judgment) main = <LLMDecisionDetail j={judgment} trade={trade} />;
  else if ((e === "QUANT_SIGNAL" || e === "ENTRY_ASSESSMENT") && trade) main = <QuantDecisionDetail trade={trade} />;
  else if (trade) main = <ExecutionDetail trade={trade} row={row} />;
  else
    main = (
      <Card title="Event" testId="why">
        <KV
          rows={[
            ["Event", <span className="mono">{row.event.type}</span>],
            ["Status", <span className="mono">{row.event.status ?? "—"}</span>],
            ["Summary", <span>{row.event.summary || "—"}</span>],
          ]}
        />
      </Card>
    );

  // 다른 이벤트를 고르면 상세를 맨 위(헤더)부터 보여준다
  const ref = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = 0;
    ref.current?.parentElement?.scrollTo?.({ top: 0 });
  }, [row.id]);

  return (
    <aside ref={ref} className="scroll flex min-h-0 flex-col gap-3" data-testid="detail" aria-label="Selected Event Detail">
      {onClose && (
        <button className="btn self-end" onClick={onClose} aria-label="상세 닫기">
          <X size={14} /> 닫기
        </button>
      )}
      <EventHeader row={row} />
      {main}
      <RelationPanel ctx={ctx} />
      <EvidenceTraceViewer key={row.id} ctx={ctx} />
    </aside>
  );
}
