import type { CSSProperties, ReactNode } from "react";
import type { Provenance } from "../data/schema";
import { TONE_HEX, type Tone } from "../lib/format";

export function Panel({
  title,
  right,
  children,
  className = "",
  bodyClass = "",
  accent = "cyan",
  testId,
}: {
  title: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClass?: string;
  accent?: Tone;
  testId?: string;
}) {
  return (
    <section className={`panel flex flex-col ${className}`} data-testid={testId} aria-label={title}>
      <header className="flex h-[30px] shrink-0 items-center gap-2 border-b border-line/70 px-3">
        <span className="h-[9px] w-[3px] rounded-sm" style={{ background: TONE_HEX[accent] }} />
        <h2 className="label !text-ink/90">{title}</h2>
        <div className="ml-auto flex items-center gap-1.5">{right}</div>
      </header>
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  );
}

/** 상태 칩: 색 + 텍스트를 항상 함께 표시 */
export function Chip({
  tone = "gray",
  children,
  solid = false,
  dashed = false,
  className = "",
  tip,
}: {
  tone?: Tone;
  children: ReactNode;
  solid?: boolean;
  dashed?: boolean;
  className?: string;
  tip?: string;
}) {
  const hex = TONE_HEX[tone];
  const style: CSSProperties = solid
    ? { background: hex, color: "#050A13", borderColor: hex }
    : { color: tone === "gray" ? "#91A7BC" : hex, borderColor: `${hex}99`, background: `${hex}14` };
  return (
    <span
      data-tip={tip}
      className={`mono inline-flex h-[19px] items-center rounded-[4px] border px-1.5 text-[11px] font-bold tracking-wide whitespace-nowrap ${dashed ? "border-dashed" : ""} ${className}`}
      style={style}
    >
      {children}
    </span>
  );
}

const PROV: Record<Provenance, { tone: Tone; glyph: string; text: string; dashed: boolean }> = {
  RECORDED: { tone: "blue", glyph: "●", text: "RECORDED", dashed: false },
  RETROSPECTIVE: { tone: "amber", glyph: "◐", text: "RETROSPECTIVE", dashed: true },
  SYNTHETIC_TEST: { tone: "gray", glyph: "◇", text: "SYNTHETIC TEST", dashed: true },
  NOT_AVAILABLE: { tone: "gray", glyph: "○", text: "NOT AVAILABLE", dashed: true },
};

export function ProvBadge({ p, short = false }: { p: Provenance; short?: boolean }) {
  const v = PROV[p];
  return (
    <Chip tone={v.tone} dashed={v.dashed} tip={short ? v.text : undefined}>
      {v.glyph}
      {short ? "" : ` ${v.text}`}
    </Chip>
  );
}

export function Field({
  k,
  children,
  tip,
  className = "",
}: {
  k: string;
  children: ReactNode;
  tip?: string;
  className?: string;
}) {
  return (
    <div className={`flex items-baseline justify-between gap-2 ${className}`} data-tip={tip}>
      <span className="label shrink-0 !text-[10.5px]">{k}</span>
      <span className="mono min-w-0 text-right text-[12.5px] text-ink">{children}</span>
    </div>
  );
}

export const NA = ({ text = "N/A" }: { text?: string }) => <span className="mono text-dim">{text}</span>;
