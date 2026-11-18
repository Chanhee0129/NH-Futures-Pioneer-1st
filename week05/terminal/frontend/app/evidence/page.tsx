'use client';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useMemo, useState } from 'react';
import { DataState, KV, Panel, Pill, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { kstDateTime, shortId } from '@/lib/format';
import { useTerminal } from '@/lib/store';

const COLUMNS = ['Economic Indicator', 'Event', 'Document', 'Thesis', 'Strategy', 'LLM Decision', 'Order', 'Fill'];
const NODE_COLOR: Record<string, string> = {
  'Economic Indicator': 'var(--color-event)', Event: 'var(--color-event)', Document: 'var(--color-mute)', Thesis: 'var(--color-ink)',
  Strategy: 'var(--color-pos)', 'LLM Decision': 'var(--color-ai)', Order: 'var(--color-mute)', Fill: 'var(--color-pos)',
};
const EDGE_COLOR: Record<string, string> = {
  SUPPORTS: 'var(--color-pos)', CONTRADICTS: 'var(--color-neg)', TRIGGERED: 'var(--color-event)',
  REFERENCED_BY: 'var(--color-mute)', PRODUCED: 'var(--color-ai)', EXECUTED_AS: 'var(--color-pos)',
};

function Graph({ graph, selected, onSelect }: { graph: any; selected: string | null; onSelect: (id: string) => void }) {
  const layout = useMemo(() => {
    const cols = COLUMNS.map((type) => graph.nodes.filter((n: any) => n.type === type)).filter((c) => c.length);
    const rows = Math.max(1, ...cols.map((c) => c.length));
    const W = Math.max(720, cols.length * 150);
    const H = Math.max(300, rows * 46 + 60);
    const pos: Record<string, { x: number; y: number }> = {};
    cols.forEach((col, ci) => {
      const x = 90 + (ci * (W - 180)) / Math.max(1, cols.length - 1);
      col.forEach((n: any, ri: number) => {
        pos[n.id] = { x, y: 50 + ((ri + 0.5) * (H - 60)) / col.length };
      });
    });
    return { cols, W, H, pos };
  }, [graph]);
  const near = new Set<string>();
  if (selected) for (const e of graph.edges) if (e.source === selected || e.target === selected) { near.add(e.source); near.add(e.target); }

  return (
    <svg viewBox={`0 0 ${layout.W} ${layout.H}`} style={{ width: layout.W, height: layout.H }} className="max-w-none" role="img" aria-label="Evidence graph" data-testid="evidence-graph">
      <defs>
        {Object.entries(EDGE_COLOR).map(([k, c]) => (
          <marker key={k} id={`arrow-${k}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill={c} /></marker>
        ))}
      </defs>
      {layout.cols.map((col) => (
        <text key={col[0].type} x={layout.pos[col[0].id].x} y={18} textAnchor="middle" fill="var(--color-mute)" fontSize={10} letterSpacing="0.08em">{col[0].type.toUpperCase()}</text>
      ))}
      {graph.edges.map((e: any, i: number) => {
        const a = layout.pos[e.source], b = layout.pos[e.target];
        if (!a || !b) return null;
        const active = !selected || e.source === selected || e.target === selected;
        const mx = (a.x + b.x) / 2;
        return (
          <path key={i} d={`M${a.x + 7},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x - 9},${b.y}`} fill="none" stroke={EDGE_COLOR[e.relation]} strokeWidth={1.1}
            strokeDasharray={e.basis === 'RECORDED' ? undefined : '4 3'} opacity={active ? 0.9 : 0.12} markerEnd={`url(#arrow-${e.relation})`}>
            <title>{e.relation} ({e.basis})</title>
          </path>
        );
      })}
      {graph.nodes.map((n: any) => {
        const p = layout.pos[n.id];
        const dim = selected && n.id !== selected && !near.has(n.id);
        return (
          <g key={n.id} transform={`translate(${p.x},${p.y})`} opacity={dim ? 0.25 : 1} className="cursor-pointer" onClick={() => onSelect(n.id)} role="button" aria-label={`${n.type}: ${n.label}`}>
            <circle r={6} fill={n.id === selected ? NODE_COLOR[n.type] : 'var(--color-panel)'} stroke={NODE_COLOR[n.type]} strokeWidth={1.6} />
            <text y={-11} textAnchor="middle" fill="var(--color-ink)" fontSize={10.5}>{n.label.length > 30 ? `${n.label.slice(0, 29)}…` : n.label}</text>
            <text y={18} textAnchor="middle" fill="var(--color-mute)" fontSize={9} fontFamily="var(--font-mono)">{shortId(n.id.replace(/^DOC-|^DEC-/, ''), 22)}</text>
          </g>
        );
      })}
    </svg>
  );
}

function Evidence() {
  const params = useSearchParams();
  const router = useRouter();
  const inspect = useTerminal((s) => s.set);
  const [kind, setKind] = useState('');
  const [text, setText] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const decision = params.get('decision');
  const thesis = params.get('thesis') ?? (decision ? null : 'TH-UKCPI-2026-10');

  const lib = useApi<any>('evidence', '/evidence?limit=1000');
  const focus = useApi<any>('evidence', decision ? `/evidence?decision_id=${decision}` : `/evidence?thesis_id=${thesis}`);
  const theses = useApi<any[]>('theses', '/theses');
  const decisions = useApi<any[]>('decisions', '/decisions');
  const docs: any[] = lib.data?.data?.documents ?? [];
  const kinds = [...new Set(docs.map((d) => d.kind))].sort();
  const shown = docs.filter((d) => (!kind || d.kind === kind) && (!text || `${d.title} ${d.url ?? ''} ${d.document_id}`.toLowerCase().includes(text.toLowerCase())));
  const graph = focus.data?.data?.graph;
  const node = graph?.nodes.find((n: any) => n.id === selected);
  const doc = docs.find((d) => d.document_id === selected || `DEC-${selected}` === d.document_id);
  const adapter = lib.data?.data?.adapter;

  return (
    <div className="flex h-full min-h-0 flex-col gap-1 overflow-y-auto p-1 xl:flex-row xl:overflow-hidden" data-testid="evidence">
      <Panel title="Library" className="shrink-0 xl:w-[380px]" right={<span className="num text-[10.5px] text-mute">{shown.length} / {docs.length}</span>}>
        <div className="flex gap-1 border-b border-line p-1.5">
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Search title, URL, id" aria-label="Search documents"
            className="h-6 min-w-0 flex-1 rounded-sm border border-line bg-bg2 px-1.5 text-[11.5px] text-ink placeholder:text-mute" />
          <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Document kind" className="num h-6 rounded-sm border border-line bg-bg2 px-1 text-[11px] text-ink">
            <option value="">all kinds</option>
            {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </div>
        {!shown.length ? (
          <DataState loading={lib.isLoading} error={lib.isError ? lib.error : null} empty={!lib.isLoading} />
        ) : (
          <ul data-testid="library-list">
            {shown.slice(0, 250).map((d) => (
              <li key={d.document_id}>
                <button onClick={() => setSelected(d.document_id)} className={`block w-full border-b border-line px-2.5 py-1.5 text-left hover:bg-line/30 ${selected === d.document_id ? 'bg-line/40' : ''}`}>
                  <div className="flex items-center justify-between gap-2"><span className="num truncate text-[10.5px] text-ai">{d.document_id}</span><Pill>{d.kind}</Pill></div>
                  <div className="mt-0.5 truncate text-[12px]" title={d.title}>{d.title}</div>
                  <div className="num mt-0.5 truncate text-[10.5px] text-mute">{d.source}{d.system_received_at ? ` · received ${kstDateTime(d.system_received_at)}` : ''}</div>
                </button>
              </li>
            ))}
          </ul>
        )}
        <Source>internal document library: {adapter?.internal_library ?? '—'} — {adapter?.reason}</Source>
      </Panel>

      <Panel
        title="Evidence Graph — subgraph of one thesis or decision"
        className="min-h-[380px] min-w-0 flex-1"
        bodyClass="!overflow-auto"
        right={
          <>
            <select aria-label="Focus thesis" value={decision ? '' : thesis ?? ''} onChange={(e) => e.target.value && router.replace(`/evidence?thesis=${e.target.value}`)}
              className="num h-5 max-w-[200px] rounded-sm border border-line bg-bg2 px-1 text-[11px] text-ink">
              <option value="">thesis…</option>
              {(theses.data?.data ?? []).map((t) => <option key={t.thesis_id} value={t.thesis_id}>{t.thesis_id}</option>)}
            </select>
            <select aria-label="Focus decision" value={decision ?? ''} onChange={(e) => e.target.value && router.replace(`/evidence?decision=${e.target.value}`)}
              className="num h-5 max-w-[170px] rounded-sm border border-line bg-bg2 px-1 text-[11px] text-ink">
              <option value="">decision…</option>
              {(decisions.data?.data ?? []).map((d) => <option key={d.decision_id} value={d.decision_id}>{shortId(d.decision_id)} {d.action ?? d.llm_status}</option>)}
            </select>
          </>
        }
      >
        {graph?.nodes?.length ? (
          <Graph graph={graph} selected={selected} onSelect={setSelected} />
        ) : (
          <DataState loading={focus.isLoading} error={focus.isError ? focus.error : null} empty={!focus.isLoading} emptyHint="No linked evidence for this focus." />
        )}
        <div className="flex flex-wrap gap-x-3 gap-y-0.5 border-t border-line px-2.5 py-1 text-[10px] text-mute">
          {Object.entries(EDGE_COLOR).map(([k, c]) => <span key={k}><span style={{ color: c }}>→</span> {k}</span>)}
          <span>- - - inferred link (not recorded by the engine)</span>
          <span className="ml-auto num">{graph?.nodes?.length ?? 0} nodes · {graph?.edges?.length ?? 0} edges</span>
        </div>
      </Panel>

      <Panel title="Selection" className="shrink-0 xl:w-[320px]">
        {!selected ? (
          <DataState empty emptyLabel="NOTHING_SELECTED" emptyHint="Select a node in the graph or a document in the library." />
        ) : (
          <div className="p-2.5">
            {node && <Pill>{node.type}</Pill>}
            <div className="mt-1.5 text-[13px] font-semibold leading-snug">{doc?.title ?? node?.label ?? selected}</div>
            <dl className="mt-2">
              <KV k="ID">{shortId(selected, 26)}</KV>
              {doc && (
                <>
                  <KV k="Kind">{doc.kind}</KV>
                  <KV k="Source" mono={false}>{doc.source}</KV>
                  <KV k="Published">{doc.source_published_at ? kstDateTime(doc.source_published_at) : 'not recorded'}</KV>
                  <KV k="Received by system">{doc.system_received_at ? kstDateTime(doc.system_received_at) : 'not recorded'}</KV>
                  <KV k="Valid from">{doc.valid_from ? kstDateTime(doc.valid_from) : 'not recorded'}</KV>
                  <KV k="Content hash">{doc.content_hash ? `${doc.content_hash.slice(0, 18)}…` : 'not recorded'}</KV>
                </>
              )}
              {node?.status && <KV k="Status">{node.status}</KV>}
              {node?.state && <KV k="State">{node.state}</KV>}
            </dl>
            {doc?.url && <a href={doc.url} target="_blank" rel="noreferrer noopener" className="mt-2 block break-all text-[11.5px] text-ai hover:underline">{doc.url}</a>}
            {doc?.path && <div className="num mt-2 break-all text-[11px] text-mute">{doc.path}</div>}
            {doc && (
              <div className="mt-2 space-y-1 text-[11px] text-mute">
                <div>events: <span className="num">{doc.related_event_ids.join(', ') || '—'}</span></div>
                <div>theses: <span className="num">{doc.related_thesis_ids.join(', ') || '—'}</span></div>
                <div>decisions: <span className="num">{doc.related_decision_ids.map((x: string) => shortId(x)).join(', ') || '—'}</span></div>
              </div>
            )}
            {node?.type === 'LLM Decision' && (
              <button onClick={() => inspect({ inspectId: selected })} className="mt-3 rounded-sm border border-ai/60 bg-ai/10 px-2.5 py-1.5 text-[11.5px] font-medium text-ai hover:bg-ai/20">Inspect Decision</button>
            )}
            {node?.type === 'Thesis' && (
              <button onClick={() => router.push(`/thesis?id=${selected}`)} className="mt-3 rounded-sm border border-line px-2.5 py-1.5 text-[11.5px] text-ink hover:bg-line/40">Open thesis</button>
            )}
          </div>
        )}
      </Panel>
    </div>
  );
}

export default function EvidencePage() {
  return (
    <Suspense fallback={null}>
      <Evidence />
    </Suspense>
  );
}
