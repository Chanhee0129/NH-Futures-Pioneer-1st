/**
 * 원본 대조: 파서 코드를 거치지 않고 week03/results 원본 파일을 직접 읽어
 * 화면이 쓰는 replay.json 값(시각·입력·근거·거래 연결)이 그대로인지 확인한다.
 */
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { replay } from "./fixture";
import { exitWhy, llmWhy } from "../lib/explain";
import { buildHybridRows } from "../lib/hybrid";
import { buildLogRows } from "../lib/events";

const RESULTS = resolve(__dirname, "../../../results");
const RUNS = ["single_run_20261103_125907_ac4e68", "new_run_20261104_091326_c18107", "new_run_20261104_101414_11ef9d"];
const ms = (iso: string) => Date.parse(iso);

function csv(path: string): Record<string, string>[] {
  const [head, ...lines] = readFileSync(path, "utf-8").replace(/^﻿/, "").trim().split(/\r?\n/);
  const cols = head.split(",");
  return lines.map((l) => Object.fromEntries(l.split(",").map((v, i) => [cols[i], v])));
}
const json = (p: string) => JSON.parse(readFileSync(p, "utf-8").replace(/^﻿/, ""));

describe("raw ledger ↔ replay.json", () => {
  const rawTrades = RUNS.flatMap((d) => csv(resolve(RESULTS, d, "trades.csv")));

  it("every trade price, P&L and close time matches trades.csv", () => {
    expect(rawTrades).toHaveLength(replay.trades.length);
    for (const t of replay.trades) {
      const r = rawTrades.find((x) => x.id === t.id)!;
      expect(Number(r.entry_price)).toBe(t.entry_price);
      expect(Number(r.exit_price)).toBe(t.exit_price);
      expect(Number(r.gross_pnl_usd)).toBe(t.gross_usd);
      expect(Number(r.net_pnl_usd)).toBe(t.net_usd);
      expect(r.exit_reason).toBe(t.exit_reason);
      expect(ms(r.completed_at)).toBe(t.completed_ms);
    }
  });
});

describe("raw LLM cases ↔ displayed judgments", () => {
  const cases = RUNS.slice(1).flatMap((d) => readdirSync(resolve(RESULTS, d, "llm_cases")).map((f) => json(resolve(RESULTS, d, "llm_cases", f))));

  it("judgment times, decision, reason and hypotheses equal the stored case and its raw_text", () => {
    expect(cases).toHaveLength(5);
    for (const c of cases) {
      const j = replay.judgments.find((x) => x.id === c.key)!;
      expect(j.status).toBe(c.status);
      expect(j.captured_at && ms(j.captured_at)).toBe(ms(c.captured_at));
      if (c.status !== "OK") {
        expect(j.semantic_decision).toBeNull();
        expect(j.raw_response).toBeNull();
        continue;
      }
      const raw = JSON.parse(c.raw_text);
      expect(j.completed_ms).toBe(ms(c.completed_at));
      expect(j.started_ms).toBe(ms(c.started_at));
      expect(j.semantic_decision).toBe(raw.semantic_decision);
      expect(j.reason).toBe(raw.reason);
      expect(j.hypotheses).toEqual(raw.hypotheses);
      expect(j.horizon_assessment).toBe(raw.horizon_assessment);
      expect(j.main_uncertainties).toEqual(raw.main_uncertainties);
      expect(c.runtime.think).toBe(false);
    }
  });

  it("LLM input candidate is the same S1 signal as the linked trade", () => {
    for (const c of cases) {
      const t = replay.trades.find((x) => x.judgment_id === c.key)!;
      expect(c.payload.political.current).toBe(t.signal.p);
      expect(c.payload.political.reference).toBe(t.signal.reference);
      expect(ms(c.payload.political.observed_at)).toBe(t.signal.created_ms);
      expect(c.payload.proposed_side).toBe(t.side);
    }
  });

  it("trade_links decision_timing and order control equal the Hybrid Review", () => {
    const hy = buildHybridRows(replay, buildLogRows(replay));
    const links = RUNS.slice(1).flatMap((d) => json(resolve(RESULTS, d, "trade_links.json")).records);
    expect(links).toHaveLength(5);
    for (const l of links) {
      const h = hy.find((x) => x.trade.id === l.trade_id)!;
      expect(l.llm_allowed_order).toBe(false);
      expect(l.llm_approved_entry).toBe(false);
      expect(l.entry_route).toBe("S1_RULE");
      expect(ms(l.order_submitted_at)).toBe(h.trade.entry.submitted_ms);
      expect(h.timing).toBe(l.decision_timing === "NOT_AVAILABLE" ? "NO_MODEL_OUTPUT" : l.decision_timing);
    }
  });

  it("T5 policy mismatch is grounded in raw_text and the recorded prompt sentence", () => {
    const t5 = replay.trades.find((t) => t.label === "T5")!;
    const c = cases.find((x) => x.key === t5.judgment_id)!;
    const raw = JSON.parse(c.raw_text);
    expect(raw.horizon_assessment).toBe("INCOMPATIBLE");
    expect(raw.semantic_decision).toBe("ABSTAIN");
    const prompt = json(resolve(RESULTS, RUNS[1], "manifest.json")).llm_prompt as string;
    expect(prompt).toContain("VETO for an implausible relationship, clear horizon incompatibility");
    const w = llmWhy(replay, replay.judgments.find((j) => j.id === t5.judgment_id)!);
    expect(w.consistent).toBe(false);
  });
});

describe("raw quotes/events ↔ outage exits", () => {
  const events = readFileSync(resolve(RESULTS, RUNS[1], "events.jsonl"), "utf-8")
    .split(/\r?\n/)
    .filter((l) => l.includes('"quote_unavailable"') || l.includes('"exit_trigger"'))
    .map((l) => JSON.parse(l));
  const quotes = csv(resolve(RESULTS, RUNS[1], "quotes.csv"));

  it("T5 has a logged quote_unavailable before its trigger; T6 has none", () => {
    for (const [label, expected] of [
      ["T5", 1],
      ["T6", 0],
    ] as const) {
      const t = replay.trades.find((x) => x.label === label)!;
      const logged = events.filter((e) => e.event === "quote_unavailable" && ms(e.at) >= t.entry.fill_ms && ms(e.at) <= t.exit.trigger_ms!);
      expect(logged).toHaveLength(expected);
      expect(exitWhy(replay, t)!.outageEvents).toHaveLength(expected);
    }
  });

  it("the last two raw quotes before each outage trigger share the same observed_at (delay, observed)", () => {
    for (const label of ["T5", "T6"]) {
      const t = replay.trades.find((x) => x.label === label)!;
      const before = quotes.filter((q) => ms(q.received_at) <= t.exit.trigger_ms!);
      const [prev, last] = before.slice(-2);
      expect(last.observed_at).toBe(prev.observed_at);
      expect(exitWhy(replay, t)!.staleQuote).toBe(true);
    }
  });

  it("session A runner code is not preserved, session B adds a 300s quote-outage tolerance", () => {
    const a = replay.sessions.find((s) => s.run_dir === RUNS[1])!;
    const b = replay.sessions.find((s) => s.run_dir === RUNS[2])!;
    expect(a.code_source ?? null).toBeNull();
    expect(a.config.quote_outage_seconds ?? null).toBeNull();
    expect(b.config.quote_outage_seconds).toBe(300);
    expect(json(resolve(RESULTS, RUNS[2], "manifest.json")).config.quote_outage_seconds).toBe(300);
  });
});
