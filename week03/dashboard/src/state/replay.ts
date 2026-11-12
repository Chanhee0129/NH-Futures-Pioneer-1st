import type { Judgment, ReplayData, ReplayEvent, Trade } from "../data/schema";

export type DayFilter = "ALL" | string;
export type Hypothesis = "H_PLUS" | "H_MINUS" | "H_ZERO";
export type Speed = 1 | 2 | 4;

export interface DrawerContent {
  title: string;
  subtitle?: string;
  provenance?: string;
  source?: string | null;
  refId?: string | null;
  body: unknown;
  text?: string;
}

export interface ReplayState {
  day: DayFilter;
  tradeId: string | null;
  judgmentId: string | null;
  cursorId: string | null;
  playing: boolean;
  speed: Speed;
  hypothesis: Hypothesis | null;
  zoom: "DAY" | "TRADE";
  drawer: DrawerContent | null;
}

export interface ReplayIndex {
  data: ReplayData;
  trades: Map<string, Trade>;
  judgments: Map<string, Judgment>;
  events: Map<string, ReplayEvent>;
  keyEvents: ReplayEvent[];
  days: string[];
}

export type Action =
  | { type: "SELECT_TRADE"; id: string }
  | { type: "SELECT_JUDGMENT"; id: string }
  | { type: "SELECT_EVENT"; id: string }
  | { type: "SET_DAY"; day: DayFilter }
  | { type: "STEP"; dir: 1 | -1 }
  | { type: "TICK" }
  | { type: "PLAY" }
  | { type: "PAUSE" }
  | { type: "RESTART" }
  | { type: "SPEED"; speed: Speed }
  | { type: "HYPOTHESIS"; id: Hypothesis | null }
  | { type: "ZOOM"; zoom: "DAY" | "TRADE" }
  | { type: "DRAWER"; content: DrawerContent | null };

const KST = 9 * 3600 * 1000;
/** 이벤트의 KST 날짜 (YYYY-MM-DD) */
export const eventDay = (e: { ts_ms: number }) => new Date(e.ts_ms + KST).toISOString().slice(0, 10);

export function buildIndex(data: ReplayData): ReplayIndex {
  return {
    data,
    trades: new Map(data.trades.map((t) => [t.id, t])),
    judgments: new Map(data.judgments.map((j) => [j.id, j])),
    events: new Map(data.events.map((e) => [e.id, e])),
    keyEvents: data.events.filter((e) => e.key),
    days: [...new Set(data.trades.map((t) => t.day))].sort(),
  };
}

/** 재생 대상: 핵심 이벤트를 시간순으로. 날짜 필터 적용. */
export function replayList(index: ReplayIndex, day: DayFilter): ReplayEvent[] {
  return day === "ALL" ? index.keyEvents : index.keyEvents.filter((e) => eventDay(e) === day);
}

export function tradeEvents(index: ReplayIndex, tradeId: string, keyOnly = true): ReplayEvent[] {
  return index.data.events.filter((e) => e.trade_id === tradeId && (!keyOnly || e.key));
}

/** 거래 선택 시 커서: 그 거래의 마지막 RECORDED 핵심 이벤트 (전체 경로가 확정된 상태) */
function lastRecordedEvent(index: ReplayIndex, tradeId: string): ReplayEvent | null {
  const list = tradeEvents(index, tradeId).filter((e) => e.provenance === "RECORDED");
  return list.length ? list[list.length - 1] : null;
}

function withTrade(index: ReplayIndex, state: ReplayState, tradeId: string): ReplayState {
  const trade = index.trades.get(tradeId);
  if (!trade) return state;
  const cursor = lastRecordedEvent(index, tradeId);
  return { ...state, tradeId, judgmentId: trade.judgment_id, cursorId: cursor ? cursor.id : state.cursorId };
}

function withEvent(index: ReplayIndex, state: ReplayState, event: ReplayEvent): ReplayState {
  let { tradeId, judgmentId } = state;
  if (event.trade_id) {
    tradeId = event.trade_id;
    judgmentId = event.judgment_id ?? index.trades.get(event.trade_id)?.judgment_id ?? null;
  } else if (event.judgment_id) {
    tradeId = null;
    judgmentId = event.judgment_id;
  }
  return { ...state, tradeId, judgmentId, cursorId: event.id };
}

export function initialState(index: ReplayIndex, day: DayFilter = "ALL"): ReplayState {
  const base: ReplayState = {
    day,
    tradeId: null,
    judgmentId: null,
    cursorId: null,
    playing: false,
    speed: 1,
    hypothesis: null,
    zoom: "DAY",
    drawer: null,
  };
  const representative = index.data.meta.representative_trade_id;
  const inDay = (t: Trade) => day === "ALL" || t.day === day;
  const pick = index.data.trades.find((t) => t.id === representative && inDay(t)) ?? index.data.trades.find(inDay);
  return pick ? withTrade(index, base, pick.id) : base;
}

function cursorPosition(list: ReplayEvent[], index: ReplayIndex, cursorId: string | null): number {
  if (!cursorId) return -1;
  const direct = list.findIndex((e) => e.id === cursorId);
  if (direct >= 0) return direct;
  const cursor = index.events.get(cursorId);
  if (!cursor) return -1;
  const after = list.findIndex((e) => e.ts_ms >= cursor.ts_ms);
  return after < 0 ? list.length - 1 : after - 1;
}

export function reducer(index: ReplayIndex) {
  return (state: ReplayState, action: Action): ReplayState => {
    switch (action.type) {
      case "SELECT_TRADE":
        return withTrade(index, { ...state, playing: false }, action.id);
      case "SELECT_JUDGMENT": {
        const judgment = index.judgments.get(action.id);
        if (!judgment) return state;
        const own = index.keyEvents.filter((e) => e.judgment_id === judgment.id);
        const anchor =
          own.find((e) => ["LLM_RESPONSE", "DECISION_FROZEN", "LLM_REPLAY"].includes(e.type)) ?? own[own.length - 1];
        return {
          ...state,
          playing: false,
          judgmentId: judgment.id,
          tradeId: judgment.linked_trade_id,
          cursorId: anchor ? anchor.id : state.cursorId,
        };
      }
      case "SELECT_EVENT": {
        const event = index.events.get(action.id);
        return event ? withEvent(index, { ...state, playing: false }, event) : state;
      }
      case "SET_DAY": {
        const next = { ...state, day: action.day, playing: false };
        const current = state.tradeId ? index.trades.get(state.tradeId) : null;
        if (action.day === "ALL" || (current && current.day === action.day)) return next;
        const first = initialState(index, action.day);
        return { ...next, tradeId: first.tradeId, judgmentId: first.judgmentId, cursorId: first.cursorId };
      }
      case "STEP":
      case "TICK": {
        const list = replayList(index, state.day);
        if (!list.length) return { ...state, playing: false };
        const dir = action.type === "TICK" ? 1 : action.dir;
        const position = cursorPosition(list, index, state.cursorId);
        const target = Math.min(list.length - 1, Math.max(0, position + dir));
        const atEnd = target === list.length - 1;
        const moved = withEvent(index, state, list[target]);
        return { ...moved, playing: action.type === "TICK" ? state.playing && !atEnd : false };
      }
      case "PLAY": {
        const list = replayList(index, state.day);
        if (!list.length) return state;
        const position = cursorPosition(list, index, state.cursorId);
        // 끝에서 PLAY → 처음부터 다시
        if (position >= list.length - 1) return { ...withEvent(index, state, list[0]), playing: true };
        return { ...state, playing: true };
      }
      case "PAUSE":
        return { ...state, playing: false };
      case "RESTART": {
        const list = replayList(index, state.day);
        return list.length ? { ...withEvent(index, state, list[0]), playing: false } : state;
      }
      case "SPEED":
        return { ...state, speed: action.speed };
      case "HYPOTHESIS":
        return { ...state, hypothesis: state.hypothesis === action.id ? null : action.id };
      case "ZOOM":
        return { ...state, zoom: action.zoom };
      case "DRAWER":
        return { ...state, drawer: action.content };
      default:
        return state;
    }
  };
}

/** 재생 위치 (1-based) / 전체 */
export function replayProgress(index: ReplayIndex, state: ReplayState) {
  const list = replayList(index, state.day);
  return { position: cursorPosition(list, index, state.cursorId) + 1, total: list.length };
}

/** 커서 이벤트가 나타내는 시스템 상태 라벨 (기록된 이벤트 타입에서만 파생) */
export const CORE_STATE: Record<string, string> = {
  MARKET_DATA: "MARKET DATA",
  QUANT_SIGNAL: "RULE MATCHED",
  LLM_REQUEST: "LLM SCREENING",
  LLM_RESPONSE: "JUDGMENT RECORDED",
  ENTRY_ASSESSMENT: "ENTRY CHECK PASSED",
  ORDER_SUBMITTED: "ORDER SUBMITTED",
  FILL: "ORDER FILLED",
  EXIT_TRIGGER: "EXIT RULE HIT",
  CLOSE: "POSITION CLOSED",
  RECONCILIATION: "P&L RECONCILED",
  SHADOW_POLICY: "SHADOW EVALUATED",
  SCREENING_COMPLETED: "FROZEN SCREENING",
  DECISION_FROZEN: "DECISION FROZEN",
  LLM_REPLAY: "POST-HOC REPLAY",
  SESSION_START: "SESSION START",
  SESSION_END: "SESSION END",
};

/** 그래프 노드 id */
export type NodeId = "pm" | "rule" | "gate" | "order" | "fill" | "pnl" | "elec" | "llm" | "judg" | "shadow" | "cmp" | "frozen";

export function nodeOfEvent(e: ReplayEvent): NodeId | null {
  switch (e.type) {
    case "MARKET_DATA":
      return "pm";
    case "QUANT_SIGNAL":
    case "EXIT_TRIGGER":
      return "rule";
    case "ENTRY_ASSESSMENT":
      return "gate";
    case "ORDER_SUBMITTED":
      return "order";
    case "FILL":
    case "CLOSE":
      return "fill";
    case "RECONCILIATION":
      return "pnl";
    case "LLM_REQUEST":
      return "llm";
    case "LLM_RESPONSE":
    case "LLM_REPLAY":
      return "judg";
    case "SHADOW_POLICY":
      return "shadow";
    case "SCREENING_COMPLETED":
    case "DECISION_FROZEN":
      return "frozen";
    default:
      return null;
  }
}

/** 선택된 거래에서 커서 시각까지 도달한 노드 (재생 진행 표현) */
export function reachedNodes(index: ReplayIndex, state: ReplayState): Set<NodeId> {
  const reached = new Set<NodeId>();
  const cursor = state.cursorId ? index.events.get(state.cursorId) : null;
  if (!cursor) return reached;
  if (state.tradeId) {
    for (const e of tradeEvents(index, state.tradeId)) {
      if (e.ts_ms > cursor.ts_ms || e.provenance !== "RECORDED") continue;
      const node = nodeOfEvent(e);
      if (node) reached.add(node);
      if (e.type === "QUANT_SIGNAL") reached.add("pm");
      if (e.type === "LLM_REQUEST" && e.status === "PENDING") reached.add("elec");
      if (e.type === "RECONCILIATION") reached.add("cmp");
    }
  }
  const node = nodeOfEvent(cursor);
  if (node) reached.add(node);
  return reached;
}
