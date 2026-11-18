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
import { Blotter } from './Blotter';
import { DecisionInspector } from './DecisionInspector';
import { Dot, Pill } from './ui';

const NAV = [
  { href: '/', label: 'Trading Cockpit', short: 'Cockpit', icon: LayoutDashboard },
  { href: '/thesis', label: 'Thesis Board', short: 'Thesis', icon: BookOpenText },
  { href: '/replay', label: 'Decision Replay', short: 'Replay', icon: History },
  { href: '/research', label: 'Strategy Research', short: 'Research', icon: FlaskConical },
  { href: '/evidence', label: 'Evidence Library', short: 'Evidence', icon: Network },
  { href: '/health', label: 'System Health', short: 'Health', icon: HeartPulse },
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
          <select aria-label="Selected instrument" value={s.instrument} onChange={(e) => s.set({ instrument: e.target.value })} className="num bg-transparent text-[11.5px] text-ink outline-none">
            <option value="6BZ26">6BZ26</option>
            <option value="M6BZ26">M6BZ26</option>
          </select>
          <span className="num text-[11px] text-mute">{now ? kstTime(now.toISOString()) : ''}</span>
        </div>
        <div className="grid grid-cols-4 border-t border-line">
          <div className={cell}><span className={lab}>NH feed</span><span className={`num truncate text-[11px] ${toneText[tone(feedStatus)]}`} data-testid="feed-status">{feedStatus}</span></div>
          <div className={cell}><span className={lab}>LLM</span><span className={`num truncate text-[11px] ${llm?.status === 'CONNECTED' ? 'text-ai' : toneText[tone(llm?.status)]}`} data-testid="llm-status">{llm?.status ?? '—'}</span></div>
          <div className={cell}><span className={lab}>Risk</span><span className={`num truncate text-[11px] ${toneText[tone(risk?.status)]}`}>{risk?.status ?? '—'}</span></div>
          <div className={cell} title={`stream seq ${s.lastSeq} · reconnects ${s.reconnects}`}><span className={lab}>Sync</span><span className={`num truncate text-[11px] ${s.conn === 'LIVE' ? '' : toneText[tone(s.conn)]}`}><span data-testid="stream-conn">{s.conn}</span>{syncAge === null ? '' : ` ${syncAge}s`}</span></div>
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
          <div className="hidden text-[9.5px] tracking-wide text-mute xl:block">Agentic Trading Decision &amp; Execution Workstation</div>
        </div>
      </div>
      <Stat label="Strategy">{d?.active_strategy ?? '—'}</Stat>
      <Stat label="Instrument">
        <select
          aria-label="Selected instrument"
          value={s.instrument}
          onChange={(e) => s.set({ instrument: e.target.value })}
          className="num cursor-pointer bg-transparent text-[11.5px] text-ink outline-none"
        >
          <option value="6BZ26">6BZ26</option>
          <option value="M6BZ26">M6BZ26</option>
        </select>
      </Stat>
      <Stat label="Account" title={d?.account?.note}>
        <Pill t="warn">DEMO</Pill>
        <span className="text-mute">read-only</span>
      </Stat>
      <Stat label="NH Feed" title={`session ${feed?.session ?? '—'} · last message ${kstTime(feed?.last_market_message_at)} KST`}>
        <Dot t={tone(feedStatus)} />
        <span className={toneText[tone(feedStatus)]} data-testid="feed-status">{feedStatus}</span>
        {feed?.age_s != null && !backendDown && <span className="text-mute">{feed.age_s.toFixed(0)}s</span>}
      </Stat>
      <Stat label="Data age p50" title={lat?.definition ?? 'No latency sample for this instrument yet'}>
        {lat ? ms(lat.p50_ms) : 'not measured'}
      </Stat>
      <Stat label="LLM" title={llm?.reason ?? llm?.basis}>
        <Dot t={llm?.status === 'CONNECTED' ? 'ai' : tone(llm?.status)} />
        <span className={llm?.status === 'CONNECTED' ? 'text-ai' : toneText[tone(llm?.status)]} data-testid="llm-status">
          {llm?.status ?? '—'}
        </span>
      </Stat>
      <Stat label="Risk" title="Engine journal: reconciled / blocked">
        <span className={toneText[tone(risk?.status)]}>{risk?.status ?? '—'}</span>
      </Stat>
      <Stat label="NH Account" title={d?.account?.note}>
        <span className="text-mute">{d?.account?.nh_account_snapshot ?? '—'}</span>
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
      <Stat label="Last sync" title={`stream seq ${s.lastSeq} · reconnects ${s.reconnects} · UI update ${ms(s.uiLatencyMs)}`}>
        <Dot t={s.conn === 'LIVE' ? 'pos' : s.conn === 'BACKEND_DOWN' ? 'neg' : 'warn'} />
        <span className={s.conn === 'LIVE' ? '' : toneText[tone(s.conn)]} data-testid="stream-conn">{s.conn}</span>
        <span className="text-mute">{syncAge === null ? '' : `${syncAge}s`}</span>
      </Stat>
    </header>
  );
}

function SampleBanner() {
  const status = useApi<any>('status', '/status');
  if (!status.data?.data?.sample_data) return null;
  return (
    <div data-testid="sample-banner" className="num shrink-0 border-b border-warn/50 bg-warn/15 px-3 py-1 text-center text-[11.5px] font-semibold tracking-[0.2em] text-warn">
      SAMPLE DATA — test fixture, not NH market data and not real decisions
    </div>
  );
}

function BackendBanner() {
  const conn = useTerminal((s) => s.conn);
  if (conn === 'OFFLINE')
    return (
      <div role="alert" className="shrink-0 border-b border-warn/50 bg-warn/10 px-3 py-1 text-[11.5px] text-warn">
        <span className="num font-semibold">OFFLINE</span> — this browser has no network. Values on screen are the last received. The
        stream resumes from the last event when the connection returns.
      </div>
    );
  if (conn !== 'BACKEND_DOWN') return null;
  return (
    <div role="alert" className="shrink-0 border-b border-neg/50 bg-neg/10 px-3 py-1 text-[11.5px] text-neg">
      <span className="num font-semibold">BACKEND_DOWN</span> — the terminal backend is unreachable; values on screen are the last
      received and may be out of date. Retrying every 2 s. The trading engine is a separate process and is not affected.
    </div>
  );
}

function Dock({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <div className="flex h-full min-h-0 flex-col border-t border-line bg-panel" data-testid="dock">
      <Blotter
        right={
          <button onClick={onToggle} aria-label={open ? 'Collapse dock' : 'Expand dock'} className="px-1.5 text-mute hover:text-ink">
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
  const [dockOpen, setDockOpen] = useState(true);
  const layout = useDefaultLayout({ id: 'thesis-shell-v2', storage: layoutStorage });

  if (desktop === null) return <div className="h-dvh bg-bg" />;

  if (!desktop) {
    return (
      <div className="flex h-dvh flex-col">
        <TopBar compact />
        <SampleBanner />
        <BackendBanner />
        <main className="min-h-0 flex-1 overflow-y-auto" data-testid="main">{children}</main>
        <nav className="flex h-12 shrink-0 border-t border-line bg-bg2" aria-label="Primary">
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
        <nav className="flex w-[52px] shrink-0 flex-col items-stretch gap-0.5 border-r border-line bg-bg2 py-1.5 2xl:w-[168px]" aria-label="Primary">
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
