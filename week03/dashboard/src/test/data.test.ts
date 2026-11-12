import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { REPLAY_PATH, replay } from "./fixture";

describe("replay.json — ledger ground truth", () => {
  it("has 9 round trips with reported P&L", () => {
    expect(replay.trades).toHaveLength(9);
    const sum = (f: (t: (typeof replay.trades)[number]) => number) => replay.trades.reduce((a, t) => a + f(t), 0);
    expect(sum((t) => t.gross_usd)).toBe(-39);
    expect(sum((t) => t.fees_usd)).toBe(36);
    expect(sum((t) => t.net_usd)).toBe(-75);
  });

  it("matches the per-day breakdown", () => {
    const byDay = (day: string) => replay.trades.filter((t) => t.day === day).reduce((a, t) => a + t.net_usd, 0);
    expect(byDay("2026-11-03")).toBe(-25);
    expect(byDay("2026-11-04")).toBe(-50);
  });

  it("every signal crossed the ±1%p operating threshold", () => {
    for (const t of replay.trades) {
      expect(t.signal.threshold_pp).toBe(1);
      expect(Math.abs(t.signal.delta_pp)).toBeGreaterThanOrEqual(1 - 1e-9);
      expect(Math.sign(t.signal.delta_pp)).toBe(t.side === "LONG" ? 1 : -1);
    }
  });

  it("passes every integrity check recorded by the parser", () => {
    expect(replay.validation.filter((c) => !c.pass)).toEqual([]);
    expect(replay.meta.validation_pass).toBe(true);
  });
});

describe("replay.json — LLM records", () => {
  const live = replay.judgments.filter((j) => j.kind === "LIVE_CANDIDATE");

  it("has 5 live candidates, 4 valid judgments, 1 skipped", () => {
    expect(live).toHaveLength(5);
    expect(live.filter((j) => j.status === "OK").map((j) => j.semantic_decision).sort()).toEqual(["ABSTAIN", "ALLOW", "ALLOW", "ALLOW"]);
    expect(live.filter((j) => j.status !== "OK").map((j) => j.status)).toEqual(["SKIPPED_DATA"]);
  });

  it("never stores a reasoning trace or news input", () => {
    for (const j of replay.judgments) {
      expect(j.reasoning_trace).toBeNull();
      expect(j.news_in_input).toBe(false);
      expect(j.think ?? false).toBe(false);
    }
  });

  it("links 11/04 trades to judgments without LLM order authority", () => {
    const nov4 = replay.trades.filter((t) => t.day === "2026-11-04");
    expect(nov4).toHaveLength(5);
    for (const t of nov4) {
      expect(t.link?.entry_route).toBe("S1_RULE");
      expect(t.link?.llm_allowed_order).toBe(false);
      expect(t.link?.llm_approved_entry).toBe(false);
      expect(t.link?.decision_timing_recomputed).toBe(t.link?.decision_timing);
    }
    expect(nov4.map((t) => t.link?.decision_timing)).toEqual(["AFTER_ORDER", "AFTER_ORDER", "NOT_AVAILABLE", "BEFORE_ORDER", "BEFORE_ORDER"]);
  });

  it("keeps 11/03 trades free of per-trade judgments", () => {
    for (const t of replay.trades.filter((t) => t.day === "2026-11-03")) {
      expect(t.judgment_id).toBeNull();
      expect(t.link).toBeNull();
    }
  });

  it("separates recorded, retrospective and frozen judgments", () => {
    const retro = replay.judgments.filter((j) => j.kind === "RETROSPECTIVE_REPLAY");
    expect(retro).toHaveLength(1);
    expect(retro[0].provenance).toBe("RETROSPECTIVE");
    expect(retro[0].retro?.orders_generated).toBe(0);
    const frozen = replay.judgments.filter((j) => j.kind === "FROZEN_SCREENING");
    expect(frozen.map((j) => j.semantic_decision)).toEqual(["ABSTAIN", "ABSTAIN"]);
    expect(frozen.every((j) => j.linked_trade_id === null)).toBe(true);
  });

  it("marks trades before the freeze as post-hoc only", () => {
    const applicable = replay.frozen.applicable_ms!;
    for (const t of replay.trades) {
      expect(t.frozen?.mapping).toBe("NOT_RECORDED");
      expect(t.frozen?.temporal).toBe(applicable <= t.signal.created_ms ? "ELIGIBLE_IN_TIME" : "POSTHOC_ONLY");
    }
    expect(replay.trades.filter((t) => t.frozen?.temporal === "POSTHOC_ONLY").map((t) => t.label)).toEqual(["T1", "T2", "T3"]);
  });
});

describe("replay.json — events and privacy", () => {
  it("orders events by time and gives each a source reference", () => {
    for (let i = 1; i < replay.events.length; i++) expect(replay.events[i].ts_ms).toBeGreaterThanOrEqual(replay.events[i - 1].ts_ms);
    expect(replay.events.every((e) => !!e.source_file)).toBe(true);
  });

  it("contains no local absolute paths or credentials", () => {
    const raw = readFileSync(REPLAY_PATH, "utf-8");
    expect(raw).not.toMatch(/[A-Za-z]:\\\\[A-Za-z]/);
    expect(raw).not.toMatch(/app_?secret|appkey|authorization|access_token/i);
  });

  it("only non-recorded events are the post-hoc replay", () => {
    expect(replay.events.filter((e) => e.provenance !== "RECORDED").map((e) => e.type)).toEqual(["LLM_REPLAY"]);
  });
});
