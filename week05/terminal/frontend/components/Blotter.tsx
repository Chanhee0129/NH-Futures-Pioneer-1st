'use client';
import { useState, type ReactNode } from 'react';
import { useApi } from '@/lib/api';
import { kstTime, ms, px, shortId, tone, usd } from '@/lib/format';
import { useTerminal } from '@/lib/store';
import { koCode, koText } from '@/lib/ko';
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
        emptyHint="엔진이 기록한 모델 결정이 없습니다."
      />
    );
  return (
    <table className="grid-table" data-testid="decisions-table">
      <thead>
        <tr>
          <th>시각 KST</th><th>결정 ID</th><th>모델</th><th>LLM</th><th>행동</th><th className="r">확신도</th>
          <th>사유</th><th className="r">신호</th><th>위험 판정</th><th>엔진 결과</th><th>주문</th><th>최종</th><th className="r">소요</th>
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
            <td className="num" title={d.final_status}>{koCode(d.final_status)}</td>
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
        emptyHint={`제출된 주문이 없습니다. NH DEMO로 보낸 주문: ${q.data?.data?.nh_orders_submitted ?? 0}건. ${koText(q.data?.data?.scope_note ?? '')}`}
      />
    );
  return (
    <table className="grid-table" data-testid="orders-table">
      <thead>
        <tr><th>제출 KST</th><th>주문 ID</th><th>종목</th><th>방향</th><th className="r">수량</th><th className="r">지정가</th><th>상태</th><th className="r">체결</th><th className="r">잔량</th><th className="r">평균가</th><th>처리처</th></tr>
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
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyLabel="NO_FILL" emptyHint="체결 기록이 없습니다. 접수된 주문을 체결로 표시하지 않습니다." />;
  return (
    <table className="grid-table" data-testid="fills-table">
      <thead>
        <tr><th>체결 ID</th><th>주문 ID</th><th>종목</th><th>방향</th><th className="r">수량</th><th className="r">가격</th><th>체결 시각</th><th>주문 제출 KST</th><th>처리처</th></tr>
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
            <td className="text-mute" title="가상 브로커는 체결 시각을 기록하지 않습니다">{f.filled_at ? kstTime(f.filled_at) : '기록 없음'}</td>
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
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty emptyLabel="NO_ENGINE_STATE" emptyHint="엔진 저널에 상태 기록이 없습니다." />;
  const e = pnl.data?.data?.engine;
  return (
    <table className="grid-table">
      <thead>
        <tr><th>상품</th><th className="r">포지션</th><th className="r">평균 진입가</th><th className="r">평가 손익</th><th className="r">당일 손익</th><th className="r">진입 횟수</th><th>대기 주문</th><th>진입 차단</th><th>계좌 대사</th><th>NH 계좌</th><th>처리처</th></tr>
      </thead>
      <tbody>
        {rows.map((p: any) => (
          <tr key={p.instrument}>
            <td className="num">{p.instrument}</td>
            <td className="num r" data-testid="dock-position" data-state={p.position === 0 ? 'FLAT' : p.position}>{p.position === 0 ? '없음' : p.position}</td>
            <td className="num r">{px(p.average_entry, p.instrument)}</td>
            <td className="num r">{usd(e?.unrealized)}</td>
            <td className="num r">{usd(e?.day_pnl)}</td>
            <td className="num r">{p.entries_today}</td>
            <td className="num text-mute">{p.pending_order ? '있음' : '없음'}</td>
            <td><Pill t={p.blocked ? 'neg' : 'mute'}>{p.blocked ? 'BLOCKED' : '아니오'}</Pill></td>
            <td><Pill>{rec?.status}</Pill></td>
            <td className="text-mute">{koCode(rec?.nh_account)}</td>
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
    return <DataState loading={q.isLoading} error={q.isError ? q.error : null} empty={!rows.length} emptyHint="엔진 저널이 비어 있습니다." />;
  return (
    <table className="grid-table">
      <thead><tr><th className="r">순번</th><th>엔진 저널 기록</th><th>내용</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.seq}>
            <td className="num r text-mute">{r.seq}</td>
            <td className="num" title={r.kind}>{koCode(r.kind)}</td>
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
      <thead><tr><th>시각 KST</th><th>유형</th><th>내용</th><th>ID</th></tr></thead>
      <tbody>
        {rows.map((r: any, i: number) => (
          <tr key={i}>
            <td className="num">{kstTime(r.t)}</td>
            <td><Pill t={r.type === 'LLM_DECISION' ? 'ai' : r.type?.startsWith('EVENT') || r.type?.includes('ACTUAL') ? 'event' : tone(r.type)}>{r.type}</Pill></td>
            <td className="text-mute">{String(koText(r.label))}</td>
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
            { id: 'decisions', label: '결정', count: dec.data?.data?.length },
            { id: 'orders', label: '주문', count: ord.data?.data?.orders?.length },
            { id: 'fills', label: '체결', count: fil.data?.data?.fills?.length },
            { id: 'positions', label: '포지션' },
            { id: 'risk', label: '위험 이벤트' },
            { id: 'logs', label: '시스템 로그' },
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
