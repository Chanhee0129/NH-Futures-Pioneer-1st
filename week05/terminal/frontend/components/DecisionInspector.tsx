'use client';
import clsx from 'clsx';
import { X } from 'lucide-react';
import Link from 'next/link';
import { useEffect, type ReactNode } from 'react';
import { useApi } from '@/lib/api';
import { kstDateTime, kstTime, ms, px, tone, type Tone } from '@/lib/format';
import { useTerminal } from '@/lib/store';
import { ActionPill } from './Blotter';
import { DataState, KV, Pill } from './ui';

function Step({ n, title, id, at, t = 'mute', children }: { n: number; title: string; id?: string | null; at?: string | null; t?: Tone; children: ReactNode }) {
  const bar = { pos: 'bg-pos', neg: 'bg-neg', warn: 'bg-warn', ai: 'bg-ai', event: 'bg-event', mute: 'bg-line' }[t];
  return (
    <li className="relative pl-5">
      <span className={clsx('absolute left-[3px] top-1.5 h-2 w-2 rounded-full', bar)} aria-hidden />
      <span className="absolute bottom-[-10px] left-[6.5px] top-4 w-px bg-line" aria-hidden />
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h4 className="text-[11px] font-semibold uppercase tracking-[0.08em] text-mute">
          {n}. {title}
        </h4>
        <span className="num text-[10.5px] text-mute">{at ? `${kstTime(at, true)} KST` : ''}</span>
      </div>
      {id !== undefined && <div className="num break-all text-[10.5px] text-mute">{id ?? 'no id recorded'}</div>}
      <div className="mt-1 pb-3">{children}</div>
    </li>
  );
}

function Chips({ items, t = 'mute' }: { items?: string[] | null; t?: Tone }) {
  if (!items?.length) return <span className="text-[11.5px] text-mute">none recorded</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((i) => (
        <Pill key={i} t={t}>{i}</Pill>
      ))}
    </div>
  );
}

/** The full recorded chain for one decision. Shows structured evidence the model returned and
 *  the inputs it was given — not hidden reasoning. */
export function TraceView({ trace }: { trace: any }) {
  const llm = trace.llm;
  const ev = trace.event_snapshot;
  const risk = trace.risk;
  const mkt = trace.market_snapshot;
  return (
    <ol className="list-none" data-testid="trace">
      <Step n={1} title="Event" id={trace.event_id} t="event">
        {ev ? (
          <dl>
            <KV k="Release time">{kstDateTime(ev.release_time)} KST</KV>
            <KV k="Actual (as given to model)" t={ev.actual == null ? 'warn' : undefined}>{ev.actual ?? 'null — not yet available'}</KV>
            <KV k="Consensus / Previous">{ev.consensus ?? '—'} / {ev.previous ?? '—'}</KV>
            <KV k="Core actual / cons / prev">{ev.core_actual ?? 'null'} / {ev.core_consensus ?? '—'} / {ev.core_previous ?? '—'}</KV>
            <KV k="Surprise (pp)">{ev.surprise_pp ?? 'null'}</KV>
            <KV k="Bank Rate %">{ev.bank_rate_percent ?? 'null'}</KV>
          </dl>
        ) : (
          <span className="text-[11.5px] text-mute">No event snapshot in the model input.</span>
        )}
      </Step>
      <Step n={2} title="Market snapshot" id={trace.market_snapshot_id} at={mkt?.as_of}>
        {mkt?.instruments && Object.keys(mkt.instruments).length ? (
          <table className="grid-table">
            <thead><tr><th>Symbol</th><th className="r">Bid</th><th className="r">Ask</th><th className="r">Spread tk</th><th>Fresh</th><th>Features</th></tr></thead>
            <tbody>
              {Object.entries<any>(mkt.instruments).map(([sym, m]) => (
                <tr key={sym}>
                  <td className="num">{sym}</td>
                  <td className="num r">{px(m.quote?.bid, sym)}</td>
                  <td className="num r">{px(m.quote?.ask, sym)}</td>
                  <td className="num r">{m.spread_ticks ?? '—'}</td>
                  <td><Pill t={m.quote_fresh ? 'pos' : 'warn'}>{m.quote_fresh ? 'FRESH' : m.quote ? 'STALE' : 'NO_QUOTE'}</Pill></td>
                  <td className="num text-mute">{m.features ? `z=${Number(m.features.z).toFixed(2)}` : 'null'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <span className="text-[11.5px] text-mute">No market block in the model input.</span>
        )}
        {mkt?.limitations && Object.keys(mkt.limitations).length > 0 && (
          <div className="num mt-1 text-[11px] text-warn">limitations: {JSON.stringify(mkt.limitations)}</div>
        )}
      </Step>
      <Step n={3} title="Quant signals" id={trace.signal_ids?.length ? trace.signal_ids.join(', ') : null} t={trace.signals?.length ? 'pos' : 'mute'}>
        {trace.signals?.length ? (
          <table className="grid-table">
            <thead><tr><th>Strategy</th><th>Side</th><th className="r">Stop tk</th><th className="r">Target tk</th><th className="r">Hold min</th></tr></thead>
            <tbody>
              {trace.signals.map((s: any) => (
                <tr key={s.signal_id}>
                  <td className="num">{s.strategy}</td>
                  <td><Pill t={s.side === 'LONG' ? 'pos' : 'neg'}>{s.side}</Pill></td>
                  <td className="num r">{s.stop_ticks}</td><td className="num r">{s.target_ticks}</td><td className="num r">{s.holding_minutes}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div><Pill>NO_SIGNAL</Pill><span className="ml-2 text-[11.5px] text-mute">The engine packet contained no quant candidate.</span></div>
        )}
      </Step>
      <Step n={4} title="Thesis version">
        {trace.thesis_links?.length ? (
          <ul className="space-y-0.5">
            {trace.thesis_links.map((l: any) => (
              <li key={l.thesis_id} className="flex items-center justify-between gap-2">
                <Link href={`/thesis?id=${l.thesis_id}`} className="num text-ai hover:underline">{l.thesis_id} v{l.thesis_version}</Link>
                <Pill t="warn">{l.link_type}</Pill>
              </li>
            ))}
          </ul>
        ) : (
          <span className="text-[11.5px] text-mute">No thesis linked.</span>
        )}
        <div className="mt-1 text-[10.5px] text-mute">The engine does not record a thesis id; links are inferred from the event id.</div>
      </Step>
      <Step n={5} title="LLM output" id={`${llm.llm_request_id ?? 'no request id'} → ${llm.llm_response_id ?? 'no response'}`} at={llm.received_at} t="ai">
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
          <ActionPill action={llm.action} status={llm.status} />
          <Pill>{llm.status}</Pill>
          {trace.engine_decision && <Pill t="ai">engine: {trace.engine_decision.action}</Pill>}
        </div>
        <dl>
          <KV k="Model (requested)">{llm.model_name ?? '—'} · {llm.provider ?? '—'}</KV>
          <KV k="Model version" t="mute">{llm.model_version ?? `not confirmed (${llm.model_identity_basis ?? 'n/a'})`}</KV>
          <KV k="Prompt version" t="mute">{llm.prompt_version ?? 'not recorded by engine'}</KV>
          <KV k="Confidence">{llm.confidence ?? '—'}</KV>
          <KV k="Reason code">{llm.reason_code ?? llm.error_type ?? '—'}</KV>
          <KV k="Economic channel">{llm.economic_channel ?? '—'}</KV>
          <KV k="Decision latency">{ms(llm.latency_ms)}</KV>
          <KV k="Tokens in / out">{llm.usage ? `${llm.usage.input_tokens} / ${llm.usage.output_tokens}` : '—'}</KV>
          <KV k="Input sha256">{llm.input_sha256 ? `${llm.input_sha256.slice(0, 20)}…` : '—'}</KV>
        </dl>
        <div className="mt-1.5 text-[11px] text-mute">Supporting evidence</div>
        <Chips items={llm.supporting_evidence} t="pos" />
        <div className="mt-1.5 text-[11px] text-mute">Counter evidence</div>
        <Chips items={llm.counter_evidence} t="warn" />
      </Step>
      <Step n={6} title="Risk decision" id={trace.risk_check_id} at={risk.recorded_at} t={tone(risk.result)}>
        <div className="flex flex-wrap items-center gap-1.5">
          <Pill>{risk.result}</Pill>
          <span className="num text-[11.5px]">{risk.engine_outcome ?? 'no engine outcome recorded'}</span>
        </div>
        <div className="mt-1 text-[11.5px] text-mute">{risk.explanation}</div>
      </Step>
      <Step n={7} title="Order" id={trace.order_ids?.length ? trace.order_ids.join(', ') : null} t={trace.orders?.length ? tone(trace.order_state) : 'mute'}>
        {trace.orders?.length ? (
          trace.orders.map((o: any) => (
            <dl key={o.order_id}>
              <KV k="Side / Qty">{o.side === 'LONG' ? 'BUY' : 'SELL'} {o.quantity} {o.symbol}</KV>
              <KV k="Limit">{px(o.limit, o.symbol)}</KV>
              <KV k="Submitted">{kstTime(o.submitted_at, true)} KST</KV>
              <KV k="Status"><Pill>{o.status}</Pill></KV>
              <KV k="Venue" t="warn">{o.scope} (not NH)</KV>
            </dl>
          ))
        ) : (
          <div><Pill>ORDER_{trace.order_state}</Pill><span className="ml-2 text-[11.5px] text-mute">NH orders sent: {trace.nh_orders ?? 0}</span></div>
        )}
      </Step>
      <Step n={8} title="Fill" id={trace.fill_ids?.length ? trace.fill_ids.join(', ') : null} t={trace.fills?.length ? 'pos' : 'mute'}>
        {trace.fills?.length ? (
          trace.fills.map((f: any) => (
            <div key={f.fill_id} className="num">{f.side === 'LONG' ? 'BUY' : 'SELL'} {f.quantity} @ {px(f.price)} <Pill t="warn">{f.scope}</Pill></div>
          ))
        ) : (
          <Pill>NO_FILL</Pill>
        )}
      </Step>
      <Step n={9} title="P&L / final status" id={trace.position_id}>
        <dl>
          <KV k="Final status">{trace.final_status}</KV>
          <KV k="Position after">{trace.position_after ?? '—'}</KV>
          <KV k="Realized P&L" t="mute">{trace.pnl ?? 'none — no fill'}</KV>
        </dl>
      </Step>
    </ol>
  );
}

export function DecisionInspector() {
  const id = useTerminal((s) => s.inspectId);
  const set = useTerminal((s) => s.set);
  const q = useApi<any>('decision', id ? `/decisions/${id}` : null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && set({ inspectId: null });
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [set]);
  if (!id) return null;
  return (
    <aside
      role="dialog"
      aria-label="Decision Inspector"
      data-testid="inspector"
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-[520px] flex-col border-l border-line bg-bg2 shadow-[-12px_0_24px_rgba(0,0,0,0.35)]"
    >
      <header className="flex h-11 shrink-0 items-center justify-between border-b border-line px-3">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.08em] text-ai">Decision Inspector</div>
          <div className="num text-[10.5px] text-mute">{id}</div>
        </div>
        <div className="flex items-center gap-2">
          <Link href={`/replay?decision=${id}`} onClick={() => set({ inspectId: null })} className="rounded-sm border border-line px-2 py-1 text-[11px] text-mute hover:text-ink">
            Open in Replay
          </Link>
          <Link href={`/evidence?decision=${id}`} onClick={() => set({ inspectId: null })} className="rounded-sm border border-line px-2 py-1 text-[11px] text-mute hover:text-ink">
            Evidence graph
          </Link>
          <button onClick={() => set({ inspectId: null })} aria-label="Close inspector" className="p-1 text-mute hover:text-ink">
            <X size={15} />
          </button>
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {q.data?.data ? <TraceView trace={q.data.data} /> : <DataState loading={q.isLoading} error={q.isError ? q.error : null} />}
      </div>
    </aside>
  );
}
