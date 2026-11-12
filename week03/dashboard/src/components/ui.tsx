import { useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import type { Tone } from "../lib/events";

const TONE: Record<Tone, string> = {
  allow: "bg-[#e7f5ef] text-allow border-[#bfe3d3]",
  veto: "bg-[#fbecee] text-veto border-[#f2c6ca]",
  abstain: "bg-[#fbf1e1] text-abstain border-[#efd8ae]",
  skipped: "bg-[#f1f3f6] text-skipped border-[#dde1e8]",
  error: "bg-[#fbecee] text-veto border-[#f2c6ca]",
  long: "bg-primary-soft text-primary border-[#c9d2fc]",
  short: "bg-[#e7f3f7] text-[#0e7490] border-[#bfdfe8]",
  neutral: "bg-[#f1f4f9] text-[#3e4c63] border-[#dfe4ec]",
  up: "bg-[#fdeced] text-up border-[#f5c9cb]",
  down: "bg-[#eaf0fd] text-down border-[#c8d5f6]",
};

/** 상태 배지: 색과 함께 항상 글자로 표시 */
export function Badge({ tone = "neutral", children, dashed = false, title, size = "md" }: { tone?: Tone; children: ReactNode; dashed?: boolean; title?: string; size?: "sm" | "md" | "lg" }) {
  const sz = size === "lg" ? "h-[30px] px-3 text-[15px] font-bold" : size === "sm" ? "h-[20px] px-1.5 text-[11.5px] font-semibold" : "h-[23px] px-2 text-[12.5px] font-semibold";
  return (
    <span title={title} className={`inline-flex items-center rounded-full border whitespace-nowrap ${sz} ${dashed ? "border-dashed" : ""} ${TONE[tone]}`}>
      {children}
    </span>
  );
}

const PROV: Record<string, { text: string; tone: Tone; title: string }> = {
  RECORDED: { text: "RECORDED", tone: "neutral", title: "당시 실행 중 저장된 원본 기록" },
  RETROSPECTIVE: { text: "POST-HOC", tone: "abstain", title: "실행 이후 별도로 만든 평가·계산 — 당시 판단 아님" },
  SYNTHETIC_TEST: { text: "SYNTHETIC TEST", tone: "skipped", title: "시험용 합성 입력" },
  NOT_AVAILABLE: { text: "NOT AVAILABLE", tone: "skipped", title: "원본 기록 없음" },
};

export function Prov({ p }: { p: string }) {
  const v = PROV[p] ?? { text: p, tone: "neutral" as Tone, title: p };
  return (
    <Badge tone={v.tone} size="sm" dashed={p !== "RECORDED"} title={v.title}>
      {v.text}
    </Badge>
  );
}

export function SourceChip({ source }: { source: string }) {
  const color: Record<string, string> = { QUANT: "#506cf5", LLM: "#7c5cd6", SHADOW: "#64748b", NH_DEMO: "#0e7490", SYSTEM: "#94a3b8" };
  return (
    <span className="mono inline-flex items-center gap-1.5 text-[12px] font-semibold" style={{ color: color[source] ?? "#64748b" }}>
      <span className="h-[7px] w-[7px] rounded-full" style={{ background: color[source] ?? "#94a3b8" }} />
      {source}
    </span>
  );
}

export function Card({ title, aside, children, className = "", testId }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; testId?: string }) {
  return (
    <section className={`card ${className}`} data-testid={testId}>
      {title && (
        <header className="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <h3 className="m-0 text-[13.5px] font-bold text-ink">{title}</h3>
          {aside && <div className="ml-auto flex items-center gap-1.5 text-[12px] text-mute">{aside}</div>}
        </header>
      )}
      <div className="px-4 py-3">{children}</div>
    </section>
  );
}

export function KV({ rows, cols = "max-content" }: { rows: [ReactNode, ReactNode][]; cols?: string }) {
  return (
    <dl className="m-0 grid gap-x-4 gap-y-[5px]" style={{ gridTemplateColumns: `${cols} minmax(0,1fr)` }}>
      {rows.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-[12.5px] text-mute">{k}</dt>
          <dd className="m-0 min-w-0 text-[13.5px] text-ink">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="btn !h-[26px] !px-2 !text-[12px]"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
        } catch {
          /* 권한 없는 환경 */
        }
        setDone(true);
        window.setTimeout(() => setDone(false), 1200);
      }}
    >
      {done ? <Check size={13} /> : <Copy size={13} />} {done ? "Copied" : label}
    </button>
  );
}

/** JSON 코드 뷰어. highlight 키가 들어간 줄을 강조해 UI 근거와 원본 필드를 연결한다. */
export function JsonView({ value, text, highlight = [], maxHeight = 260 }: { value?: unknown; text?: string; highlight?: string[]; maxHeight?: number }) {
  const body = text ?? JSON.stringify(value, null, 2) ?? "null";
  const keys = highlight.map((k) => `"${k}":`);
  const lines = body.split("\n");
  return (
    <pre className="mono scroll m-0 rounded-lg border border-line bg-soft py-2 text-[12px] leading-[1.55] text-[#334155]" style={{ maxHeight }} data-testid="json-view">
      {lines.map((line, i) => {
        const hit = keys.some((k) => line.includes(k));
        return (
          <div key={i} className={`flex px-3 ${hit ? "bg-[#fff6d6]" : ""}`} data-hit={hit || undefined}>
            <span className="mr-3 w-7 shrink-0 text-right text-dim select-none">{i + 1}</span>
            <span className="break-all whitespace-pre-wrap">{line}</span>
          </div>
        );
      })}
    </pre>
  );
}

export const NA = ({ text = "N/A" }: { text?: string }) => <span className="text-dim">{text}</span>;
