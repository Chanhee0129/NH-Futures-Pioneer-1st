import { describe, expect, it } from "vitest";
import { entryWhy, exitWhy, llmWhy } from "../lib/explain";
import { buildLogRows, representativeEventId } from "../lib/events";
import { replay } from "./fixture";

const trade = (label: string) => replay.trades.find((t) => t.label === label)!;
const judgment = (id: string) => replay.judgments.find((j) => j.id === id)!;

describe("rule-based 'why' from records", () => {
  it("every entry crossed the threshold with no blockers and spread within limit", () => {
    for (const t of replay.trades) {
      const w = entryWhy(replay, t);
      expect(Math.abs(w.deltaPp)).toBeGreaterThanOrEqual(w.thresholdPp - 1e-9);
      expect(w.gate?.blockers).toEqual([]);
      expect(w.quote).not.toBeNull();
      expect(w.quote!.spreadTicks).toBeLessThanOrEqual(w.maxSpreadTicks!);
      expect(w.referenceAtMs).not.toBeNull();
    }
  });

  it("stop/take exits are reproduced from the last recorded quote (run.py manage: long→bid, short→ask)", () => {
    for (const t of replay.trades) {
      const x = exitWhy(replay, t)!;
      expect(x.markSide).toBe(t.side === "LONG" ? "bid" : "ask");
      if (t.exit_reason === "stop_loss") expect(x.markTicks!).toBeLessThanOrEqual(-x.stopTicks!);
      if (t.exit_reason === "take_profit") expect(x.markTicks!).toBeGreaterThanOrEqual(x.takeTicks!);
    }
  });

  it("quote-outage exits show the repeated (not updated) quote timestamp", () => {
    const outage = replay.trades.filter((t) => t.exit_reason === "oil_quote_unavailable");
    expect(outage.map((t) => t.label)).toEqual(["T5", "T6"]);
    for (const t of outage) expect(exitWhy(replay, t)!.staleQuote).toBe(true);
    expect(exitWhy(replay, trade("T5"))!.outageEvents).toHaveLength(1);
    expect(exitWhy(replay, trade("T6"))!.outageEvents).toHaveLength(0);
  });
});

describe("LLM prompt-rule evaluation", () => {
  it("live ALLOW judgments satisfy every ALLOW condition of the recorded prompt", () => {
    for (const label of ["T6", "T8", "T9"]) {
      const w = llmWhy(replay, judgment(trade(label).judgment_id!));
      expect(w.promptVerified).toBe(true);
      expect(w.ruleSentences.length).toBeGreaterThanOrEqual(3);
      expect(w.allow.every((c) => c.pass)).toBe(true);
      expect(w.expected).toBe("ALLOW");
      expect(w.consistent).toBe(true);
      expect(w.flags.some((f) => f.includes("H+·H− 모두 POSSIBLE"))).toBe(true);
    }
  });

  it("T5 ABSTAIN: horizon INCOMPATIBLE is a VETO reason in the prompt → flagged inconsistent", () => {
    const w = llmWhy(replay, judgment(trade("T5").judgment_id!));
    expect(w.proposedDirection).toBe("NEGATIVE");
    expect(w.allow.filter((c) => !c.pass).map((c) => c.label)).toHaveLength(3);
    expect(w.veto.find((c) => c.label.includes("기간"))!.pass).toBe(true);
    expect(w.expected).toBe("VETO");
    expect(w.consistent).toBe(false);
  });

  it("frozen screening: H+ ABSTAIN follows the ambiguous-direction rule, H− is not determined by the rule text", () => {
    const plus = llmWhy(replay, judgment("FROZEN-H_PLUS"));
    expect(plus.promptVerified).toBe(true);
    expect(plus.expected).toBe("ABSTAIN");
    expect(plus.consistent).toBe(true);
    const minus = llmWhy(replay, judgment("FROZEN-H_MINUS"));
    expect(minus.expected).toBe("NOT_DETERMINED");
    expect(minus.consistent).toBeNull();
    expect(minus.vetoComputable).toBe(false);
  });

  it("skipped judgment has no rule evaluation", () => {
    const w = llmWhy(replay, judgment(trade("T7").judgment_id!));
    expect(w.allow).toEqual([]);
    expect(w.expected).toBeNull();
  });
});

describe("event classification", () => {
  const rows = buildLogRows(replay);

  it("classifies every recorded event exactly once", () => {
    expect(rows).toHaveLength(replay.events.length);
    expect(new Set(rows.map((r) => r.id)).size).toBe(replay.events.length);
  });

  it("separates model outputs from system states", () => {
    const skipped = rows.filter((r) => r.llmResult === "SKIPPED");
    expect(skipped).toHaveLength(1);
    expect(skipped[0].modelOutput).toBe(false);
    expect(skipped[0].kind).toBe("SKIPPED");
    const live = rows.filter((r) => r.event.type === "LLM_RESPONSE" && r.modelOutput && !r.tag);
    expect(live.map((r) => r.result).sort()).toEqual(["ABSTAIN", "ALLOW", "ALLOW", "ALLOW"]);
    expect(rows.filter((r) => r.tag === "POST-HOC")).toHaveLength(1);
    expect(rows.filter((r) => r.tag === "PRE-TRADE SCREENING" && r.kind === "DECISION")).toHaveLength(2);
  });

  it("representative event is a real LLM response, not SKIPPED", () => {
    const id = representativeEventId(replay, rows)!;
    const r = rows.find((x) => x.id === id)!;
    expect(r.event.type).toBe("LLM_RESPONSE");
    expect(r.result).toBe("ALLOW");
    expect(r.tradeId).toBe(replay.meta.representative_trade_id);
  });

  it("default view hides detailed system events but keeps errors and skips", () => {
    const shown = rows.filter((r) => !r.system);
    expect(shown.length).toBe(102);
    expect(shown.some((r) => r.event.type === "MARKET_DATA")).toBe(false);
    expect(shown.filter((r) => r.llmResult === "ERROR")).toHaveLength(6);
  });
});
