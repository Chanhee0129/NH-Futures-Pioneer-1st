import { createContext, useContext, useState, type ReactNode } from "react";
import { Database, Monitor, RefreshCw, X } from "lucide-react";
import { useStore } from "../state/store";
import { dayLabel, pnlClass, shortHash } from "../lib/format";
import { llmCounts } from "../lib/events";
import { Prov } from "./ui";

export const ReloadContext = createContext<{ reload: () => void; loading: boolean }>({ reload: () => undefined, loading: false });

function DataSourceMenu() {
  const { data } = useStore();
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button className="flex h-[30px] items-center gap-1.5 rounded-md border border-white/15 px-2.5 text-[12.5px] text-white/85 hover:bg-white/10" onClick={() => setOpen((v) => !v)} aria-expanded={open} data-testid="source-toggle">
        <Database size={14} /> Data Source
      </button>
      {open && (
        <div className="card absolute right-0 z-40 mt-1.5 w-[560px] p-4 text-ink shadow-xl" data-testid="source-menu">
          <div className="mb-2 flex items-center">
            <span className="eyebrow">Data source & provenance</span>
            <button className="ml-auto text-mute" onClick={() => setOpen(false)} aria-label="닫기">
              <X size={15} />
            </button>
          </div>
          <div className="flex flex-col gap-1.5">
            {data.registry.map((r) => (
              <div key={r.dataset} className="grid grid-cols-[124px_1fr] gap-2 border-b border-line pb-1.5 last:border-0">
                <span>
                  <Prov p={r.provenance} />
                </span>
                <div className="min-w-0">
                  <div className="text-[13px] font-semibold">{r.dataset}</div>
                  <div className="text-[12px] text-mute">{r.detail}</div>
                  <div className="mono clamp-1 text-[11px] text-dim" title={r.source}>
                    {r.source}
                  </div>
                </div>
              </div>
            ))}
          </div>
          <div className="mt-3 rounded-lg bg-soft p-2.5">
            <div className="text-[13px] font-semibold">
              무결성 검증 {data.meta.validation_passed}/{data.meta.validation_total} {data.meta.validation_pass ? "통과" : "— 실패 항목 있음"}
            </div>
            <div className="scroll mt-1 max-h-[160px] text-[12px]">
              {data.validation.map((c) => (
                <div key={c.id} className="flex gap-2">
                  <span className={c.pass ? "text-allow" : "text-veto"}>{c.pass ? "✓" : "✗"}</span>
                  <span className="text-mute">{c.label}</span>
                  <span className="mono ml-auto shrink-0 text-dim">{String(c.actual)}</span>
                </div>
              ))}
            </div>
            <div className="mono mt-1.5 text-[11px] text-dim">
              replay.json 생성 {data.meta.generated_at} · commit {shortHash(data.meta.source_commit, 8)} · 사전심사 commit {data.meta.screening_commit ?? "N/A"}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Kpi({ label, value, valueClass = "", sub, testId }: { label: string; value: ReactNode; valueClass?: string; sub: ReactNode; testId: string }) {
  return (
    <div className="card flex items-center gap-4 px-4 py-2" data-testid={testId}>
      <div className="min-w-0 flex-1">
        <div className="eyebrow">{label}</div>
        <div className="mt-0.5 text-[12.5px] text-mute">{sub}</div>
      </div>
      <div className={`mono shrink-0 text-[26px] leading-none font-bold ${valueClass}`}>{value}</div>
    </div>
  );
}

export function AppHeader() {
  const { data, presentation, rows } = useStore();
  const { reload, loading } = useContext(ReloadContext);
  const { totals, llm } = data.meta;
  const days = Object.keys(totals.trades_by_day).sort();
  const c = llmCounts(rows);

  const togglePresentation = () => {
    const url = new URL(window.location.href);
    if (presentation) url.searchParams.delete("mode");
    else url.searchParams.set("mode", "presentation");
    window.location.assign(url.toString());
  };

  return (
    <>
      <header className="flex min-h-[58px] flex-wrap items-center gap-x-6 gap-y-2 bg-header px-5 py-2 text-white">
        <div className="leading-tight">
          <div className="text-[10.5px] font-semibold tracking-[0.12em] text-white/55">NH FUTURES PIONEER · WEEK 03</div>
          <div className="flex items-baseline gap-2.5">
            <h1 className="m-0 text-[18px] font-bold">PECO Decision Explorer</h1>
            <span className="text-[12.5px] text-white/60">Quant × LLM Historical Decision Trace</span>
          </div>
        </div>
        <div className="flex items-center gap-2 text-[12px]">
          <span className="rounded-full bg-white/12 px-2.5 py-[3px] text-white/90">Historical Replay</span>
          <span className="rounded-full bg-white/12 px-2.5 py-[3px] text-white/90">Shadow Mode</span>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <span className="mono rounded-md border border-white/15 px-2.5 py-[5px] text-[12px] text-white/85" title={`digest ${shortHash(llm.model_digest, 16)}… · Ollama ${llm.runtime_version} · temperature ${String(llm.options?.temperature)} · seed ${String(llm.options?.seed)} · ${llm.prompt_version}`}>
            Model · {llm.model}
          </span>
          <DataSourceMenu />
          <button className="flex h-[30px] items-center gap-1.5 rounded-md border border-white/15 px-2.5 text-[12.5px] text-white/85 hover:bg-white/10" onClick={reload} disabled={loading} title="replay.json 다시 읽기">
            <RefreshCw size={14} className={loading ? "animate-spin" : ""} /> Reload
          </button>
          <button className="flex h-[30px] items-center gap-1.5 rounded-md bg-primary px-3 text-[12.5px] font-semibold text-white hover:brightness-110" onClick={togglePresentation} data-testid="presentation-toggle">
            <Monitor size={14} /> {presentation ? "Exit Presentation" : "Presentation View"}
          </button>
        </div>
      </header>
      <div className="grid grid-cols-4 gap-3 px-4 py-2.5" data-testid="kpi">
        <Kpi testId="kpi-trades" label="Actual Trades" value={totals.round_trips} sub={`${days.map((d) => `${dayLabel(d)} ×${totals.trades_by_day[d]}`).join(" · ")} · NH 해외 모의계좌 MCLZ26`} />
        <Kpi testId="kpi-pnl" label="Net P&L" value={`${totals.net_usd > 0 ? "+" : totals.net_usd < 0 ? "−" : ""}${Math.abs(totals.net_usd)} USD`} valueClass={pnlClass(totals.net_usd)} sub={`매매 ${totals.gross_usd} · 수수료 ${totals.fees_usd} (체결·수수료 검증 9/9)`} />
        <Kpi
          testId="kpi-llm"
          label="LLM Judgments · 실시간 응답"
          value={c.live}
          valueClass="text-[#7c5cd6]"
          sub={
            <span title={`사전심사 판단 ${c.screening} (호출 ${c.screeningCalls}, 기술 오류 ${c.screeningErrors}) · 사후 평가 ${c.posthoc} — 모두 별도 집계`}>
              ALLOW {c.liveResults.ALLOW} · ABSTAIN {c.liveResults.ABSTAIN} · VETO {c.liveResults.VETO} · 요청 {c.request} · 실행 안 됨 {c.skipped}
              <span className="block text-[11.5px] text-dim">
                별도: 사전심사 {c.screening} · 사후 {c.posthoc}
              </span>
            </span>
          }
        />
        <Kpi
          testId="kpi-control"
          label="LLM Execution Status"
          value="QUANT ONLY"
          valueClass="text-primary !text-[22px]"
          sub={<>Shadow · LLM 주문 관여 {data.meta.order_control.llm_allowed_order_count}/{data.meta.order_control.linked_trades} · 11.03 LLM 미실행</>}
        />
      </div>
    </>
  );
}
