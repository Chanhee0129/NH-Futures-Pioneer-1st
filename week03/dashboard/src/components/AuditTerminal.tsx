import { useEffect, useMemo, useRef, useState } from "react";
import { Braces, Check, Copy, Maximize2, Minimize2, Search } from "lucide-react";
import { useStore } from "../state/store";
import { eventDay } from "../state/replay";
import type { ReplayEvent } from "../data/schema";
import { TONE_HEX, decisionTone, kstDate, kstTimeMs, type Tone } from "../lib/format";
import { Panel, ProvBadge } from "./ui";

type Scope = "ALL" | "TRADE" | "JUDGMENT";

const COMPONENT_TONE: Record<string, Tone> = {
  QUANT: "cyan",
  POLYMARKET: "cyan",
  NH_DEMO: "blue",
  LLM: "purple",
  LLM_FROZEN: "purple",
  SHADOW: "purple",
  ELECTION: "gray",
  SYSTEM: "gray",
};

function statusTone(e: ReplayEvent): Tone {
  const s = e.status ?? "";
  if (["ALLOW", "VETO", "ABSTAIN"].includes(s)) return decisionTone(s);
  if (["PASS", "FILLED", "CLOSED", "OK", "ACKNOWLEDGED", "CLEAN", "TAKE_PROFIT"].includes(s)) return "green";
  if (["BLOCKED", "ERROR", "NOT_CLEAN", "STOP_LOSS"].includes(s)) return "red";
  if (s.startsWith("SKIPPED") || s === "AFTER_ORDER" || s === "OIL_QUOTE_UNAVAILABLE" || s === "IDENTITY_MISMATCH") return "amber";
  return "gray";
}

const refOf = (e: ReplayEvent) => {
  if (!e.source_file) return "N/A";
  const [path, commit] = e.source_file.split("@");
  const parts = path.split("/");
  const run = parts.length > 1 ? parts[parts.length - 2].replace(/^(?:new_run|single_run)_\d{4}(\d{4})_(\d{4}).*$/, "$1-$2") : "";
  return `${run ? run + "/" : ""}${parts[parts.length - 1]}${e.source_line ? ":" + e.source_line : ""}${commit ? "@" + commit : ""}`;
};

export function AuditTerminal() {
  const { data, state, dispatch, presentation } = useStore();
  const [query, setQuery] = useState("");
  const [component, setComponent] = useState("ALL");
  const [scope, setScope] = useState<Scope>("TRADE");
  const [keyOnly, setKeyOnly] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);

  const components = useMemo(() => ["ALL", ...new Set(data.events.map((e) => e.component))], [data]);
  const effectiveScope: Scope = scope === "TRADE" && !state.tradeId ? (state.judgmentId ? "JUDGMENT" : "ALL") : scope === "JUDGMENT" && !state.judgmentId ? "ALL" : scope;

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return data.events.filter((e) => {
      if (keyOnly && !e.key) return false;
      if (component !== "ALL" && e.component !== component) return false;
      if (effectiveScope === "TRADE" && e.trade_id !== state.tradeId) return false;
      if (effectiveScope === "JUDGMENT" && e.judgment_id !== state.judgmentId) return false;
      if (effectiveScope === "ALL" && state.day !== "ALL" && eventDay(e) !== state.day) return false;
      if (q && !`${e.id} ${e.type} ${e.component} ${e.status ?? ""} ${e.summary} ${e.source_file ?? ""}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [data, query, component, effectiveScope, keyOnly, state.tradeId, state.judgmentId, state.day]);

  // 커서 행을 보이는 범위로
  useEffect(() => {
    const row = bodyRef.current?.querySelector<HTMLElement>(`[data-row="${state.cursorId}"]`);
    row?.scrollIntoView({ block: "nearest" });
  }, [state.cursorId, rows]);

  const openJson = (e: ReplayEvent) =>
    dispatch({
      type: "DRAWER",
      content: {
        title: `${e.type} · ${e.id}`,
        subtitle: `${e.ts_kst} · ${e.component}${e.raw_event ? ` · raw: ${e.raw_event}` : ""}`,
        provenance: e.provenance,
        source: e.source_file ? `${e.source_file}${e.source_line ? ":" + e.source_line : ""}` : null,
        refId: e.id,
        body: e.payload,
      },
    });

  const copy = async (id: string) => {
    try {
      await navigator.clipboard.writeText(id);
    } catch {
      /* clipboard 권한이 없는 환경: 표시만 갱신 */
    }
    setCopied(id);
    window.setTimeout(() => setCopied((c) => (c === id ? null : c)), 1200);
  };

  const rowsVisible = presentation ? 5 : expanded ? 18 : 6;

  return (
    <Panel
      title="Audit Log Terminal"
      accent="blue"
      testId="terminal"
      right={
        <>
          <div className="flex items-center gap-1" role="group" aria-label="Log scope">
            {(["ALL", "TRADE", "JUDGMENT"] as Scope[]).map((s) => (
              <button
                key={s}
                className="btn mono !h-[22px] !text-[10.5px]"
                aria-pressed={effectiveScope === s}
                disabled={(s === "TRADE" && !state.tradeId) || (s === "JUDGMENT" && !state.judgmentId)}
                onClick={() => setScope(s)}
                data-testid={`scope-${s}`}
              >
                {s === "TRADE" ? "THIS TRADE" : s === "JUDGMENT" ? "THIS JUDGMENT" : "ALL"}
              </button>
            ))}
          </div>
          {!presentation && (
            <>
              <button className="btn mono !h-[22px] !text-[10.5px]" aria-pressed={keyOnly} onClick={() => setKeyOnly((v) => !v)} data-tip={"KEY: 신호·판단·주문·체결 등 핵심 이벤트만\nOFF: 확률·개표 관측 포함 전체"} data-tip-right>
                KEY ONLY
              </button>
              <select
                aria-label="Component filter"
                value={component}
                onChange={(ev) => setComponent(ev.target.value)}
                className="mono h-[22px] rounded-[5px] border border-line bg-surface px-1 text-[10.5px] text-mute"
              >
                {components.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <label className="flex h-[22px] items-center gap-1 rounded-[5px] border border-line bg-surface px-1.5">
                <Search size={12} className="text-dim" />
                <input
                  aria-label="Search events"
                  value={query}
                  onChange={(ev) => setQuery(ev.target.value)}
                  placeholder="search event / status / file"
                  className="mono w-[190px] bg-transparent text-[11px] text-ink outline-none placeholder:text-dim"
                />
              </label>
              <button className="btn !h-[22px] !px-1.5" aria-label={expanded ? "Collapse log" : "Expand log"} onClick={() => setExpanded((v) => !v)}>
                {expanded ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
              </button>
            </>
          )}
          <span className="mono text-[11px] text-mute" data-testid="log-count">
            {rows.length} / {data.events.length}
          </span>
        </>
      }
    >
      <div className="mono grid grid-cols-[150px_104px_168px_150px_minmax(0,1fr)_270px_56px] items-center border-b border-line/60 px-3 text-[10px] font-bold tracking-[0.1em] text-dim" style={{ height: 20 }}>
        <span>TIME (KST)</span>
        <span>COMPONENT</span>
        <span>EVENT</span>
        <span>STATUS</span>
        <span>DETAIL</span>
        <span>REF</span>
        <span />
      </div>
      <div ref={bodyRef} className="scroll" style={{ height: rowsVisible * 22 }} data-testid="log-body">
        {rows.length === 0 && <div className="mono flex h-full items-center justify-center text-[11.5px] text-dim">NO MATCHING RECORD</div>}
        {rows.map((e) => {
          const selected = state.cursorId === e.id;
          const tone = TONE_HEX[COMPONENT_TONE[e.component] ?? "gray"];
          return (
            <div
              key={e.id}
              data-row={e.id}
              role="button"
              tabIndex={0}
              onClick={() => dispatch({ type: "SELECT_EVENT", id: e.id })}
              onKeyDown={(ev) => ev.key === "Enter" && dispatch({ type: "SELECT_EVENT", id: e.id })}
              className="mono grid h-[22px] cursor-pointer grid-cols-[150px_104px_168px_150px_minmax(0,1fr)_270px_56px] items-center px-3 text-[11.5px] hover:bg-card"
              style={selected ? { background: "rgba(0,216,255,0.12)", boxShadow: "inset 2px 0 0 #00D8FF" } : undefined}
            >
              <span className="text-mute">
                <span className="text-dim">{kstDate(e.ts_ms)}</span> {kstTimeMs(e.ts_ms)}
              </span>
              <span style={{ color: tone }}>{e.component}</span>
              <span className="font-bold text-ink">{e.type}</span>
              <span className="clamp-1" style={{ color: TONE_HEX[statusTone(e)] === "#5F7890" ? "#91A7BC" : TONE_HEX[statusTone(e)] }}>
                {e.provenance !== "RECORDED" && "◐ "}
                {e.status ?? "—"}
              </span>
              <span className="clamp-1 pr-3 font-sans text-[12px] text-ink/80">{e.summary}</span>
              <span className="clamp-1 text-[10.5px] text-dim" title={e.source_file ?? ""}>
                {refOf(e)}
              </span>
              <span className="flex items-center justify-end gap-1">
                <button
                  className="rounded p-[2px] text-dim hover:text-cyan"
                  aria-label={`Open raw JSON ${e.id}`}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    openJson(e);
                  }}
                >
                  <Braces size={13} />
                </button>
                <button
                  className="rounded p-[2px] text-dim hover:text-cyan"
                  aria-label={`Copy log id ${e.id}`}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    void copy(e.id);
                  }}
                >
                  {copied === e.id ? <Check size={13} className="text-green" /> : <Copy size={13} />}
                </button>
              </span>
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

export function JsonDrawer() {
  const { state, dispatch } = useStore();
  const content = state.drawer;
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!content) return;
    const onKey = (ev: KeyboardEvent) => ev.key === "Escape" && dispatch({ type: "DRAWER", content: null });
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [content, dispatch]);

  if (!content) return null;
  const text = content.text ?? JSON.stringify(content.body, null, 2);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      /* ignore */
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1200);
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/55" onClick={() => dispatch({ type: "DRAWER", content: null })} data-testid="drawer">
      <aside
        role="dialog"
        aria-label={content.title}
        className="flex h-full w-[640px] max-w-[92vw] flex-col border-l border-cyan/50 bg-[#071220] shadow-2xl"
        onClick={(ev) => ev.stopPropagation()}
      >
        <header className="border-b border-line p-3">
          <div className="flex items-center gap-2">
            <h3 className="mono text-[13px] font-bold text-ink">{content.title}</h3>
            {content.provenance && <ProvBadge p={content.provenance as "RECORDED"} />}
            <button className="btn ml-auto" onClick={copy}>
              {copied ? <Check size={12} /> : <Copy size={12} />} COPY
            </button>
            <button className="btn" onClick={() => dispatch({ type: "DRAWER", content: null })} aria-label="Close">
              CLOSE
            </button>
          </div>
          {content.subtitle && <div className="mono mt-1 text-[11.5px] text-mute">{content.subtitle}</div>}
          {content.source && (
            <div className="mono mt-1 text-[11px] break-all text-cyan">
              <span className="text-dim">SOURCE </span>
              {content.source}
            </div>
          )}
        </header>
        <pre className="mono scroll m-0 flex-1 p-3 text-[11.5px] leading-[1.5] break-words whitespace-pre-wrap text-ink/90" data-testid="drawer-body">
          {text}
        </pre>
      </aside>
    </div>
  );
}
