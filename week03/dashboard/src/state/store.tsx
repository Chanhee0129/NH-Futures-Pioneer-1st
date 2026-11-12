import { createContext, useContext, useEffect, useMemo, useReducer, type Dispatch, type ReactNode } from "react";
import type { Judgment, ReplayData, ReplayEvent, Trade } from "../data/schema";
import { buildIndex, initialState, reducer, type Action, type DayFilter, type ReplayIndex, type ReplayState } from "./replay";

interface Store {
  data: ReplayData;
  index: ReplayIndex;
  state: ReplayState;
  dispatch: Dispatch<Action>;
  trade: Trade | null;
  judgment: Judgment | null;
  cursor: ReplayEvent | null;
  presentation: boolean;
}

const Ctx = createContext<Store | null>(null);

/** 재생 간격(ms): 과거 이벤트를 일정 간격으로 넘긴다. 실시간 수신이 아니다. */
export const STEP_MS = 1100;

export function StoreProvider({
  data,
  presentation = false,
  initialDay = "ALL",
  children,
}: {
  data: ReplayData;
  presentation?: boolean;
  initialDay?: DayFilter;
  children: ReactNode;
}) {
  const index = useMemo(() => buildIndex(data), [data]);
  const [state, dispatch] = useReducer(reducer(index), undefined, () => initialState(index, initialDay));

  useEffect(() => {
    if (!state.playing) return;
    const timer = window.setInterval(() => dispatch({ type: "TICK" }), STEP_MS / state.speed);
    return () => window.clearInterval(timer);
  }, [state.playing, state.speed]);

  const store = useMemo<Store>(
    () => ({
      data,
      index,
      state,
      dispatch,
      trade: state.tradeId ? (index.trades.get(state.tradeId) ?? null) : null,
      judgment: state.judgmentId ? (index.judgments.get(state.judgmentId) ?? null) : null,
      cursor: state.cursorId ? (index.events.get(state.cursorId) ?? null) : null,
      presentation,
    }),
    [data, index, state, presentation],
  );
  return <Ctx.Provider value={store}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const store = useContext(Ctx);
  if (!store) throw new Error("StoreProvider missing");
  return store;
}
