'use client';
import { useEffect } from 'react';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { api } from './api';
import { candleBus, useTerminal } from './store';

/** Which REST snapshots a server event makes stale. The browser never derives trading state itself. */
const INVALIDATES: Record<string, string[]> = {
  llm_decision: ['decisions', 'decision', 'strategies', 'status', 'replay', 'evidence', 'theses', 'research'],
  risk_decision: ['decisions', 'decision', 'risk-events'],
  quant_signal: ['signals', 'strategies'],
  order_update: ['orders', 'decisions', 'decision', 'positions'],
  fill_update: ['fills', 'orders', 'decisions', 'decision', 'positions', 'pnl'],
  position_update: ['positions', 'risk-events'],
  pnl_update: ['pnl'],
  economic_event: ['events'],
  thesis_update: ['theses'],
};

const CHANNELS = [
  'market_tick', 'candle_update', 'economic_event', 'quant_signal', 'thesis_update', 'llm_decision',
  'risk_decision', 'order_update', 'fill_update', 'position_update', 'pnl_update', 'system_health',
];

function connect(qc: QueryClient, onClosed: () => void): EventSource {
  const { lastSeq } = useTerminal.getState();
  // First connection starts at the snapshot's sequence; reconnects resume from the last seen event
  // (EventSource also sends Last-Event-ID by itself on automatic retries).
  const es = new EventSource(`/api/stream?cursor=${lastSeq}`);
  const st = useTerminal.getState;

  es.addEventListener('hello', () => st().set({ conn: 'LIVE', lastSyncAt: Date.now() }));
  es.addEventListener('heartbeat', () => st().set({ conn: 'LIVE', lastSyncAt: Date.now() }));
  es.addEventListener('resync', (ev) => {
    const d = JSON.parse((ev as MessageEvent).data);
    st().set({ lastSeq: d.seq, lastSyncAt: Date.now() });
    qc.invalidateQueries(); // history gap: reload every snapshot from the server
  });

  for (const channel of CHANNELS) {
    es.addEventListener(channel, (ev) => {
      const e = JSON.parse((ev as MessageEvent).data);
      const s = st();
      if (e.seq <= s.lastSeq) {
        s.set({ duplicatesDropped: s.duplicatesDropped + 1 });
        return;
      }
      s.set({
        lastSeq: e.seq,
        lastSyncAt: Date.now(),
        conn: 'LIVE',
        uiLatencyMs: Math.max(0, Date.now() - new Date(e.published_at).getTime()),
      });
      if (channel === 'market_tick') s.onTick(e.payload);
      else if (channel === 'candle_update') candleBus.emit(e.payload);
      else if (channel === 'system_health') s.set({ health: e.payload });
      for (const key of INVALIDATES[channel] ?? []) qc.invalidateQueries({ queryKey: [key] });
    });
  }

  es.onerror = () => {
    const s = st();
    if (es.readyState === EventSource.CLOSED) {
      s.set({ conn: 'BACKEND_DOWN' });
      onClosed();
    } else {
      s.set({ conn: 'RECONNECTING', reconnects: s.reconnects + 1 });
    }
  };
  return es;
}

/** Mounted once. Loads the REST snapshot cursor first, then attaches the event stream. */
export function useTerminalStream() {
  const qc = useQueryClient();
  useEffect(() => {
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const start = async (fresh: boolean) => {
      if (stopped) return;
      try {
        if (fresh || useTerminal.getState().lastSeq === 0) {
          const status = await api<any>('/status');
          useTerminal.getState().set({ lastSeq: status.data.stream_seq, lastSyncAt: Date.now() });
          // seed last quote/trade from the snapshot so quiet instruments are not blank until their next tick
          const snap = await api<any>('/market/snapshot').catch(() => null);
          for (const row of snap?.data?.instruments ?? []) {
            if (row.quote) useTerminal.getState().onTick(row.quote);
            if (row.last_trade) useTerminal.getState().onTick(row.last_trade);
          }
        }
        es = connect(qc, () => {
          es?.close();
          timer = setTimeout(() => start(false), 2000);
        });
      } catch {
        useTerminal.getState().set({ conn: 'BACKEND_DOWN' });
        timer = setTimeout(() => start(false), 2000);
      }
    };
    start(true);

    // Browser went offline, or the connection is half-open (server heartbeats every 10 s):
    // drop it and resume from the last sequence number we processed.
    const restart = () => {
      es?.close();
      if (timer) clearTimeout(timer);
      useTerminal.getState().set({ conn: 'RECONNECTING', reconnects: useTerminal.getState().reconnects + 1 });
      timer = setTimeout(() => start(false), 500);
    };
    const offline = () => {
      es?.close();
      if (timer) clearTimeout(timer);
      useTerminal.getState().set({ conn: 'OFFLINE' });
    };
    const online = () => restart();
    window.addEventListener('offline', offline);
    window.addEventListener('online', online);
    const watchdog = setInterval(() => {
      const { lastSyncAt, conn } = useTerminal.getState();
      if (conn === 'LIVE' && navigator.onLine && lastSyncAt && Date.now() - lastSyncAt > 25_000) restart();
    }, 5_000);

    return () => {
      stopped = true;
      es?.close();
      if (timer) clearTimeout(timer);
      clearInterval(watchdog);
      window.removeEventListener('offline', offline);
      window.removeEventListener('online', online);
    };
  }, [qc]);
}
