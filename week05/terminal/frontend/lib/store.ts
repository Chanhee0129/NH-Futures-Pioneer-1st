'use client';
import { create } from 'zustand';

export type Conn = 'CONNECTING' | 'LIVE' | 'RECONNECTING' | 'BACKEND_DOWN' | 'OFFLINE';

export interface Tick {
  instrument: string;
  event_type: 'TRADE' | 'QUOTE';
  bid: number | null;
  ask: number | null;
  last: number | null;
  bid_size: number | null;
  ask_size: number | null;
  volume: number | null;
  event_time_utc: string | null;
  received_at_utc: string;
  source_age_ms: number | null;
  depth?: { bid: number | null; bid_size: number | null; ask: number | null; ask_size: number | null }[];
}

export interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  instrument: string;
  engine_confirmed?: boolean;
  engine_invalidated?: boolean;
}

type CandleListener = (c: Candle) => void;
const candleListeners = new Set<CandleListener>();
export const candleBus = {
  emit: (c: Candle) => candleListeners.forEach((l) => l(c)),
  subscribe: (l: CandleListener) => {
    candleListeners.add(l);
    return () => {
      candleListeners.delete(l);
    };
  },
};

interface TerminalState {
  conn: Conn;
  lastSeq: number;
  lastSyncAt: number | null;
  uiLatencyMs: number | null;
  reconnects: number;
  duplicatesDropped: number;
  quotes: Record<string, Tick>;
  trades: Record<string, Tick>;
  health: any | null;
  instrument: string;
  interval: '1m' | '5m' | '15m';
  inspectId: string | null;
  set: (p: Partial<TerminalState>) => void;
  onTick: (t: Tick) => void;
}

export const useTerminal = create<TerminalState>((set) => ({
  conn: 'CONNECTING',
  lastSeq: 0,
  lastSyncAt: null,
  uiLatencyMs: null,
  reconnects: 0,
  duplicatesDropped: 0,
  quotes: {},
  trades: {},
  health: null,
  instrument: '6BZ26',
  interval: '1m',
  inspectId: null,
  set: (p) => set(p),
  onTick: (t) =>
    set((s) =>
      t.event_type === 'QUOTE'
        ? { quotes: { ...s.quotes, [t.instrument]: t } }
        : { trades: { ...s.trades, [t.instrument]: t } },
    ),
}));
