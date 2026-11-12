import { useStore } from "../state/store";
import type { Hypothesis } from "../state/replay";
import type { Provenance } from "../data/schema";
import { TONE_HEX, type Tone } from "../lib/format";
import { Chip, Field, NA, Panel, ProvBadge } from "./ui";

const HYPOTHESES: { id: Hypothesis; code: string; name: string; chain: string; tone: Tone }[] = [
  { id: "H_PLUS", code: "H+", name: "SUPPLY RISK UP", chain: "Political Pressure → Iran Risk → WTI ↑", tone: "cyan" },
  { id: "H_MINUS", code: "H−", name: "SUPPLY RISK DOWN", chain: "Congressional Constraint → Diplomacy → WTI ↓", tone: "blue" },
  { id: "H_ZERO", code: "H0", name: "NO EDGE", chain: "No Reliable Predictive Relationship", tone: "gray" },
];

export function assessmentTone(value: string | null | undefined): Tone {
  switch (value) {
    case "POSSIBLE":
    case "COMPATIBLE":
    case "POSITIVE":
      return "green";
    case "UNSUPPORTED":
    case "UNCERTAIN":
    case "AMBIGUOUS":
    case "NOT_ESTABLISHED":
    case "NONE_IDENTIFIED":
      return "amber";
    case "CONTRADICTED":
    case "IMPLAUSIBLE":
    case "INCOMPATIBLE":
    case "NEGATIVE":
      return "red";
    default:
      return "gray";
  }
}

export function StrategyThesis() {
  const { data, state, dispatch, judgment, trade } = useStore();
  const op = data.configs.operating as Record<string, number | string>;
  const design = data.configs.design_history[0];
  const counts = data.registry.reduce<Record<string, number>>((acc, r) => ((acc[r.provenance] = (acc[r.provenance] ?? 0) + 1), acc), {});

  const limitations = data.sessions[0]?.limitations ?? [];

  const flags: { k: string; v: string | null }[] = judgment
    ? [
        { k: "PLAUSIBILITY", v: judgment.economic_plausibility },
        { k: "DIRECTION", v: judgment.transmission_direction },
        { k: "HORIZON", v: judgment.horizon_assessment },
      ]
    : [];

  const openRegistry = () =>
    dispatch({
      type: "DRAWER",
      content: {
        title: "EVIDENCE REGISTRY & VALIDATION",
        subtitle: `무결성 검증 ${data.meta.validation_passed}/${data.meta.validation_total} PASS`,
        source: "week03/dashboard/public/data/validation.json",
        body: { registry: data.registry, validation: data.validation },
      },
    });

  return (
    <Panel title="Strategy Thesis" testId="thesis" bodyClass="scroll flex flex-col gap-2.5 p-2.5">
      {/* Quant rules */}
      <div className="card p-2.5">
        <div className="mb-1.5 flex items-center justify-between">
          <span className="label !text-cyan">QUANT RULES · S1</span>
          <Chip tone="blue" tip={`실제 운영 설정\n${String(op.source)}`}>
            RUN CONFIG 3/3
          </Chip>
        </div>
        <div className="flex flex-col gap-[5px]">
          <Field k="SIGNAL SOURCE" tip={`Polymarket Gamma 표시 확률 · market ${op.market_id}\n${op.pm_interval}초마다 조회 (GAMMA_DISPLAY_ONLY)`}>
            Polymarket #{String(op.market_id)}
          </Field>
          <Field k="THRESHOLD" tip={`기준 확률 대비 변화. 재무장 ±${op.rearm_pp}%p`}>
            ±{String(op.threshold_pp)}%p
          </Field>
          <Field k="SYMBOL">
            {String(op.symbol)} × {String(op.quantity)}
          </Field>
          <Field k="TP / SL">
            {String(op.take_ticks)} / {String(op.stop_ticks)} ticks
          </Field>
          <Field k="MAX HOLD">{String(op.hold_min)} min</Field>
          <Field k="TTL / COOLDOWN" tip={`스프레드 한도 ${op.max_spread_ticks} ticks`}>
            {String(op.signal_ttl_min)} / {String(op.cooldown_min)} min
          </Field>
        </div>
        {design && (
          <div className="mt-2 flex items-center justify-between border-t border-line/60 pt-1.5">
            <span className="label !text-[10px]">PAST DESIGN</span>
            <Chip tone="gray" dashed tip={`${design.label}\n주문에 사용되지 않음\n${design.source}`}>
              ±{design.threshold_pp}%p · NOT USED FOR ORDERS
            </Chip>
          </div>
        )}
      </div>

      {/* Economic thesis */}
      <div>
        <div className="mb-1.5 flex items-center justify-between px-0.5">
          <span className="label">ECONOMIC THESIS</span>
          <span className="mono text-[10.5px] text-dim">
            {judgment ? `ASSESSED BY ${judgment.kind === "FROZEN_SCREENING" ? "FROZEN" : judgment.kind === "RETROSPECTIVE_REPLAY" ? "RETRO" : (trade?.label ?? "")} JUDGMENT` : "NO JUDGMENT SELECTED"}
          </span>
        </div>
        <div className="flex flex-col gap-1.5">
          {HYPOTHESES.map((h) => {
            const view = judgment?.hypotheses?.[h.id];
            const active = state.hypothesis === h.id;
            return (
              <button
                key={h.id}
                data-testid={`hyp-${h.id}`}
                aria-pressed={active}
                onClick={() => dispatch({ type: "HYPOTHESIS", id: h.id })}
                className="card w-full p-2 text-left transition-colors"
                style={{
                  borderColor: active ? TONE_HEX[h.tone] : undefined,
                  boxShadow: active ? `0 0 0 1px ${TONE_HEX[h.tone]}66, 0 0 16px ${TONE_HEX[h.tone]}22` : undefined,
                }}
              >
                <div className="flex items-center gap-2">
                  <span className="mono text-[14px] font-bold" style={{ color: TONE_HEX[h.tone] }}>
                    {h.code}
                  </span>
                  <span className="text-[12px] font-bold tracking-wide text-ink">{h.name}</span>
                  {h.id === "H_PLUS" && (
                    <Chip tone="cyan" className="!h-[16px] !text-[10px]" tip="S1 규칙이 사용한 부호: 확률 상승=매수, 하락=매도 (미검증 가설)">
                      S1 SIGN
                    </Chip>
                  )}
                  <span className="ml-auto">
                    {view ? <Chip tone={assessmentTone(view.assessment)}>{view.assessment}</Chip> : <Chip tone="gray" dashed>N/A</Chip>}
                  </span>
                </div>
                <div className="mt-1 text-[12px] text-mute">{h.chain}</div>
                {view && active && (
                  <div className="mt-1 border-t border-line/50 pt-1 text-[11.5px] text-ink/85">
                    <span className="text-dim">MODEL: </span>
                    {view.reason}
                  </div>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Recorded flags */}
      <div className="card p-2.5">
        <div className="label mb-1.5" data-tip={"선택한 LLM 판단에 기록된 평가값.\n기록이 없으면 N/A."}>
          RECORDED FLAGS
        </div>
        {flags.length ? (
          <div className="flex flex-col gap-[5px]">
            {flags.map((f) => (
              <div key={f.k} className="flex items-center justify-between">
                <span className="label !text-[10.5px]">{f.k}</span>
                {f.v ? <Chip tone={assessmentTone(f.v)}>{f.v}</Chip> : <NA text={judgment?.status === "OK" ? "N/A" : (judgment?.status ?? "N/A")} />}
              </div>
            ))}
          </div>
        ) : (
          <div className="mono text-[11.5px] text-dim">NOT RECORDED — 이 거래에는 LLM 판단 기록이 없음</div>
        )}
      </div>

      {/* Recorded limitations (summary.json) */}
      {limitations.length > 0 && (
        <button
          className="card flex w-full items-center justify-between px-2.5 py-2 text-left"
          data-testid="limitations"
          onClick={() =>
            dispatch({
              type: "DRAWER",
              content: {
                title: "RECORDED LIMITATIONS",
                subtitle: "실행 종료 시 summary.json 에 기록된 한계",
                provenance: "RECORDED",
                source: Object.values(data.sessions.map((s) => s.source_files.summary)).join(" · "),
                body: null,
                text: limitations.map((t) => `▪ ${t}`).join("\n"),
              },
            })
          }
        >
          <span className="label">RECORDED LIMITATIONS</span>
          <span className="mono text-[11px] text-amber">{limitations.length} ITEMS ▸</span>
        </button>
      )}

      {/* Provenance */}
      <button className="card mt-auto w-full p-2.5 text-left" onClick={openRegistry} data-testid="registry-open">
        <div className="mb-1.5 flex items-center justify-between">
          <span className="label">DATA PROVENANCE</span>
          <span className="mono text-[11px] text-blue">
            CHECKS {data.meta.validation_passed}/{data.meta.validation_total} ▸
          </span>
        </div>
        <div className="grid grid-cols-2 gap-x-2 gap-y-1">
          {(["RECORDED", "RETROSPECTIVE", "SYNTHETIC_TEST", "NOT_AVAILABLE"] as Provenance[]).map((p) => (
            <div key={p} className="flex items-center justify-between gap-1">
              <ProvBadge p={p} />
              <span className="mono text-[12px] text-mute">{counts[p] ?? 0}</span>
            </div>
          ))}
        </div>
      </button>
    </Panel>
  );
}
