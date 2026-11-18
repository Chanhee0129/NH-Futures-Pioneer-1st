'use client';
import clsx from 'clsx';
import { Activity, BookOpenText, ChevronDown, ChevronUp, FlaskConical, HeartPulse, History, LayoutDashboard, Network } from 'lucide-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useState, type ReactNode } from 'react';
import { Group, Panel as RPanel, Separator, useDefaultLayout } from 'react-resizable-panels';
import { useApi } from '@/lib/api';
import { kstTime, ms, tone, toneText, utcTime } from '@/lib/format';
import { layoutStorage, useIsDesktop, useNow } from '@/lib/hooks';
import { useTerminal } from '@/lib/store';
import { useTerminalStream } from '@/lib/stream';
import { koCode, koText } from '@/lib/ko';
import { Blotter } from './Blotter';
import { DecisionInspector } from './DecisionInspector';
import { Dot, Pill } from './ui';

const NAV = [
  { href: '/', label: '트레이딩 콕핏', short: '콕핏', icon: LayoutDashboard },
  { href: '/thesis', label: 'Thesis 보드', short: 'Thesis', icon: BookOpenText },
  { href: '/replay', label: '결정 재현', short: '재현', icon: History },
  { href: '/research', label: '전략 연구', short: '연구', icon: FlaskConical },
  { href: '/evidence', label: '근거 라이브러리', short: '근거', icon: Network },
  { href: '/health', label: '시스템 상태', short: '상태', icon: HeartPulse },
];

function Stat({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return (
    <div className="flex h-full shrink-0 flex-col justify-center border-l border-line px-2.5" title={title}>
      <span className="text-[9.5px] uppercase tracking-[0.1em] text-mute">{label}</span>
      <span className="num flex items-center gap-1.5 text-[11.5px] leading-4">{children}</span>
    </div>
  );
}

function TopBar({ compact = false }: { compact?: boolean }) {
  const status = useApi<any>('status', '/status', { refetchInterval: 5000 });
  const s = useTerminal();
  const now = useNow();
  const d = status.data?.data;
  const live = s.health; // pushed by the stream; falls back to the REST snapshot
  const feed = live?.feed ?? d?.feed;
  const llm = live?.llm ?? d?.llm;
  const risk = live?.risk ?? d?.risk;
  const lat = (live?.latency ?? d?.latency)?.[s.instrument];
  const backendDown = s.conn === 'BACKEND_DOWN' || (status.isError && !d);
  const feedStatus = backendDown ? 'BACKEND_DOWN' : feed?.status ?? 'CONNECTING';
  const syncAge = s.lastSyncAt && now ? Math.max(0, Math.round((now.getTime() - s.lastSyncAt) / 1000)) : null;

  if (compact) {
    // Phone: connection state first, always visible without horizontal scrolling.
    const cell = 'flex min-w-0 flex-col border-l border-line px-2 py-1 first:border-l-0';
    const lab = 'text-[9px] uppercase tracking-[0.08em] text-mute';
    return (
      <header className="shrink-0 border-b border-line bg-bg2" data-testid="topbar">
        <div className="flex h-9 items-center gap-2 px-2.5">
          <Activity size={14} className="text-ai" aria-hidden />
          <span className="text-[12px] font-semibold tracking-[0.12em]">THESIS TERMINAL</span>
          <Pill t="warn">DEMO</Pill>
          <div className="flex-1" />
          <select aria-label="선택 상품" value={s.instrument} onChange={(e) => s.set({ instrument: e.target.value })} className="num bg-transparent text-[11.5px] text-ink outline-none">
            <option value="6BZ26">6BZ26</option>
            <option value="M6BZ26">M6BZ26</option>
          </select>
          <span className="num text-[11px] text-mute">{now ? kstTime(now.toISOString()) : ''}</span>
        </div>
        <div className="grid grid-cols-4 border-t border-line">
          <div className={cell}><span className={lab}>NH 시세</span><span className={`num truncate text-[11px] ${toneText[tone(feedStatus)]}`} data-testid="feed-status" data-state={feedStatus}>{koCode(feedStatus)}</span></div>
          <div className={cell}><span className={lab}>LLM</span><span className={`num truncate text-[11px] ${llm?.status === 'CONNECTED' ? 'text-ai' : toneText[tone(llm?.status)]}`} data-testid="llm-status" data-state={llm?.status}>{koCode(llm?.status)}</span></div>
          <div className={cell}><span className={lab}>위험관리</span><span className={`num truncate text-[11px] ${toneText[tone(risk?.status)]}`}>{koCode(risk?.status)}</span></div>
          <div className={cell} title={`스트림 순번 ${s.lastSeq} · 재연결 ${s.reconnects}회`}><span className={lab}>동기화</span><span className={`num truncate text-[11px] ${s.conn === 'LIVE' ? '' : toneText[tone(s.conn)]}`}><span data-testid="stream-conn" data-state={s.conn}>{koCode(s.conn)}</span>{syncAge === null ? '' : ` ${syncAge}초`}</span></div>
        </div>
      </header>
    );
  }

  return (
    <header className="flex h-11 shrink-0 items-stretch overflow-x-auto border-b border-line bg-bg2" data-testid="topbar">
      <div className="flex shrink-0 items-center gap-2 px-3">
        <Activity size={15} className="text-ai" aria-hidden />
        <div className="leading-tight">
          <div className="text-[12.5px] font-semibold tracking-[0.14em]">THESIS TERMINAL</div>
          <div className="hidden text-[9.5px] tracking-wide text-mute xl:block">AI 매매 의사결정·실행 워크스테이션</div>
        </div>
      </div>
      <Stat label="전략">{d?.active_strategy ?? '—'}</Stat>
      <Stat label="상품">
        <select
          aria-label="선택 상품"
          value={s.instrument}
          onChange={(e) => s.set({ instrument: e.target.value })}
          className="num cursor-pointer bg-transparent text-[11.5px] text-ink outline-none"
        >
          <option value="6BZ26">6BZ26</option>
          <option value="M6BZ26">M6BZ26</option>
        </select>
      </Stat>
      <Stat label="계좌" title="터미널은 NH에 로그인하지 않습니다. 엔진은 NH를 시세 수신에만 쓰고 주문은 가상 브로커로 처리합니다.">
        <Pill t="warn">DEMO</Pill>
        <span className="text-mute">읽기 전용</span>
      </Stat>
      <Stat label="NH 시세" title={`거래 세션 ${koCode(feed?.session)} · 마지막 수신 ${kstTime(feed?.last_market_message_at)} KST`}>
        <Dot t={tone(feedStatus)} />
        <span className={toneText[tone(feedStatus)]} data-testid="feed-status" data-state={feedStatus}>{koCode(feedStatus)}</span>
        {feed?.age_s != null && !backendDown && <span className="text-mute">{feed.age_s.toFixed(0)}초</span>}
      </Stat>
      <Stat label="데이터 지연 중앙값" title={lat?.definition ? String(koText(lat.definition)) : '이 상품의 지연 표본이 아직 없습니다'}>
        {lat ? ms(lat.p50_ms) : '측정 안 함'}
      </Stat>
      <Stat label="LLM" title={String(koText(llm?.reason ?? llm?.basis ?? ''))}>
        <Dot t={llm?.status === 'CONNECTED' ? 'ai' : tone(llm?.status)} />
        <span className={llm?.status === 'CONNECTED' ? 'text-ai' : toneText[tone(llm?.status)]} data-testid="llm-status" data-state={llm?.status}>
          {koCode(llm?.status)}
        </span>
      </Stat>
      <Stat label="위험관리" title="엔진 저널 기준: 대사 완료 여부 / 진입 차단 여부">
        <span className={toneText[tone(risk?.status)]}>{koCode(risk?.status)}</span>
      </Stat>
      <Stat label="NH 계좌" title="터미널은 NH 계좌를 조회하지 않습니다">
        <span className="text-mute">{koCode(d?.account?.nh_account_snapshot)}</span>
      </Stat>
      <div className="flex-1" />
      <Stat label="KST / UTC">
        {now ? (
          <>
            {kstTime(now.toISOString())} <span className="text-mute">/ {utcTime(now)}</span>
          </>
        ) : (
          '—'
        )}
      </Stat>
      <Stat label="마지막 동기화" title={`스트림 순번 ${s.lastSeq} · 재연결 ${s.reconnects}회 · 화면 반영 ${ms(s.uiLatencyMs)}`}>
        <Dot t={s.conn === 'LIVE' ? 'pos' : s.conn === 'BACKEND_DOWN' ? 'neg' : 'warn'} />
        <span className={s.conn === 'LIVE' ? '' : toneText[tone(s.conn)]} data-testid="stream-conn" data-state={s.conn}>{koCode(s.conn)}</span>
        <span className="text-mute">{syncAge === null ? '' : `${syncAge}초`}</span>
      </Stat>
    </header>
  );
}

function SampleBanner() {
  const status = useApi<any>('status', '/status');
  if (!status.data?.data?.sample_data) return null;
  return (
    <div data-testid="sample-banner" className="num shrink-0 border-b border-warn/50 bg-warn/15 px-3 py-1 text-center text-[11.5px] font-semibold tracking-[0.2em] text-warn">
      SAMPLE DATA — 테스트용 가상 데이터입니다. NH 시세나 실제 결정이 아닙니다
    </div>
  );
}

function BackendBanner() {
  const conn = useTerminal((s) => s.conn);
  if (conn === 'OFFLINE')
    return (
      <div role="alert" className="shrink-0 border-b border-warn/50 bg-warn/10 px-3 py-1 text-[11.5px] text-warn">
        <span className="num font-semibold">오프라인</span> — 이 브라우저가 네트워크에 연결되어 있지 않습니다. 화면 값은 마지막으로 받은 값입니다.
        연결이 돌아오면 마지막 이벤트부터 이어 받습니다.
      </div>
    );
  if (conn !== 'BACKEND_DOWN') return null;
  return (
    <div role="alert" className="shrink-0 border-b border-neg/50 bg-neg/10 px-3 py-1 text-[11.5px] text-neg">
      <span className="num font-semibold">백엔드 연결 끊김</span> — 터미널 백엔드에 연결할 수 없습니다. 화면 값은 마지막으로 받은 값이라 오래됐을 수 있습니다.
      2초마다 다시 연결합니다. 거래 엔진은 별도 프로세스라 영향을 받지 않습니다.
    </div>
  );
}

function Dock({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <div className="flex h-full min-h-0 flex-col border-t border-line bg-panel" data-testid="dock">
      <Blotter
        right={
          <button onClick={onToggle} aria-label={open ? '하단 패널 접기' : '하단 패널 펼치기'} className="px-1.5 text-mute hover:text-ink">
            {open ? <ChevronDown size={14} /> : <ChevronUp size={14} />}
          </button>
        }
        collapsed={!open}
      />
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  useTerminalStream();
  const pathname = usePathname();
  const desktop = useIsDesktop();
  const bare = pathname?.startsWith('/report');
  const [dockOpen, setDockOpen] = useState(true);
  const layout = useDefaultLayout({ id: 'thesis-shell-v2', storage: layoutStorage });

  if (bare) return <>{children}</>; // report pages are rendered alone for capture
  if (desktop === null) return <div className="h-dvh bg-bg" />;

  if (!desktop) {
    return (
      <div className="flex h-dvh flex-col">
        <TopBar compact />
        <SampleBanner />
        <BackendBanner />
        <main className="min-h-0 flex-1 overflow-y-auto" data-testid="main">{children}</main>
        <nav className="flex h-12 shrink-0 border-t border-line bg-bg2" aria-label="주 메뉴">
          {NAV.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={pathname === n.href ? 'page' : undefined}
              className={clsx('flex flex-1 flex-col items-center justify-center gap-0.5 text-[9.5px]', pathname === n.href ? 'text-ink' : 'text-mute')}
            >
              <n.icon size={16} aria-hidden />
              {n.short}
            </Link>
          ))}
        </nav>
        <DecisionInspector />
      </div>
    );
  }

  return (
    <div className="flex h-dvh flex-col">
      <TopBar />
      <SampleBanner />
      <BackendBanner />
      <div className="flex min-h-0 flex-1">
        <nav className="flex w-[52px] shrink-0 flex-col items-stretch gap-0.5 border-r border-line bg-bg2 py-1.5 2xl:w-[168px]" aria-label="주 메뉴">
          {NAV.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              title={n.label}
              aria-current={pathname === n.href ? 'page' : undefined}
              className={clsx(
                'mx-1 flex h-8 items-center gap-2.5 rounded-sm px-2.5 text-[12px]',
                pathname === n.href ? 'bg-panel text-ink' : 'text-mute hover:bg-panel/60 hover:text-ink',
              )}
            >
              <n.icon size={15} className="shrink-0" aria-hidden />
              <span className="hidden truncate 2xl:inline">{n.label}</span>
            </Link>
          ))}
        </nav>
        <Group orientation="vertical" className="min-w-0 flex-1" defaultLayout={layout.defaultLayout} onLayoutChanged={layout.onLayoutChanged}>
          <RPanel id="main-pane" minSize="35%" className="min-h-0">
            <main className="h-full min-h-0 overflow-hidden" data-testid="main">{children}</main>
          </RPanel>
          {dockOpen ? (
            <>
              <Separator className="h-1" />
              <RPanel id="dock-pane" defaultSize="26%" minSize="12%" maxSize="60%">
                <Dock open onToggle={() => setDockOpen(false)} />
              </RPanel>
            </>
          ) : null}
        </Group>
      </div>
      {!dockOpen && (
        <div className="h-8 shrink-0">
          <Dock open={false} onToggle={() => setDockOpen(true)} />
        </div>
      )}
      <DecisionInspector />
    </div>
  );
}
