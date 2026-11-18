'use client';
import { useState, type ReactNode } from 'react';
import { useApi } from '@/lib/api';
import { kstTime, ms, px, shortId, tone, usd } from '@/lib/format';
import { useTerminal } from '@/lib/store';
import { DataState, Pill, Tabs } from './ui';

type Tab = 'decisions' | 'orders' | 'fills' | 'positions' | 'risk' | 'logs';

export function ActionPill({ action, status }: { action?: string | null; status?: string | null }) {
  if (!action) return <Pill t={tone(status)}>{status ?? 'NO_DECISION'}</Pill>;
  const t = /LONG/.test(action) ? 'pos' : /SHORT/.test(action) ? 'neg' : 'ai';
  return <Pill t={t}>{action}</Pill>;
}

function Decisions() {
  const q = useApi<any[]>('decisions', '/decisions');
  const inspect = useTerminal((s) => s.set);
  const rows = [...(q.data?.data ?? [])].reverse();
  if (q.isLoading || q.isError || !rows.length)
    return (
      <DataState
        loading={q.isLoading}
        error={q.isError ? q.error : null}
        empty={!rows.length}
        emptyLabel={q.data?.status ?? 'NO_DECISION'}
        emptyHint="No model decision has been recorded by the engine."
      />
    );
  return (
    <table className="grid-table" data-testid="decisions-table">
      <thead>
        <tr>
          <th>Time KST</th><th>Decision ID</th><th>Model</th><th>LLM</th><th>Action</th><th className="r">Conf</th>
          <th>Reason</th><th className="r">Signals</th><th>Risk gate</th><th>Engine outcome</th><th>Order</th><th>Final</th><th className="r">Latency</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((d) => (
          <tr key={d.decision_id} className="cursor-pointer" onClick={() => inspect({ inspectId: d.decision_id })} data-testid="decision-row">
            <td className="num">{kstTime(d.timestamp)}</td>
            <td className="num text-ai">{shortId(d.decision_id)}</td>
            <td className="num text-mute">{d.model_name ?? '—'}</td>
            <td><Pill>{d.llm_status}</Pill></td>
            <td><ActionPill action={d.action} status={d.llm_status} /></td>
            <td className="num r">{d.confidence ?? '—'}</td>
            <td className="num text-mute">{d.reason_code ?? '—'}</td>
            <td className="num r">{d.signal_count}</td>
            <td><Pill>{d.risk_result}</Pill></td>
            <td className="num text-mute">{d.engine_outcome ?? '—'}</td>
            <td><Pill>{d.order_state}</Pill></td>
            <td className="num">{d.final_status}</td>
            <td className="num r">{ms(d.latency_ms)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Orders() {
  const q = useApi<any>('orders', '/orders');
  const rows = q.data?.data?.orders ?? [];
  if (q.isLoading || q.isError || !rows.length)
    return (
      <DataState
        loading={q.isLoading}
        error={q.isError ? q.error : null}
        empty
        emptyLabel="ORDER_NOT_SUBMITTED"
        emptyHint={`No order has been submitted. NH DEMO orders sent: ${q.data?.data?.nh_orders_submitted ?? 0}. ${q.data?.data?.scope_note ?? ''}`}
      />
    );
  return (
    <table className="grid-table" data-testid="orders-table">
      <thead>
        <tr><th>Submitted KST</th><th>Order ID</th><th>Symbol</th><th>Side</th><th className="r">Qty</th><th className="r">Limit</th><th>Status</th><th className="r">Filled</th><th className="r">Remaining</th><th className="r">Avg px</th><th>Venue</th></tr>
      </thead>
      <tbody>
        {rows.map((o: any) => (
          <tr key={o.order_id}>
            <td className="num">{kstTime(o.submitted_at)}</td>
            <td className="num text-ai">{shortId(o.order_id)}</td>
            <td className="num">{o.symbol}</td>
            <td><Pill t={o.side === 'LONG' ? 'pos' : 'neg'}>{o.side === 'LONG' ? 'BUY' : 'SELL'}</Pill></td>
            <td className="num r">{o.quantity}</td>
            <td className="num r">{px(o.limit, o.symbol)}</td>
            <td><Pill>{o.status}</Pill></td>
            <td className="num r">{o.filled}</td>
            <td className="num r">{o.remaining}</td>
            <td className="num r">{px(o.average_price, o.symbol)}</td>
            <td><Pill t="warn">{o.scope}</Pill></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Fills() {
  const q = useApi<any>('fills', '/fills');
  const rows = q.data?.data?.fills ?? [];
  if (q.isLoading || q.isError || !rows.length)
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyLabel="NO_FILL" emptyHint="No fill recorded. An accepted order is never shown as a fill." />;
  return (
    <table className="grid-table" data-testid="fills-table">
      <thead>
        <tr><th>Fill ID</th><th>Order ID</th><th>Symbol</th><th>Side</th><th className="r">Qty</th><th className="r">Price</th><th>Fill time</th><th>Order submitted KST</th><th>Venue</th></tr>
      </thead>
      <tbody>
        {rows.map((f: any) => (
          <tr key={f.fill_id}>
            <td className="num">{shortId(f.fill_id, 13)}</td>
            <td className="num text-ai">{shortId(f.order_id)}</td>
            <td className="num">{f.symbol}</td>
            <td><Pill t={f.side === 'LONG' ? 'pos' : 'neg'}>{f.side === 'LONG' ? 'BUY' : 'SELL'}</Pill></td>
            <td className="num r">{f.quantity}</td>
            <td className="num r">{px(f.price, f.symbol)}</td>
            <td className="text-mute" title={f.filled_at_note}>{f.filled_at ? kstTime(f.filled_at) : 'not recorded'}</td>
            <td className="num">{kstTime(f.order_submitted_at)}</td>
            <td><Pill t="warn">{f.scope}</Pill></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Positions() {
  const q = useApi<any>('positions', '/positions');
  const pnl = useApi<any>('pnl', '/pnl');
  const rows = q.data?.data?.positions ?? [];
  const rec = q.data?.data?.reconciliation;
  if (q.isLoading || q.isError || !rows.length)
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyLabel="NO_ENGINE_STATE" emptyHint="The engine journal has no state row." />;
  const e = pnl.data?.data?.engine;
  return (
    <table className="grid-table">
      <thead>
        <tr><th>Instrument</th><th className="r">Position</th><th className="r">Avg entry</th><th className="r">Unrealized</th><th className="r">Day P&amp;L</th><th className="r">Entries</th><th>Pending</th><th>Blocked</th><th>Reconciliation</th><th>NH account</th><th>Venue</th></tr>
      </thead>
      <tbody>
        {rows.map((p: any) => (
          <tr key={p.instrument}>
            <td className="num">{p.instrument}</td>
            <td className="num r">{p.position === 0 ? 'FLAT' : p.position}</td>
            <td className="num r">{px(p.average_entry, p.instrument)}</td>
            <td className="num r">{usd(e?.unrealized)}</td>
            <td className="num r">{usd(e?.day_pnl)}</td>
            <td className="num r">{p.entries_today}</td>
            <td className="num text-mute">{p.pending_order ? 'YES' : 'none'}</td>
            <td><Pill t={p.blocked ? 'neg' : 'mute'}>{p.blocked ? 'BLOCKED' : 'no'}</Pill></td>
            <td><Pill>{rec?.status}</Pill></td>
            <td className="text-mute">{rec?.nh_account}</td>
            <td><Pill t="warn">{p.scope}</Pill></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RiskEvents() {
  const q = useApi<any[]>('risk-events', '/risk/events');
  const rows = [...(q.data?.data ?? [])].reverse();
  if (q.isLoading || q.isError || !rows.length)
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!rows.length} emptyHint="Engine journal is empty." />;
  return (
    <table className="grid-table">
      <thead><tr><th className="r">Seq</th><th>Engine journal record</th><th>Payload</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.seq}>
            <td className="num r text-mute">{r.seq}</td>
            <td className="num">{r.kind}</td>
            <td className="num max-w-[900px] truncate text-mute">{Object.keys(r.payload ?? {}).length ? JSON.stringify(r.payload) : '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Logs() {
  const q = useApi<any>('replay', '/replay');
  const rows = [...(q.data?.data?.timeline ?? [])].reverse();
  if (q.isLoading || q.isError || !rows.length)
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!rows.length} />;
  return (
    <table className="grid-table">
      <thead><tr><th>Time KST</th><th>Type</th><th>Detail</th><th>ID</th></tr></thead>
      <tbody>
        {rows.map((r: any, i: number) => (
          <tr key={i}>
            <td className="num">{kstTime(r.t)}</td>
            <td><Pill t={r.type === 'LLM_DECISION' ? 'ai' : r.type?.startsWith('EVENT') || r.type?.includes('ACTUAL') ? 'event' : tone(r.type)}>{r.type}</Pill></td>
            <td className="text-mute">{r.label}</td>
            <td className="num text-mute">{shortId(r.id, 12)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Blotter({ right, collapsed }: { right?: ReactNode; collapsed?: boolean }) {
  const [tab, setTab] = useState<Tab>('decisions');
  const dec = useApi<any[]>('decisions', '/decisions');
  const ord = useApi<any>('orders', '/orders');
  const fil = useApi<any>('fills', '/fills');
  return (
    <>
      <div className="flex h-8 shrink-0 items-center justify-between border-b border-line pl-1.5 pr-1">
        <Tabs<Tab>
          value={tab}
          onChange={setTab}
          tabs={[
            { id: 'decisions', label: 'Decisions', count: dec.data?.data?.length },
            { id: 'orders', label: 'Orders', count: ord.data?.data?.orders?.length },
            { id: 'fills', label: 'Fills', count: fil.data?.data?.fills?.length },
            { id: 'positions', label: 'Positions' },
            { id: 'risk', label: 'Risk Events' },
            { id: 'logs', label: 'System Logs' },
          ]}
        />
        {right}
      </div>
      {!collapsed && (
        <div className="min-h-0 flex-1 overflow-auto" role="tabpanel">
          {tab === 'decisions' && <Decisions />}
          {tab === 'orders' && <Orders />}
          {tab === 'fills' && <Fills />}
          {tab === 'positions' && <Positions />}
          {tab === 'risk' && <RiskEvents />}
          {tab === 'logs' && <Logs />}
        </div>
      )}
    </>
  );
}
