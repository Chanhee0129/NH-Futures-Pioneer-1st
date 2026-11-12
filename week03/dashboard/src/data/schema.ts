import { z } from "zod";

/** 데이터 출처 상태. 원본에 없는 값은 NOT_AVAILABLE. */
export const Provenance = z.enum(["RECORDED", "SYNTHETIC_TEST", "RETROSPECTIVE", "NOT_AVAILABLE"]);
export type Provenance = z.infer<typeof Provenance>;

const nstr = z.string().nullable();
const nnum = z.number().nullable();
const json = z.unknown();

const HypothesisView = z.object({ assessment: z.string(), reason: z.string() });

export const TradeSchema = z.object({
  id: z.string(),
  n: z.number(),
  label: z.string(),
  session_id: z.string(),
  run_dir: z.string(),
  day: z.string(),
  side: z.enum(["LONG", "SHORT"]),
  symbol: z.string(),
  quantity: z.number(),
  entry_price: z.number(),
  exit_price: z.number(),
  exit_reason: z.string(),
  gross_usd: z.number(),
  fees_usd: z.number(),
  net_usd: z.number(),
  fees_verified: z.boolean(),
  signal: z.object({
    id: z.string(),
    created_at: z.string(),
    created_ms: z.number(),
    p: z.number(),
    reference: z.number(),
    delta_pp: z.number(),
    threshold_pp: z.number(),
    reference_generation: nnum.optional(),
  }),
  entry: z.object({
    submitted_at: z.string(),
    submitted_ms: z.number(),
    broker_id: z.string(),
    fill_time: z.string(),
    fill_ms: z.number(),
    price_source: z.string(),
  }),
  exit: z.object({
    submitted_at: z.string(),
    submitted_ms: z.number(),
    broker_id: z.string(),
    fill_time: z.string(),
    fill_ms: z.number(),
    trigger_at: nstr,
    trigger_ms: nnum,
  }),
  completed_at: z.string(),
  completed_ms: z.number(),
  judgment_id: nstr,
  retro_judgment_id: nstr,
  link: z
    .object({
      decision_timing: z.string(),
      decision_timing_recomputed: z.string().optional(),
      entry_route: z.string(),
      llm_policy: z.string(),
      llm_approved_entry: z.boolean(),
      llm_allowed_order: z.boolean(),
      actual_entry_confirmed: z.boolean(),
      linked_at: z.string(),
      source_file: z.string(),
    })
    .nullable(),
  frozen: z
    .object({ temporal: z.string(), mapping: z.string(), provenance: Provenance, basis: z.string() })
    .nullable(),
  source_file: z.string(),
  source_line: z.number(),
});
export type Trade = z.infer<typeof TradeSchema>;

export const JudgmentSchema = z.object({
  id: z.string(),
  kind: z.enum(["LIVE_CANDIDATE", "FROZEN_SCREENING", "RETROSPECTIVE_REPLAY"]),
  provenance: Provenance,
  status: z.string(),
  error: nstr.optional(),
  session_id: nstr,
  linked_trade_id: nstr,
  relationship_id: nstr,
  proposed_hypothesis: nstr,
  proposed_side: nstr.optional(),
  model: nstr,
  model_digest: nstr,
  quantization: nstr.optional(),
  runtime_version: nstr.optional(),
  options: z.record(z.string(), json).nullable().optional(),
  think: z.boolean().nullable().optional(),
  prompt_version: nstr,
  prompt_sha256: nstr.optional(),
  input_hash: nstr,
  input_hash_verified: z.boolean().nullable().optional(),
  captured_at: nstr,
  started_at: nstr,
  completed_at: nstr,
  applicable_from: nstr,
  started_ms: nnum,
  completed_ms: nnum,
  latency_ms: nnum,
  usage: z.object({ input_tokens: z.number(), output_tokens: z.number() }).nullable().optional(),
  horizon_minutes: nnum,
  economic_plausibility: nstr,
  transmission_direction: nstr,
  horizon_assessment: nstr,
  hypotheses: z.object({ H_PLUS: HypothesisView, H_MINUS: HypothesisView, H_ZERO: HypothesisView }).nullable(),
  main_uncertainties: z.array(z.string()).nullable(),
  semantic_decision: nstr,
  reason: nstr,
  raw_response: nstr,
  raw_matches_decision: z.boolean().nullable().optional(),
  reasoning_trace: nstr,
  input: json,
  news_in_input: z.boolean(),
  policy: nstr.optional(),
  scope: nstr.optional(),
  replicates: z
    .array(
      z.object({
        index: z.number(),
        status: z.string(),
        completed_at: z.string(),
        latency_ms: z.number(),
        semantic_decision: z.string(),
        transmission_direction: z.string(),
        horizon_assessment: z.string(),
      }),
    )
    .nullable(),
  consistency: z.object({ status: z.string(), pairwise_agreement: z.number() }).nullable(),
  retro: z
    .object({
      original_status: z.string(),
      changed_fields: z.array(z.string()),
      orders_generated: z.number(),
    })
    .optional(),
  freeze_id: z.string().optional(),
  source_file: z.string(),
  source_record_id: nstr,
});
export type Judgment = z.infer<typeof JudgmentSchema>;

export const EventSchema = z.object({
  id: z.string(),
  type: z.string(),
  component: z.string(),
  raw_event: nstr,
  ts_utc: z.string(),
  ts_kst: z.string(),
  ts_ms: z.number(),
  session_id: nstr,
  trade_id: nstr,
  judgment_id: nstr,
  status: nstr,
  summary: z.string(),
  provenance: Provenance,
  source_file: nstr,
  source_line: nnum,
  key: z.boolean(),
  payload: json,
});
export type ReplayEvent = z.infer<typeof EventSchema>;

export const SessionSchema = z.object({
  id: z.string(),
  run_dir: z.string(),
  label: z.string(),
  day: z.string(),
  start_ms: z.number(),
  end_ms: z.number(),
  status: z.string(),
  config: z.record(z.string(), json),
  llm: z
    .object({
      policy: nstr,
      prompt_version: nstr,
      prompt_sha256: nstr.optional(),
      model_digest: nstr,
      options: z.record(z.string(), json).nullable().optional(),
      prompt: nstr.optional(),
      comparison_note: nstr.optional(),
    })
    .nullable(),
  code_sha256: nstr.optional(),
  code_source: z.object({ path: z.string(), commit: z.string() }).nullable().optional(),
  limitations: z.array(z.string()).nullable().optional(),
  completed_trades: z.number(),
  nh_api_calls: z.number(),
  source_files: z.record(z.string(), z.string()),
});
export type Session = z.infer<typeof SessionSchema>;

export const ReplayDataSchema = z.object({
  meta: z.object({
    generated_at: z.string(),
    source_commit: nstr,
    screening_commit: nstr,
    representative_trade_id: z.string(),
    representative_rule: z.string(),
    totals: z.object({
      round_trips: z.number(),
      gross_usd: z.number(),
      fees_usd: z.number(),
      net_usd: z.number(),
      net_by_day: z.record(z.string(), z.number()),
      trades_by_day: z.record(z.string(), z.number()),
    }),
    llm: z.object({
      model: nstr,
      model_digest: nstr,
      quantization: nstr,
      runtime_version: nstr,
      options: z.record(z.string(), json).nullable(),
      prompt_version: nstr,
      policy: z.string(),
      live_candidates: z.number(),
      live_judgments: z.number(),
      live_decisions: z.record(z.string(), z.number()),
      live_skipped: z.number(),
      frozen_decisions: z.record(z.string(), z.number()).nullable().optional(),
      frozen_valid_replicates: nnum.optional(),
      retrospective: z.number(),
      reasoning_trace_recorded: z.boolean(),
    }),
    order_control: z.object({
      route: z.string(),
      llm_allowed_order_count: z.number(),
      linked_trades: z.number(),
      gate_rule: z.string(),
    }),
    validation_pass: z.boolean(),
    validation_passed: z.number(),
    validation_total: z.number(),
  }),
  configs: z.object({
    operating: z.record(z.string(), json),
    design_history: z.array(
      z.object({ label: z.string(), threshold_pp: nnum.optional(), used_for_orders: z.boolean(), source: z.string() }),
    ),
  }),
  frozen: z.object({
    available: z.boolean(),
    commit: z.string(),
    branch: z.string(),
    applicable_from: z.string().optional(),
    applicable_ms: z.number().optional(),
    prompt_version: nstr.optional(),
    valid_model_outputs: nnum.optional(),
    technical_v1_invalid_requests: nnum.optional(),
    performance: nstr.optional(),
    source: z.string().optional(),
    prompt: nstr.optional(),
    prompt_source: z.string().optional(),
    prompt_hash_verified: z.boolean().optional(),
  }),
  sessions: z.array(SessionSchema),
  trades: z.array(TradeSchema),
  judgments: z.array(JudgmentSchema),
  events: z.array(EventSchema),
  series: z.record(
    z.string(),
    z.object({
      prob: z.array(z.tuple([z.number(), z.number()])),
      quotes: z.array(z.tuple([z.number(), z.number(), z.number(), z.number().nullable()])),
      prob_source: z.string(),
      quotes_source: z.string(),
    }),
  ),
  registry: z.array(
    z.object({ dataset: z.string(), provenance: Provenance, detail: z.string(), source: z.string() }),
  ),
  validation: z.array(
    z.object({
      id: z.string(),
      label: z.string(),
      expected: json,
      actual: json,
      pass: z.boolean(),
      source: z.string(),
      note: nstr.optional(),
    }),
  ),
});
export type ReplayData = z.infer<typeof ReplayDataSchema>;

export async function loadReplay(url = "./data/replay.json"): Promise<ReplayData> {
  const response = await fetch(url, { cache: "no-cache" });
  if (!response.ok) throw new Error(`replay.json HTTP ${response.status}`);
  return ReplayDataSchema.parse(await response.json());
}
