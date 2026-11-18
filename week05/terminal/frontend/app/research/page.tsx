'use client';
import { useMemo, useState } from 'react';
import { DataState, KV, Panel, Pill, Seg, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { koCode, koText, koThesis } from '@/lib/ko';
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
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="이벤트별 누적 순손익">
      <line x1={P} x2={W - P} y1={y(0)} y2={y(0)} stroke="var(--color-line)" />
      {series.map((s) => (
        <polyline key={s.id} fill="none" stroke={s.color} strokeWidth={1.5} strokeDasharray={s.dashed ? '5 4' : undefined}
          points={s.points.map((p, i) => `${x(i)},${y(p)}`).join(' ')} />
      ))}
      <text x={P} y={12} fill="var(--color-mute)" fontSize={10} fontFamily="var(--font-mono)">누적 순손익(USD) · {hi.toFixed(0)} / {lo.toFixed(0)}</text>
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
      <Panel title="전략 연구 · 평가" right={<><Pill t="warn">{q.data?.status}</Pill><Pill>{d.completion?.verdict ?? '—'}</Pill></>} className="shrink-0">
        <div className="grid gap-x-8 gap-y-1 p-2.5 lg:grid-cols-3">
          <dl>
            <KV k="오프라인 백테스트" t="warn">{koCode(d.offline_backtest.status)}</KV>
            <KV k="배포 승인" t="warn">{koCode(d.offline_backtest.deployment_gate)}</KV>
            <KV k="우위 증명" mono={false} t="mute">미발급 (방향별 검증과 근거 영수증 필요)</KV>
          </dl>
          <dl>
            <KV k="고정한 과거 이벤트">{d.historical_recovery.frozen_events}건</KV>
            <KV k="시점 적격(정식) 이벤트" t="warn">{d.historical_recovery.formal_events}건</KV>
            <KV k="모의 거래">{d.historical_recovery.actual_simulated_trades}건</KV>
          </dl>
          <dl>
            <KV k="비용 기준" mono={false} t="mute">연구용 가정 (실제 수수료 아님)</KV>
            <KV k="표시 기준">비용 차감 후</KV>
            <KV k="샤프 지수" t="mute">{koCode(d.sharpe.status)}</KV>
          </dl>
        </div>
        <p className="border-t border-line px-2.5 py-2 text-[11.5px] leading-relaxed text-mute">
          {String(koText(d.historical_recovery.uncertainty))} 샤프 지수 정의: 이벤트별 순손익 평균 / 표준편차, 독립 이벤트 = 런던 발표일 기준, 적격 이벤트 2개 이상 필요. 실시간 SHADOW LLM 프로세스는 없으며, 정책 비교는 같은 이벤트를 독립적으로 오프라인 재실행해서만 합니다.
        </p>
      </Panel>

      <Panel
        title="전략 비교"
        className="shrink-0"
        right={scenarios.length ? <Seg label="비용 시나리오" options={scenarios as string[]} value={scenario} onChange={setScenario} /> : undefined}
        testId="strategy-comparison"
      >
        <div className="overflow-x-auto">
          <table className="grid-table">
            <thead>
              <tr>
                <th>전략</th><th>오프라인 상태</th><th className="r">적격 이벤트</th><th className="r">제외</th><th className="r">신호</th><th className="r">거래</th>
                <th className="r">순손익</th><th className="r">총손익</th><th className="r">승률</th><th className="r">거래당 평균</th><th className="r">손익비</th><th className="r">MDD</th>
                <th className="r">수수료</th><th className="r">슬리피지</th><th className="r">체결률</th><th className="r">신호→실행</th>
              </tr>
            </thead>
            <tbody>
              {d.strategies.map((s: any) => {
                const sc = s.scenarios?.[scenario];
                const m = sc?.metrics ?? {};
                const noTrades = !sc || !sc.trades;
                return (
                  <tr key={s.strategy_id}>
                    <td><span className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle" style={{ background: colors[s.strategy_id] }} />{String(koText(s.label))}</td>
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
        <Source>week05/results/backtest.json · &quot;n/a&quot; = 추정 불가 (적격 이벤트나 거래 없음), 0이 아님</Source>
      </Panel>

      <div className="grid shrink-0 gap-1 lg:grid-cols-2">
        <Panel title="누적 손익 · 낙폭 · 거래 분포" right={<span className="text-[10.5px] text-mute">- - - 오프라인 백테스트 &nbsp; —— 실제 실행</span>}>
          {curves.length ? (
            <div className="p-2.5"><PnlCurves series={curves} /></div>
          ) : (
            <DataState
              empty
              emptyLabel="NOT_COMPUTABLE"
              emptyHint={`오프라인 거래 ${totalTrades}건, 실제 체결 ${live.fills ?? 0}건이라 손익 곡선·낙폭·수익 분포를 그릴 수 없습니다. 0 선 대신 빈 상태로 표시합니다.`}
            />
          )}
        </Panel>
        <Panel title={<span className="text-ai">LLM 결정 기여 — 실시간 엔진</span>} testId="llm-attribution">
          <div className="grid gap-x-6 p-2.5 sm:grid-cols-2">
            <dl>
              <KV k="기록된 모델 호출">{live.model_calls}</KV>
              <KV k="엔진 결과가 있는 결정">{live.decisions_recorded}</KV>
              <KV k="유효한 모델 응답">{live.valid_decisions}</KV>
              <KV k="Quant 후보가 있던 결정">{live.decisions_with_quant_candidates}</KV>
              <KV k="후보가 있는데 LLM이 관망">{live.llm_differs_from_quant}</KV>
            </dl>
            <dl>
              <KV k="주문 (가상 브로커)">{live.orders}</KV>
              <KV k="체결 (가상 브로커)">{live.fills}</KV>
              <KV k="NH 주문">{live.nh_orders}</KV>
              <KV k="실현 손익">{usd(live.realized_pnl_usd)}</KV>
              <KV k="Quant 대비 추가 효과" t="mute">추정 불가</KV>
            </dl>
          </div>
          <Bars data={Object.entries<number>(live.actions ?? {}).map(([k, n]) => [koCode(k), n] as [string, number])} color="var(--color-ai)" />
          <Source>{String(koText(live.scope))}</Source>
        </Panel>
      </div>

      <div className="grid shrink-0 gap-1 lg:grid-cols-3">
        <Panel title="이벤트 적격 등급">
          <Bars data={Object.entries<number>(d.event_grades).map(([g, n]) => [`${g}등급`, n])} color="var(--color-event)" />
          <Source>A = 정식 시점 기준, B = 탐색용, C = 제외</Source>
        </Panel>
        <Panel title="이벤트 유형별 등급">
          <Bars data={Object.entries<any>(d.grades_by_type).flatMap(([t, g]) => Object.entries<number>(g).map(([k, n]) => [`${t} · ${k}`, n] as [string, number]))} color="var(--color-event)" />
        </Panel>
        <Panel title={<span className="text-warn">이벤트 제외 사유</span>} className="max-h-[260px]">
          <Bars data={Object.entries<number>(d.exclusion_reasons)} color="var(--color-warn)" />
        </Panel>
      </div>

      <div className="grid shrink-0 gap-1 lg:grid-cols-[1fr_380px]">
        <Panel title="이벤트별 상태" className="max-h-[360px]">
          <table className="grid-table">
            <thead><tr><th>이벤트</th><th>유형</th><th>구간</th><th>등급</th><th>상태</th><th>차단 사유</th></tr></thead>
            <tbody>
              {d.events.map((e: any) => (
                <tr key={e.event_id}>
                  <td className="num">{e.event_id.replace('consumerpriceinflationuk', 'CPI ').replace('retailsalesgreatbritain', '소매판매 ')}</td>
                  <td>{e.event_type}</td><td className="num text-mute">{e.split}</td><td><Pill t={e.grade === 'A' ? 'pos' : 'warn'}>{e.grade}</Pill></td>
                  <td className="num text-mute">{e.status}</td><td className="num max-w-[520px] truncate text-mute" title={e.reasons.join('; ')}>{e.reasons.length} · {e.reasons.slice(0, 2).join('; ')}…</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="검증 절차">
          <dl className="p-2.5">
            <KV k="학습 / 검증 / 시험">{d.offline_backtest.split?.train?.length} / {d.offline_backtest.split?.validation?.length} / {d.offline_backtest.split?.test?.length}</KV>
            <KV k="파라미터 시도">{d.offline_backtest.trial_count}</KV>
            {Object.entries<any>(d.offline_backtest.frozen_parameters ?? {}).map(([k, val]) => <KV key={k} k={k}>{String(val)}</KV>)}
            <KV k="과거 복원 실행">{kstDateTime(d.historical_recovery.executed_at)}</KV>
          </dl>
          <p className="border-t border-line px-2.5 py-2 text-[11.5px] leading-relaxed text-mute">파라미터는 학습 구간에서만 고정하고, 검증 구간은 재조정 없이 진행 여부만 판단합니다. 편도 USD 1 수수료와 2틱 스프레드는 가정이며 실제 계좌 수수료나 과거 스프레드로 검증하지 않았습니다.</p>
          <p className="px-2.5 pb-2 text-[11.5px] leading-relaxed text-mute">기준선 비교: {d.baseline_comparison.length}개 항목 모두 {d.baseline_comparison[0]?.status} (짝지을 적격 이벤트 없음).</p>
        </Panel>
      </div>
    </div>
  );
}
