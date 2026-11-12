import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { ReplayData } from "../data/schema";
import { buildLogRows, representativeEventId, type Group, type LlmKind, type LlmResult, type LogRow, type Source } from "../lib/events";
import { buildHybridRows, type HybridRow } from "../lib/hybrid";

export interface Filters {
  date: "ALL" | string;
  /** hybrid = 거래별 Quant×LLM 비교(기본) · event = 시간순 로그 · trade = 거래별 이벤트 묶음 */
  view: "hybrid" | "event" | "trade";
  source: "ALL" | Source;
  type: "ALL" | Group;
  /** LLM 기록 종류 (screening 은 고정 판단 + 반복 호출을 함께 보여 줌) */
  llmKind: "ALL" | LlmKind;
  /** 판단 결과 — llmKind 가 ALL 이면 실시간 모델 응답만 대상 */
  llm: "ALL" | LlmResult;
  query: string;
  system: boolean;
}

interface Store {
  data: ReplayData;
  rows: LogRow[];
  byId: Map<string, LogRow>;
  /** 필터 적용 후 표시 순서 (Trade View 에서는 거래별로 묶인 순서) */
  visible: LogRow[];
  selected: LogRow | null;
  selectedHidden: boolean;
  select: (id: string) => void;
  step: (dir: 1 | -1) => void;
  filters: Filters;
  setFilters: (patch: Partial<Filters>) => void;
  days: string[];
  playing: boolean;
  setPlaying: (v: boolean) => void;
  presentation: boolean;
  hybrid: HybridRow[];
  /** 날짜 필터를 적용한 Hybrid Review 행 */
  hybridVisible: HybridRow[];
  selectedHybrid: HybridRow | null;
  selectTrade: (tradeId: string) => void;
}

const Ctx = createContext<Store | null>(null);
export const STEP_MS = 1200;

export function matchesLlm(r: LogRow, f: Pick<Filters, "llmKind" | "llm">): boolean {
  if (f.llmKind !== "ALL") {
    const kinds: LlmKind[] = f.llmKind === "screening" ? ["screening", "screening_call"] : [f.llmKind];
    if (!r.llmKind || !kinds.includes(r.llmKind)) return false;
  }
  if (f.llm !== "ALL") {
    if (r.llmResult !== f.llm) return false;
    if (f.llmKind === "ALL" && r.llmKind !== "live") return false;
  }
  return true;
}

function matches(r: LogRow, f: Filters): boolean {
  if (f.date !== "ALL" && r.day !== f.date) return false;
  if (!f.system && r.system) return false;
  if (f.source !== "ALL" && r.source !== f.source) return false;
  if (f.type !== "ALL" && r.group !== f.type) return false;
  if (!matchesLlm(r, f)) return false;
  const q = f.query.trim().toLowerCase();
  if (q) {
    const hay = `${r.id} ${r.event.ts_kst} ${r.source} ${r.kind} ${r.result} ${r.context} ${r.tradeLabel ?? ""} ${r.tradeId ?? ""} ${r.judgmentId ?? ""} ${r.event.summary}`.toLowerCase();
    if (!hay.includes(q)) return false;
  }
  return true;
}

/** Trade View: 거래별(T1…T9) 로 묶고, 거래와 연결되지 않은 이벤트는 마지막에 */
export function tradeOrder(rows: LogRow[], data: ReplayData): LogRow[] {
  const rank = new Map(data.trades.map((t) => [t.id, t.n]));
  return [...rows].sort((a, b) => {
    const ra = a.tradeId ? (rank.get(a.tradeId) ?? 99) : 99;
    const rb = b.tradeId ? (rank.get(b.tradeId) ?? 99) : 99;
    return ra - rb || a.ts_ms - b.ts_ms;
  });
}

function readUrl() {
  if (typeof window === "undefined") return new URLSearchParams();
  return new URLSearchParams(window.location.search);
}

export function StoreProvider({ data, presentation = false, children }: { data: ReplayData; presentation?: boolean; children: ReactNode }) {
  const rows = useMemo(() => buildLogRows(data), [data]);
  const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
  const days = useMemo(() => [...new Set(data.trades.map((t) => t.day))].sort(), [data]);

  const hybrid = useMemo(() => buildHybridRows(data, rows), [data, rows]);
  const repDay = data.trades.find((t) => t.id === data.meta.representative_trade_id)?.day ?? "ALL";

  const [filters, setFilterState] = useState<Filters>(() => {
    const p = readUrl();
    const date = p.get("date");
    const view = p.get("view");
    return {
      // 기본: 대표 사례(T8)가 있는 11월 4일
      date: date === "all" ? "ALL" : date && days.includes(date) ? date : repDay,
      view: view === "trade" || view === "event" ? view : "hybrid",
      source: "ALL",
      type: "ALL",
      llmKind: "ALL",
      llm: "ALL",
      query: "",
      system: false,
    };
  });
  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const id = readUrl().get("event");
    return id && byId.has(id) ? id : representativeEventId(data, rows);
  });
  const [playing, setPlaying] = useState(false);

  const visible = useMemo(() => {
    const list = rows.filter((r) => matches(r, filters));
    return filters.view === "trade" ? tradeOrder(list, data) : list;
  }, [rows, filters, data]);

  const select = useCallback((id: string) => setSelectedId(id), []);
  const hybridVisible = useMemo(() => hybrid.filter((h) => filters.date === "ALL" || h.trade.day === filters.date), [hybrid, filters.date]);
  const selectTrade = useCallback(
    (tradeId: string) => {
      const h = hybrid.find((x) => x.trade.id === tradeId);
      if (h) setSelectedId(h.anchorEventId);
    },
    [hybrid],
  );
  const step = useCallback(
    (dir: 1 | -1) => {
      if (filters.view === "hybrid") {
        // Hybrid Review: 거래 단위로 이동
        if (!hybridVisible.length) return;
        const cur = selectedId ? byId.get(selectedId) : null;
        const i = hybridVisible.findIndex((h) => h.trade.id === cur?.tradeId);
        const next = i < 0 ? 0 : Math.min(hybridVisible.length - 1, Math.max(0, i + dir));
        setSelectedId(hybridVisible[next].anchorEventId);
        return;
      }
      if (!visible.length) return;
      const i = visible.findIndex((r) => r.id === selectedId);
      if (i < 0) {
        // 선택이 필터로 숨겨진 경우: 시각 기준으로 가장 가까운 다음/이전 행
        const cur = selectedId ? byId.get(selectedId) : null;
        const t = cur?.ts_ms ?? -Infinity;
        const next = dir > 0 ? visible.find((r) => r.ts_ms > t) : [...visible].reverse().find((r) => r.ts_ms < t);
        setSelectedId((next ?? visible[0]).id);
        return;
      }
      setSelectedId(visible[Math.min(visible.length - 1, Math.max(0, i + dir))].id);
    },
    [visible, selectedId, byId, filters.view, hybridVisible],
  );

  const setFilters = useCallback(
    (patch: Partial<Filters>) => {
      setFilterState((f) => {
        const next = { ...f, ...patch };
        // 날짜를 바꿨는데 선택이 다른 날짜면, 그 날짜의 첫 실시간 LLM 응답(없으면 첫 행)으로 이동
        if (patch.date && patch.date !== "ALL") {
          const cur = selectedId ? byId.get(selectedId) : null;
          if (!cur || cur.day !== patch.date) {
            const inDay = rows.filter((r) => r.day === patch.date && !r.system);
            const pick = inDay.find((r) => r.llmKind === "live") ?? inDay[0];
            if (pick) setSelectedId(pick.id);
          }
        }
        return next;
      });
    },
    [rows, byId, selectedId],
  );

  // 자동 재생: 표시된 다음 행(Hybrid Review 에서는 다음 거래)으로 이동 (부가 기능)
  useEffect(() => {
    if (!playing) return;
    const order = filters.view === "hybrid" ? hybridVisible.map((h) => h.anchorEventId) : visible.map((r) => r.id);
    const cur = selectedId ? byId.get(selectedId) : null;
    const i = filters.view === "hybrid" ? hybridVisible.findIndex((h) => h.trade.id === cur?.tradeId) : order.indexOf(selectedId ?? "");
    if (i >= order.length - 1) {
      setPlaying(false);
      return;
    }
    const timer = window.setTimeout(() => setSelectedId(order[i + 1]), STEP_MS);
    return () => window.clearTimeout(timer);
  }, [playing, visible, hybridVisible, selectedId, filters.view, byId]);

  // URL 동기화: ?date=…&event=E00123&view=trade
  useEffect(() => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    if (selectedId) url.searchParams.set("event", selectedId);
    url.searchParams.set("date", filters.date === "ALL" ? "all" : filters.date);
    if (filters.view !== "hybrid") url.searchParams.set("view", filters.view);
    else url.searchParams.delete("view");
    window.history.replaceState(null, "", url.toString());
  }, [selectedId, filters.date, filters.view]);

  const selected = selectedId ? (byId.get(selectedId) ?? null) : null;
  const store = useMemo<Store>(
    () => ({
      data,
      rows,
      byId,
      visible,
      selected,
      selectedHidden: !!selected && !visible.some((r) => r.id === selected.id),
      select,
      step,
      filters,
      setFilters,
      days,
      playing,
      setPlaying,
      presentation,
      hybrid,
      hybridVisible,
      selectedHybrid: selected?.tradeId ? (hybrid.find((h) => h.trade.id === selected.tradeId) ?? null) : null,
      selectTrade,
    }),
    [data, rows, byId, visible, selected, select, step, filters, setFilters, days, playing, presentation, hybrid, hybridVisible, selectTrade],
  );
  return <Ctx.Provider value={store}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const store = useContext(Ctx);
  if (!store) throw new Error("StoreProvider missing");
  return store;
}
