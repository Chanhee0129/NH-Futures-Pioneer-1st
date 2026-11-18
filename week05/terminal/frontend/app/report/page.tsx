'use client';
/**
 * 결정 보고 화면: 결정 하나를 한 장(1920×1080)에 담는다. 보고서 캡처용.
 *   /report?decision=<ID>&post=1&sym=6BZ26
 * 차트·판단·시장 상태·Thesis는 판단 시점 t에 알던 값만 쓴다(백엔드 replay as-of 필터).
 * post=1이면 t 이후 30분을 흐리게 덧붙이고 사후 결과를 별도 영역에 적는다.
 */
import { useSearchParams } from 'next/navigation';
import { Suspense, useMemo } from 'react';
import { MarketChart } from '@/components/MarketChart';
import { DataState, KV, Pill } from '@/components/ui';
import { useApi } from '@/lib/api';
import { kstDateTime, kstTime, ms, px, shortId, tone, usd } from '@/lib/format';
import { koCode, koText, koThesis } from '@/lib/ko';
import { buildEventLines, buildMarkers } from '@/lib/markers';

const POST_MIN = 30;
const PRE_MIN = 90;
const TICK = 0.0001;

function Box({ n, title, children, className = '', tint }: { n?: string; title: string; children: React.ReactNode; className?: string; tint?: 'ai' }) {
  return (
    <section className={`flex min-h-0 min-w-0 flex-col rounded-sm border bg-panel ${tint === 'ai' ? 'border-ai/50' : 'border-line'} ${className}`}>
      <h2 className={`flex h-8 shrink-0 items-center gap-2 border-b border-line px-3 text-[12.5px] font-semibold tracking-[0.04em] ${tint === 'ai' ? 'text-ai' : 'text-mute'}`}>
        {n && <span className="num text-[11px] opacity-80">{n}</span>}
        {title}
      </h2>
      <div className="min-h-0 flex-1 overflow-hidden p-3 text-[13px]">{children}</div>
    </section>
  );
}

function actionLabel(a?: string | null, st?: string | null) {
  return koCode(a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : a ?? st);
}

function Report() {
  const params = useSearchParams();
  const id = params.get('decision');
  const post = params.get('post') !== '0';
  const sym = params.get('sym') ?? '6BZ26';
  const full = useApi<any>('decision', id ? `/decisions/${id}` : null);
  const rep = useApi<any>('replay-at', id ? `/replay?decision_id=${id}&instrument=${sym}&window_min=${PRE_MIN}` : null);
  const all = useApi<any[]>('candles', `/market/candles?instrument=${sym}&interval=1m&limit=5000`);
  const theses = useApi<any[]>('theses', '/theses');
  const status = useApi<any>('status', '/status');

  const d = rep.data?.data;
  const at: string | undefined = d?.at;
  const t = d?.known_at_t?.decision; // as of t
  const f = full.data?.data; // final record (used only for the post-hoc block)
  const tSec = at ? new Date(at).getTime() / 1000 : 0;

  const chart = useMemo(() => {
    if (!d) return { candles: [], quote: [] as any[] };
    if (!post) return { candles: d.known_at_t.candles, quote: d.known_at_t.quote_line };
    const rows = (all.data?.data ?? []).filter((c: any) => c.time >= tSec - PRE_MIN * 60 && c.time + 60 <= tSec + POST_MIN * 60);
    const ql = ((all.data as any)?.quote_line ?? []).filter((q: any) => q.time >= tSec - PRE_MIN * 60 && q.time + 60 <= tSec + POST_MIN * 60);
    return { candles: rows, quote: ql };
  }, [d, all.data, post, tSec]);

  // price reaction after t, from real 1-minute closes (post-hoc)
  const reaction = useMemo(() => {
    const src = (chart.quote.length ? chart.quote.map((q: any) => ({ time: q.time, close: q.mid })) : chart.candles) as { time: number; close: number }[];
    const before = src.filter((c) => c.time + 60 <= tSec);
    const base = before.length ? before[before.length - 1].close : null;
    const after = (m: number) => {
      const hit = src.filter((c) => c.time + 60 <= tSec + m * 60 && c.time + 60 > tSec);
      return hit.length ? hit[hit.length - 1].close : null;
    };
    return { base, rows: [5, 15, 30].map((m) => ({ m, px: after(m), ticks: base != null && after(m) != null ? Math.round(((after(m) as number) - base) / TICK) : null })) };
  }, [chart, tSec]);

  if (!id) return <div className="p-6"><DataState empty emptyLabel="NO_DECISION" emptyHint="주소에 ?decision=<결정 ID>를 넣어 주세요." /></div>;
  if (!d || !t || !f) return <div className="p-6"><DataState loading={rep.isLoading || full.isLoading} error={rep.error ?? full.error ?? null} /></div>;

  const ev = d.known_at_t.event;
  const llm = t.llm;
  const sample = Boolean(status.data?.data?.sample_data);
  const origin: string | undefined = status.data?.data?.data_origin;
  const sourceLabel: string | undefined = status.data?.data?.source_label;
  const windowStart = tSec - PRE_MIN * 60;
  const windowEnd = tSec + (post ? POST_MIN * 60 : 0);
  const firstBar = Math.min(...[...chart.candles.map((c: any) => c.time), ...chart.quote.map((q: any) => q.time)].filter(Number.isFinite), Infinity);
  // markers outside the plotted window would be pinned to the edge bar by the chart library: drop them
  const inWindow = (iso?: string | null) => {
    if (!iso) return false;
    const s = new Date(iso).getTime() / 1000;
    return s >= Math.max(windowStart, firstBar) && s <= windowEnd + 60;
  };
  const markersAll = buildMarkers(
    d.known_at_t.decisions_so_far,
    t.signals,
    post ? f.orders.map((o: any) => ({ ...o, side: o.side })) : t.orders,
    post ? f.fills.map((x: any) => ({ ...x, order_submitted_at: f.orders.find((o: any) => o.order_id === x.order_id)?.submitted_at })) : [],
  );
  const markers = markersAll.filter((m) => inWindow(m.time));
  const vlines = buildEventLines(ev ? [ev] : []);
  const thesisLink = t.thesis_links?.[0];
  const thesisRec = (theses.data?.data ?? []).find((x: any) => x.thesis_id === thesisLink?.thesis_id);
  const thesis = thesisRec ? koThesis(thesisRec.thesis_id, thesisRec.current) : null;
  const thesisAtT = d.known_at_t.theses.find((x: any) => x.thesis_id === thesisLink?.thesis_id);
  const mkt = t.market_snapshot?.instruments ?? {};
  const m6b = mkt.M6BZ26 ?? {};
  const feats = m6b.features;
  const metric = (name: string) => ev?.metrics?.find((m: any) => m.metric === name);
  const cpi = metric('CPI YoY %');
  const core = metric('Core CPI YoY %');
  const sinceRelease = ev && at ? Math.round((new Date(at).getTime() - new Date(ev.scheduled_utc).getTime()) / 60000) : null;
  const order = t.orders?.[0];
  const finalOrder = f.orders?.[0];
  const fill = f.fills?.[0];

  return (
    <div className="grid h-[1080px] w-[1920px] grid-rows-[auto_minmax(0,1fr)_250px_150px] gap-2 bg-bg p-3 text-ink" data-testid="report">
      {/* header */}
      <header className="flex items-stretch gap-4 rounded-sm border border-line bg-bg2 px-4 py-2.5">
        <div className="flex flex-col justify-center">
          <div className="text-[15px] font-semibold tracking-[0.14em]">THESIS TERMINAL <span className="ml-2 text-[13px] tracking-normal text-mute">결정 보고</span></div>
          <div className="num mt-0.5 text-[12px] text-mute" data-testid="report-ids">결정 {t.decision_id} · {t.event_id}</div>
          <div className="num text-[12px] text-mute">거래 상품 M6BZ26 · 모델 {llm.model_name ?? '—'} ({llm.provider ?? '—'})</div>
        </div>
        <div className="flex flex-col justify-center border-l border-line pl-4">
          <div className="text-[11px] text-mute">판단 시각 t</div>
          <div className="num text-[22px] font-semibold leading-7">{kstTime(at, false)} <span className="text-[13px] text-mute">KST · {kstDateTime(at).slice(0, 10)}</span></div>
        </div>
        <div className="flex flex-col justify-center border-l border-line pl-4">
          <div className="text-[11px] text-mute">{String(koText(ev?.name ?? '이벤트'))}</div>
          <div className="num text-[15px]">
            CPI 예상 {cpi?.consensus ?? '—'} / 실제 <span className={cpi?.actual != null ? 'text-event' : 'text-warn'}>{cpi?.actual ?? '미발표'}</span>
            {cpi?.surprise_pp != null && <span className="text-event"> ({cpi.surprise_pp > 0 ? '+' : ''}{cpi.surprise_pp}%p)</span>}
            <span className="text-mute"> · 근원 {core?.consensus ?? '—'} / {core?.actual ?? '미발표'}</span>
          </div>
          <div className="text-[12px] text-mute">{sinceRelease == null ? '' : sinceRelease >= 0 ? `발표 후 ${sinceRelease}분` : `발표 ${-sinceRelease}분 전`} · 이벤트 상태 {koCode(ev?.state)}</div>
        </div>
        <div className="flex-1" />
        <div className="flex flex-col items-end justify-center gap-1">
          <div className="flex gap-1.5">
            <Pill t="warn">DEMO</Pill>
            <Pill t="warn">FAKE_BROKER_ONLY</Pill>
            <Pill t={d.integrity.future_data_in_model_input ? 'neg' : 'pos'}>{d.integrity.future_data_in_model_input ? 'FUTURE_DATA_LEAK' : 'NO_FUTURE_DATA'}</Pill>
          </div>
          {sample ? (
            <div className="num rounded-sm bg-warn/20 px-2 text-[13px] font-semibold tracking-[0.12em] text-warn" data-testid="report-sample">SAMPLE DATA — 테스트용 가상 데이터</div>
          ) : (
            <div className="num rounded-sm bg-pos/15 px-2 text-[12px] font-semibold text-pos" data-testid="report-real">
              실제 데이터 · {origin === 'EXPORT' ? `읽기 전용 Export ${sourceLabel ?? ''}` : 'NH DEMO 실시간 수집'}
            </div>
          )}
        </div>
      </header>

      {/* chart + LLM */}
      <div className="grid min-h-0 grid-cols-[minmax(0,1fr)_560px] gap-2">
        <section className="flex min-h-0 flex-col rounded-sm border border-line bg-panel">
          <h2 className="flex h-8 shrink-0 items-center gap-2 border-b border-line px-3 text-[12.5px] font-semibold text-mute">
            <span className="num text-[11px] opacity-80">①</span> 시세 차트 · {sym} 1분봉 {sym === '6BZ26' ? '(유동성 기준 · 주문 상품은 M6BZ26)' : ''}
            <span className="ml-auto num text-[11px] font-normal">t−{PRE_MIN}분 ~ t{post ? ` + ${POST_MIN}분 (사후)` : ''}</span>
          </h2>
          <div className="min-h-0 flex-1">
            <MarketChart instrument={sym} interval="1m" candles={chart.candles} quoteLine={chart.quote} markers={markers} vlines={vlines}
              shadeAfter={post ? at : undefined} defaultRange="전체" hideControls sourceNote="NH DEMO 실시간 체결(FA) 1분봉 · 호가(FB) 중간값 · 보간 없음" />
          </div>
        </section>

        <Box n="②" title="LLM 판단" tint="ai">
          <div className="flex items-end justify-between gap-3">
            <div>
              <div className="text-[11px] text-mute">행동</div>
              <div className={`num text-[30px] font-semibold leading-9 ${llm.action === 'LONG' ? 'text-pos' : llm.action === 'SHORT' ? 'text-neg' : 'text-ai'}`} data-testid="report-action">
                {actionLabel(llm.action, llm.status)}
              </div>
            </div>
            <div className="text-right">
              <div className="text-[11px] text-mute">확신도</div>
              <div className="num text-[22px]">{llm.confidence ?? '—'}</div>
            </div>
          </div>
          <dl className="mt-2 text-[13px]">
            <KV k="사유 코드">{llm.reason_code ?? llm.error_type ?? '—'}</KV>
            <KV k="경제적 경로">{llm.economic_channel ?? '—'}</KV>
            <KV k="엔진 변환">{t.engine_decision ? `${koCode(t.engine_decision.action)} · ${t.engine_decision.side} · ${t.engine_decision.quantity}계약` : '—'}</KV>
            <KV k="모델">{llm.model_name ?? '—'} · {llm.provider ?? '—'}</KV>
            <KV k="응답 소요">{ms(llm.latency_ms)}</KV>
            <KV k="입력 고정 시각">{kstTime(t.market_snapshot?.as_of, true)} KST</KV>
          </dl>
          <div className="mt-2 text-[11.5px] text-mute">근거</div>
          <div className="mt-1 flex flex-wrap gap-1">{(llm.supporting_evidence ?? []).map((e: string) => <Pill key={e} t="pos">{e}</Pill>)}{!llm.supporting_evidence?.length && <span className="text-mute">없음</span>}</div>
          <div className="mt-2 text-[11.5px] text-mute">반대 근거</div>
          <div className="mt-1 flex flex-wrap gap-1">{(llm.counter_evidence ?? []).map((e: string) => <Pill key={e} t="warn">{e}</Pill>)}{!llm.counter_evidence?.length && <span className="text-mute">없음</span>}</div>
          <div className="mt-2 text-[11px] leading-snug text-mute">모델이 반환한 구조화된 근거 코드입니다. 모델 내부 추론 과정은 기록하지 않습니다.</div>
        </Box>
      </div>

      {/* quant / market / execution */}
      <div className="grid min-h-0 grid-cols-[1fr_1fr_1.15fr] gap-2">
        <Box n="③" title="Quant 신호 (엔진 입력 패킷)">
          {t.signals.length ? (
            t.signals.map((s: any) => (
              <div key={s.signal_id} className="mb-1.5">
                <div className="flex items-center gap-2"><span className="font-medium">{s.strategy === 'continuation' ? '지속형' : s.strategy === 'reversal' ? '반전형' : s.strategy}</span><Pill t={s.side === 'LONG' ? 'pos' : 'neg'}>{s.side}</Pill></div>
                <div className="num text-[12.5px] text-mute">손절 {s.stop_ticks}틱 · 목표 {s.target_ticks}틱 · 보유 {s.holding_minutes}분 · 구조가 {px(s.structure_price)}</div>
              </div>
            ))
          ) : (
            <div><Pill>NO_SIGNAL</Pill> <span className="text-[12.5px] text-mute">이 시점 엔진 패킷에 Quant 후보 없음</span></div>
          )}
          <dl className="mt-2">
            {feats ? (
              <>
                <KV k="표준화 충격 Z">{Number(feats.z).toFixed(2)}</KV>
                <KV k="되돌림">{feats.retracement != null ? Number(feats.retracement).toFixed(2) : '—'}</KV>
                <KV k="1분 변동성 σ">{feats.sigma_1m != null ? Number(feats.sigma_1m).toFixed(5) : '—'}</KV>
              </>
            ) : (
              <KV k="반응 지표" t="mute">{Object.values(t.market_snapshot?.limitations ?? {})[0] ? String(Object.values(t.market_snapshot.limitations)[0]) : '발표 3분 뒤부터 계산'}</KV>
            )}
          </dl>
        </Box>

        <Box n="④" title="판단 시점 시장 상태 (모델 입력)">
          <table className="grid-table">
            <thead><tr><th>종목</th><th className="r">매수호가</th><th className="r">매도호가</th><th className="r">스프레드</th><th>호가</th></tr></thead>
            <tbody>
              {Object.entries<any>(mkt).map(([s, m]) => (
                <tr key={s}>
                  <td className="num">{s}</td>
                  <td className="num r">{px(m.quote?.bid, s)}</td>
                  <td className="num r">{px(m.quote?.ask, s)}</td>
                  <td className="num r">{m.spread_ticks != null ? `${m.spread_ticks}틱` : '—'}</td>
                  <td><Pill t={m.quote_fresh ? 'pos' : 'warn'}>{m.quote_fresh ? 'FRESH' : m.quote ? 'STALE' : 'NO_QUOTE'}</Pill></td>
                </tr>
              ))}
            </tbody>
          </table>
          <dl className="mt-2">
            <KV k="포지션 (판단 전)">{t.portfolio_snapshot?.position ?? '—'}</KV>
            <KV k="남은 일일 위험 한도">{t.portfolio_snapshot?.remaining_risk_usd != null ? `$${t.portfolio_snapshot.remaining_risk_usd}` : '—'}</KV>
            <KV k="영란은행 기준금리">{t.event_snapshot?.bank_rate_percent != null ? `${t.event_snapshot.bank_rate_percent}%` : '—'}</KV>
          </dl>
        </Box>

        <Box n="⑤" title="투자 판단 → 실행">
          <ol className="space-y-1.5 text-[13.5px]">
            <li className="flex items-center gap-2"><span className="w-[72px] shrink-0 text-mute">LLM</span><Pill t={llm.action === 'LONG' ? 'pos' : llm.action === 'SHORT' ? 'neg' : 'ai'}>{llm.action === 'LONG' ? 'ENTER_LONG' : llm.action === 'SHORT' ? 'ENTER_SHORT' : llm.action ?? llm.status}</Pill></li>
            <li className="flex items-center gap-2"><span className="w-[72px] shrink-0 text-mute">위험 판정</span><Pill>{t.risk.result}</Pill><span className="num text-[12px] text-mute">{t.risk.engine_outcome ?? ''}</span></li>
            <li className="pl-[80px] text-[12px] leading-snug text-mute">{String(koText(t.risk.explanation))}</li>
            <li className="flex items-center gap-2"><span className="w-[72px] shrink-0 text-mute">주문</span>
              {order ? <><Pill t="warn">SUBMITTED</Pill><span className="num">{order.side === 'LONG' ? '매수' : '매도'} {order.quantity} {order.symbol} @ {px(order.limit)} · {kstTime(order.submitted_at, true)}</span></> : <Pill>{t.order_state}</Pill>}
            </li>
            <li className="flex items-center gap-2"><span className="w-[72px] shrink-0 text-mute">체결</span>
              {post && fill ? <><Pill t="pos">FILLED</Pill><span className="num">{fill.quantity} @ {px(fill.price)} <span className="text-mute">(사후 확인)</span></span></> : <Pill>NO_FILL</Pill>}
            </li>
          </ol>
          <div className="num mt-2 rounded-sm border border-line bg-bg2 px-2 py-1 text-[12.5px]" data-testid="report-chain">
            {llm.action ?? llm.status} → {t.engine_decision?.action ?? '—'} → RISK {t.risk.result} → {order ? 'ORDER_SUBMITTED' : 'ORDER_NOT_SUBMITTED'}{post ? ` → ${fill ? 'FILLED' : 'NO_FILL'}` : ''}
          </div>
          <div className="mt-1.5 text-[11.5px] text-mute">NH 모의투자 주문: {t.nh_orders ?? 0}건 (엔진의 NH 주문 기능 꺼짐). 위 주문·체결은 가상 브로커(FakeBroker) 기록이며 NH 체결이 아닙니다.</div>
        </Box>
      </div>

      {/* thesis + post-hoc + source */}
      <div className="grid min-h-0 grid-cols-[1.25fr_1fr] gap-2">
        <Box n="⑥" title={`관련 Thesis · ${thesisLink ? `${thesisLink.thesis_id} v${thesisLink.thesis_version}` : '없음'} · ${thesisAtT ? koCode(thesisAtT.status) : ''} · 이벤트 ID로 추론한 연결`}>
          {thesis ? (
            <div className="grid grid-cols-2 gap-x-4 text-[12.5px] leading-snug">
              <div><span className="text-mute">가설 </span>{thesis.title}</div>
              <div><span className="text-mute">강세 </span>{thesis.bullish_scenario}</div>
              <div className="mt-1"><span className="text-mute">무효화 </span>{(thesis.invalidation_conditions ?? []).slice(0, 3).join(' · ')}</div>
              <div className="mt-1"><span className="text-mute">약세 </span>{thesis.bearish_scenario}</div>
            </div>
          ) : (
            <span className="text-mute">연결된 Thesis 없음</span>
          )}
        </Box>
        <Box n="⑦" title={post ? '사후 결과 (t 이후 · 판단에 쓰이지 않음)' : '사후 결과 생략'}>
          {post ? (
            <div className="flex gap-6">
              <dl className="min-w-[220px]">
                <KV k="최종 상태">{koCode(f.final_status)}</KV>
                <KV k="주문 최종">{finalOrder ? koCode(finalOrder.status) : '주문 없음'}</KV>
                <KV k="실현 손익">{f.pnl != null ? usd(f.pnl) : fill ? '엔진 일일 손익 참조' : '없음 (체결 없음)'}</KV>
              </dl>
              <table className="grid-table">
                <thead><tr><th>t 이후</th><th className="r">{sym} 가격</th><th className="r">t 대비</th></tr></thead>
                <tbody>
                  {reaction.rows.map((r) => (
                    <tr key={r.m}>
                      <td className="num">+{r.m}분</td>
                      <td className="num r">{px(r.px, sym)}</td>
                      <td className={`num r ${r.ticks == null ? 'text-mute' : r.ticks > 0 ? 'text-pos' : r.ticks < 0 ? 'text-neg' : ''}`}>{r.ticks == null ? '자료 없음' : `${r.ticks > 0 ? '+' : ''}${r.ticks}틱`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <span className="text-mute">판단 시점 정보만 표시합니다.</span>
          )}
          <div className="num mt-1.5 text-[11px] text-mute">
            출처: {sample ? 'SAMPLE DATA 테스트 fixture' : `NH DEMO 시세 · week05.live_cpi 엔진 결정 기록${origin === 'EXPORT' ? ` (Export ${sourceLabel ?? ''})` : ''}`} · 캡처 {kstTime(new Date().toISOString())} KST
          </div>
        </Box>
      </div>
    </div>
  );
}

export default function ReportPage() {
  return (
    <Suspense fallback={null}>
      <Report />
    </Suspense>
  );
}
