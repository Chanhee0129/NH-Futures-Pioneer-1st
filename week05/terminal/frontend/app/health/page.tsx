'use client';
import { DataState, KV, Panel, Pill, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { kstTime, ms, tone } from '@/lib/format';
import { useTerminal } from '@/lib/store';

function Lat({ k, l }: { k: string; l: any }) {
  return (
    <tr>
      <td>{k}</td>
      <td className="num r">{l ? ms(l.p50_ms) : 'not measured'}</td>
      <td className="num r">{l ? ms(l.p95_ms) : '—'}</td>
      <td className="num r">{l?.n ?? 0}</td>
      <td className="max-w-[420px] truncate text-mute" title={l?.definition}>{l?.definition ?? 'no sample yet'}</td>
    </tr>
  );
}

export default function HealthPage() {
  const q = useApi<any>('health', '/system/health', { refetchInterval: 5000 });
  const dec = useApi<any[]>('decisions', '/decisions');
  const s = useTerminal();
  const h = s.health ?? q.data?.data;
  if (!h) return <div className="p-2"><DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!q.isLoading} /></div>;
  const es = h.engine_status;
  const llmLat = (dec.data?.data ?? []).map((d) => d.latency_ms).filter((x) => x != null).sort((a, b) => a - b);
  const llm = llmLat.length ? { p50_ms: llmLat[Math.floor(llmLat.length / 2)], p95_ms: llmLat[Math.floor(0.95 * (llmLat.length - 1))], n: llmLat.length, definition: 'model call start → response received (engine record)' } : null;

  return (
    <div className="grid h-full min-h-0 auto-rows-min gap-1 overflow-y-auto p-1 lg:grid-cols-2 2xl:grid-cols-3" data-testid="health">
      <Panel title="Connections" right={<Pill>{h.feed.status}</Pill>}>
        <dl className="p-2.5">
          <KV k="Feed connected"><Pill>{h.feed.status}</Pill></KV>
          <KV k="Market session (CME FX)">{h.feed.session}</KV>
          <KV k="Last market tick">{kstTime(h.feed.last_market_message_at, true)} KST · {h.feed.age_s ?? '—'}s ago</KV>
          {Object.entries<any>(h.feed.symbols).map(([sym, v]) => (
            <KV key={sym} k={`${sym} last msg / quote`}>{v.age_s ?? '—'}s / {v.quote_age_s ?? '—'}s {v.quote_fresh ? '' : '(stale > 3s)'}</KV>
          ))}
          <KV k="Stale threshold">{h.feed.stale_after_s}s without any message</KV>
          <KV k="Last decision">{kstTime(h.last_decision_at)} KST</KV>
          <KV k="Last fill">{h.last_fill ? `${h.last_fill.side} @ ${h.last_fill.price}` : 'none'}</KV>
          <KV k="Backend status"><Pill t={s.conn === 'LIVE' ? 'pos' : tone(s.conn)}>{s.conn === 'LIVE' ? 'OK' : s.conn}</Pill></KV>
          <KV k="Last sync (browser)">{s.lastSyncAt ? kstTime(new Date(s.lastSyncAt).toISOString(), true) : '—'} KST</KV>
        </dl>
        <Source>{h.source_root} ({h.source_basis})</Source>
      </Panel>

      <Panel title="Engine process (week05.live_cpi)" right={<Pill t={h.collector.alive ? 'pos' : h.collector.alive === false ? 'neg' : 'mute'}>{h.collector.alive ? 'RUNNING' : h.collector.alive === false ? 'NOT_RUNNING' : 'UNKNOWN'}</Pill>}>
        <dl className="p-2.5">
          <KV k="Collector pid / supervisor">{h.collector.pid ?? '—'} / {h.collector.supervisor_pid ?? '—'} · attempt {h.collector.attempt ?? '—'}</KV>
          <KV k="Runs until">{kstTime(h.collector.until)} KST</KV>
          <KV k="Engine status file age" t={es.age_s > 90 ? 'warn' : undefined}>{es.age_s ?? '—'}s</KV>
          <KV k="Mode">{es.mode ?? '—'}</KV>
          <KV k="TECH_GO"><Pill>{es.TECH_GO ?? '—'}</Pill></KV>
          <KV k="DATA_GO"><Pill t="warn">{es.DATA_GO ?? '—'}</Pill></KV>
          <KV k="ORDER_GO"><Pill t="warn">{es.ORDER_GO ?? '—'}</Pill></KV>
          <KV k="STRATEGY_EVIDENCE"><Pill t="warn">{es.STRATEGY_EVIDENCE ?? '—'}</Pill></KV>
          <KV k="ONS status">{es.ons_status ?? '—'}</KV>
          <KV k="NH orders enabled" t={h.collector.nh_orders_enabled ? 'neg' : 'pos'}>{String(h.collector.nh_orders_enabled)}</KV>
          <KV k="NH DEMO / REAL orders sent">{es.nh_demo_orders ?? '—'} / {es.nh_live_orders ?? '—'}</KV>
          <KV k="Source build verified">{String(h.collector.source_build_verified)}</KV>
        </dl>
        <div className="flex flex-wrap gap-1 border-t border-line p-2.5">{(es.blockers ?? []).map((b: string) => <Pill key={b} t="warn">{b}</Pill>)}</div>
      </Panel>

      <Panel title="LLM & Risk" right={<Pill t={h.llm.status === 'CONNECTED' ? 'ai' : tone(h.llm.status)}>{h.llm.status}</Pill>}>
        <dl className="p-2.5">
          <KV k="Provider / model (requested)">{h.llm.provider ?? '—'} / {h.llm.model_name ?? '—'}</KV>
          <KV k="Model identity basis" t="mute">{h.llm.model_identity_basis ?? '—'}</KV>
          <KV k="Calls / valid">{h.llm.calls ?? 0} / {h.llm.valid_calls ?? 0}</KV>
          <KV k="Last call">{kstTime(h.llm.last_call_at)} KST · {h.llm.last_status ?? '—'}</KV>
          <KV k="Risk engine"><Pill>{h.risk.status}</Pill></KV>
          <KV k="Position / pending">{h.risk.engine_state?.position ?? '—'} / {h.risk.engine_state?.pending ? 'yes' : 'none'}</KV>
          <KV k="Reconciled / ownership">{String(h.risk.engine_state?.reconciled)} / {String(h.risk.engine_state?.ownership_ok)}</KV>
          <KV k="Entries today / day P&L">{h.risk.engine_state?.entries_today ?? '—'} / {h.risk.engine_state?.day_pnl ?? '—'}</KV>
        </dl>
        <Source>{h.llm.basis ?? h.llm.reason}</Source>
      </Panel>

      <Panel title="Latency — measured values only" className="lg:col-span-2">
        <table className="grid-table">
          <thead><tr><th>Stage</th><th className="r">p50</th><th className="r">p95</th><th className="r">n</th><th>Definition</th></tr></thead>
          <tbody>
            <Lat k="NH source → collector (6BZ26)" l={h.latency['6BZ26']} />
            <Lat k="NH source → collector (M6BZ26)" l={h.latency['M6BZ26']} />
            <Lat k="Collector → terminal backend" l={h.latency.backend_processing} />
            <Lat k="LLM decision" l={llm} />
            <Lat k="Quant signal" l={null} />
            <Lat k="Order submission / acknowledgement" l={null} />
            <tr>
              <td>Backend publish → browser</td>
              <td className="num r">{ms(s.uiLatencyMs)}</td><td className="num r">—</td><td className="num r">last</td>
              <td className="text-mute">browser clock minus server publish time of the last stream event</td>
            </tr>
          </tbody>
        </table>
        <Source>stages without a recorded timestamp pair are shown as &quot;not measured&quot;, never as 0 ms</Source>
      </Panel>

      <Panel title="Terminal stream">
        <dl className="p-2.5">
          <KV k="Stream state">{s.conn}</KV>
          <KV k="Last seq (browser / server)">{s.lastSeq} / {h.terminal.bus.seq}</KV>
          <KV k="Reconnects (this tab)">{s.reconnects}</KV>
          <KV k="Duplicate events dropped">{s.duplicatesDropped}</KV>
          <KV k="Server dedup (uid)">{h.terminal.bus.deduplicated}</KV>
          <KV k="Last poll">{kstTime(h.terminal.last_poll_at, true)} · {ms(h.terminal.last_poll_ms)}</KV>
          <KV k="Tick file offset">{h.terminal.tick_file_offset?.toLocaleString()} B</KV>
          <KV k="Bad lines / read errors">{h.terminal.bad_lines} / {h.terminal.read_errors.length}</KV>
        </dl>
      </Panel>

      <Panel title="NH stream counters (engine)">
        <table className="grid-table">
          <tbody>
            {Object.entries<any>(es.stream_counts ?? {}).map(([k, v]) => (
              <tr key={k}><td className="num">{k}</td><td className="num r">{Number(v).toLocaleString()}</td></tr>
            ))}
            {Object.entries<any>(h.terminal.counts ?? {}).map(([k, v]) => (
              <tr key={`t-${k}`}><td className="num text-mute">terminal · {k}</td><td className="num r">{Number(v).toLocaleString()}</td></tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel title="NH stream connection log">
        <table className="grid-table">
          <thead><tr><th>Time KST</th><th>State</th></tr></thead>
          <tbody>
            {[...h.connections].reverse().map((c: any, i: number) => (
              <tr key={i}><td className="num">{kstTime(c.at, true)}</td><td><Pill t={c.connected ? 'pos' : 'neg'}>{c.connected ? 'CONNECTED' : 'DISCONNECTED'}</Pill></td></tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel title="Minute quality (engine)">
        <table className="grid-table">
          <thead><tr><th>Minute KST</th><th>Symbol</th><th>Status</th></tr></thead>
          <tbody>
            {[...h.minute_quality_recent].reverse().map((m: any, i: number) => (
              <tr key={i}><td className="num">{kstTime(m.start)}</td><td className="num">{m.symbol}</td><td className="num text-warn">{m.status}</td></tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </div>
  );
}
