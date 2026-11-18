'use client';
import clsx from 'clsx';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useMemo, useState } from 'react';
import { ActionPill } from '@/components/Blotter';
import { TraceView } from '@/components/DecisionInspector';
import { MarketChart } from '@/components/MarketChart';
import { DataState, KV, Panel, Pill, Seg, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { kstDateTime, kstTime, shortId, tone } from '@/lib/format';
import { buildEventLines, buildMarkers } from '@/lib/markers';

const TYPE_TONE: Record<string, string> = {
  LLM_DECISION: 'bg-ai',
  EVENT_SCHEDULED: 'bg-event',
  FIRST_OBSERVED_OFFICIAL_ACTUAL: 'bg-event',
  CONSENSUS_LOCKED: 'bg-event',
  ORDER_SUBMITTED: 'bg-pos',
  STREAM_DISCONNECTED: 'bg-neg',
};

/** KST wall-clock string <-> ISO for the datetime-local input. */
const toLocalInput = (iso: string) => new Date(new Date(iso).getTime() + 9 * 3600_000).toISOString().slice(0, 19);
const fromLocalInput = (v: string) => new Date(`${v}+09:00`).toISOString();

function Timeline({ items, at, onPick }: { items: any[]; at: string | null; onPick: (iso: string) => void }) {
  const times = items.map((i) => new Date(i.t).getTime());
  const min = Math.min(...times);
  const max = Math.max(...times, Date.now());
  const span = Math.max(1, max - min);
  const pos = (t: number) => `${((t - min) / span) * 100}%`;
  const hours: number[] = [];
  for (let h = Math.ceil(min / 3600_000) * 3600_000; h <= max; h += 3600_000) hours.push(h);
  return (
    <div
      className="relative mx-3 h-14 cursor-crosshair select-none"
      data-testid="replay-timeline"
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        onPick(new Date(min + ((e.clientX - r.left) / r.width) * span).toISOString());
      }}
    >
      <div className="absolute inset-x-0 top-7 h-px bg-line" />
      {hours.map((h) => (
        <div key={h} className="absolute top-7 h-2 border-l border-line" style={{ left: pos(h) }}>
          <span className="num absolute left-1 top-2 text-[9.5px] text-mute">{kstTime(new Date(h).toISOString()).slice(0, 5)}</span>
        </div>
      ))}
      {items.map((i, k) => (
        <button
          key={k}
          title={`${kstTime(i.t)} KST · ${i.type} · ${i.label}`}
          aria-label={`${i.type} at ${kstTime(i.t)}`}
          onClick={(e) => {
            e.stopPropagation();
            onPick(i.t);
          }}
          className={clsx('absolute top-[22px] h-3 w-1.5 -translate-x-1/2 rounded-[1px] hover:scale-150', TYPE_TONE[i.type] ?? 'bg-mute', i.type === 'LLM_DECISION' && 'top-[19px] h-[18px] w-2')}
          style={{ left: pos(new Date(i.t).getTime()) }}
        />
      ))}
      {at && (
        <div className="pointer-events-none absolute bottom-0 top-0 border-l border-ink" style={{ left: pos(new Date(at).getTime()) }}>
          <span className="num absolute left-1 top-0 whitespace-nowrap bg-bg2 px-1 text-[10px]">t = {kstTime(at)} KST</span>
        </div>
      )}
    </div>
  );
}

function Replay() {
  const params = useSearchParams();
  const router = useRouter();
  const [symbol, setSymbol] = useState<'6BZ26' | 'M6BZ26'>('6BZ26');
  const [interval, setInterval_] = useState<'1m' | '5m' | '15m'>('1m');
  const decisionId = params.get('decision');
  const atParam = params.get('at');
  const eventId = params.get('event');

  const index = useApi<any>('replay', '/replay');
  const timeline: any[] = index.data?.data?.timeline ?? [];
  const decisions = timeline.filter((i) => i.type === 'LLM_DECISION');
  const histIds: string[] = index.data?.data?.historical_events ?? [];

  const fallbackAt = decisions.length ? decisions[decisions.length - 1].t : null;
  const query = eventId
    ? `/replay?event_id=${eventId}&instrument=${symbol}&interval=${interval}`
    : decisionId
      ? `/replay?decision_id=${decisionId}&instrument=${symbol}&interval=${interval}`
      : atParam || fallbackAt
        ? `/replay?at=${encodeURIComponent(atParam ?? fallbackAt)}&instrument=${symbol}&interval=${interval}`
        : null;
  const q = useApi<any>('replay-at', query);
  const d = q.data?.data;
  const at: string | null = eventId ? null : (d?.at ?? atParam ?? fallbackAt);
  const known = d?.known_at_t;
  const post = d?.post_hoc;
  const cur = known?.decision;

  const go = (iso: string) => router.replace(`/replay?at=${encodeURIComponent(iso)}`);
  const idx = cur ? decisions.findIndex((x) => x.id === cur.decision_id) : -1;
  const step = (n: number) => {
    const base = idx >= 0 ? idx : n > 0 ? -1 : decisions.length;
    const target = decisions[base + n];
    if (target) router.replace(`/replay?decision=${target.id}`);
  };

  const markers = useMemo(() => buildMarkers(known?.decisions_so_far, cur?.signals, known?.orders, []), [known, cur]);
  const vlines = useMemo(() => {
    const ev = eventId ? d?.event : known?.event;
    return ev ? buildEventLines([{ ...ev, actual_received_at: ev.actual_received_at }]) : [];
  }, [known, d, eventId]);
  const histCandles = eventId ? (post?.candles ?? []) : (known?.candles ?? []);

  return (
    <div className="flex h-full min-h-0 flex-col gap-1 overflow-y-auto p-1 xl:overflow-hidden" data-testid="replay">
      <Panel
        title="Replay Timeline"
        className="shrink-0"
        bodyClass="!overflow-visible"
        right={
          <>
            <button onClick={() => step(-1)} aria-label="Previous decision" className="rounded-sm border border-line p-0.5 text-mute hover:text-ink" data-testid="prev-decision"><ChevronLeft size={13} /></button>
            <button onClick={() => step(1)} aria-label="Next decision" className="rounded-sm border border-line p-0.5 text-mute hover:text-ink" data-testid="next-decision"><ChevronRight size={13} /></button>
            <input
              type="datetime-local"
              step={1}
              aria-label="Replay time (KST)"
              value={at ? toLocalInput(at) : ''}
              onChange={(e) => e.target.value && go(fromLocalInput(e.target.value))}
              className="num h-5 rounded-sm border border-line bg-bg2 px-1 text-[11px] text-ink [color-scheme:dark]"
            />
            <select
              aria-label="Past release (post-hoc data)"
              value={eventId ?? ''}
              onChange={(e) => router.replace(e.target.value ? `/replay?event=${e.target.value}` : '/replay')}
              className="num h-5 max-w-[190px] rounded-sm border border-line bg-bg2 px-1 text-[11px] text-ink"
            >
              <option value="">Live session 2026-11-18</option>
              {histIds.map((id) => <option key={id} value={id}>{id.replace('consumerpriceinflationuk', 'CPI ').replace('retailsalesgreatbritain', 'Retail ')}</option>)}
            </select>
          </>
        }
      >
        {timeline.length ? <Timeline items={timeline} at={at} onPick={go} /> : <DataState loading={index.isLoading} error={index.isError ? index.error : null} empty={!index.isLoading} />}
        <div className="flex flex-wrap gap-x-3 px-3 pb-1.5 text-[10px] text-mute">
          <span><span className="text-ai">▮</span> LLM decision</span><span><span className="text-event">▮</span> event / consensus</span>
          <span><span className="text-pos">▮</span> order</span><span><span className="text-neg">▮</span> stream disconnected</span><span>▮ other</span>
          <span className="ml-auto">Click anywhere on the line to rebuild the state known at that instant.</span>
        </div>
      </Panel>

      {q.isLoading || (q.isError && !d) || !d ? (
        <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!q.isLoading && !d} emptyHint="Pick a time, a decision or a past release." />
      ) : (
        <div className="grid min-h-0 flex-1 gap-1 xl:grid-cols-[minmax(250px,22%)_1fr_minmax(330px,28%)]">
          <div className="flex min-h-0 flex-col gap-1">
            <Panel title={eventId ? 'Selected event' : 'Known at t'} right={<Pill t={d.integrity.future_data_in_model_input ? 'neg' : 'pos'}>{d.integrity.future_data_in_model_input ? 'FUTURE_DATA_LEAK' : 'NO_FUTURE_DATA'}</Pill>} className="xl:flex-1" testId="known-at-t">
              {eventId ? (
                <div className="p-2.5">
                  <div className="text-[12.5px] font-semibold">{d.event.name}</div>
                  <dl className="mt-1.5">
                    <KV k="Release">{kstDateTime(d.event.scheduled_utc)} KST</KV>
                    <KV k="Actual (current ONS copy)">{d.event.actual ?? '—'} {d.event.unit}</KV>
                    <KV k="First release verified" t={d.event.first_release_verified ? 'pos' : 'warn'}>{String(d.event.first_release_verified)}</KV>
                    <KV k="Consensus" t="warn">{d.event.consensus_status}</KV>
                    <KV k="Decision"><Pill>{known.decision_status}</Pill></KV>
                  </dl>
                  <p className="mt-2 text-[11.5px] leading-relaxed text-mute">{known.reason}</p>
                </div>
              ) : (
                <div className="p-2.5">
                  <dl>
                    <KV k="t (KST)">{kstDateTime(at)}</KV>
                    <KV k="Decisions so far">{known.decisions_so_far.length}</KV>
                    <KV k="Latest decision">{cur ? shortId(cur.decision_id) : 'none yet'}</KV>
                    <KV k="Event state at t"><Pill t={known.event?.state === 'RELEASED' ? 'event' : tone(known.event?.state)}>{known.event?.state ?? '—'}</Pill></KV>
                    {known.event?.metrics.map((m: any) => (
                      <KV key={m.metric} k={m.metric}>cons {m.consensus ?? '—'} · act {m.actual ?? 'null'}</KV>
                    ))}
                    <KV k="Last closed candle">{kstTime(d.integrity.max_candle_end)}</KV>
                    <KV k="Orders known at t">{known.orders.length}</KV>
                  </dl>
                  <div className="mt-2 text-[11px] uppercase tracking-[0.08em] text-mute">Thesis versions valid at t</div>
                  <ul className="mt-1 space-y-0.5">
                    {known.theses.map((t: any) => (
                      <li key={t.thesis_id} className="flex items-center justify-between gap-2">
                        <span className="num truncate text-[11px]">{t.thesis_id}{t.version_valid_at_t ? ` v${t.version_valid_at_t}` : ''}</span>
                        <Pill>{t.status}</Pill>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <Source>candles: {d.integrity.candle_rule ?? 'post-hoc download'} · model input checked against t</Source>
            </Panel>
            <Panel title={<span className="text-warn">After t — post-hoc outcome</span>} className="xl:max-h-[42%]" testId="post-hoc">
              <div className="p-2.5">
                <p className="text-[11.5px] leading-relaxed text-mute">{post.note}</p>
                {!eventId && (
                  <dl className="mt-1.5">
                    <KV k="Selected decision final">{post.selected_decision_outcome?.final_status ?? '—'}</KV>
                    <KV k="Fills">{post.selected_decision_outcome?.fills?.length ?? 0}</KV>
                    <KV k="Later decisions">{post.later_decisions.length}</KV>
                    <KV k="Event state now"><Pill t={post.event_final?.state === 'RELEASED' ? 'event' : tone(post.event_final?.state)}>{post.event_final?.state ?? '—'}</Pill></KV>
                    <KV k="Actual now">{post.event_final?.metrics?.[0]?.actual ?? 'null'}</KV>
                  </dl>
                )}
              </div>
            </Panel>
          </div>

          <Panel
            title={eventId ? 'Historical Market Chart — post-hoc data' : 'Historical Market Chart — as known at t'}
            bodyClass="!overflow-hidden"
            className="min-h-[340px]"
            right={<Seg label="Symbol" options={['6BZ26', 'M6BZ26']} value={symbol} onChange={setSymbol} />}
          >
            <MarketChart
              instrument={symbol}
              interval={interval}
              candles={histCandles}
              quoteLine={eventId ? [] : known?.quote_line}
              markers={eventId ? [] : markers}
              vlines={vlines}
              status={eventId ? post.candle_status : histCandles.length ? 'HISTORICAL_SNAPSHOT' : 'NO_DATA'}
              sourceNote={eventId ? 'market_sample.json: NH DEMO bars downloaded 2026-11-17 (not real-time)' : 'only minutes closed at or before t'}
              onInterval={setInterval_}
            />
          </Panel>

          <Panel title={<span className="text-ai">Decision Inspector</span>} right={cur ? <ActionPill action={cur.llm.action} status={cur.llm.status} /> : undefined} className="min-h-[340px]">
            <div className="p-2.5">
              {cur ? <TraceView trace={cur} /> : <DataState empty emptyLabel="NO_DECISION" emptyHint={eventId ? known.reason : 'No decision had been made at or before t.'} />}
            </div>
          </Panel>
        </div>
      )}

      {!eventId && known && (
        <Panel title="Audit Trail — everything recorded at or before t" className="max-h-[26%] shrink-0" testId="audit-trail">
          <table className="grid-table">
            <thead><tr><th>Time KST</th><th>Type</th><th>Detail</th><th>ID</th></tr></thead>
            <tbody>
              {[...known.timeline].reverse().map((r: any, i: number) => (
                <tr key={i} className={r.id && r.type === 'LLM_DECISION' ? 'cursor-pointer' : ''} onClick={() => r.type === 'LLM_DECISION' && router.replace(`/replay?decision=${r.id}`)}>
                  <td className="num">{kstTime(r.t, true)}</td>
                  <td><Pill t={r.type === 'LLM_DECISION' ? 'ai' : r.type.includes('EVENT') || r.type.includes('ACTUAL') || r.type.includes('CONSENSUS') ? 'event' : tone(r.type)}>{r.type}</Pill></td>
                  <td className="text-mute">{r.label}{r.type === 'EVENT_SCHEDULED' && new Date(r.t) > new Date(at!) ? ' (schedule known in advance)' : ''}</td>
                  <td className="num text-mute">{shortId(r.id, 16)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}
    </div>
  );
}

export default function ReplayPage() {
  return (
    <Suspense fallback={null}>
      <Replay />
    </Suspense>
  );
}
