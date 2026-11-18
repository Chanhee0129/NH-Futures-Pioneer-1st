'use client';
import { useMemo, useState } from 'react';
import { DataState, KV, Panel, Pill, Seg, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { kstDateTime, num, usd } from '@/lib/format';

const NA = <span className="text-mute">n/a</span>;
const v = (x: any, f: (n: number) => string = (n) => String(n)) => (x === null || x === undefined ? NA : f(x));

function Bars({ data, color = 'var(--color-mute)', unit = '' }: { data: [string, number][]; color?: string; unit?: string }) {
  const max = Math.max(1, ...data.map(([, n]) => n));
  return (
    <ul className="space-y-1 p-2.5">
      {data.map(([label, n]) => (
        <li key={label} className="grid grid-cols-[minmax(0,1fr)_minmax(60px,40%)_34px] items-center gap-2">
          <span className="num truncate text-[10.5px]" title={label}>{label}</span>
          <span className="h-2.5 bg-bg2"><span className="block h-full" style={{ width: `${(n / max) * 100}%`, background: color }} /></span>
          <span className="num text-right text-[11px]">{n}{unit}</span>
        </li>
      ))}
    </ul>
  );
}

/** Cumulative net P&L per independent event. Dashed = offline backtest, solid = live execution. */
function PnlCurves({ series }: { series: { id: string; label: string; color: string; dashed: boolean; points: number[] }[] }) {
  const all = series.flatMap((s) => s.points);
  if (!all.length) return null;
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  const n = Math.max(...series.map((s) => s.points.length));
  const W = 640, H = 180, P = 28;
  const x = (i: number) => P + (i / Math.max(1, n - 1)) * (W - 2 * P);
  const y = (val: number) => H - P - ((val - lo) / Math.max(1e-9, hi - lo)) * (H - 2 * P);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Cumulative net P&L by event">
      <line x1={P} x2={W - P} y1={y(0)} y2={y(0)} stroke="var(--color-line)" />
      {series.map((s) => (
        <polyline key={s.id} fill="none" stroke={s.color} strokeWidth={1.5} strokeDasharray={s.dashed ? '5 4' : undefined}
          points={s.points.map((p, i) => `${x(i)},${y(p)}`).join(' ')} />
      ))}
      <text x={P} y={12} fill="var(--color-mute)" fontSize={10} fontFamily="var(--font-mono)">USD net, cumulative · {hi.toFixed(0)} / {lo.toFixed(0)}</text>
    </svg>
  );
}

export default function ResearchPage() {
  const q = useApi<any>('research', '/research/summary', { refetchInterval: 30000 });
  const [scenario, setScenario] = useState('slip_1');
  const d = q.data?.data;
  const scenarios: string[] = useMemo(() => Object.keys(d?.strategies?.[0]?.scenarios ?? {}), [d]);
  if (!d) return <div className="p-2"><DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!q.isLoading} /></div>;

  const live = d.strategies.find((s: any) => s.strategy_id === 'LLM_DECISION')?.live ?? {};
  const colors: Record<string, string> = { NO_TRADE: 'var(--color-mute)', QUANT_BASELINE: 'var(--color-event)', CONTINUATION_REVERSAL: 'var(--color-pos)', LLM_DECISION: 'var(--color-ai)' };
  const curves = d.strategies
    .map((s: any) => {
      const pnl = s.scenarios?.[scenario]?.metrics?.event_pnl ?? {};
      let acc = 0;
      const points = Object.keys(pnl).sort().map((k) => (acc += pnl[k] ?? 0));
      return { id: s.strategy_id, label: s.label, color: colors[s.strategy_id], dashed: true, points, trades: s.scenarios?.[scenario]?.trades ?? 0 };
    })
    .filter((c: any) => c.trades > 0);
  const totalTrades = d.strategies.reduce((a: number, s: any) => a + (s.scenarios?.[scenario]?.trades ?? 0), 0);

  return (
    <div className="flex h-full min-h-0 flex-col gap-1 overflow-y-auto p-1" data-testid="research">
      <Panel title="Strategy Research & Evaluation" right={<><Pill t="warn">{q.data?.status}</Pill><Pill>{d.completion?.verdict ?? '—'}</Pill></>} className="shrink-0">
        <div className="grid gap-x-8 gap-y-1 p-2.5 lg:grid-cols-3">
          <dl>
            <KV k="Offline backtest status" t="warn">{d.offline_backtest.status}</KV>
            <KV k="Deployment gate" t="warn">{d.offline_backtest.deployment_gate}</KV>
            <KV k="Edge artifact" mono={false} t="mute">{d.offline_backtest.edge_artifact}</KV>
          </dl>
          <dl>
            <KV k="Frozen events (historical)">{d.historical_recovery.frozen_events}</KV>
            <KV k="Formal (PIT-eligible) events" t="warn">{d.historical_recovery.formal_events}</KV>
            <KV k="Simulated trades">{d.historical_recovery.actual_simulated_trades}</KV>
          </dl>
          <dl>
            <KV k="Cost basis" mono={false} t="mute">{d.cost_basis}</KV>
            <KV k="Results shown">net of costs</KV>
            <KV k="Sharpe" t="mute">{d.sharpe.status}</KV>
          </dl>
        </div>
        <p className="border-t border-line px-2.5 py-2 text-[11.5px] leading-relaxed text-mute">
          {d.historical_recovery.uncertainty} Sharpe definition: {d.sharpe.definition}. No live shadow LLM process exists; policies are compared only by independent offline re-runs on the same events.
        </p>
      </Panel>

      <Panel
        title="Strategy comparison"
        className="shrink-0"
        right={scenarios.length ? <Seg label="Cost scenario" options={scenarios as string[]} value={scenario} onChange={setScenario} /> : undefined}
        testId="strategy-comparison"
      >
        <div className="overflow-x-auto">
          <table className="grid-table">
            <thead>
              <tr>
                <th>Strategy</th><th>Offline status</th><th className="r">Eligible ev.</th><th className="r">Excluded</th><th className="r">Signals</th><th className="r">Trades</th>
                <th className="r">Net P&amp;L</th><th className="r">Gross</th><th className="r">Win rate</th><th className="r">Avg / trade</th><th className="r">PF</th><th className="r">MDD</th>
                <th className="r">Fees</th><th className="r">Slippage</th><th className="r">Fill rate</th><th className="r">Signal→exec</th>
              </tr>
            </thead>
            <tbody>
              {d.strategies.map((s: any) => {
                const sc = s.scenarios?.[scenario];
                const m = sc?.metrics ?? {};
                const noTrades = !sc || !sc.trades;
                return (
                  <tr key={s.strategy_id}>
                    <td><span className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle" style={{ background: colors[s.strategy_id] }} />{s.label}</td>
                    <td><Pill t="warn">{sc?.mode ?? s.offline_status}</Pill></td>
                    <td className="num r">{v(sc?.eligible_events)}</td>
                    <td className="num r">{v(sc?.excluded_events)}</td>
                    <td className="num r">{v(sc?.signals)}</td>
                    <td className="num r">{v(sc?.trades)}</td>
                    <td className="num r">{noTrades ? NA : usd(m.net_usd)}</td>
                    <td className="num r">{noTrades ? NA : usd(m.gross_usd)}</td>
                    <td className="num r">{v(m.win_rate, (n) => `${(n * 100).toFixed(0)}%`)}</td>
                    <td className="num r">{v(m.mean_usd, usd)}</td>
                    <td className="num r">{v(m.profit_factor, (n) => num(n))}</td>
                    <td className="num r">{noTrades ? NA : usd(m.mdd_usd)}</td>
                    <td className="num r">{noTrades ? NA : usd(-Math.abs(m.commission_usd ?? 0))}</td>
                    <td className="num r">{noTrades ? NA : usd(-Math.abs(m.spread_slippage_usd ?? 0))}</td>
                    <td className="num r">{v(m.real_fill_rate, (n) => `${(n * 100).toFixed(0)}%`)}</td>
                    <td className="num r">{NA}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Source>week05/results/backtest.json · &quot;n/a&quot; = not estimable (no eligible event or no trade), never zero</Source>
      </Panel>

      <div className="grid shrink-0 gap-1 lg:grid-cols-2">
        <Panel title="Cumulative P&L · Drawdown · Trade distribution" right={<span className="text-[10.5px] text-mute">- - - offline backtest &nbsp; —— live execution</span>}>
          {curves.length ? (
            <div className="p-2.5"><PnlCurves series={curves} /></div>
          ) : (
            <DataState
              empty
              emptyLabel="NOT_COMPUTABLE"
              emptyHint={`${totalTrades} offline trades and ${live.fills ?? 0} live fills exist, so there is no P&L curve, drawdown or return distribution to draw. An empty chart is shown instead of a zero line.`}
            />
          )}
        </Panel>
        <Panel title={<span className="text-ai">LLM decision attribution — live engine</span>} testId="llm-attribution">
          <div className="grid gap-x-6 p-2.5 sm:grid-cols-2">
            <dl>
              <KV k="Model calls recorded">{live.model_calls}</KV>
              <KV k="Decisions with engine outcome">{live.decisions_recorded}</KV>
              <KV k="Valid model answers">{live.valid_decisions}</KV>
              <KV k="With quant candidates">{live.decisions_with_quant_candidates}</KV>
              <KV k="LLM WAIT against a candidate">{live.llm_differs_from_quant}</KV>
            </dl>
            <dl>
              <KV k="Orders (FakeBroker)">{live.orders}</KV>
              <KV k="Fills (FakeBroker)">{live.fills}</KV>
              <KV k="NH orders">{live.nh_orders}</KV>
              <KV k="Realized P&L">{usd(live.realized_pnl_usd)}</KV>
              <KV k="Added value vs Quant" t="mute">not estimable</KV>
            </dl>
          </div>
          <Bars data={Object.entries<number>(live.actions ?? {})} color="var(--color-ai)" />
          <Source>{live.scope}</Source>
        </Panel>
      </div>

      <div className="grid shrink-0 gap-1 lg:grid-cols-3">
        <Panel title="Event eligibility grade">
          <Bars data={Object.entries<number>(d.event_grades).map(([g, n]) => [`grade ${g}`, n])} color="var(--color-event)" />
          <Source>A = formal PIT, B = exploratory, C = excluded</Source>
        </Panel>
        <Panel title="Grade by event type">
          <Bars data={Object.entries<any>(d.grades_by_type).flatMap(([t, g]) => Object.entries<number>(g).map(([k, n]) => [`${t} · ${k}`, n] as [string, number]))} color="var(--color-event)" />
        </Panel>
        <Panel title={<span className="text-warn">Why events are excluded</span>} className="max-h-[260px]">
          <Bars data={Object.entries<number>(d.exclusion_reasons)} color="var(--color-warn)" />
        </Panel>
      </div>

      <div className="grid shrink-0 gap-1 lg:grid-cols-[1fr_380px]">
        <Panel title="Event-type performance & per-event status" className="max-h-[360px]">
          <table className="grid-table">
            <thead><tr><th>Event</th><th>Type</th><th>Split</th><th>Grade</th><th>Status</th><th>Blocking reasons</th></tr></thead>
            <tbody>
              {d.events.map((e: any) => (
                <tr key={e.event_id}>
                  <td className="num">{e.event_id.replace('consumerpriceinflationuk', 'CPI ').replace('retailsalesgreatbritain', 'Retail ')}</td>
                  <td>{e.event_type}</td><td className="num text-mute">{e.split}</td><td><Pill t={e.grade === 'A' ? 'pos' : 'warn'}>{e.grade}</Pill></td>
                  <td className="num text-mute">{e.status}</td><td className="num max-w-[520px] truncate text-mute" title={e.reasons.join('; ')}>{e.reasons.length} · {e.reasons.slice(0, 2).join('; ')}…</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="Protocol">
          <dl className="p-2.5">
            <KV k="Train / validation / test">{d.offline_backtest.split?.train?.length} / {d.offline_backtest.split?.validation?.length} / {d.offline_backtest.split?.test?.length}</KV>
            <KV k="Parameter trials">{d.offline_backtest.trial_count}</KV>
            {Object.entries<any>(d.offline_backtest.frozen_parameters ?? {}).map(([k, val]) => <KV key={k} k={k}>{String(val)}</KV>)}
            <KV k="Recovery run">{kstDateTime(d.historical_recovery.executed_at)}</KV>
          </dl>
          <p className="border-t border-line px-2.5 py-2 text-[11.5px] leading-relaxed text-mute">{d.offline_backtest.test_policy} {d.historical_recovery.fees}</p>
          <p className="px-2.5 pb-2 text-[11.5px] leading-relaxed text-mute">Baseline comparison: {d.baseline_comparison.length} cells, all {d.baseline_comparison[0]?.status}.</p>
        </Panel>
      </div>
    </div>
  );
}
