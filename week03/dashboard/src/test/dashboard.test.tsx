import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Dashboard } from "../App";
import { StoreProvider, STEP_MS } from "../state/store";
import { ReplayDataSchema, type ReplayData } from "../data/schema";
import { replay } from "./fixture";

const mount = (data: ReplayData = replay, presentation = false) =>
  render(
    <StoreProvider data={data} presentation={presentation}>
      <Dashboard />
    </StoreProvider>,
  );

describe("dashboard", () => {
  it("renders KPIs from recorded data", () => {
    mount();
    expect(within(screen.getByTestId("kpi-trades")).getByText("9")).toBeTruthy();
    expect(within(screen.getByTestId("kpi-pnl")).getByText("−$75")).toBeTruthy();
    expect(within(screen.getByTestId("kpi-llm")).getByText("4")).toBeTruthy();
    expect(within(screen.getByTestId("kpi-control")).getByText("QUANT ONLY")).toBeTruthy();
  });

  it("selects the representative trade on load", () => {
    mount();
    expect(screen.getByTestId("trade-T8").getAttribute("aria-selected")).toBe("true");
    expect(screen.getByTestId("judgment-decision").textContent).toBe("ALLOW");
    expect(screen.getByTestId("judgment-timing").textContent).toContain("BEFORE ORDER");
    expect(screen.getByTestId("core-state").textContent).toBe("SHADOW EVALUATED");
  });

  it("syncs graph, inspector and log when a trade is selected", () => {
    mount();
    fireEvent.click(screen.getByTestId("trade-T5"));
    expect(screen.getByTestId("judgment-decision").textContent).toBe("ABSTAIN");
    expect(screen.getByTestId("judgment-timing").textContent).toContain("AFTER ORDER");
    const rows = screen.getByTestId("log-body").querySelectorAll("[data-row]");
    expect(rows.length).toBeGreaterThan(5);
    expect(screen.getByTestId("log-body").textContent).toContain("SHADOW_POLICY");
  });

  it("shows an explicit empty state for trades without an LLM record", () => {
    mount();
    fireEvent.click(screen.getByTestId("trade-T2"));
    expect(screen.getByTestId("inspector-empty").textContent).toContain("NO LLM JUDGMENT FOR T2");
    expect(document.querySelector('[data-node="llm"]')!.getAttribute("data-state")).toBe("off");
    expect(document.querySelector('[data-node="judg"]')!.getAttribute("data-state")).toBe("off");
    expect(document.querySelector('[data-node="pnl"]')!.getAttribute("data-state")).toBe("active");
    expect(screen.getByTestId("comparison").textContent).toContain("NOT ESTIMABLE");
  });

  it("never activates the LLM → order gate edge", () => {
    mount();
    for (const label of ["T1", "T5", "T7", "T8", "T9"]) {
      fireEvent.click(screen.getByTestId(`trade-${label}`));
      expect(document.querySelector('[data-edge="judg-gate"]')!.getAttribute("data-active")).toBe("false");
      expect(document.querySelector('[data-edge="shadow-cmp"]')!.getAttribute("data-active")).toBe("false");
    }
  });

  it("opens the raw model response and closes the drawer", () => {
    mount();
    fireEvent.click(screen.getByTestId("open-raw"));
    expect(screen.getByTestId("drawer-body").textContent).toContain('"semantic_decision": "ALLOW"');
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("drawer")).toBeNull();
  });

  it("filters the audit log by search text", () => {
    mount();
    fireEvent.click(screen.getByTestId("scope-ALL"));
    fireEvent.change(screen.getByLabelText("Search events"), { target: { value: "LLM_RESPONSE" } });
    expect(screen.getByTestId("log-body").querySelectorAll("[data-row]")).toHaveLength(4);
    fireEvent.change(screen.getByLabelText("Search events"), { target: { value: "no-such-record" } });
    expect(screen.getByTestId("log-body").textContent).toContain("NO MATCHING RECORD");
  });

  it("hides exploration controls in presentation mode", () => {
    mount(replay, true);
    expect(screen.queryByLabelText("Search events")).toBeNull();
    expect(screen.queryByLabelText("Component filter")).toBeNull();
  });
});

describe("timeline replay (timers)", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("advances one event per interval while playing and stops on pause", () => {
    mount();
    fireEvent.click(screen.getByLabelText("Restart"));
    expect(screen.getByTestId("replay-progress").textContent).toMatch(/^1\//);
    fireEvent.click(screen.getByLabelText("Play"));
    act(() => void vi.advanceTimersByTime(STEP_MS * 3 + 10));
    expect(screen.getByTestId("replay-progress").textContent).toMatch(/^4\//);
    fireEvent.click(screen.getByLabelText("Pause"));
    act(() => void vi.advanceTimersByTime(STEP_MS * 3));
    expect(screen.getByTestId("replay-progress").textContent).toMatch(/^4\//);
  });
});

describe("missing data", () => {
  it("renders with no LLM records, no series and no frozen screening", () => {
    const stripped = ReplayDataSchema.parse({
      ...replay,
      judgments: [],
      series: {},
      frozen: { available: false, commit: replay.frozen.commit, branch: replay.frozen.branch },
      trades: replay.trades.map((t) => ({ ...t, judgment_id: null, retro_judgment_id: null, link: null, frozen: null })),
      events: replay.events.filter((e) => !e.component.startsWith("LLM") && e.component !== "SHADOW"),
    });
    mount(stripped);
    expect(screen.getByTestId("inspector-empty").textContent).toContain("NO LLM JUDGMENT");
    expect(screen.getByTestId("graph").textContent).toContain("NOT AVAILABLE");
    expect(screen.getByTestId("timeline").textContent).toContain("NOT RECORDED");
    expect(within(screen.getByTestId("kpi-trades")).getByText("9")).toBeTruthy();
  });

  it("rejects a dataset that violates the schema", () => {
    expect(() => ReplayDataSchema.parse({ ...replay, trades: [{ id: "x" }] })).toThrow();
  });
});
