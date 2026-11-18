'use client';
import Link from 'next/link';
import { useApi } from '@/lib/api';
import { duration, kstDateTime, kstTime, ms, px, tone, usd } from '@/lib/format';
import { useNow } from '@/lib/hooks';
import { useTerminal } from '@/lib/store';
import { ActionPill } from './Blotter';
import { AsOf, DataState, KV, Panel, Pill, Source } from './ui';

export function EventMonitor() {
  const q = useApi<any>('events', '/events', { refetchInterval: 15000 });
  const now = useNow();
  const live = q.data?.data?.live ?? [];
  const upcoming = (q.data?.data?.upcoming ?? []).filter((u: any) => now && new Date(u.scheduled_utc).getTime() > now.getTime());
  return (
    <Panel title="Event & Thesis Monitor" right={<AsOf at={q.data?.as_of} />} testId="event-monitor">
      {!live.length ? (
        <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyHint="No live event manifest found in the engine directory." />
      ) : (
        live.map((e: any) => {
          const t0 = new Date(e.scheduled_utc).getTime();
          const diff = now ? (now.getTime() - t0) / 1000 : null;
          const state = e.state === 'SCHEDULED' && diff !== null && diff >= 0 ? 'AWAITING_DATA' : e.state;
          return (
            <div key={e.event_id} className="border-b border-line p-2.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-[12.5px] font-semibold leading-snug">{e.name}</div>
                  <div className="num mt-0.5 text-[10.5px] text-mute">{e.event_id}</div>
                </div>
                <Pill t={state === 'RELEASED' ? 'event' : tone(state)}>{state}</Pill>
              </div>
              <dl className="mt-2">
                <KV k="Scheduled KST">{kstDateTime(e.scheduled_utc)}</KV>
                <KV k={diff !== null && diff >= 0 ? 'Since release' : 'Until release'} t="event">
                  {diff === null ? '—' : duration(diff)}
                </KV>
              </dl>
              <table className="grid-table mt-1.5 [&_td]:!px-1 [&_th]:!px-1" data-testid="event-metrics">
                <thead>
                  <tr><th>Metric</th><th className="r">Cons</th><th className="r">Prev</th><th className="r">Actual</th><th className="r" title="Actual minus consensus, percentage points">Surp</th></tr>
                </thead>
                <tbody>
                  {e.metrics.map((m: any) => (
                    <tr key={m.metric}>
                      <td>{m.metric.replace(' CPI YoY %', ' YoY').replace('CPI YoY %', 'CPI YoY')}</td>
                      <td className="num r">{m.consensus ?? '—'}</td>
                      <td className="num r">{m.previous ?? '—'}</td>
                      <td className="num r" data-testid="event-actual">
                        {m.actual != null ? <span className="text-event">{m.actual}</span> : <span className="text-warn" title={state === 'SCHEDULED' ? 'not released yet' : 'AWAITING_DATA'}>{state === 'SCHEDULED' ? '—' : 'AWAIT'}</span>}
                      </td>
                      <td className="num r">{m.surprise_pp != null ? `${m.surprise_pp > 0 ? '+' : ''}${m.surprise_pp}` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <dl className="mt-2">
                <KV k="Data status" t={tone(e.data_status)}>{e.data_status}</KV>
                <KV k="Last ONS poll">{kstTime(e.last_poll?.received_at ?? e.last_poll?.at)} · #{e.poll_count}</KV>
                <KV k="Consensus locked">{kstTime(e.consensus_locked_at)}</KV>
                {e.actual_received_at && <KV k="Actual received" t="event">{kstTime(e.actual_received_at, true)} KST</KV>}
                <KV k="Instruments">{e.instruments.filter(Boolean).join(' · ')}</KV>
              </dl>
              <div className="mt-2 text-[11px] text-mute">Released together</div>
              <div className="mt-1 flex flex-wrap gap-1">{e.simultaneous.map((s: string) => <Pill key={s}>{s}</Pill>)}</div>
              <div className="mt-2 text-[11px] text-mute">Related thesis</div>
              <div className="mt-1 flex flex-col gap-0.5">
                {e.thesis_ids.map((id: string) => (
                  <Link key={id} href={`/thesis?id=${id}`} className="num text-[11.5px] text-ai hover:underline">{id}</Link>
                ))}
              </div>
              <div className="mt-2 text-[11px] text-mute">Sources</div>
              <ul className="mt-1 space-y-0.5">
                {e.sources.map((s: any, i: number) => (
                  <li key={i} className="truncate text-[11.5px]">
                    <a href={s.url} target="_blank" rel="noreferrer noopener" className="text-ai hover:underline" title={s.url}>{s.label}: {new URL(s.url).hostname}</a>
                  </li>
                ))}
              </ul>
            </div>
          );
        })
      )}
      {upcoming.length > 0 && (
        <div className="p-2.5">
          <div className="text-[11px] uppercase tracking-[0.08em] text-mute">ONS calendar · upcoming</div>
          <ul className="mt-1 space-y-1">
            {upcoming.slice(0, 8).map((u: any, i: number) => (
              <li key={i} className="flex items-baseline justify-between gap-2 text-[11.5px]">
                <a href={u.url} target="_blank" rel="noreferrer noopener" className="truncate hover:underline" title={u.title}>{u.title}</a>
                <span className="num shrink-0 text-mute">{kstDateTime(u.scheduled_utc).slice(5, 16)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

export function StrategySignals() {
  const q = useApi<any>('strategies', '/strategies', { refetchInterval: 15000 });
  const rows = q.data?.data?.strategies ?? [];
  return (
    <Panel title="Strategy Signals" right={<Pill t="mute">mode {q.data?.data?.execution_mode ?? '—'}</Pill>} testId="strategy-signals">
      {!rows.length ? (
        <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty />
      ) : (
        <ul>
          {rows.map((s: any) => (
            <li key={s.strategy_id} className="border-b border-line px-2.5 py-2 last:border-b-0">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-medium">{s.label}</span>
                <Pill t={s.signal === 'LONG' ? 'pos' : s.signal === 'SHORT' ? 'neg' : 'mute'}>{s.signal}</Pill>
              </div>
              <div className="mt-1 text-[11.5px] leading-snug text-mute">{s.reason}</div>
              {s.metrics && (
                <div className="num mt-1 text-[11px]">
                  {Object.entries(s.metrics).filter(([, v]) => v != null).map(([k, v]) => `${k} ${typeof v === 'number' ? Number(v).toFixed(4).replace(/\.?0+$/, '') : v}`).join(' · ')}
                </div>
              )}
              <div className="num mt-1 flex flex-wrap gap-x-3 text-[10.5px] text-mute">
                {s.signal_time && <span>signal {kstTime(s.signal_time)}</span>}
                {s.as_of && <span>packet {kstTime(s.as_of)}</span>}
                <span>{s.config_version}</span>
                <span>{s.validation_status}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function LlmDecisionCard() {
  const q = useApi<any[]>('decisions', '/decisions');
  const set = useTerminal((s) => s.set);
  const rows = q.data?.data ?? [];
  const last = rows[rows.length - 1];
  const llm = (q.data as any)?.llm;
  const detail = useApi<any>('decision', last ? `/decisions/${last.decision_id}` : null);
  const t = detail.data?.data;
  return (
    <Panel
      title={<span className="text-ai">LLM Decision</span>}
      right={<Pill t={llm?.status === 'CONNECTED' ? 'ai' : tone(llm?.status)}>{llm?.status ?? '—'}</Pill>}
      className="border-ai/40"
      testId="llm-decision"
    >
      {!last ? (
        <DataState
          loading={q.isLoading}
          error={q.isError ? q.error : null}
          empty
          emptyLabel={llm?.status === 'LLM_NOT_CONNECTED' ? 'LLM_NOT_CONNECTED' : 'NO_DECISION'}
          emptyHint={llm?.reason ?? 'The engine has not recorded a model decision. Nothing is shown until a real decision exists.'}
        />
      ) : (
        <div className="p-2.5">
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">Latest action</div>
              <div className={`num text-[22px] font-semibold leading-7 ${last.action === 'LONG' ? 'text-pos' : last.action === 'SHORT' ? 'text-neg' : 'text-ai'}`} data-testid="llm-action">
                {last.action === 'LONG' ? 'ENTER_LONG' : last.action === 'SHORT' ? 'ENTER_SHORT' : last.action ?? last.llm_status}
              </div>
            </div>
            <button
              onClick={() => set({ inspectId: last.decision_id })}
              className="rounded-sm border border-ai/60 bg-ai/10 px-2.5 py-1.5 text-[11.5px] font-medium text-ai hover:bg-ai/20"
              data-testid="inspect-decision"
            >
              Inspect Decision
            </button>
          </div>
          <dl className="mt-2">
            <KV k="Decision time">{kstTime(last.timestamp, true)} KST</KV>
            <KV k="Model">{last.model_name ?? '—'} · {last.provider ?? '—'}</KV>
            <KV k="Model version" t="mute">{t?.llm?.model_version ?? 'not confirmed by server'}</KV>
            <KV k="Prompt version" t="mute">{t?.llm?.prompt_version ?? 'not recorded'}</KV>
            <KV k="Event">{last.event_id}</KV>
            <KV k="Engine action / side / qty">{last.engine_action ?? '—'} / {last.side ?? '—'} / {last.quantity ?? '—'}</KV>
            <KV k="Confidence">{last.confidence ?? 'not provided'}</KV>
            <KV k="Rationale code">{last.reason_code ?? '—'}</KV>
            <KV k="Economic channel">{last.economic_channel ?? '—'}</KV>
            <KV k="Decision latency">{ms(last.latency_ms)}</KV>
            <KV k="Thesis">{t?.thesis_links?.[0] ? `${t.thesis_links[0].thesis_id} v${t.thesis_links[0].thesis_version} (inferred)` : '—'}</KV>
          </dl>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <div>
              <div className="text-[10.5px] text-mute">Supporting evidence</div>
              <div className="mt-1 flex flex-wrap gap-1">{(t?.llm?.supporting_evidence ?? []).map((e: string) => <Pill key={e} t="pos">{e}</Pill>)}{!t?.llm?.supporting_evidence?.length && <span className="text-[11px] text-mute">none</span>}</div>
            </div>
            <div>
              <div className="text-[10.5px] text-mute">Counter evidence</div>
              <div className="mt-1 flex flex-wrap gap-1">{(t?.llm?.counter_evidence ?? []).map((e: string) => <Pill key={e} t="warn">{e}</Pill>)}{!t?.llm?.counter_evidence?.length && <span className="text-[11px] text-mute">none</span>}</div>
            </div>
          </div>
          <div className="num mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-line pt-2 text-[11px]" data-testid="decision-chain">
            <span className="text-mute">LLM</span><ActionPill action={last.action} status={last.llm_status} />
            <span className="text-mute">→ RISK</span><Pill>{last.risk_result}</Pill>
            <span className="text-mute">→ ORDER</span><Pill>{last.order_state}</Pill>
            <span className="text-mute">→ FILL</span><Pill>{last.fill_ids?.length ? 'FILLED' : 'NO_FILL'}</Pill>
          </div>
          <div className="num mt-1 text-[10.5px] text-mute">{last.engine_outcome}</div>
        </div>
      )}
    </Panel>
  );
}

export function ExecutionMonitor() {
  const pos = useApi<any>('positions', '/positions', { refetchInterval: 10000 });
  const pnl = useApi<any>('pnl', '/pnl', { refetchInterval: 10000 });
  const ord = useApi<any>('orders', '/orders');
  const quote = useTerminal((s) => s.quotes['M6BZ26']);
  const p = pos.data?.data?.positions?.[0];
  const rec = pos.data?.data?.reconciliation;
  const e = pnl.data?.data?.engine;
  const lim = pnl.data?.data?.limits;
  const open = ord.data?.data?.open_orders ?? [];
  const lastOrder = (ord.data?.data?.orders ?? []).slice(-1)[0];
  return (
    <Panel title="Execution Monitor" right={<Pill t="warn">FAKE_BROKER_ONLY</Pill>} testId="execution-monitor">
      {!p ? (
        <DataState loading={pos.isLoading} error={pos.isError ? pos.error : null} empty emptyLabel="NO_ENGINE_STATE" emptyHint="No engine journal state available." />
      ) : (
        <div className="p-2.5">
          <div className="grid grid-cols-3 gap-2">
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">Position M6B</div>
              <div className={`num text-[17px] font-semibold ${p.position > 0 ? 'text-pos' : p.position < 0 ? 'text-neg' : ''}`} data-testid="position">{p.position === 0 ? 'FLAT' : `${p.position > 0 ? 'LONG' : 'SHORT'} ${Math.abs(p.position)}`}</div>
            </div>
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">Unrealized</div>
              <div className={`num text-[17px] font-semibold ${e?.unrealized > 0 ? 'text-pos' : e?.unrealized < 0 ? 'text-neg' : ''}`}>{usd(e?.unrealized)}</div>
            </div>
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">Day P&amp;L</div>
              <div className={`num text-[17px] font-semibold ${e?.day_pnl > 0 ? 'text-pos' : e?.day_pnl < 0 ? 'text-neg' : ''}`}>{usd(e?.day_pnl)}</div>
            </div>
          </div>
          <dl className="mt-2">
            <KV k="Avg entry">{px(p.average_entry, 'M6BZ26')}</KV>
            <KV k="M6B bid × ask">{px(quote?.bid)} × {px(quote?.ask)}</KV>
            <KV k="Order status">{lastOrder ? <Pill>{lastOrder.status}</Pill> : <Pill>ORDER_NOT_SUBMITTED</Pill>}</KV>
            <KV k="Open orders">{open.length}</KV>
            <KV k="Entries today">{p.entries_today} / {lim?.entries_per_day ?? '—'}</KV>
            <KV k="Risk limit / trade · day">${lim?.loss_per_trade_usd} · ${lim?.loss_per_day_usd}</KV>
            <KV k="Max contracts · hold">{lim?.max_contracts} · {lim?.max_holding_minutes}m</KV>
            <KV k="Forced exit">{p.blocked ? <Pill t="neg">ENTRIES BLOCKED</Pill> : 'not triggered'}</KV>
            <KV k="Reconciliation"><Pill>{rec?.status}</Pill></KV>
            <KV k="NH account" t="mute">{rec?.nh_account} · NH orders 0</KV>
            <KV k="NH realized P&L" t="mute">{pnl.data?.data?.nh_realized_pnl ?? 'none (no NH order)'}</KV>
          </dl>
        </div>
      )}
      <Source>engine journal (copy) vs FakeBroker file · fee basis: {e?.fee_basis ?? '—'}</Source>
    </Panel>
  );
}
