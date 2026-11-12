import { MonitorPlay, X } from "lucide-react";
import { useStore } from "../state/store";
import { dayLabel, shortHash } from "../lib/format";

function Stat({ k, v, tip, tone }: { k: string; v: string; tip: string; tone: string }) {
  return (
    <div className="flex flex-col items-start px-3" data-tip={tip} data-tip-right>
      <span className="label !text-[10px]">{k}</span>
      <span className="mono text-[13.5px] font-bold" style={{ color: tone }}>
        {v}
      </span>
    </div>
  );
}

export function DashboardHeader() {
  const { data, state, dispatch, index, presentation } = useStore();
  const { meta } = data;
  const model = (meta.llm.model ?? "N/A").toUpperCase().replace(":", "-").replace("-Q4_K_M", "");
  const dataState = meta.validation_pass ? "RECORDED" : "PARTIAL";

  const toggleUrl = () => {
    const url = new URL(window.location.href);
    if (presentation) url.searchParams.delete("mode");
    else url.searchParams.set("mode", "presentation");
    window.location.assign(url.toString());
  };

  return (
    <header className="panel flex h-[58px] items-center px-4" data-testid="header">
      {/* identity */}
      <div className="flex items-center gap-3">
        <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden>
          <circle cx="17" cy="17" r="15" fill="none" stroke="#24445F" strokeWidth="1" />
          <path d="M17 2 A15 15 0 0 1 32 17" fill="none" stroke="#00D8FF" strokeWidth="2" strokeLinecap="round" />
          <path d="M17 32 A15 15 0 0 1 2 17" fill="none" stroke="#AC8DFF" strokeWidth="2" strokeLinecap="round" />
          <circle cx="17" cy="17" r="4.5" fill="#00D8FF" />
        </svg>
        <div className="leading-tight">
          <div className="flex items-baseline gap-2.5">
            <span className="text-[22px] font-extrabold tracking-[0.14em] text-ink">PECO</span>
            <span className="text-[12px] font-semibold tracking-[0.2em] text-cyan">HYBRID DECISION INTELLIGENCE</span>
          </div>
          <div className="label !text-[10px]">
            NH FUTURES PIONEER · TEAM 10 · <span className="text-mute/80 normal-case tracking-normal">Rule-Based Trading × LLM Semantic Screening</span>
          </div>
        </div>
      </div>

      {/* replay status */}
      <div className="mx-auto flex items-center gap-3">
        <div className="text-center leading-tight">
          <div className="label !text-cyan">HISTORICAL REPLAY</div>
          <div className="mono text-[15px] font-bold text-ink">2026.11.03 — 11.04</div>
        </div>
        <span
          className="mono rounded border border-line px-2 py-[3px] text-[11px] font-bold text-mute"
          data-tip={"과거 기록 재생 전용.\n주문 API·LLM 서버를 호출하지 않습니다."}
        >
          READ-ONLY · {state.playing ? `PLAYING ×${state.speed}` : "PAUSED"}
        </span>
      </div>

      {/* system status */}
      <div className="flex items-center divide-x divide-line/70">
        <Stat
          k="MODEL"
          v={model}
          tone="#AC8DFF"
          tip={`${meta.llm.model} · ${meta.llm.quantization}\ndigest ${shortHash(meta.llm.model_digest, 16)}…\nOllama ${meta.llm.runtime_version} · temperature ${meta.llm.options?.temperature} · seed ${meta.llm.options?.seed}\nprompt ${meta.llm.prompt_version}`}
        />
        <Stat
          k="MODE"
          v={meta.llm.policy.toUpperCase()}
          tone="#EDF6FF"
          tip={`llm_policy=${meta.llm.policy} (11/04 manifests)\n${meta.order_control.gate_rule}`}
        />
        <Stat
          k="DATA"
          v={dataState}
          tone={meta.validation_pass ? "#428CFF" : "#FFB84D"}
          tip={`무결성 검증 ${meta.validation_passed}/${meta.validation_total} PASS\nsource commit ${shortHash(meta.source_commit, 8)}\nscreening commit ${meta.screening_commit ?? "N/A"}`}
        />
        <div className="flex items-center gap-1 pl-3" role="group" aria-label="Date selector">
          {(["ALL", ...index.days] as string[]).map((d) => (
            <button
              key={d}
              className="btn mono"
              aria-pressed={state.day === d}
              onClick={() => dispatch({ type: "SET_DAY", day: d })}
            >
              {d === "ALL" ? "ALL" : dayLabel(d)}
            </button>
          ))}
          <button
            className="btn ml-1.5 !px-1.5"
            onClick={toggleUrl}
            aria-label={presentation ? "Exit presentation mode" : "Presentation mode"}
            data-tip={presentation ? "발표 모드 종료" : "발표 모드 (1920×1080)"}
            data-tip-right
          >
            {presentation ? <X size={14} /> : <MonitorPlay size={14} />}
          </button>
        </div>
      </div>
    </header>
  );
}
