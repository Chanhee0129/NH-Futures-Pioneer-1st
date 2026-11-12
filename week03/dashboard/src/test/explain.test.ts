import { describe, expect, it } from "vitest";
import { entryWhy, exitWhy, llmWhy } from "../lib/explain";
import { buildLogRows, llmCounts, representativeEventId } from "../lib/events";
import { buildHybridRows, integrationStatus } from "../lib/hybrid";
import { matchesLlm } from "../state/store";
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

  it("separates real model responses from requests, skips, screening, post-hoc and errors", () => {
    const kind = (k: string) => rows.filter((r) => r.llmKind === k);
    expect(kind("skipped")).toHaveLength(1);
    expect(kind("skipped")[0].modelOutput).toBe(false);
    expect(kind("skipped")[0].llmResult).toBeNull();
    expect(kind("live").map((r) => r.result).sort()).toEqual(["ABSTAIN", "ALLOW", "ALLOW", "ALLOW"]);
    expect(kind("request")).toHaveLength(4);
    expect(kind("posthoc")).toHaveLength(1);
    expect(kind("screening")).toHaveLength(2);
    expect(kind("screening_call")).toHaveLength(6);
    expect(kind("screening_call").every((r) => r.llmResult === null)).toBe(true);
    expect(kind("screening_error")).toHaveLength(6);
  });

  it("KPI and filters share one count: live ALLOW 3 · ABSTAIN 1, others counted separately", () => {
    const c = llmCounts(rows);
    expect(c).toMatchObject({ live: 4, request: 4, skipped: 1, screening: 2, screeningCalls: 6, screeningErrors: 6, posthoc: 1, mismatch: 1 });
    expect(c.liveResults).toEqual({ ALLOW: 3, VETO: 0, ABSTAIN: 1 });
    // 결과 필터는 종류가 ALL 이면 실시간 응답만 센다
    expect(rows.filter((r) => matchesLlm(r, { llmKind: "ALL", llm: "ABSTAIN" }))).toHaveLength(1);
    expect(rows.filter((r) => matchesLlm(r, { llmKind: "ALL", llm: "ALLOW" }))).toHaveLength(3);
    expect(rows.filter((r) => matchesLlm(r, { llmKind: "screening", llm: "ABSTAIN" }))).toHaveLength(2);
    expect(rows.filter((r) => matchesLlm(r, { llmKind: "posthoc", llm: "ALLOW" }))).toHaveLength(1);
  });

  it("only T5 is a policy mismatch among live responses", () => {
    const mism = rows.filter((r) => r.audit === "MISMATCH");
    expect(mism.map((r) => r.tradeLabel)).toEqual(["T5"]);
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
    expect(shown.filter((r) => r.llmKind === "screening_error")).toHaveLength(6);
  });
});

describe("hybrid review rows", () => {
  const hy = buildHybridRows(replay, buildLogRows(replay));
  const by = (l: string) => hy.find((h) => h.trade.label === l)!;

  it("matches the recorded review per trade", () => {
    const table = hy.map((h) => [h.trade.label, h.trade.side, h.status === "REVIEWED" ? h.decision : h.status, h.timing]);
    expect(table).toEqual([
      ["T1", "LONG", "NOT_RUN", "NOT_RUN"],
      ["T2", "LONG", "NOT_RUN", "NOT_RUN"],
      ["T3", "SHORT", "NOT_RUN", "NOT_RUN"],
      ["T4", "LONG", "NOT_RUN", "NOT_RUN"],
      ["T5", "SHORT", "ABSTAIN", "AFTER_ORDER"],
      ["T6", "LONG", "ALLOW", "AFTER_ORDER"],
      ["T7", "LONG", "SKIPPED", "NO_MODEL_OUTPUT"],
      ["T8", "LONG", "ALLOW", "BEFORE_ORDER"],
      ["T9", "LONG", "ALLOW", "BEFORE_ORDER"],
    ]);
  });

  it("timing sign agrees with the recorded label and the recomputed one", () => {
    for (const h of hy.filter((x) => x.status === "REVIEWED")) {
      expect(h.lagMs! < 0).toBe(h.timing === "BEFORE_ORDER");
      expect(h.trade.link?.decision_timing_recomputed).toBe(h.timing);
    }
    expect(by("T8").lagMs!).toBeCloseTo(-3637, -1);
  });

  it("integration status never claims LLM control of orders", () => {
    for (const h of hy) {
      const text = integrationStatus(h).join(" ");
      expect(text).toContain("ORDER CONTROLLED BY QUANT");
      expect(text).not.toMatch(/APPROV|PREVENT|PROFIT/i);
    }
    expect(integrationStatus(by("T5"))[0]).toContain("AFTER ORDER");
    expect(integrationStatus(by("T7"))[0]).toContain("NO MODEL OUTPUT");
    expect(by("T5").audit).toBe("MISMATCH");
  });

  it("anchors open the real LLM event (or the signal when no LLM ran)", () => {
    const rowsById = new Map(buildLogRows(replay).map((r) => [r.id, r]));
    expect(rowsById.get(by("T8").anchorEventId)!.event.type).toBe("LLM_RESPONSE");
    expect(rowsById.get(by("T7").anchorEventId)!.llmKind).toBe("skipped");
    expect(rowsById.get(by("T1").anchorEventId)!.event.type).toBe("QUANT_SIGNAL");
  });
});
