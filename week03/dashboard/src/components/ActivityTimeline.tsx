import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { useStore } from "../state/store";
import type { LogRow } from "../lib/events";
import { dayLabel, kstHm, kstTimeMs } from "../lib/format";

const LANES = [
  { id: "quant", label: "Quant 신호", test: (r: LogRow) => r.event.type === "QUANT_SIGNAL" },
  { id: "llm", label: "LLM 실제 호출", test: (r: LogRow) => (r.event.type === "LLM_RESPONSE" || r.event.type === "LLM_REQUEST") && !r.tag && (r.event.type === "LLM_RESPONSE" || r.result !== "SENT") },
  { id: "pre", label: "LLM 사전·사후", test: (r: LogRow) => r.event.type === "DECISION_FROZEN" || r.event.type === "LLM_REPLAY" },
  { id: "nh", label: "NH 주문·청산", test: (r: LogRow) => r.event.type === "FILL" || r.event.type === "CLOSE" },
] as const;

const COLOR: Record<string, string> = {
  allow: "#158766",
  veto: "#d34c56",
  abstain: "#a46d14",
  skipped: "#8993a5",
  error: "#d34c56",
  long: "#506cf5",
  short: "#0e7490",
  neutral: "#64748b",
  up: "#d9363e",
  down: "#2f5bd3",
};

function useWidth() {
  const ref = useRef<HTMLDivElement | null>(null);
  const [w, setW] = useState(600);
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

const LABEL_W = 92;
const LANE_H = 14;

function DayStrip({ day, compact }: { day: string; compact: boolean }) {
  const { rows, data, selected, select } = useStore();
  const [ref, width] = useWidth();
  const sessions = data.sessions.filter((s) => s.day === day);
  const dayRows = rows.filter((r) => r.day === day);
  const t0 = Math.min(...sessions.map((s) => s.start_ms), ...dayRows.filter((r) => !r.system).map((r) => r.ts_ms));
  const t1 = Math.max(...sessions.map((s) => s.end_ms), ...dayRows.filter((r) => !r.system).map((r) => r.ts_ms));
  const x = (ms: number) => LABEL_W + 6 + ((ms - t0) / (t1 - t0 || 1)) * (width - LABEL_W - 14);
  const hours: number[] = [];
  for (let t = Math.ceil(t0 / 3_600_000) * 3_600_000; t <= t1; t += 3_600_000) hours.push(t);
  const lanes = compact ? LANES.filter((l) => l.id === "quant" || l.id === "llm") : LANES;
  const H = lanes.length * LANE_H + 16;

  return (
    <div ref={ref} className="min-w-0 flex-1" data-testid={`timeline-${day}`}>
      <div className="mb-0.5 text-[12px] font-semibold text-ink">{`2026.${dayLabel(day)}`}</div>
      <svg width={width} height={H} className="block">
        {sessions.map((s) => (
          <rect key={s.id} x={x(s.start_ms)} y={0} width={Math.max(1, x(s.end_ms) - x(s.start_ms))} height={lanes.length * LANE_H} fill="#eef1f6" rx="3" />
        ))}
        {lanes.map((lane, i) => (
          <g key={lane.id}>
            <text x={0} y={i * LANE_H + 11} fontSize="11" fill="#64748b">
              {lane.label}
            </text>
            <line x1={LABEL_W} x2={width - 4} y1={i * LANE_H + 7.5} y2={i * LANE_H + 7.5} stroke="#e2e7f0" />
          </g>
        ))}
        {hours.map((h) => (
          <text key={h} x={x(h)} y={H - 2} textAnchor="middle" className="mono" fontSize="10" fill="#94a3b8">
            {kstHm(h)}
          </text>
        ))}
        {selected && selected.day === day && <line x1={x(selected.ts_ms)} x2={x(selected.ts_ms)} y1={-2} y2={lanes.length * LANE_H} stroke="#506cf5" strokeWidth="1.5" data-testid="timeline-cursor" />}
        {lanes.map((lane, i) =>
          dayRows.filter(lane.test).map((r) => {
            const cx = x(r.ts_ms);
            const cy = i * LANE_H + 7.5;
            const sel = selected?.id === r.id;
            const c = COLOR[r.tone];
            return (
              <g key={r.id} style={{ cursor: "pointer" }} onClick={() => select(r.id)} data-marker={r.id}>
                <title>{`${kstTimeMs(r.ts_ms)} ${r.source} ${r.kind} ${r.result}${r.tag ? ` (${r.tag})` : ""}`}</title>
                <rect x={cx - 6} y={cy - 7} width="12" height="14" fill="transparent" />
                {lane.id === "llm" || lane.id === "pre" ? (
                  <rect x={cx - 4.5} y={cy - 4.5} width="9" height="9" transform={`rotate(45 ${cx} ${cy})`} fill={lane.id === "pre" ? "#fff" : c} stroke={c} strokeWidth={lane.id === "pre" ? 1.6 : 0} strokeDasharray={r.tag === "POST-HOC" ? "2 1.5" : undefined} />
                ) : lane.id === "quant" ? (
                  <circle cx={cx} cy={cy} r="4" fill={c} />
                ) : (
                  <rect x={cx - 1.2} y={cy - 5} width="2.4" height="10" fill={r.event.type === "CLOSE" ? "#18253a" : "#94a3b8"} />
                )}
                {sel && <circle cx={cx} cy={cy} r="8" fill="none" stroke="#506cf5" strokeWidth="1.6" />}
              </g>
            );
          }),
        )}
      </svg>
    </div>
  );
}

export function ActivityTimeline({ compact = false }: { compact?: boolean }) {
  const { days, filters, step, playing, setPlaying, visible, selected } = useStore();
  const shown = filters.date === "ALL" ? days : [filters.date];
  const pos = selected ? visible.findIndex((r) => r.id === selected.id) + 1 : 0;
  return (
    <div className="card mb-2.5 flex items-stretch gap-4 px-4 py-2" data-testid="activity">
      <div className="flex min-w-0 flex-1 gap-6">
        {shown.map((d) => (
          <DayStrip key={d} day={d} compact={compact} />
        ))}
      </div>
      <div className="flex w-[150px] shrink-0 flex-col justify-center gap-1.5 border-l border-line pl-4">
        <div className="eyebrow">Navigate</div>
        <div className="flex items-center gap-1">
          <button className="btn !px-2" aria-label="이전 이벤트" onClick={() => step(-1)}>
            <ChevronLeft size={15} />
          </button>
          <button className="btn !px-2" aria-label={playing ? "일시정지" : "재생"} aria-pressed={playing} onClick={() => setPlaying(!playing)}>
            {playing ? <Pause size={14} /> : <Play size={14} />}
          </button>
          <button className="btn !px-2" aria-label="다음 이벤트" onClick={() => step(1)}>
            <ChevronRight size={15} />
          </button>
        </div>
        <div className="mono text-[11.5px] text-mute" data-testid="position">
          {pos > 0 ? `${pos} / ${visible.length}` : `— / ${visible.length}`}
        </div>
      </div>
    </div>
  );
}
