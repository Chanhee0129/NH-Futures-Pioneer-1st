'use client';
import clsx from 'clsx';
import { X } from 'lucide-react';
import Link from 'next/link';
import { useEffect, type ReactNode } from 'react';
import { useApi } from '@/lib/api';
import { kstDateTime, kstTime, ms, px, tone, type Tone } from '@/lib/format';
import { useTerminal } from '@/lib/store';
import { koCode, koText } from '@/lib/ko';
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
      {id !== undefined && <div className="num break-all text-[10.5px] text-mute">{id ?? 'ID 기록 없음'}</div>}
      <div className="mt-1 pb-3">{children}</div>
    </li>
  );
}

function Chips({ items, t = 'mute' }: { items?: string[] | null; t?: Tone }) {
  if (!items?.length) return <span className="text-[11.5px] text-mute">기록 없음</span>;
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
      <Step n={1} title="이벤트" id={trace.event_id} t="event">
        {ev ? (
          <dl>
            <KV k="발표 시각">{kstDateTime(ev.release_time)} KST</KV>
            <KV k="실제치 (모델에 전달된 값)" t={ev.actual == null ? 'warn' : undefined}>{ev.actual ?? '없음 — 아직 발표 전'}</KV>
            <KV k="예상치 / 이전치">{ev.consensus ?? '—'} / {ev.previous ?? '—'}</KV>
            <KV k="근원 실제 / 예상 / 이전">{ev.core_actual ?? '없음'} / {ev.core_consensus ?? '—'} / {ev.core_previous ?? '—'}</KV>
            <KV k="서프라이즈 (%p)">{ev.surprise_pp ?? '없음'}</KV>
            <KV k="영란은행 기준금리 %">{ev.bank_rate_percent ?? '없음'}</KV>
          </dl>
        ) : (
          <span className="text-[11.5px] text-mute">모델 입력에 이벤트 정보가 없습니다.</span>
        )}
      </Step>
      <Step n={2} title="시장 스냅숏" id={trace.market_snapshot_id} at={mkt?.as_of}>
        {mkt?.instruments && Object.keys(mkt.instruments).length ? (
          <table className="grid-table">
            <thead><tr><th>종목</th><th className="r">매수호가</th><th className="r">매도호가</th><th className="r">스프레드(틱)</th><th>최신 여부</th><th>반응 지표</th></tr></thead>
            <tbody>
              {Object.entries<any>(mkt.instruments).map(([sym, m]) => (
                <tr key={sym}>
                  <td className="num">{sym}</td>
                  <td className="num r">{px(m.quote?.bid, sym)}</td>
                  <td className="num r">{px(m.quote?.ask, sym)}</td>
                  <td className="num r">{m.spread_ticks ?? '—'}</td>
                  <td><Pill t={m.quote_fresh ? 'pos' : 'warn'}>{m.quote_fresh ? 'FRESH' : m.quote ? 'STALE' : 'NO_QUOTE'}</Pill></td>
                  <td className="num text-mute">{m.features ? `z=${Number(m.features.z).toFixed(2)}` : '없음'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <span className="text-[11.5px] text-mute">모델 입력에 시장 정보가 없습니다.</span>
        )}
        {mkt?.limitations && Object.keys(mkt.limitations).length > 0 && (
          <div className="num mt-1 text-[11px] text-warn">제한 사항: {JSON.stringify(mkt.limitations)}</div>
        )}
      </Step>
      <Step n={3} title="Quant 신호" id={trace.signal_ids?.length ? trace.signal_ids.join(', ') : null} t={trace.signals?.length ? 'pos' : 'mute'}>
        {trace.signals?.length ? (
          <table className="grid-table">
            <thead><tr><th>전략</th><th>방향</th><th className="r">손절(틱)</th><th className="r">목표(틱)</th><th className="r">보유(분)</th></tr></thead>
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
          <div><Pill>NO_SIGNAL</Pill><span className="ml-2 text-[11.5px] text-mute">엔진 입력 패킷에 Quant 후보가 없었습니다.</span></div>
        )}
      </Step>
      <Step n={4} title="Thesis 버전">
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
          <span className="text-[11.5px] text-mute">연결된 Thesis가 없습니다.</span>
        )}
        <div className="mt-1 text-[10.5px] text-mute">엔진은 thesis ID를 기록하지 않습니다. 연결은 이벤트 ID로 추론한 것입니다.</div>
      </Step>
      <Step n={5} title="LLM 출력" id={`${llm.llm_request_id ?? '요청 ID 없음'} → ${llm.llm_response_id ?? '응답 없음'}`} at={llm.received_at} t="ai">
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
          <ActionPill action={llm.action} status={llm.status} />
          <Pill>{llm.status}</Pill>
          {trace.engine_decision && <Pill t="ai">{`엔진: ${koCode(trace.engine_decision.action)}`}</Pill>}
        </div>
        <dl>
          <KV k="모델 (요청값)">{llm.model_name ?? '—'} · {llm.provider ?? '—'}</KV>
          <KV k="모델 버전" t="mute">{llm.model_version ?? `확인 안 됨 (${llm.model_identity_basis ?? '—'})`}</KV>
          <KV k="프롬프트 버전" t="mute">{llm.prompt_version ?? '엔진 미기록'}</KV>
          <KV k="확신도">{llm.confidence ?? '—'}</KV>
          <KV k="사유 코드">{llm.reason_code ?? llm.error_type ?? '—'}</KV>
          <KV k="경제적 경로">{llm.economic_channel ?? '—'}</KV>
          <KV k="결정 소요 시간">{ms(llm.latency_ms)}</KV>
          <KV k="토큰 입력 / 출력">{llm.usage ? `${llm.usage.input_tokens} / ${llm.usage.output_tokens}` : '—'}</KV>
          <KV k="입력 sha256">{llm.input_sha256 ? `${llm.input_sha256.slice(0, 20)}…` : '—'}</KV>
        </dl>
        <div className="mt-1.5 text-[11px] text-mute">근거</div>
        <Chips items={llm.supporting_evidence} t="pos" />
        <div className="mt-1.5 text-[11px] text-mute">반대 근거</div>
        <Chips items={llm.counter_evidence} t="warn" />
      </Step>
      <Step n={6} title="위험 판정" id={trace.risk_check_id} at={risk.recorded_at} t={tone(risk.result)}>
        <div className="flex flex-wrap items-center gap-1.5">
          <Pill>{risk.result}</Pill>
          <span className="num text-[11.5px]">{risk.engine_outcome ?? '엔진 결과 기록 없음'}</span>
        </div>
        <div className="mt-1 text-[11.5px] text-mute">{String(koText(risk.explanation))}</div>
      </Step>
      <Step n={7} title="주문" id={trace.order_ids?.length ? trace.order_ids.join(', ') : null} t={trace.orders?.length ? tone(trace.order_state) : 'mute'}>
        {trace.orders?.length ? (
          trace.orders.map((o: any) => (
            <dl key={o.order_id}>
              <KV k="방향 / 수량">{o.side === 'LONG' ? '매수' : '매도'} {o.quantity} {o.symbol}</KV>
              <KV k="지정가">{px(o.limit, o.symbol)}</KV>
              <KV k="제출">{kstTime(o.submitted_at, true)} KST</KV>
              <KV k="상태"><Pill>{o.status}</Pill></KV>
              <KV k="처리처" t="warn">{koCode(o.scope)} (NH 아님)</KV>
            </dl>
          ))
        ) : (
          <div><Pill>{trace.order_state}</Pill><span className="ml-2 text-[11.5px] text-mute">NH로 보낸 주문: {trace.nh_orders ?? 0}건</span></div>
        )}
      </Step>
      <Step n={8} title="체결" id={trace.fill_ids?.length ? trace.fill_ids.join(', ') : null} t={trace.fills?.length ? 'pos' : 'mute'}>
        {trace.fills?.length ? (
          trace.fills.map((f: any) => (
            <div key={f.fill_id} className="num">{f.side === 'LONG' ? '매수' : '매도'} {f.quantity} @ {px(f.price)} <Pill t="warn">{f.scope}</Pill></div>
          ))
        ) : (
          <Pill>NO_FILL</Pill>
        )}
      </Step>
      <Step n={9} title="손익 / 최종 상태" id={trace.position_id}>
        <dl>
          <KV k="최종 상태">{koCode(trace.final_status)}</KV>
          <KV k="결정 후 포지션">{trace.position_after ?? '—'}</KV>
          <KV k="실현 손익" t="mute">{trace.pnl ?? '없음 — 체결 없음'}</KV>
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
      aria-label="결정 상세"
      data-testid="inspector"
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-[520px] flex-col border-l border-line bg-bg2 shadow-[-12px_0_24px_rgba(0,0,0,0.35)]"
    >
      <header className="flex h-11 shrink-0 items-center justify-between border-b border-line px-3">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.08em] text-ai">결정 상세</div>
          <div className="num text-[10.5px] text-mute">{id}</div>
        </div>
        <div className="flex items-center gap-2">
          <Link href={`/replay?decision=${id}`} onClick={() => set({ inspectId: null })} className="rounded-sm border border-line px-2 py-1 text-[11px] text-mute hover:text-ink">
            재현 화면에서 보기
          </Link>
          <Link href={`/evidence?decision=${id}`} onClick={() => set({ inspectId: null })} className="rounded-sm border border-line px-2 py-1 text-[11px] text-mute hover:text-ink">
            근거 그래프
          </Link>
          <button onClick={() => set({ inspectId: null })} aria-label="결정 상세 닫기" className="p-1 text-mute hover:text-ink">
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
