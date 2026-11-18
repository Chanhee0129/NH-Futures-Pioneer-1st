'use client';
import clsx from 'clsx';
import { ArrowRight } from 'lucide-react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense } from 'react';
import { ActionPill } from '@/components/Blotter';
import { DataState, KV, Panel, Pill, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { koCode, koText, koThesis } from '@/lib/ko';
import { kstDateTime, kstTime, shortId } from '@/lib/format';
import { useTerminal } from '@/lib/store';

function List({ items }: { items: string[] }) {
  return (
    <ul className="space-y-1 p-2.5">
      {items.map((x, i) => (
        <li key={i} className="flex gap-2 text-[12px] leading-snug">
          <span className="num shrink-0 text-mute">{String(i + 1).padStart(2, '0')}</span>
          <span>{x}</span>
        </li>
      ))}
    </ul>
  );
}

function Board() {
  const params = useSearchParams();
  const router = useRouter();
  const inspect = useTerminal((s) => s.set);
  const q = useApi<any[]>('theses', '/theses');
  const theses = q.data?.data ?? [];
  const selected = theses.find((t) => t.thesis_id === params.get('id')) ?? theses[0];
  const ev = useApi<any>('evidence', selected ? `/evidence?thesis_id=${selected.thesis_id}` : null);
  if (!selected) return <div className="p-2"><DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!q.isLoading} /></div>;
  const v = koThesis(selected.thesis_id, selected.current);
  const docs: any[] = ev.data?.data?.documents ?? [];
  const byId = Object.fromEntries(docs.map((d) => [d.document_id, d]));

  return (
    <div className="flex h-full min-h-0 flex-col gap-1 p-1 lg:flex-row" data-testid="thesis-board">
      <Panel title="Thesis 목록" className="shrink-0 lg:w-[260px]" right={<span className="num text-[10.5px] text-mute">{theses.length}</span>}>
        <ul>
          {theses.map((t) => (
            <li key={t.thesis_id}>
              <button
                onClick={() => router.replace(`/thesis?id=${t.thesis_id}`)}
                className={clsx('block w-full border-b border-line px-2.5 py-2 text-left hover:bg-line/30', t.thesis_id === selected.thesis_id && 'bg-line/40')}
                aria-current={t.thesis_id === selected.thesis_id}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="num text-[10.5px] text-ai">{t.thesis_id}</span>
                  <Pill>{t.current.status}</Pill>
                </div>
                <div className="mt-1 text-[12px] leading-snug">{koThesis(t.thesis_id, t.current).title}</div>
                <div className="num mt-1 text-[10.5px] text-mute">v{t.current.version} · {t.current.instrument} · {t.current.strategy_type}</div>
              </button>
            </li>
          ))}
        </ul>
      </Panel>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-1 overflow-y-auto">
        <Panel title="Thesis 개요" right={<Pill>{v.status}</Pill>} className="shrink-0">
          <div className="grid gap-x-6 gap-y-2 p-2.5 xl:grid-cols-[1fr_300px]">
            <div>
              <div className="num text-[10.5px] text-mute">{selected.thesis_id} · 버전 {v.version}</div>
              <h1 className="mt-0.5 text-[16px] font-semibold leading-snug">{v.title}</h1>
              <p className="mt-2 text-[12.5px] leading-relaxed">{v.economic_hypothesis}</p>
              <p className="mt-2 text-[11.5px] text-warn">{v.status_reason}</p>
            </div>
            <dl>
              <KV k="상품">{v.instrument}</KV>
              <KV k="전략 유형">{v.strategy_type}</KV>
              <KV k="확신도" t="mute">{v.confidence ?? '지정 안 됨'}</KV>
              <KV k="작성 주체">연구 문서 가져오기</KV>
              <KV k="모델 생성 여부" t="mute">{v.generated_by_model ?? '아니오'}</KV>
              <KV k="유효 시작">{kstDateTime(v.valid_from)}</KV>
              <KV k="유효 종료">{v.valid_until ? kstDateTime(v.valid_until) : '열림'}</KV>
              <KV k="원문">{v.source_document} @ {v.source_commit}</KV>
            </dl>
          </div>
          <div className="border-t border-line px-2.5 py-2 text-[11px] text-mute">
            Thesis는 판단의 근거일 뿐 주문을 만들지 않습니다. 주문은 LLM 결정 엔진이 내리고 위험 엔진을 통과해야만 나갑니다.
          </div>
        </Panel>

        <Panel title="경제적 인과관계" className="shrink-0">
          <ol className="flex flex-wrap items-center gap-1.5 p-2.5">
            {v.causal_mechanism.map((step: string, i: number) => (
              <li key={i} className="flex items-center gap-1.5">
                <span className="rounded-sm border border-line bg-bg2 px-2 py-1 text-[11.5px]">{step}</span>
                {i < v.causal_mechanism.length - 1 && <ArrowRight size={12} className="text-mute" aria-hidden />}
              </li>
            ))}
          </ol>
        </Panel>

        <div className="grid shrink-0 gap-1 md:grid-cols-3">
          <Panel title={<span className="text-pos">강세 시나리오</span>}><p className="p-2.5 text-[12px] leading-relaxed">{v.bullish_scenario}</p></Panel>
          <Panel title={<span className="text-neg">약세 시나리오</span>}><p className="p-2.5 text-[12px] leading-relaxed">{v.bearish_scenario}</p></Panel>
          <Panel title="중립 시나리오"><p className="p-2.5 text-[12px] leading-relaxed">{v.neutral_scenario}</p></Panel>
        </div>

        <div className="grid shrink-0 gap-1 md:grid-cols-3">
          <Panel title={<span className="text-event">촉매</span>}>
            <div className="flex flex-wrap gap-1 p-2.5">{v.catalyst.map((c: string) => <Pill key={c} t="event">{c}</Pill>)}</div>
          </Panel>
          <Panel title="진입 조건"><List items={v.trigger_conditions} /></Panel>
          <Panel title={<span className="text-neg">무효화 조건</span>}><List items={v.invalidation_conditions} /></Panel>
        </div>

        <div className="grid shrink-0 gap-1 md:grid-cols-2">
          <Panel title="근거 자료" right={<Link href={`/evidence?thesis=${selected.thesis_id}`} className="text-[11px] text-ai hover:underline">그래프 보기</Link>}>
            <EvidenceList refs={v.evidence_refs} byId={byId} loading={ev.isLoading} />
          </Panel>
          <Panel title={<span className="text-warn">반대 논거 · 상충 근거</span>}>
            <EvidenceList refs={v.counter_evidence_refs} byId={byId} loading={ev.isLoading} />
          </Panel>
        </div>

        <div className="grid shrink-0 gap-1 xl:grid-cols-[300px_1fr]">
          <Panel title="버전 이력">
            <table className="grid-table">
              <thead><tr><th>버전</th><th>상태</th><th>유효 시작 KST</th><th>커밋</th></tr></thead>
              <tbody>
                {[...selected.versions].reverse().map((ver: any) => (
                  <tr key={ver.version}>
                    <td className="num">v{ver.version}</td><td><Pill>{ver.status}</Pill></td>
                    <td className="num">{kstDateTime(ver.valid_from)}</td><td className="num text-mute">{ver.source_commit}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Source>week05/terminal/data/theses.json — 정정은 기존 내용을 고치지 않고 새 버전으로 추가</Source>
          </Panel>
          <Panel title="관련 결정 → 거래" right={<Pill t="warn">{selected.link_basis?.split(' ')[0]}</Pill>}>
            {selected.related_decisions.length === 0 ? (
              <DataState empty emptyLabel="NO_DECISION" emptyHint="이 Thesis의 촉매 이벤트에 연결된 엔진 결정이 없습니다." />
            ) : (
              <table className="grid-table" data-testid="thesis-decisions">
                <thead><tr><th>시각 KST</th><th>결정</th><th>행동</th><th>위험</th><th>주문</th><th>체결</th><th>최종</th></tr></thead>
                <tbody>
                  {[...selected.related_decisions].reverse().map((d: any) => (
                    <tr key={d.decision_id} className="cursor-pointer" onClick={() => inspect({ inspectId: d.decision_id })}>
                      <td className="num">{kstTime(d.timestamp)}</td>
                      <td className="num text-ai">{shortId(d.decision_id)}</td>
                      <td><ActionPill action={d.action} status={d.llm_status} /></td>
                      <td><Pill>{d.risk_result}</Pill></td>
                      <td><Pill>{d.order_state}</Pill></td>
                      <td><Pill>{d.fill_ids.length ? 'FILLED' : 'NO_FILL'}</Pill></td>
                      <td className="num" title={d.final_status}>{koCode(d.final_status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="border-t border-line p-2.5">
              <div className="text-[11px] uppercase tracking-[0.08em] text-mute">성과 귀속</div>
              <dl className="mt-1">
                <KV k="상태"><Pill>{selected.performance_attribution.status}</Pill></KV>
                <KV k="실현 손익" t="mute">{selected.performance_attribution.realized_pnl ?? '없음'}</KV>
                <KV k="사유" mono={false} t="mute">{selected.performance_attribution.reason ? '이 Thesis에 귀속된 체결 없음' : '—'}</KV>
              </dl>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}

function EvidenceList({ refs, byId, loading }: { refs: string[]; byId: Record<string, any>; loading: boolean }) {
  if (!refs.length) return <DataState empty emptyHint="기록된 참조가 없습니다." />;
  return (
    <ul>
      {refs.map((r) => {
        const d = byId[r];
        return (
          <li key={r} className="border-b border-line px-2.5 py-1.5 last:border-b-0">
            <div className="flex items-center justify-between gap-2">
              <span className="num text-[10.5px] text-ai">{r}</span>
              {d && <Pill>{d.kind}</Pill>}
            </div>
            <div className="mt-0.5 text-[12px]">{d ? String(koText(d.title)) : loading ? '…' : '라이브러리에 없는 문서'}</div>
            {d?.url && <a href={d.url} target="_blank" rel="noreferrer noopener" className="block truncate text-[11px] text-ai hover:underline">{d.url}</a>}
            {d?.path && <div className="num truncate text-[10.5px] text-mute">{d.path}</div>}
            {d?.content_hash && <div className="num truncate text-[10.5px] text-mute">sha256 {d.content_hash.slice(0, 24)}…</div>}
          </li>
        );
      })}
    </ul>
  );
}

export default function ThesisPage() {
  return (
    <Suspense fallback={null}>
      <Board />
    </Suspense>
  );
}
