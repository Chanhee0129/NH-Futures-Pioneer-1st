import { useEffect, useRef, useState } from "react";
import { useStore, type Filters } from "../state/store";
import { TIMING_LABEL, type HybridRow } from "../lib/hybrid";
import { EXIT_KO } from "../lib/explain";
import { dayLabel, delta, kstTimeMs, pct, pnlClass, pp, usd } from "../lib/format";
import { Badge } from "./ui";
import { EventLogTable } from "./EventLogTable";
import { SelectedRelation } from "./EventDetailPanel";

/* ------------------------------------------------------------------ tabs */

const TABS: { id: Filters["view"]; label: string }[] = [
  { id: "hybrid", label: "Hybrid Review" },
  { id: "event", label: "Event Log" },
  { id: "trade", label: "Trade Events" },
];

export function ViewTabs() {
  const { filters, setFilters } = useStore();
  return (
    <div className="flex items-end gap-1 border-b border-line px-1" role="tablist" aria-label="보기">
      {TABS.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={filters.view === t.id}
          onClick={() => setFilters({ view: t.id })}
          data-testid={`tab-${t.id}`}
          className={`-mb-px rounded-t-lg border px-4 py-2 text-[13.5px] ${
            filters.view === t.id ? "border-line border-b-surface bg-surface font-bold text-ink" : "border-transparent text-mute hover:text-ink"
          }`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ hybrid table */

const QUANT_BG = "bg-[#f3f6ff]";
/** 표 안 짧은 청산 사유 (전체 문구는 툴팁·상세) */
const EXIT_SHORT: Record<string, string> = { stop_loss: "손절", take_profit: "익절", oil_quote_unavailable: "호가 미확인" };
const LLM_BG = "bg-[#f6f3ff]";

function decisionTone(d: string | null): "allow" | "veto" | "abstain" | "skipped" {
  return d === "ALLOW" ? "allow" : d === "VETO" ? "veto" : d === "ABSTAIN" ? "abstain" : "skipped";
}

function LlmCell({ h }: { h: HybridRow }) {
  if (h.status === "NOT_RUN")
    return (
      <Badge tone="skipped" size="sm" dashed>
        LLM NOT RUN
      </Badge>
    );
  if (h.status === "SKIPPED")
    return (
      <span className="flex flex-col items-start gap-0.5">
        <Badge tone="skipped" size="sm">
          SKIPPED_DATA
        </Badge>
        <span className="text-[11.5px] text-dim">모델 출력 없음 · 판단 수 미포함</span>
      </span>
    );
  return (
    <span className="flex min-w-0 flex-col items-start gap-0.5">
      <Badge tone={decisionTone(h.decision)} size="sm">
        {h.decision}
      </Badge>
      {h.audit === "MISMATCH" && (
        <span className="rounded bg-[#fbecee] px-1 text-[10.5px] leading-tight font-bold text-veto" title="Policy Audit (대시보드 재검증): 프롬프트 규칙과 출력 불일치">
          POLICY MISMATCH
        </span>
      )}
      <span className="mono text-[11.5px] text-mute">응답 {kstTimeMs(h.completedMs).slice(0, 12)}</span>
    </span>
  );
}

function TimingCell({ h }: { h: HybridRow }) {
  if (h.timing === "NOT_RUN") return <span className="text-[12.5px] text-dim">—</span>;
  if (h.timing === "NO_MODEL_OUTPUT") return <span className="text-[12.5px] text-mute">No Model Output</span>;
  const before = h.timing === "BEFORE_ORDER";
  return (
    <span className="flex min-w-0 flex-col">
      <span className={`text-[12.5px] font-semibold ${before ? "text-[#7c5cd6]" : "text-abstain"}`}>{TIMING_LABEL[h.timing]}</span>
      <span className="mono text-[11.5px] text-mute">주문 대비 {h.lagMs != null ? delta(h.lagMs) : "N/A"}</span>
    </span>
  );
}

export function HybridReviewTable({ compact = false }: { compact?: boolean }) {
  const { hybridVisible, selected, selectTrade, filters } = useStore();
  const bodyRef = useRef<HTMLDivElement | null>(null);
  // 선택한 거래 행이 보이도록 (가운데 열이 스크롤될 때)
  useEffect(() => {
    if (!selected?.tradeId) return;
    const label = hybridVisible.find((h) => h.trade.id === selected.tradeId)?.trade.label;
    if (label) bodyRef.current?.querySelector<HTMLElement>(`[data-trade="${label}"]`)?.scrollIntoView({ block: "nearest" });
  }, [selected, hybridVisible]);
  let lastDay = "";
  const cols = "grid-cols-[minmax(68px,92px)_minmax(32px,48px)_minmax(0,1.1fr)_minmax(118px,1fr)_minmax(0,1fr)_minmax(0,1fr)]";
  return (
    <section className="card flex shrink-0 flex-col overflow-hidden" data-testid="hybrid-table" aria-label="Hybrid Review">
      <header className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="m-0 text-[15px] font-bold">Hybrid Review</h2>
          <div className="text-[12px] text-mute">거래 후보마다 Quant 신호와 LLM 병행 검토(Shadow Assessment)를 나란히 · 주문은 Quant 단독 실행</div>
        </div>
        {compact && <DateChips />}
        {!compact && <span className="ml-auto text-[12px] text-dim">{filters.date === "ALL" ? "전체 기간" : `2026.${dayLabel(filters.date)}`} · Date 필터만 적용</span>}
      </header>
      <div className={`grid ${cols} gap-x-2 border-b border-line px-4 py-1.5 text-[11.5px] font-semibold tracking-wide text-mute`}>
        <span>TIME (KST)</span>
        <span>TRADE</span>
        <span className="text-primary">QUANT SIGNAL</span>
        <span className="text-[#7c5cd6]">LLM REVIEW</span>
        <span>TIMING</span>
        <span>ACTUAL RESULT</span>
      </div>
      <div ref={bodyRef} data-testid="hybrid-body">
        {hybridVisible.map((h) => {
          const t = h.trade;
          const head = t.day !== lastDay;
          lastDay = t.day;
          const sel = selected?.tradeId === t.id;
          return (
            <div key={t.id}>
              {head && (
                <div className="border-b border-line bg-soft px-4 py-1 text-[12px] font-semibold text-mute">
                  2026.{dayLabel(t.day)} {t.day === "2026-11-03" ? "· 이 실행에는 LLM 검토 없음 (Quant-Only Execution)" : "· LLM Parallel Review (shadow) 실행"}
                </div>
              )}
              <div
                role="button"
                tabIndex={0}
                aria-selected={sel}
                data-trade={t.label}
                onClick={() => selectTrade(t.id)}
                onKeyDown={(e) => e.key === "Enter" && selectTrade(t.id)}
                className={`grid ${cols} cursor-pointer items-center gap-x-2 border-b border-line/70 px-4 ${compact ? "py-2.5" : "py-2"} ${sel ? "bg-primary-soft" : "hover:bg-soft"}`}
                style={sel ? { boxShadow: "inset 3px 0 0 #506cf5" } : undefined}
              >
                <span className="mono text-[12.5px] text-mute">{kstTimeMs(t.signal.created_ms).slice(0, 8)}</span>
                <span className="mono text-[14px] font-bold">{t.label}</span>
                <span className={`-my-2 flex min-w-0 flex-col justify-center self-stretch px-2 py-2 ${QUANT_BG}`}>
                  <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                    <Badge tone={t.side === "LONG" ? "long" : "short"} size="sm">
                      {t.side}
                    </Badge>
                    <span className="mono text-[12.5px] font-semibold whitespace-nowrap text-primary">{pp(t.signal.delta_pp)}</span>
                  </span>
                  <span className="mono text-[11.5px] text-mute">
                    {pct(t.signal.reference)} → {pct(t.signal.p)}
                  </span>
                </span>
                <span className={`-my-2 flex min-w-0 flex-col justify-center self-stretch px-2 py-2 ${LLM_BG}`}>
                  <LlmCell h={h} />
                </span>
                <TimingCell h={h} />
                <span className="flex min-w-0 flex-col">
                  <span className={`mono text-[13px] font-semibold ${pnlClass(t.net_usd)}`}>{usd(t.net_usd)}</span>
                  <span className="mono text-[11.5px] text-mute" title={`${EXIT_KO[t.exit_reason] ?? t.exit_reason} · ${t.exit_reason}`}>
                    {t.entry_price.toFixed(2)}→{t.exit_price.toFixed(2)} · {EXIT_SHORT[t.exit_reason] ?? t.exit_reason}
                  </span>
                </span>
              </div>
            </div>
          );
        })}
      </div>
      <footer className="border-t border-line px-4 py-1.5 text-[11.5px] text-dim">
        ALLOW = LLM의 경제적 관계 평가(Shadow Assessment)이며 수익성 검증이 아님 · 모든 주문: Quant-Only Execution · 손익: 실제 체결·수수료 기준
      </footer>
    </section>
  );
}

function DateChips() {
  const { filters, setFilters, days } = useStore();
  return (
    <div className="ml-auto flex items-center gap-1" role="group" aria-label="날짜">
      {["ALL", ...days].map((d) => (
        <button key={d} className="btn !h-[28px] !text-[12.5px]" aria-pressed={filters.date === d} onClick={() => setFilters({ date: d })} data-testid={`date-${d}`}>
          {d === "ALL" ? "전체" : dayLabel(d)}
        </button>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ two-lane timeline */

function useWidth() {
  const ref = useRef<HTMLDivElement | null>(null);
  const [w, setW] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => el.clientWidth > 0 && setW(el.clientWidth);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

interface Point {
  id: string | null;
  label: string;
  ms: number;
  lane: "quant" | "llm";
}

export function TwoLaneTimeline() {
  const { selectedHybrid: h, rows, select } = useStore();
  const [ref, width] = useWidth();
  if (!h)
    return (
      <section className="card px-4 py-3 text-[13px] text-mute" data-testid="two-lane">
        거래를 선택하면 Quant와 LLM의 시각 관계가 표시됩니다.
      </section>
    );
  const t = h.trade;
  const ev = (type: string, pred: (s: string | null) => boolean = () => true) => rows.find((r) => r.tradeId === t.id && r.event.type === type && pred(r.event.status));
  const gate = ev("ENTRY_ASSESSMENT", (s) => s === "PASS");
  const order = ev("ORDER_SUBMITTED", (s) => s === "ENTRY");
  const fill = ev("FILL");
  const request = rows.find((r) => r.tradeId === t.id && (r.llmKind === "request" || r.llmKind === "skipped"));
  const response = rows.find((r) => r.tradeId === t.id && r.llmKind === "live");
  const shadow = ev("SHADOW_POLICY");

  const quant: Point[] = [
    { id: h.signalEventId, label: "Signal", ms: t.signal.created_ms, lane: "quant" },
    ...(gate ? [{ id: gate.id, label: "Entry Check", ms: gate.ts_ms, lane: "quant" as const }] : []),
    { id: order?.id ?? null, label: "Order", ms: t.entry.submitted_ms, lane: "quant" },
    { id: fill?.id ?? null, label: "Fill", ms: t.entry.fill_ms, lane: "quant" },
  ];
  const llm: Point[] = [
    ...(request ? [{ id: request.id, label: request.llmKind === "skipped" ? "Skipped" : "Request", ms: request.ts_ms, lane: "llm" as const }] : []),
    ...(response ? [{ id: response.id, label: `Response · ${h.decision}`, ms: response.ts_ms, lane: "llm" as const }] : []),
  ];
  const all = [...quant, ...llm];
  const t0 = Math.min(...all.map((p) => p.ms)) - 1000;
  const t1 = Math.max(...all.map((p) => p.ms)) + 1000;
  const L = 112;
  const SHADOW_W = shadow ? 196 : 16;
  const x = (ms: number) => L + ((ms - t0) / (t1 - t0)) * (width - L - SHADOW_W);
  const yQ = 40;
  const yL = 110;
  const H = 150;
  const origin = t.signal.created_ms;
  const sel = (id: string | null) => !!id && rows.some((r) => r.id === id);

  return (
    <section className="card shrink-0" data-testid="two-lane">
      <header className="flex items-center gap-2 border-b border-line px-4 py-2">
        <h3 className="m-0 text-[13.5px] font-bold">Decision Timeline · {t.label}</h3>
        <span className="text-[12px] text-mute">실제 타임스탬프 순서 · 두 레인은 서로 독립 (LLM → 주문 경로 없음)</span>
        {h.lagMs != null && (
          <span className={`ml-auto text-[12px] font-semibold ${h.lagMs < 0 ? "text-[#7c5cd6]" : "text-abstain"}`}>
            LLM 응답 {delta(h.lagMs)} vs 주문 · {h.lagMs < 0 ? "Reviewed Before Order" : "Reviewed After Order"}
          </span>
        )}
      </header>
      <div ref={ref} className="px-2 py-1">
        <svg width={width} height={H} className="block">
          {/* lanes */}
          <rect x={L - 6} y={yQ - 20} width={width - L - SHADOW_W + 12} height={40} rx="6" fill="#f3f6ff" />
          <rect x={L - 6} y={yL - 20} width={width - L + 2} height={40} rx="6" fill="#f6f3ff" />
          <text x={8} y={yQ + 4} fontSize="12" fontWeight="700" fill="#506cf5">
            QUANT
          </text>
          <text x={8} y={yQ + 18} fontSize="10.5" fill="#64748b">
            실제 주문 경로
          </text>
          <text x={8} y={yL + 4} fontSize="12" fontWeight="700" fill="#7c5cd6">
            LLM
          </text>
          <text x={8} y={yL + 18} fontSize="10.5" fill="#64748b">
            Shadow 검토
          </text>
          {/* 주문 시각 기준선 (인과 화살표 아님) */}
          <line x1={x(t.entry.submitted_ms)} x2={x(t.entry.submitted_ms)} y1={yQ - 22} y2={yL + 22} stroke="#18253a" strokeDasharray="3 3" strokeWidth="1" />
          <text x={x(t.entry.submitted_ms) - 6} y={(yQ + yL) / 2 + 8} textAnchor="end" fontSize="10.5" fill="#18253a">
            주문 제출 {kstTimeMs(t.entry.submitted_ms).slice(0, 12)}
          </text>
          {/* in-lane connectors */}
          {[quant, llm].map((pts, li) =>
            pts.slice(1).map((p, i) => (
              <line key={`${li}-${i}`} x1={x(pts[i].ms)} x2={x(p.ms)} y1={p.lane === "quant" ? yQ : yL} y2={p.lane === "quant" ? yQ : yL} stroke={p.lane === "quant" ? "#506cf5" : "#7c5cd6"} strokeWidth="1.6" />
            )),
          )}
          {all.map((p) => {
            const y = p.lane === "quant" ? yQ : yL;
            // Quant 라벨은 위, LLM 라벨은 아래. 같은 레인에서 가까우면 반대쪽으로
            const lanePts = p.lane === "quant" ? quant : llm;
            const k = lanePts.indexOf(p);
            const crowded = k > 0 && Math.abs(x(p.ms) - x(lanePts[k - 1].ms)) < 70;
            const up = p.lane === "quant" ? !crowded || k % 2 === 0 : crowded && k % 2 === 1;
            const color = p.lane === "quant" ? "#506cf5" : p.label.startsWith("Skipped") ? "#8993a5" : "#7c5cd6";
            return (
              <g key={`${p.lane}-${p.label}`} style={{ cursor: p.id ? "pointer" : "default" }} onClick={() => sel(p.id) && select(p.id!)} data-point={p.label}>
                <circle cx={x(p.ms)} cy={y} r="5.5" fill="#fff" stroke={color} strokeWidth="2.2" />
                <text x={x(p.ms)} y={up ? y - 9 : y + 19} textAnchor="middle" fontSize="11" fontWeight="600" fill="#18253a">
                  {p.label}
                </text>
                <text x={x(p.ms)} y={up ? y - 21 : y + 31} textAnchor="middle" className="mono" fontSize="10" fill="#64748b">
                  {p.ms === origin ? kstTimeMs(p.ms).slice(0, 8) : delta(p.ms - origin)}
                </text>
              </g>
            );
          })}
          {llm.length === 0 && (
            <text x={L + 6} y={yL + 4} fontSize="12" fill="#8993a5">
              LLM NOT RUN — 이 실행(11.03)에는 LLM 검토가 없었음
            </text>
          )}
          {shadow && (
            <g style={{ cursor: "pointer" }} onClick={() => select(shadow.id)} data-point="Shadow Review">
              <text x={width - SHADOW_W + 8} y={yL + 4} fontSize="12" fill="#94a3b8">
                ⋯
              </text>
              <rect x={width - SHADOW_W + 24} y={yL - 12} width={SHADOW_W - 30} height={24} rx="5" fill="#fff" stroke="#7c5cd6" strokeDasharray="3 2" />
              <text x={width - SHADOW_W + 24 + (SHADOW_W - 30) / 2} y={yL + 4} textAnchor="middle" fontSize="11.5" fontWeight="600" fill="#7c5cd6">
                Shadow Review
              </text>
              <text x={width - SHADOW_W + 24 + (SHADOW_W - 30) / 2} y={yL + 30} textAnchor="middle" className="mono" fontSize="10" fill="#64748b">
                {kstTimeMs(shadow.ts_ms).slice(0, 8)} · 세션 종료 시 기록
              </text>
            </g>
          )}
        </svg>
        <div className="px-2 pb-1 text-[11px] text-dim">체결 시각은 거래소 초 단위 기록이라 주문 제출보다 앞서 보일 수 있음 · 점을 누르면 해당 이벤트 상세</div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ center pane */

export function CenterPane({ compact = false }: { compact?: boolean }) {
  const { filters } = useStore();
  return (
    <div className="flex min-h-0 min-w-0 flex-col" data-testid="center">
      <ViewTabs />
      <div className={`flex min-h-0 flex-1 flex-col gap-3 pt-3 ${filters.view === "hybrid" ? "scroll pr-1" : ""}`} data-testid="center-body">
        {filters.view === "hybrid" ? (
          <>
            <HybridReviewTable compact={compact} />
            <TwoLaneTimeline />
          </>
        ) : (
          <>
            <EventLogTable compact={compact} />
            {compact && <SelectedRelation />}
          </>
        )}
      </div>
    </div>
  );
}
