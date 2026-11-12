import type { ReactNode } from "react";
import { matchesLlm, useStore, type Filters } from "../state/store";
import { GROUP_LABEL, type Group, type LlmKind, type LlmResult, type Source } from "../lib/events";
import { dayLabel } from "../lib/format";

function NavGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mb-3">
      <div className="eyebrow mb-1 px-2.5">{title}</div>
      <div className="flex flex-col gap-0.5">{children}</div>
    </div>
  );
}

function Item({ active, onClick, label, count, dot, testId }: { active: boolean; onClick: () => void; label: ReactNode; count?: number; dot?: string; testId?: string }) {
  return (
    <button className="nav-item" aria-pressed={active} onClick={onClick} data-testid={testId}>
      {dot && <span className="h-[8px] w-[8px] shrink-0 rounded-full" style={{ background: dot }} />}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {count != null && <span className="mono text-[12px] text-dim">{count}</span>}
    </button>
  );
}

/** DateNavigation + EventFilterBar */
export function SideNav() {
  const { rows, filters, setFilters, days } = useStore();
  // 다른 필터는 유지한 채 해당 값만 바꿨을 때의 건수
  const count = (patch: Partial<Filters>) => {
    const f = { ...filters, ...patch };
    return rows.filter(
      (r) =>
        (f.date === "ALL" || r.day === f.date) &&
        (f.system || !r.system) &&
        (f.source === "ALL" || r.source === f.source) &&
        (f.type === "ALL" || r.group === f.type) &&
        matchesLlm(r, f),
    ).length;
  };
  // LLM 기록·판단 건수는 날짜 필터만 적용한 원래 집계 (다른 필터에 따라 바뀌지 않게)
  const llmCount = (patch: Partial<Filters>) => {
    const f = { ...filters, ...patch };
    return rows.filter((r) => (f.date === "ALL" || r.day === f.date) && matchesLlm(r, f)).length;
  };
  const sources: (Source | "ALL")[] = ["ALL", "QUANT", "LLM", "SHADOW", "NH_DEMO", "SYSTEM"];
  const groups: (Group | "ALL")[] = ["ALL", "signal", "inference", "decision", "order", "exit"];
  const results: { id: LlmResult | "ALL"; color?: string }[] = [
    { id: "ALL" },
    { id: "ALLOW", color: "#158766" },
    { id: "VETO", color: "#d34c56" },
    { id: "ABSTAIN", color: "#a46d14" },
  ];
  const kinds: { id: LlmKind | "ALL"; label: string; sub?: string }[] = [
    { id: "ALL", label: "All" },
    { id: "live", label: "실시간 모델 응답" },
    { id: "request", label: "요청 전송" },
    { id: "skipped", label: "실행 안 됨 (SKIPPED)" },
    { id: "screening", label: "사전심사", sub: "판단 2 · 호출 6" },
    { id: "posthoc", label: "사후 평가" },
    { id: "screening_error", label: "기술 오류 (ERROR)" },
  ];
  const kindName = kinds.find((k) => k.id === filters.llmKind)?.label ?? "";

  return (
    <nav className="card scroll flex flex-col p-2.5" aria-label="필터" data-testid="sidenav">
      <NavGroup title="Date">
        {["ALL", ...days].map((d) => (
          <Item key={d} active={filters.date === d} onClick={() => setFilters({ date: d })} label={d === "ALL" ? "전체 (11.03–11.04)" : `2026.${dayLabel(d)}`} count={count({ date: d })} testId={`date-${d}`} />
        ))}
      </NavGroup>
      {filters.view === "hybrid" && (
        <div className="mb-3 rounded-lg bg-soft px-2.5 py-2 text-[11.5px] leading-snug text-mute">
          Hybrid Review에는 Date만 적용됩니다. 아래 필터는 Event Log·Trade Events 탭에 적용됩니다.
        </div>
      )}
      <NavGroup title="Source">
        {sources.map((s) => (
          <Item key={s} active={filters.source === s} onClick={() => setFilters({ source: s })} label={s === "ALL" ? "All" : s} count={count({ source: s })} testId={`source-${s}`} />
        ))}
      </NavGroup>
      <NavGroup title="LLM Records">
        {kinds.map((k) => (
          <Item
            key={k.id}
            active={filters.llmKind === k.id}
            onClick={() => setFilters({ llmKind: k.id, llm: "ALL" })}
            label={k.sub ? <>{k.label} <span className="text-[11.5px] text-dim">{k.sub}</span></> : k.label}
            count={k.id === "ALL" ? undefined : k.id === "screening" ? llmCount({ llmKind: "screening", llm: "ALL" }) - llmCount({ llmKind: "screening_call", llm: "ALL" }) : llmCount({ llmKind: k.id, llm: "ALL" })}
            testId={`kind-${k.id}`}
          />
        ))}
      </NavGroup>
      <NavGroup title={filters.llmKind === "ALL" ? "Judgment · 실시간 응답 기준" : `Judgment · ${kindName}`}>
        {results.map((r) => (
          <Item key={r.id} active={filters.llm === r.id} onClick={() => setFilters({ llm: r.id })} label={r.id === "ALL" ? "All" : r.id} dot={r.color} count={r.id === "ALL" ? undefined : llmCount({ llm: r.id })} testId={`llm-${r.id}`} />
        ))}
      </NavGroup>
      <NavGroup title="Event Type">
        {groups.map((g) => (
          <Item key={g} active={filters.type === g} onClick={() => setFilters({ type: g })} label={g === "ALL" ? "All" : GROUP_LABEL[g]} count={g === "ALL" ? undefined : count({ type: g })} testId={`type-${g}`} />
        ))}
      </NavGroup>
      <label className="mt-auto flex cursor-pointer items-start gap-2 rounded-lg bg-soft p-2.5 text-[12.5px] text-mute">
        <input type="checkbox" className="mt-[3px]" checked={filters.system} onChange={(e) => setFilters({ system: e.target.checked })} data-testid="system-toggle" />
        <span>
          세부 시스템 이벤트 표시
          <span className="block text-[11.5px] text-dim">확률·개표 관측, 주문 접수, 차단된 진입 검사 등</span>
        </span>
      </label>
    </nav>
  );
}
