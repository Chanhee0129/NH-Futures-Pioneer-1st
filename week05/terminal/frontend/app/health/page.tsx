'use client';
import { DataState, KV, Panel, Pill, Source } from '@/components/ui';
import { useApi } from '@/lib/api';
import { koCode, koText, koThesis } from '@/lib/ko';
import { kstTime, ms, tone } from '@/lib/format';
import { useTerminal } from '@/lib/store';

function Lat({ k, l }: { k: string; l: any }) {
  return (
    <tr>
      <td>{k}</td>
      <td className="num r">{l ? ms(l.p50_ms) : '측정 안 함'}</td>
      <td className="num r">{l ? ms(l.p95_ms) : '—'}</td>
      <td className="num r">{l?.n ?? 0}</td>
      <td className="max-w-[420px] truncate text-mute" title={l?.definition}>{l?.definition ? String(koText(l.definition)) : '아직 표본 없음'}</td>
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
  const llm = llmLat.length ? { p50_ms: llmLat[Math.floor(llmLat.length / 2)], p95_ms: llmLat[Math.floor(0.95 * (llmLat.length - 1))], n: llmLat.length, definition: '모델 호출 시작 → 응답 수신 (엔진 기록)' } : null;

  return (
    <div className="grid h-full min-h-0 auto-rows-min gap-1 overflow-y-auto p-1 lg:grid-cols-2 2xl:grid-cols-3" data-testid="health">
      <Panel title="연결 상태" right={<Pill>{h.feed.status}</Pill>}>
        <dl className="p-2.5">
          <KV k="시세 수신"><Pill>{h.feed.status}</Pill></KV>
          <KV k="거래 세션 (CME FX)">{koCode(h.feed.session)}</KV>
          <KV k="마지막 시세">{kstTime(h.feed.last_market_message_at, true)} KST · {h.feed.age_s ?? '—'}초 전</KV>
          {Object.entries<any>(h.feed.symbols).map(([sym, v]) => (
            <KV key={sym} k={`${sym} 마지막 수신 / 호가`}>{v.age_s ?? '—'}초 / {v.quote_age_s ?? '—'}초 {v.quote_fresh ? '' : '(3초 초과)'}</KV>
          ))}
          <KV k="지연 판정 기준">{h.feed.stale_after_s}초 무수신</KV>
          <KV k="마지막 결정">{kstTime(h.last_decision_at)} KST</KV>
          <KV k="마지막 체결">{h.last_fill ? `${h.last_fill.side} @ ${h.last_fill.price}` : '없음'}</KV>
          <KV k="백엔드 상태"><Pill t={s.conn === 'LIVE' ? 'pos' : tone(s.conn)}>{s.conn === 'LIVE' ? 'OK' : s.conn}</Pill></KV>
          <KV k="마지막 동기화 (브라우저)">{s.lastSyncAt ? kstTime(new Date(s.lastSyncAt).toISOString(), true) : '—'} KST</KV>
        </dl>
        <Source>{String(h.source_root ?? '').split(/[\\/]/).slice(-2).join('/')} ({h.source_basis})</Source>
      </Panel>

      <Panel title="엔진 프로세스 (week05.live_cpi)" right={<Pill t={h.collector.alive ? 'pos' : h.collector.alive === false ? 'neg' : 'mute'}>{h.collector.alive ? 'RUNNING' : h.collector.alive === false ? 'NOT_RUNNING' : 'UNKNOWN'}</Pill>}>
        <dl className="p-2.5">
          <KV k="수집기 PID / 감독 프로세스">{h.collector.pid ?? '—'} / {h.collector.supervisor_pid ?? '—'} · {h.collector.attempt ?? '—'}번째 실행</KV>
          <KV k="실행 종료 예정">{kstTime(h.collector.until)} KST</KV>
          <KV k="엔진 상태 파일 경과" t={es.age_s > 90 ? 'warn' : undefined}>{es.age_s ?? '—'}초</KV>
          <KV k="모드">{koCode(es.mode)}</KV>
          <KV k="TECH_GO"><Pill>{es.TECH_GO ?? '—'}</Pill></KV>
          <KV k="DATA_GO"><Pill t="warn">{es.DATA_GO ?? '—'}</Pill></KV>
          <KV k="ORDER_GO"><Pill t="warn">{es.ORDER_GO ?? '—'}</Pill></KV>
          <KV k="STRATEGY_EVIDENCE"><Pill t="warn">{es.STRATEGY_EVIDENCE ?? '—'}</Pill></KV>
          <KV k="ONS 상태">{koCode(es.ons_status)}</KV>
          <KV k="NH 주문 허용" t={h.collector.nh_orders_enabled ? 'neg' : 'pos'}>{h.collector.nh_orders_enabled ? '켜짐' : '꺼짐'}</KV>
          <KV k="NH 주문 (모의 / 실계좌)">{es.nh_demo_orders ?? '—'} / {es.nh_live_orders ?? '—'}건</KV>
          <KV k="소스 빌드 검증">{h.collector.source_build_verified ? '완료' : '미완료'}</KV>
        </dl>
        <div className="flex flex-wrap gap-1 border-t border-line p-2.5">{(es.blockers ?? []).map((b: string) => <Pill key={b} t="warn">{b}</Pill>)}</div>
      </Panel>

      <Panel title="LLM · 위험관리" right={<Pill t={h.llm.status === 'CONNECTED' ? 'ai' : tone(h.llm.status)}>{h.llm.status}</Pill>}>
        <dl className="p-2.5">
          <KV k="제공자 / 모델 (요청값)">{h.llm.provider ?? '—'} / {h.llm.model_name ?? '—'}</KV>
          <KV k="모델 식별 근거" t="mute">{h.llm.model_identity_basis ?? '—'}</KV>
          <KV k="호출 / 유효">{h.llm.calls ?? 0} / {h.llm.valid_calls ?? 0}건</KV>
          <KV k="마지막 호출">{kstTime(h.llm.last_call_at)} KST · {koCode(h.llm.last_status)}</KV>
          <KV k="위험 엔진"><Pill>{h.risk.status}</Pill></KV>
          <KV k="포지션 / 대기 주문">{h.risk.engine_state?.position ?? '—'} / {h.risk.engine_state?.pending ? '있음' : '없음'}</KV>
          <KV k="대사 / 소유권 확인">{h.risk.engine_state?.reconciled ? '완료' : '미완료'} / {h.risk.engine_state?.ownership_ok ? '정상' : '확인 필요'}</KV>
          <KV k="당일 진입 / 당일 손익">{h.risk.engine_state?.entries_today ?? '—'} / {h.risk.engine_state?.day_pnl ?? '—'}</KV>
        </dl>
        <Source>터미널은 모델을 직접 호출하지 않습니다. 가장 최근의 모델 호출 기록으로 판단한 상태입니다.</Source>
      </Panel>

      <Panel title="지연 시간 — 측정한 값만 표시" className="lg:col-span-2">
        <table className="grid-table">
          <thead><tr><th>구간</th><th className="r">중앙값</th><th className="r">95%</th><th className="r">표본</th><th>정의</th></tr></thead>
          <tbody>
            <Lat k="NH 원천 → 수집기 (6BZ26)" l={h.latency['6BZ26']} />
            <Lat k="NH 원천 → 수집기 (M6BZ26)" l={h.latency['M6BZ26']} />
            <Lat k="수집기 → 터미널 백엔드" l={h.latency.backend_processing} />
            <Lat k="LLM 결정" l={llm} />
            <Lat k="Quant 신호" l={null} />
            <Lat k="주문 제출 / 확인" l={null} />
            <tr>
              <td>백엔드 발행 → 브라우저</td>
              <td className="num r">{ms(s.uiLatencyMs)}</td><td className="num r">—</td><td className="num r">최근</td>
              <td className="text-mute">마지막 스트림 이벤트의 브라우저 수신 시각 − 서버 발행 시각</td>
            </tr>
          </tbody>
        </table>
        <Source>시각 쌍이 없는 구간은 0 ms가 아니라 &quot;측정 안 함&quot;으로 표시</Source>
      </Panel>

      <Panel title="터미널 스트림">
        <dl className="p-2.5">
          <KV k="스트림 상태">{koCode(s.conn)}</KV>
          <KV k="마지막 순번 (브라우저 / 서버)">{s.lastSeq} / {h.terminal.bus.seq}</KV>
          <KV k="재연결 (이 탭)">{s.reconnects}</KV>
          <KV k="버린 중복 이벤트">{s.duplicatesDropped}</KV>
          <KV k="서버 중복 제거 (uid)">{h.terminal.bus.deduplicated}</KV>
          <KV k="마지막 파일 확인">{kstTime(h.terminal.last_poll_at, true)} · {ms(h.terminal.last_poll_ms)}</KV>
          <KV k="시세 파일 읽은 위치">{h.terminal.tick_file_offset?.toLocaleString()} B</KV>
          <KV k="잘못된 줄 / 읽기 오류">{h.terminal.bad_lines} / {h.terminal.read_errors.length}</KV>
        </dl>
      </Panel>

      <Panel title="NH 스트림 수신 건수 (엔진)">
        <table className="grid-table">
          <tbody>
            {Object.entries<any>(es.stream_counts ?? {}).map(([k, v]) => (
              <tr key={k}><td className="num">{k}</td><td className="num r">{Number(v).toLocaleString()}</td></tr>
            ))}
            {Object.entries<any>(h.terminal.counts ?? {}).map(([k, v]) => (
              <tr key={`t-${k}`}><td className="num text-mute">터미널 · {k}</td><td className="num r">{Number(v).toLocaleString()}</td></tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel title="NH 스트림 연결 기록">
        <table className="grid-table">
          <thead><tr><th>시각 KST</th><th>상태</th></tr></thead>
          <tbody>
            {[...h.connections].reverse().map((c: any, i: number) => (
              <tr key={i}><td className="num">{kstTime(c.at, true)}</td><td><Pill t={c.connected ? 'pos' : 'neg'}>{c.connected ? 'CONNECTED' : 'DISCONNECTED'}</Pill></td></tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel title="분봉 품질 (엔진)">
        <table className="grid-table">
          <thead><tr><th>분 KST</th><th>종목</th><th>상태</th></tr></thead>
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
