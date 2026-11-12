import { describe, expect, it } from "vitest";
import { buildIndex, eventDay, initialState, reachedNodes, reducer, replayList, replayProgress } from "../state/replay";
import { replay } from "./fixture";

const index = buildIndex(replay);
const reduce = reducer(index);
const byLabel = (label: string) => replay.trades.find((t) => t.label === label)!;

describe("replay state", () => {
  it("starts on the representative trade with its judgment", () => {
    const s = initialState(index);
    expect(s.tradeId).toBe(replay.meta.representative_trade_id);
    expect(s.judgmentId).toBe(index.trades.get(s.tradeId!)!.judgment_id);
    expect(index.events.get(s.cursorId!)!.trade_id).toBe(s.tradeId);
    expect(s.playing).toBe(false);
  });

  it("restart → first event, step forward/back moves one event", () => {
    const list = replayList(index, "ALL");
    let s = reduce(initialState(index), { type: "RESTART" });
    expect(s.cursorId).toBe(list[0].id);
    s = reduce(s, { type: "STEP", dir: 1 });
    s = reduce(s, { type: "STEP", dir: 1 });
    expect(s.cursorId).toBe(list[2].id);
    s = reduce(s, { type: "STEP", dir: -1 });
    expect(s.cursorId).toBe(list[1].id);
    expect(replayProgress(index, s)).toEqual({ position: 2, total: list.length });
  });

  it("does not step past either end", () => {
    const list = replayList(index, "ALL");
    let s = reduce(initialState(index), { type: "RESTART" });
    s = reduce(s, { type: "STEP", dir: -1 });
    expect(s.cursorId).toBe(list[0].id);
    for (let i = 0; i < list.length + 5; i++) s = reduce(s, { type: "STEP", dir: 1 });
    expect(s.cursorId).toBe(list[list.length - 1].id);
  });

  it("play ticks through events and stops at the end", () => {
    const list = replayList(index, "2026-11-03");
    let s = reduce(initialState(index, "2026-11-03"), { type: "RESTART" });
    s = reduce(s, { type: "PLAY" });
    expect(s.playing).toBe(true);
    for (let i = 0; i < list.length + 3 && s.playing; i++) s = reduce(s, { type: "TICK" });
    expect(s.playing).toBe(false);
    expect(s.cursorId).toBe(list[list.length - 1].id);
    // 끝에서 PLAY 를 누르면 처음부터 다시 재생
    s = reduce(s, { type: "PLAY" });
    expect(s.cursorId).toBe(list[0].id);
    expect(s.playing).toBe(true);
  });

  it("stepping selects the trade and judgment of the cursor event", () => {
    let s = reduce(initialState(index), { type: "RESTART" });
    const seen = new Set<string>();
    for (let i = 0; i < replayList(index, "ALL").length; i++) {
      const e = index.events.get(s.cursorId!)!;
      if (e.trade_id) {
        expect(s.tradeId).toBe(e.trade_id);
        seen.add(e.trade_id);
      }
      if (e.component === "LLM_FROZEN") {
        expect(s.tradeId).toBeNull();
        expect(s.judgmentId).toBe(e.judgment_id);
      }
      s = reduce(s, { type: "STEP", dir: 1 });
    }
    expect(seen.size).toBe(9);
  });

  it("day filter limits the replay list and reselects a trade of that day", () => {
    const s = reduce(initialState(index), { type: "SET_DAY", day: "2026-11-03" });
    expect(index.trades.get(s.tradeId!)!.day).toBe("2026-11-03");
    expect(replayList(index, "2026-11-03").every((e) => eventDay(e) === "2026-11-03")).toBe(true);
    expect(replayList(index, "2026-11-03").length).toBeLessThan(replayList(index, "ALL").length);
  });

  it("selecting a trade without a judgment clears the judgment", () => {
    const s = reduce(initialState(index), { type: "SELECT_TRADE", id: byLabel("T1").id });
    expect(s.judgmentId).toBeNull();
    expect(index.events.get(s.cursorId!)!.type).toBe("RECONCILIATION");
  });

  it("selecting a judgment selects its linked trade (or none for frozen)", () => {
    const t9 = byLabel("T9");
    let s = reduce(initialState(index), { type: "SELECT_JUDGMENT", id: t9.judgment_id! });
    expect(s.tradeId).toBe(t9.id);
    expect(index.events.get(s.cursorId!)!.type).toBe("LLM_RESPONSE");
    s = reduce(s, { type: "SELECT_JUDGMENT", id: "FROZEN-H_PLUS" });
    expect(s.tradeId).toBeNull();
    expect(index.events.get(s.cursorId!)!.type).toBe("DECISION_FROZEN");
  });

  it("reached nodes grow with the cursor and never include unrecorded LLM steps", () => {
    const t8 = byLabel("T8");
    let s = reduce(initialState(index), { type: "SELECT_TRADE", id: t8.id });
    expect([...reachedNodes(index, s)].sort()).toEqual(["cmp", "elec", "fill", "gate", "judg", "llm", "order", "pm", "pnl", "rule", "shadow"]);
    const signal = replay.events.find((e) => e.trade_id === t8.id && e.type === "QUANT_SIGNAL")!;
    s = reduce(s, { type: "SELECT_EVENT", id: signal.id });
    expect([...reachedNodes(index, s)].sort()).toEqual(["pm", "rule"]);
    // 11/03 거래: LLM 경로는 끝까지 도달하지 않는다
    s = reduce(s, { type: "SELECT_TRADE", id: byLabel("T2").id });
    const reached = reachedNodes(index, s);
    for (const node of ["llm", "judg", "shadow", "elec"] as const) expect(reached.has(node)).toBe(false);
  });

  it("toggles hypothesis, speed and zoom", () => {
    let s = reduce(initialState(index), { type: "HYPOTHESIS", id: "H_MINUS" });
    expect(s.hypothesis).toBe("H_MINUS");
    s = reduce(s, { type: "HYPOTHESIS", id: "H_MINUS" });
    expect(s.hypothesis).toBeNull();
    expect(reduce(s, { type: "SPEED", speed: 4 }).speed).toBe(4);
    expect(reduce(s, { type: "ZOOM", zoom: "TRADE" }).zoom).toBe("TRADE");
  });
});
