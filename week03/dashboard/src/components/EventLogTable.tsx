import { useEffect, useRef } from "react";
import { Search } from "lucide-react";
import { useStore } from "../state/store";
import type { LogRow } from "../lib/events";
import type { Trade } from "../data/schema";
import { dayLabel, kstTimeMs, usd } from "../lib/format";
import { Badge, SourceChip } from "./ui";

const COLS = "grid-cols-[118px_92px_132px_128px_minmax(0,1fr)]";
const COLS_COMPACT = "grid-cols-[112px_74px_124px_104px_minmax(0,1fr)]";

function TradeHeader({ trade, rows }: { trade: Trade | null; rows: LogRow[] }) {
  const { data } = useStore();
  if (!trade)
    return <div className="sticky top-0 z-10 border-y border-line bg-soft px-4 py-1.5 text-[12.5px] font-semibold text-mute">거래와 연결되지 않은 이벤트 · 사전심사·세션</div>;
  const j = trade.judgment_id ? data.judgments.find((x) => x.id === trade.judgment_id) : null;
  const llm = j ? (j.status === "OK" ? `LLM ${j.semantic_decision}` : `LLM ${j.status}`) : "LLM NOT LINKED";
  return (
    <div className="sticky top-0 z-10 flex items-center gap-3 border-y border-line bg-soft px-4 py-1.5 text-[12.5px]">
      <span className="font-bold text-ink">{trade.label}</span>
      <span className="mono text-mute">{dayLabel(trade.day)} {kstTimeMs(trade.signal.created_ms).slice(0, 5)}</span>
      <span className="text-mute">
        {trade.side} {trade.entry_price.toFixed(2)} → {trade.exit_price.toFixed(2)}
      </span>
      <span className={trade.net_usd >= 0 ? "text-up" : "text-down"}>{usd(trade.net_usd)}</span>
      <span className="text-mute">· {llm}</span>
      {trade.link && <span className="text-dim">({trade.link.decision_timing.replace("_", " ")})</span>}
      <span className="ml-auto text-dim">{rows.length} events</span>
    </div>
  );
}

/** compact: 발표 모드 — 날짜 칩, 큰 행, 8행 고정 높이 */
export function EventLogTable({ compact = false }: { compact?: boolean }) {
  const { visible, selected, select, step, filters, setFilters, data, selectedHidden, days } = useStore();
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const trades = new Map(data.trades.map((t) => [t.id, t]));

  const first = useRef(true);
  useEffect(() => {
    if (!selected) return;
    const el = bodyRef.current?.querySelector<HTMLElement>(`[data-row="${selected.id}"]`);
    // 처음 열 때는 선택 행을 가운데로, 이후 이동은 최소 스크롤
    el?.scrollIntoView({ block: first.current ? "center" : "nearest" });
    first.current = false;
  }, [selected, visible]);

  let lastKey = "";
  const groupKey = (r: LogRow) => (filters.view === "trade" ? (r.tradeId ?? "none") : r.day);

  return (
    <section
      className={`card flex min-h-0 flex-col overflow-hidden ${compact ? "shrink-0" : ""}`}
      tabIndex={0}
      aria-label="Event Log"
      data-testid="event-log"
      onKeyDown={(e) => {
        if (e.target instanceof HTMLInputElement) return;
        if (e.key === "ArrowDown" || e.key === "j") (e.preventDefault(), step(1));
        if (e.key === "ArrowUp" || e.key === "k") (e.preventDefault(), step(-1));
      }}
    >
      <header className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="m-0 text-[15px] font-bold">Event Log</h2>
          <div className="text-[12px] text-mute">{filters.view === "trade" ? "거래별로 묶음" : "시간순 정렬"} · 이벤트를 클릭하면 {compact ? "오른쪽" : "우측"} 상세 정보가 바뀝니다 · ↑↓ 이동</div>
        </div>
        {compact && (
          <div className="ml-auto flex items-center gap-1" role="group" aria-label="날짜">
            {["ALL", ...days].map((d) => (
              <button key={d} className="btn !h-[28px] !text-[12.5px]" aria-pressed={filters.date === d} onClick={() => setFilters({ date: d })} data-testid={`date-${d}`}>
                {d === "ALL" ? "전체" : `${dayLabel(d)}`}
              </button>
            ))}
          </div>
        )}
        <label className={`${compact ? "hidden" : "ml-auto flex"} h-[32px] items-center gap-1.5 rounded-lg border border-line bg-soft px-2.5`}>
          <Search size={14} className="text-dim" />
          <input
            aria-label="이벤트 검색"
            value={filters.query}
            onChange={(e) => setFilters({ query: e.target.value })}
            placeholder="시각, E00123, T8, ALLOW, 메시지"
            className="w-[210px] bg-transparent text-[13px] outline-none placeholder:text-dim"
          />
        </label>
        <span className="mono text-[12px] text-mute" data-testid="log-count">
          {visible.length} rows
        </span>
      </header>
      {selectedHidden && selected && (
        <div className="flex items-center gap-2 border-b border-line bg-[#fff8e6] px-4 py-1.5 text-[12.5px] text-abstain">
          선택한 이벤트 {selected.id}는 현재 필터에 보이지 않습니다.
          <button className="underline" onClick={() => setFilters({ source: "ALL", type: "ALL", llmKind: "ALL", llm: "ALL", query: "", system: selected.system || filters.system, date: "ALL" })}>
            필터 해제
          </button>
        </div>
      )}
      <div className={`grid ${compact ? COLS_COMPACT : COLS} gap-x-3 border-b border-line bg-soft px-4 py-1.5 text-[11.5px] font-semibold tracking-wide text-mute`}>
        <span>TIME (KST)</span>
        <span>SOURCE</span>
        <span>EVENT</span>
        <span>RESULT</span>
        <span>CONTEXT</span>
      </div>
      <div ref={bodyRef} className={`scroll min-h-0 ${compact ? "" : "flex-1"}`} style={compact ? { height: 8 * 44 + 27 } : undefined} data-testid="log-body">
        {visible.length === 0 && <div className="px-4 py-12 text-center text-[13px] text-mute">조건에 맞는 이벤트가 없습니다.</div>}
        {visible.map((r) => {
          const key = groupKey(r);
          const head = key !== lastKey;
          lastKey = key;
          const sel = selected?.id === r.id;
          const trade = r.tradeId ? trades.get(r.tradeId) : null;
          return (
            <div key={r.id}>
              {head &&
                (filters.view === "trade" ? (
                  <TradeHeader trade={trade ?? null} rows={visible.filter((x) => groupKey(x) === key)} />
                ) : (
                  <div className="sticky top-0 z-10 border-y border-line bg-soft px-4 py-1 text-[12px] font-semibold text-mute">
                    2026.{dayLabel(r.day)} {r.day === "2026-11-03" ? "· 규칙 전략만 실행 (거래별 LLM 없음) · 18:33 사전심사 별도 실험" : "· 규칙 전략 + LLM shadow 심사"}
                  </div>
                ))}
              <div
                role="button"
                tabIndex={-1}
                data-row={r.id}
                aria-selected={sel}
                onClick={() => select(r.id)}
                className={`grid ${compact ? COLS_COMPACT : COLS} cursor-pointer items-center gap-x-3 border-b border-line/70 px-4 ${compact ? "h-[44px] text-[14px]" : r.system ? "py-[4px] text-[12.5px]" : "py-[7px]"} ${sel ? "bg-primary-soft" : r.modelOutput ? "bg-[#fbfaff] hover:bg-[#f3f1ff]" : "hover:bg-soft"}`}
                style={sel ? { boxShadow: "inset 3px 0 0 #506cf5" } : undefined}
              >
                <span className="mono text-[12.5px] text-mute">{kstTimeMs(r.ts_ms)}</span>
                <span>
                  <SourceChip source={r.source} />
                </span>
                <span className={`mono clamp-1 text-[12.5px] ${r.modelOutput ? "font-bold text-ink" : "text-[#3e4c63]"}`}>{r.kind}</span>
                <span className="min-w-0">
                  <Badge tone={r.tone} size="sm" dashed={!!r.tag}>
                    {r.result}
                  </Badge>
                </span>
                <span className="clamp-1 text-[13px] text-[#334155]" title={r.context}>
                  {trade && <span className="mono mr-1.5 rounded bg-[#eef1f6] px-1 text-[11.5px] text-mute">{trade.label}</span>}
                  {r.tag && <span className="mr-1.5 text-[11.5px] font-semibold text-abstain">{r.tag}</span>}
                  {r.audit === "MISMATCH" && <span className="mr-1.5 rounded bg-[#fbecee] px-1 text-[11px] font-bold text-veto" title="Policy Audit: 프롬프트 규칙과 모델 출력 불일치 (대시보드 재검증)">POLICY MISMATCH</span>}
                  {r.context}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
