import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventExplorerPage } from "../App";
import { StoreProvider, STEP_MS } from "../state/store";
import { ReplayDataSchema, type ReplayData } from "../data/schema";
import { replay } from "./fixture";

const mount = (data: ReplayData = replay, presentation = true) =>
  render(
    <StoreProvider data={data} presentation={presentation}>
      <EventExplorerPage />
    </StoreProvider>,
  );

const trade = (label: string) => replay.trades.find((t) => t.label === label)!;
const eventOf = (type: string, label: string) => replay.events.find((e) => e.type === type && e.trade_id === trade(label).id)!;
const row = (id: string) => document.querySelector(`[data-row="${id}"]`) as HTMLElement;
const detail = () => within(screen.getByTestId("detail"));

beforeEach(() => window.history.replaceState(null, "", "/"));

describe("explorer basics", () => {
  it("shows the KPI strip from recorded data", () => {
    mount();
    expect(within(screen.getByTestId("kpi-trades")).getByText("9")).toBeTruthy();
    expect(within(screen.getByTestId("kpi-pnl")).getByText("−75 USD")).toBeTruthy();
    expect(within(screen.getByTestId("kpi-llm")).getByText("4")).toBeTruthy();
    expect(screen.getByTestId("kpi-llm").textContent).toContain("생략 1");
    expect(within(screen.getByTestId("kpi-control")).getByText("QUANT ONLY")).toBeTruthy();
  });

  it("opens on the representative LLM decision and syncs the URL", () => {
    mount();
    const e = eventOf("LLM_RESPONSE", "T8");
    expect(row(e.id).getAttribute("aria-selected")).toBe("true");
    expect(detail().getAllByText("ALLOW").length).toBeGreaterThan(0);
    expect(screen.getByTestId("relation").textContent).toContain("PRE-ORDER · SHADOW");
    expect(window.location.search).toContain(`event=${e.id}`);
  });
});

describe("validation scenarios", () => {
  it("A — LLM judgment: input, reason, hypotheses, uncertainty and raw response", () => {
    mount();
    fireEvent.click(row(eventOf("LLM_RESPONSE", "T5").id));
    expect(screen.getByTestId("primary-reason").textContent).toContain("Unclear oil sensitivity");
    expect(screen.getByTestId("input-context").textContent).toContain("83% → 81.5%");
    expect(screen.getByTestId("hypotheses").textContent).toContain("UNSUPPORTED");
    expect(screen.getByTestId("why").textContent).toContain("other oil drivers");
    expect(screen.getByTestId("rule-summary").textContent).toContain("불일치");
    expect(screen.getByTestId("relation").textContent).toContain("AFTER ORDER");
    fireEvent.click(screen.getByTestId("trace-model"));
    expect(screen.getByTestId("trace-body").textContent).toContain('"semantic_decision": "ABSTAIN"');
  });

  it("A — clicking a hypothesis shows the model reason next to the input hypothesis", () => {
    mount();
    fireEvent.click(screen.getByTestId("hyp-H_PLUS"));
    expect(screen.getByTestId("hypotheses").textContent).toContain("입력으로 준 가설 문장");
  });

  it("B — quant signal: probabilities, threshold, rule, direction and the real trade", () => {
    mount();
    fireEvent.click(row(eventOf("QUANT_SIGNAL", "T8").id));
    expect(screen.getByTestId("input-context").textContent).toContain("97.45%");
    expect(screen.getByTestId("input-context").textContent).toContain("±1%p");
    expect(screen.getByTestId("why").textContent).toContain("2/2 충족");
    expect(screen.getByTestId("relation").textContent).toContain("96.14 → 95.90");
    expect(screen.getByTestId("related-trade").querySelectorAll("button").length).toBeGreaterThan(5);
  });

  it("C — SKIPPED_DATA: diagnostic, no model output, not counted as a decision", () => {
    mount();
    fireEvent.click(row(replay.events.find((e) => e.type === "LLM_REQUEST" && e.status === "SKIPPED_DATA")!.id));
    const why = screen.getByTestId("why").textContent!;
    expect(why).toContain("Execution Diagnostic");
    expect(why).toContain("election_context_unusable");
    expect(why).toContain("NOT AVAILABLE");
    expect(why).toContain("유효 판단 수에 포함하지 않음");
    fireEvent.click(screen.getByTestId("trace-model"));
    expect(screen.getByTestId("trace-body").textContent).toContain("NOT AVAILABLE");
  });

  it("D — post-hoc and frozen judgments are labelled, not presented as order decisions", () => {
    mount();
    fireEvent.click(row(replay.events.find((e) => e.type === "LLM_REPLAY")!.id));
    expect(screen.getByTestId("relation").textContent).toContain("POST-HOC ASSESSMENT");
    expect(screen.getByTestId("detail-header").textContent).toContain("POST-HOC");
    fireEvent.click(row(replay.events.find((e) => e.type === "DECISION_FROZEN")!.id));
    expect(screen.getByTestId("relation").textContent).toContain("NOT LINKED");
    fireEvent.click(row(eventOf("QUANT_SIGNAL", "T2").id));
    expect(screen.getByTestId("relation").textContent).toContain("LLM이 없었음");
  });

  it("E — raw trace tabs show stored data with source and rule evaluation", () => {
    mount();
    fireEvent.click(screen.getByTestId("trace-source"));
    expect(screen.getByTestId("trace-body").textContent).toContain("events.jsonl:");
    fireEvent.click(screen.getByTestId("trace-rule"));
    expect(screen.getByTestId("trace-body").textContent).toContain("ALLOW requires H_PLUS POSSIBLE");
    expect(screen.getByTestId("trace-body").textContent).toContain("4/4 충족");
    fireEvent.click(screen.getByTestId("trace-input"));
    expect(screen.getByTestId("trace-body").textContent).toContain('"delta_pp": 1.95');
    expect(screen.getByTestId("trace-body").querySelectorAll("[data-hit]").length).toBeGreaterThan(0);
  });
});

describe("filters and navigation", () => {
  it("LLM result filter shows only matching rows", () => {
    mount();
    fireEvent.click(screen.getByTestId("llm-ABSTAIN"));
    const rows = screen.getByTestId("log-body").querySelectorAll("[data-row]");
    expect(rows.length).toBe(9);
    rows.forEach((r) => expect(r.textContent).toContain("ABSTAIN"));
  });

  it("date filter moves selection to that day's first real LLM response", () => {
    mount();
    fireEvent.click(screen.getByTestId("date-2026-11-03"));
    const rows = screen.getByTestId("log-body").querySelectorAll("[data-row]");
    expect(rows.length).toBe(46);
    fireEvent.click(screen.getByTestId("date-2026-11-04"));
    expect(screen.getByTestId("detail-header").textContent).toContain("11.04");
  });

  it("search by event id and an empty result", () => {
    mount();
    const id = eventOf("FILL", "T3").id;
    fireEvent.change(screen.getByLabelText("이벤트 검색"), { target: { value: id } });
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("이벤트 검색"), { target: { value: "no-such-thing" } });
    expect(screen.getByTestId("log-body").textContent).toContain("조건에 맞는 이벤트가 없습니다");
  });

  it("trade view groups events under trade headers", () => {
    mount();
    fireEvent.click(screen.getByTestId("view-trade"));
    const text = screen.getByTestId("log-body").textContent!;
    expect(text.indexOf("T1")).toBeLessThan(text.indexOf("T9"));
    expect(text).toContain("LLM NOT LINKED");
    expect(text).toContain("거래와 연결되지 않은 이벤트");
  });

  it("system toggle reveals detailed events", () => {
    mount();
    const before = screen.getByTestId("log-body").querySelectorAll("[data-row]").length;
    fireEvent.click(screen.getByTestId("system-toggle"));
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]").length).toBe(replay.events.length);
    expect(before).toBe(102);
  });

  it("keyboard and prev/next move through visible rows", () => {
    mount();
    const start = screen.getByTestId("position").textContent!;
    fireEvent.keyDown(screen.getByTestId("event-log"), { key: "ArrowDown" });
    fireEvent.click(screen.getByLabelText("다음 이벤트"));
    fireEvent.click(screen.getByLabelText("이전 이벤트"));
    const [a] = start.split(" / ").map(Number);
    expect(screen.getByTestId("position").textContent).toBe(`${a + 1} / 102`);
  });

  it("timeline marker selects its event", () => {
    mount();
    const e = eventOf("QUANT_SIGNAL", "T1");
    fireEvent.click(document.querySelector(`[data-marker="${e.id}"]`)!);
    expect(row(e.id).getAttribute("aria-selected")).toBe("true");
  });
});

describe("playback (timers)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());
  it("advances while playing and stops on pause", () => {
    mount();
    const pos = () => Number(screen.getByTestId("position").textContent!.split(" / ")[0]);
    const p0 = pos();
    fireEvent.click(screen.getByLabelText("재생"));
    // 각 단계는 렌더 후 다음 타이머를 건다
    act(() => void vi.advanceTimersByTime(STEP_MS + 10));
    act(() => void vi.advanceTimersByTime(STEP_MS + 10));
    expect(pos()).toBe(p0 + 2);
    fireEvent.click(screen.getByLabelText("일시정지"));
    act(() => void vi.advanceTimersByTime(STEP_MS * 3));
    expect(pos()).toBe(p0 + 2);
  });
});

describe("missing data", () => {
  it("renders without LLM records or quotes", () => {
    const stripped = ReplayDataSchema.parse({
      ...replay,
      judgments: [],
      series: {},
      trades: replay.trades.map((t) => ({ ...t, judgment_id: null, retro_judgment_id: null, link: null })),
      events: replay.events.filter((e) => !e.component.startsWith("LLM") && e.component !== "SHADOW"),
    });
    mount(stripped);
    expect(screen.getByTestId("relation").textContent).toContain("NOT LINKED");
    expect(screen.getByTestId("log-body").textContent).not.toContain("LLM_RESPONSE");
    fireEvent.click(screen.getByTestId("trace-model"));
    expect(screen.getByTestId("trace-body").textContent).toContain("NOT AVAILABLE");
  });
});
