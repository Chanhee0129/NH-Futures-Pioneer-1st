'use client';
import Link from 'next/link';
import { useApi } from '@/lib/api';
import { duration, kstDateTime, kstTime, ms, px, tone, usd } from '@/lib/format';
import { useNow } from '@/lib/hooks';
import { useTerminal } from '@/lib/store';
import { koCode, koText } from '@/lib/ko';
import { ActionPill } from './Blotter';
import { AsOf, DataState, KV, Panel, Pill, Source } from './ui';

export function EventMonitor() {
  const q = useApi<any>('events', '/events', { refetchInterval: 15000 });
  const now = useNow();
  const live = q.data?.data?.live ?? [];
  const upcoming = (q.data?.data?.upcoming ?? []).filter((u: any) => now && new Date(u.scheduled_utc).getTime() > now.getTime());
  return (
    <Panel title="이벤트 · Thesis 모니터" right={<AsOf at={q.data?.as_of} />} testId="event-monitor">
      {!live.length ? (
        <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyHint="엔진 폴더에 실시간 이벤트 정보가 없습니다." />
      ) : (
        live.map((e: any) => {
          const t0 = new Date(e.scheduled_utc).getTime();
          const diff = now ? (now.getTime() - t0) / 1000 : null;
          const state = e.state === 'SCHEDULED' && diff !== null && diff >= 0 ? 'AWAITING_DATA' : e.state;
          return (
            <div key={e.event_id} className="border-b border-line p-2.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-[12.5px] font-semibold leading-snug">{String(koText(e.name))}</div>
                  <div className="num mt-0.5 text-[10.5px] text-mute">{e.event_id}</div>
                </div>
                <Pill t={state === 'RELEASED' ? 'event' : tone(state)}>{state}</Pill>
              </div>
              <dl className="mt-2">
                <KV k="발표 예정 (KST)">{kstDateTime(e.scheduled_utc)}</KV>
                <KV k={diff !== null && diff >= 0 ? '발표 후 경과' : '발표까지'} t="event">
                  {diff === null ? '—' : duration(diff)}
                </KV>
              </dl>
              <table className="grid-table mt-1.5 [&_td]:!px-1 [&_th]:!px-1" data-testid="event-metrics">
                <thead>
                  <tr><th>지표</th><th className="r">예상</th><th className="r">이전</th><th className="r">실제</th><th className="r" title="실제치 − 예상치 (%p)">차이</th></tr>
                </thead>
                <tbody>
                  {e.metrics.map((m: any) => (
                    <tr key={m.metric}>
                      <td>{m.metric === 'Core CPI YoY %' ? '근원 CPI 전년비' : m.metric === 'CPI YoY %' ? 'CPI 전년비' : m.metric}</td>
                      <td className="num r">{m.consensus ?? '—'}</td>
                      <td className="num r">{m.previous ?? '—'}</td>
                      <td className="num r" data-testid="event-actual">
                        {m.actual != null ? <span className="text-event">{m.actual}</span> : <span className="text-warn" title={state === 'SCHEDULED' ? '아직 발표 전' : 'AWAITING_DATA'}>{state === 'SCHEDULED' ? '—' : '수신 대기'}</span>}
                      </td>
                      <td className="num r">{m.surprise_pp != null ? `${m.surprise_pp > 0 ? '+' : ''}${m.surprise_pp}` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <dl className="mt-2">
                <KV k="데이터 상태" t={tone(e.data_status)}>{koCode(e.data_status)}</KV>
                <KV k="최근 ONS 확인">{kstTime(e.last_poll?.received_at ?? e.last_poll?.at)} · {e.poll_count}회</KV>
                <KV k="예상치 고정 시각">{kstTime(e.consensus_locked_at)}</KV>
                {e.actual_received_at && <KV k="실제치 수신" t="event">{kstTime(e.actual_received_at, true)} KST</KV>}
                <KV k="관련 상품">{e.instruments.filter(Boolean).join(' · ')}</KV>
              </dl>
              <div className="mt-2 text-[11px] text-mute">동시 발표</div>
              <div className="mt-1 flex flex-wrap gap-1">{e.simultaneous.map((s: string) => <Pill key={s}>{s}</Pill>)}</div>
              <div className="mt-2 text-[11px] text-mute">관련 Thesis</div>
              <div className="mt-1 flex flex-col gap-0.5">
                {e.thesis_ids.map((id: string) => (
                  <Link key={id} href={`/thesis?id=${id}`} className="num text-[11.5px] text-ai hover:underline">{id}</Link>
                ))}
              </div>
              <div className="mt-2 text-[11px] text-mute">출처</div>
              <ul className="mt-1 space-y-0.5">
                {e.sources.map((s: any, i: number) => (
                  <li key={i} className="truncate text-[11.5px]">
                    <a href={s.url} target="_blank" rel="noreferrer noopener" className="text-ai hover:underline" title={s.url}>{String(koText(s.label))}: {new URL(s.url).hostname}</a>
                  </li>
                ))}
              </ul>
            </div>
          );
        })
      )}
      {upcoming.length > 0 && (
        <div className="p-2.5">
          <div className="text-[11px] uppercase tracking-[0.08em] text-mute">ONS 발표 일정 · 예정</div>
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
    <Panel title="전략 신호" right={<Pill t="mute">{`모드 ${q.data?.data?.execution_mode ?? '—'}`}</Pill>} testId="strategy-signals">
      {!rows.length ? (
        <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty />
      ) : (
        <ul>
          {rows.map((s: any) => (
            <li key={s.strategy_id} className="border-b border-line px-2.5 py-2 last:border-b-0">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-medium">{String(koText(s.label))}</span>
                <Pill t={s.signal === 'LONG' ? 'pos' : s.signal === 'SHORT' ? 'neg' : 'mute'}>{s.signal}</Pill>
              </div>
              <div className="mt-1 text-[11.5px] leading-snug text-mute">{String(koText(s.reason))}</div>
              {s.metrics && (
                <div className="num mt-1 text-[11px]">
                  {Object.entries(s.metrics).filter(([, v]) => v != null).map(([k, v]) => `${k} ${typeof v === 'number' ? Number(v).toFixed(4).replace(/\.?0+$/, '') : v}`).join(' · ')}
                </div>
              )}
              <div className="num mt-1 flex flex-wrap gap-x-3 text-[10.5px] text-mute">
                {s.signal_time && <span>신호 {kstTime(s.signal_time)}</span>}
                {s.as_of && <span>패킷 {kstTime(s.as_of)}</span>}
                <span>{s.config_version}</span>
                <span>{String(koText(s.validation_status))}</span>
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
      title={<span className="text-ai">LLM 결정</span>}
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
          emptyHint={llm?.reason ? String(koText(llm.reason)) : '엔진이 기록한 모델 결정이 없습니다. 실제 결정이 생기기 전에는 아무것도 표시하지 않습니다.'}
        />
      ) : (
        <div className="p-2.5">
          <div className="flex items-end justify-between gap-2">
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">최근 결정</div>
              <div className={`num text-[22px] font-semibold leading-7 ${last.action === 'LONG' ? 'text-pos' : last.action === 'SHORT' ? 'text-neg' : 'text-ai'}`} data-testid="llm-action">
                {koCode(last.action === 'LONG' ? 'ENTER_LONG' : last.action === 'SHORT' ? 'ENTER_SHORT' : last.action ?? last.llm_status)}
              </div>
            </div>
            <button
              onClick={() => set({ inspectId: last.decision_id })}
              className="rounded-sm border border-ai/60 bg-ai/10 px-2.5 py-1.5 text-[11.5px] font-medium text-ai hover:bg-ai/20"
              data-testid="inspect-decision"
            >
              결정 상세 보기
            </button>
          </div>
          <dl className="mt-2">
            <KV k="결정 시각">{kstTime(last.timestamp, true)} KST</KV>
            <KV k="모델">{last.model_name ?? '—'} · {last.provider ?? '—'}</KV>
            <KV k="모델 버전" t="mute">{t?.llm?.model_version ?? '서버 확인 안 됨'}</KV>
            <KV k="프롬프트 버전" t="mute">{t?.llm?.prompt_version ?? '기록 없음'}</KV>
            <KV k="이벤트">{last.event_id}</KV>
            <KV k="엔진 행동 / 방향 / 수량">{last.engine_action ? koCode(last.engine_action) : '—'} / {last.side ?? '—'} / {last.quantity ?? '—'}</KV>
            <KV k="확신도">{last.confidence ?? '제공 안 됨'}</KV>
            <KV k="사유 코드">{last.reason_code ?? '—'}</KV>
            <KV k="경제적 경로">{last.economic_channel ?? '—'}</KV>
            <KV k="결정 소요 시간">{ms(last.latency_ms)}</KV>
            <KV k="Thesis">{t?.thesis_links?.[0] ? `${t.thesis_links[0].thesis_id} v${t.thesis_links[0].thesis_version} (추론)` : '—'}</KV>
          </dl>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <div>
              <div className="text-[10.5px] text-mute">근거</div>
              <div className="mt-1 flex flex-wrap gap-1">{(t?.llm?.supporting_evidence ?? []).map((e: string) => <Pill key={e} t="pos">{e}</Pill>)}{!t?.llm?.supporting_evidence?.length && <span className="text-[11px] text-mute">없음</span>}</div>
            </div>
            <div>
              <div className="text-[10.5px] text-mute">반대 근거</div>
              <div className="mt-1 flex flex-wrap gap-1">{(t?.llm?.counter_evidence ?? []).map((e: string) => <Pill key={e} t="warn">{e}</Pill>)}{!t?.llm?.counter_evidence?.length && <span className="text-[11px] text-mute">없음</span>}</div>
            </div>
          </div>
          <div className="num mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-line pt-2 text-[11px]" data-testid="decision-chain">
            <span className="text-mute">LLM</span><ActionPill action={last.action} status={last.llm_status} />
            <span className="text-mute">→ 위험</span><Pill>{last.risk_result}</Pill>
            <span className="text-mute">→ 주문</span><Pill>{last.order_state}</Pill>
            <span className="text-mute">→ 체결</span><Pill>{last.fill_ids?.length ? 'FILLED' : 'NO_FILL'}</Pill>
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
    <Panel title="실행 모니터" right={<Pill t="warn">FAKE_BROKER_ONLY</Pill>} testId="execution-monitor">
      {!p ? (
        <DataState loading={pos.isLoading} error={pos.isError ? pos.error : null} empty emptyLabel="NO_ENGINE_STATE" emptyHint="엔진 저널 상태가 없습니다." />
      ) : (
        <div className="p-2.5">
          <div className="grid grid-cols-3 gap-2">
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">포지션 M6B</div>
              <div className={`num text-[17px] font-semibold ${p.position > 0 ? 'text-pos' : p.position < 0 ? 'text-neg' : ''}`} data-testid="position" data-state={p.position === 0 ? 'FLAT' : p.position > 0 ? 'LONG' : 'SHORT'}>{p.position === 0 ? '없음' : `${p.position > 0 ? '매수' : '매도'} ${Math.abs(p.position)}`}</div>
            </div>
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">평가 손익</div>
              <div className={`num text-[17px] font-semibold ${e?.unrealized > 0 ? 'text-pos' : e?.unrealized < 0 ? 'text-neg' : ''}`}>{usd(e?.unrealized)}</div>
            </div>
            <div>
              <div className="text-[10.5px] uppercase tracking-[0.08em] text-mute">당일 손익</div>
              <div className={`num text-[17px] font-semibold ${e?.day_pnl > 0 ? 'text-pos' : e?.day_pnl < 0 ? 'text-neg' : ''}`}>{usd(e?.day_pnl)}</div>
            </div>
          </div>
          <dl className="mt-2">
            <KV k="평균 진입가">{px(p.average_entry, 'M6BZ26')}</KV>
            <KV k="M6B 매수 × 매도호가">{px(quote?.bid)} × {px(quote?.ask)}</KV>
            <KV k="주문 상태">{lastOrder ? <Pill>{lastOrder.status}</Pill> : <Pill>ORDER_NOT_SUBMITTED</Pill>}</KV>
            <KV k="미체결 주문">{open.length}건</KV>
            <KV k="당일 진입">{p.entries_today} / {lim?.entries_per_day ?? '—'}회</KV>
            <KV k="손실 한도 거래당 · 일">${lim?.loss_per_trade_usd} · ${lim?.loss_per_day_usd}</KV>
            <KV k="최대 계약 · 보유">{lim?.max_contracts}계약 · {lim?.max_holding_minutes}분</KV>
            <KV k="강제 청산">{p.blocked ? <Pill t="neg">ENTRIES BLOCKED</Pill> : '발동 안 함'}</KV>
            <KV k="계좌 대사"><Pill>{rec?.status}</Pill></KV>
            <KV k="NH 계좌" t="mute">{koCode(rec?.nh_account)} · NH 주문 0건</KV>
            <KV k="NH 실현 손익" t="mute">{pnl.data?.data?.nh_realized_pnl ?? '없음 (NH 주문 없음)'}</KV>
          </dl>
        </div>
      )}
      <Source>엔진 저널(사본)과 가상 브로커 파일 대조 · 수수료 기준: {e?.fee_basis ? String(koText(e.fee_basis)) : '—'}</Source>
    </Panel>
  );
}
