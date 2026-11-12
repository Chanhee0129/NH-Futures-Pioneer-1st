import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventExplorerPage } from "../App";
import { StoreProvider, STEP_MS } from "../state/store";
import { ReplayDataSchema, type ReplayData } from "../data/schema";
import { replay } from "./fixture";

const mount = (data: ReplayData = replay, presentation = false) =>
  render(
    <StoreProvider data={data} presentation={presentation}>
      <EventExplorerPage />
    </StoreProvider>,
  );

const trade = (label: string) => replay.trades.find((t) => t.label === label)!;
const eventOf = (type: string, label: string) => replay.events.find((e) => e.type === type && e.trade_id === trade(label).id)!;
const row = (id: string) => document.querySelector(`[data-row="${id}"]`) as HTMLElement;
const hrow = (label: string) => document.querySelector(`[data-trade="${label}"]`) as HTMLElement;
const text = (id: string) => screen.getByTestId(id).textContent ?? "";
const FORBIDDEN = /approved the actual order|prevented the trade|improved profitability|LLM 승인 주문|LLM이 주문을 (승인|차단)/i;

/* ================================================================== Hybrid Review (기본 화면) */

describe("hybrid review (default screen)", () => {
  beforeEach(() => window.history.replaceState(null, "", "/"));

  it("opens on 11/04 with T8 selected and both decisions side by side", () => {
    mount();
    expect(screen.getByTestId("tab-hybrid").getAttribute("aria-selected")).toBe("true");
    expect(screen.getByTestId("hybrid-body").querySelectorAll("[data-trade]")).toHaveLength(5);
    expect(hrow("T8").getAttribute("aria-selected")).toBe("true");
    expect(text("quant-card")).toContain("95.5% → 97.45%");
    expect(text("quant-card")).toContain("|Δ| ≥ 1%p ✓");
    expect(text("quant-card")).toContain("−28 USD");
    expect(text("llm-card")).toContain("ALLOW");
    expect(text("llm-card")).toContain("Reviewed Before Order");
    expect(text("integration-status")).toContain("LLM REVIEWED BEFORE ORDER · SHADOW ONLY");
    expect(text("integration-status")).toContain("ORDER CONTROLLED BY QUANT");
    expect(text("primary-reason")).toContain("H_PLUS is unverified but plausible");
    expect(text("hypotheses")).toContain("POSSIBLE");
    expect(window.location.search).toContain("date=2026-11-04");
    expect(window.location.search).toContain(`event=${eventOf("LLM_RESPONSE", "T8").id}`);
  });

  it("table rows and the paired panel stay in sync for T5–T9", () => {
    mount();
    const expectations: [string, string, string][] = [
      ["T5", "ABSTAIN", "Reviewed After Order"],
      ["T6", "ALLOW", "Reviewed After Order"],
      ["T7", "SKIPPED_DATA", "No Model Output"],
      ["T8", "ALLOW", "Reviewed Before Order"],
      ["T9", "ALLOW", "Reviewed Before Order"],
    ];
    for (const [label, decision, timing] of expectations) {
      fireEvent.click(hrow(label));
      expect(hrow(label).getAttribute("aria-selected")).toBe("true");
      expect(text("quant-card")).toContain(trade(label).side);
      expect(text("llm-card")).toContain(decision);
      expect(text("llm-card")).toContain(timing);
      expect(text("two-lane")).toContain(`Decision Timeline · ${label}`);
    }
  });

  it("T5 shows a POLICY MISMATCH and is not presented as pre-order approval", () => {
    mount();
    fireEvent.click(hrow("T5"));
    expect(text("llm-card")).toContain("POLICY MISMATCH");
    expect(text("integration-status")).toContain("LLM REVIEWED AFTER ORDER");
    expect(text("integration-status")).not.toContain("BEFORE ORDER");
    expect(text("rule-summary")).toContain("규칙상 VETO");
    expect(text("raw-check")).toContain("horizon_assessment=INCOMPATIBLE");
  });

  it("T7 is a system state, not a model judgment", () => {
    mount();
    fireEvent.click(hrow("T7"));
    expect(text("llm-card")).toContain("판단 수 미포함");
    expect(text("integration-status")).toContain("NO MODEL OUTPUT");
    expect(text("why")).toContain("Execution Diagnostic");
  });

  it("11/03 trades keep 'LLM not run'", () => {
    mount();
    fireEvent.click(screen.getAllByTestId("date-2026-11-03")[0]);
    expect(screen.getByTestId("hybrid-body").querySelectorAll("[data-trade]")).toHaveLength(4);
    fireEvent.click(hrow("T2"));
    expect(text("llm-card")).toContain("LLM NOT RUN");
    expect(text("integration-status")).toContain("NO LLM REVIEW IN THIS RUN");
    expect(text("two-lane")).toContain("LLM NOT RUN");
  });

  it("ALLOW is labelled as a relationship assessment, never as profitability or order approval", () => {
    mount();
    expect(text("opinion-note")).toContain("수익성을 검증한 결과가 아님");
    expect(text("opinion-note")).toContain("Plausibility is not alpha or profitability.");
    for (const label of ["T5", "T6", "T7", "T8", "T9"]) {
      fireEvent.click(hrow(label));
      expect(document.body.textContent).not.toMatch(FORBIDDEN);
    }
  });

  it("'Event Log에서 보기' opens the same event in the log", () => {
    mount();
    fireEvent.click(hrow("T9"));
    fireEvent.click(screen.getByTestId("open-in-log"));
    expect(screen.getByTestId("tab-event").getAttribute("aria-selected")).toBe("true");
    expect(row(eventOf("LLM_RESPONSE", "T9").id).getAttribute("aria-selected")).toBe("true");
  });

  it("prev/next move between trades in Hybrid Review", () => {
    mount();
    fireEvent.click(screen.getByLabelText("다음 이벤트"));
    expect(hrow("T9").getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByLabelText("이전 이벤트"));
    fireEvent.click(screen.getByLabelText("이전 이벤트"));
    expect(hrow("T7").getAttribute("aria-selected")).toBe("true");
  });

  it("hypothesis row expands to compare with the input hypothesis", () => {
    mount();
    fireEvent.click(screen.getByTestId("hyp-H_PLUS"));
    expect(text("hypotheses")).toContain("입력으로 준 가설 문장");
  });

  it("presentation mode keeps the hybrid table and the T8 comparison", () => {
    mount(replay, true);
    expect(screen.getByTestId("presentation-layout")).toBeTruthy();
    expect(screen.queryByTestId("sidenav")).toBeNull();
    expect(text("quant-card")).toContain("LONG");
    expect(text("llm-card")).toContain("ALLOW");
  });
});

/* ================================================================== Event Log (기존 기능 보존) */

describe("event log scenarios", () => {
  beforeEach(() => window.history.replaceState(null, "", "/?view=event&date=all"));

  it("A — LLM judgment: reason, hypotheses, uncertainty, input and raw response", () => {
    mount();
    fireEvent.click(row(eventOf("LLM_RESPONSE", "T5").id));
    expect(text("primary-reason")).toContain("Unclear oil sensitivity");
    expect(text("input-expander")).toContain("83% → 81.5%");
    expect(text("hypotheses")).toContain("UNSUPPORTED");
    expect(text("why")).toContain("other oil drivers");
    expect(text("rule-summary")).toContain("불일치");
    expect(text("relation")).toContain("AFTER ORDER");
    fireEvent.click(screen.getByTestId("trace-model"));
    expect(text("trace-body")).toContain('"semantic_decision": "ABSTAIN"');
  });

  it("B — quant signal: probabilities, threshold, rule, direction and the real trade", () => {
    mount();
    fireEvent.click(row(eventOf("QUANT_SIGNAL", "T8").id));
    expect(text("input-context")).toContain("97.45%");
    expect(text("input-context")).toContain("±1%p");
    expect(text("why")).toContain("2/2 충족");
    expect(text("relation")).toContain("96.14 → 95.90");
    expect(screen.getByTestId("related-trade").querySelectorAll("button").length).toBeGreaterThan(5);
  });

  it("C — SKIPPED_DATA: diagnostic, no model output, not counted", () => {
    mount();
    fireEvent.click(row(replay.events.find((e) => e.type === "LLM_REQUEST" && e.status === "SKIPPED_DATA")!.id));
    const why = text("why");
    expect(why).toContain("Execution Diagnostic");
    expect(why).toContain("election_context_unusable");
    expect(why).toContain("NOT AVAILABLE");
    expect(why).toContain("유효 판단 수에 포함하지 않음");
    fireEvent.click(screen.getByTestId("trace-model"));
    expect(text("trace-body")).toContain("NOT AVAILABLE");
  });

  it("D — post-hoc and frozen judgments are labelled, not presented as order decisions", () => {
    mount();
    fireEvent.click(row(replay.events.find((e) => e.type === "LLM_REPLAY")!.id));
    expect(text("relation")).toContain("POST-HOC ASSESSMENT");
    expect(text("detail-header")).toContain("POST-HOC");
    fireEvent.click(row(replay.events.find((e) => e.type === "DECISION_FROZEN")!.id));
    expect(text("relation")).toContain("NOT LINKED");
    fireEvent.click(row(eventOf("QUANT_SIGNAL", "T2").id));
    expect(text("relation")).toContain("LLM이 없었음");
  });

  it("E — raw trace tabs show stored data with source and rule evaluation", () => {
    mount();
    fireEvent.click(row(eventOf("LLM_RESPONSE", "T8").id));
    fireEvent.click(screen.getByTestId("trace-source"));
    expect(text("trace-body")).toContain("events.jsonl:");
    fireEvent.click(screen.getByTestId("trace-rule"));
    expect(text("trace-body")).toContain("ALLOW requires H_PLUS POSSIBLE");
    expect(text("trace-body")).toContain("4/4 충족");
    fireEvent.click(screen.getByTestId("trace-input"));
    expect(text("trace-body")).toContain('"delta_pp": 1.95');
    expect(screen.getByTestId("trace-body").querySelectorAll("[data-hit]").length).toBeGreaterThan(0);
  });

  it("outage exits separate a logged outage from an observed quote delay", () => {
    mount();
    fireEvent.click(row(eventOf("EXIT_TRIGGER", "T5").id));
    expect(text("why")).toContain("실행기 quote_unavailable 1건");
    fireEvent.click(row(eventOf("EXIT_TRIGGER", "T6").id));
    expect(text("why")).toContain("장애 이벤트 기록 없음");
    expect(text("why")).toContain("관측됨");
    expect(text("why")).toContain("미보존");
  });

  it("judgment filter counts only real live responses unless a record type is chosen", () => {
    mount();
    fireEvent.click(screen.getByTestId("llm-ABSTAIN"));
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(1);
    fireEvent.click(screen.getByTestId("llm-ALL"));
    fireEvent.click(screen.getByTestId("kind-screening"));
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(8);
    fireEvent.click(screen.getByTestId("kind-skipped"));
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(1);
  });

  it("KPI counts equal the side filter counts", () => {
    mount();
    expect(text("kpi-llm")).toContain("ALLOW 3");
    expect(text("kpi-llm")).toContain("ABSTAIN 1");
    expect(text("kpi-llm")).toContain("실행 안 됨 1");
    expect(text("llm-ALLOW")).toContain("3");
    expect(text("llm-ABSTAIN")).toContain("1");
    expect(text("kind-live")).toContain("4");
  });

  it("date filter, search, trade events tab and system toggle", () => {
    mount();
    fireEvent.click(screen.getByTestId("date-2026-11-03"));
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(46);
    fireEvent.click(screen.getByTestId("date-ALL"));
    fireEvent.change(screen.getByLabelText("이벤트 검색"), { target: { value: eventOf("FILL", "T3").id } });
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("이벤트 검색"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("tab-trade"));
    expect(text("log-body")).toContain("LLM NOT LINKED");
    fireEvent.click(screen.getByTestId("tab-event"));
    const before = screen.getByTestId("log-body").querySelectorAll("[data-row]").length;
    fireEvent.click(screen.getByTestId("system-toggle"));
    expect(before).toBe(102);
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]").length).toBe(replay.events.length);
  });

  it("keyboard and timeline markers move the selection", () => {
    mount();
    fireEvent.click(row(eventOf("QUANT_SIGNAL", "T4").id));
    const start = Number(text("position").split(" / ")[0]);
    fireEvent.keyDown(screen.getByTestId("event-log"), { key: "ArrowDown" });
    expect(Number(text("position").split(" / ")[0])).toBe(start + 1);
    const e = eventOf("QUANT_SIGNAL", "T1");
    fireEvent.click(document.querySelector(`[data-marker="${e.id}"]`)!);
    expect(row(e.id).getAttribute("aria-selected")).toBe("true");
  });
});

describe("playback (timers)", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/?view=event&date=all");
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());
  it("advances while playing and stops on pause", () => {
    mount();
    const pos = () => Number(text("position").split(" / ")[0]);
    const p0 = pos();
    fireEvent.click(screen.getByLabelText("재생"));
    act(() => void vi.advanceTimersByTime(STEP_MS + 10));
    act(() => void vi.advanceTimersByTime(STEP_MS + 10));
    expect(pos()).toBe(p0 + 2);
    fireEvent.click(screen.getByLabelText("일시정지"));
    act(() => void vi.advanceTimersByTime(STEP_MS * 3));
    expect(pos()).toBe(p0 + 2);
  });
});

describe("missing data", () => {
  beforeEach(() => window.history.replaceState(null, "", "/?view=event&date=all"));
  it("renders without LLM records or quotes", () => {
    const stripped = ReplayDataSchema.parse({
      ...replay,
      judgments: [],
      series: {},
      trades: replay.trades.map((t) => ({ ...t, judgment_id: null, retro_judgment_id: null, link: null })),
      events: replay.events.filter((e) => !e.component.startsWith("LLM") && e.component !== "SHADOW"),
    });
    mount(stripped);
    expect(text("relation")).toContain("NOT LINKED");
    expect(text("log-body")).not.toContain("LLM_RESPONSE");
    fireEvent.click(screen.getByTestId("tab-hybrid"));
    expect(within(screen.getByTestId("hybrid-body")).getAllByText("LLM NOT RUN")).toHaveLength(9);
  });
});
