'use client';
import { useMemo } from 'react';
import { Group, Panel as RPanel, Separator, useDefaultLayout } from 'react-resizable-panels';
import { Blotter } from '@/components/Blotter';
import { EventMonitor, ExecutionMonitor, LlmDecisionCard, StrategySignals } from '@/components/CockpitPanels';
import { MarketChart } from '@/components/MarketChart';
import { DataState, Panel } from '@/components/ui';
import { useApi } from '@/lib/api';
import { layoutStorage, useIsDesktop } from '@/lib/hooks';
import { buildEventLines, buildLevels, buildMarkers } from '@/lib/markers';
import { useTerminal } from '@/lib/store';

function LiveChart() {
  const instrument = useTerminal((s) => s.instrument);
  const interval = useTerminal((s) => s.interval);
  const set = useTerminal((s) => s.set);
  const candles = useApi<any[]>('candles', `/market/candles?instrument=${instrument}&interval=${interval}`, {
    refetchInterval: interval === '1m' ? 30000 : 10000,
  });
  const decisions = useApi<any[]>('decisions', '/decisions');
  const signals = useApi<any[]>('signals', '/signals');
  const orders = useApi<any>('orders', '/orders');
  const fills = useApi<any>('fills', '/fills');
  const events = useApi<any>('events', '/events');
  const positions = useApi<any>('positions', '/positions');

  const markers = useMemo(
    () => buildMarkers(decisions.data?.data, signals.data?.data, orders.data?.data?.orders, fills.data?.data?.fills),
    [decisions.data, signals.data, orders.data, fills.data],
  );
  const vlines = useMemo(() => buildEventLines(events.data?.data?.live), [events.data]);
  const levels = useMemo(
    () => (instrument === 'M6BZ26' ? buildLevels(positions.data?.data?.positions?.[0], 0.0001, (signals.data?.data ?? []).slice(-1)[0]) : []),
    [positions.data, signals.data, instrument],
  );
  const rows = candles.data?.data ?? [];
  const quoteLine = (candles.data as any)?.quote_line ?? [];

  return (
    <Panel title="Live Market Chart" className="h-full" bodyClass="!overflow-hidden" testId="chart-panel">
      {candles.isLoading || (candles.isError && !candles.data) ? (
        <DataState loading={candles.isLoading} error={candles.isError ? candles.error : null} />
      ) : (
        <MarketChart
          instrument={instrument}
          interval={interval}
          candles={rows}
          quoteLine={quoteLine}
          markers={markers}
          vlines={vlines}
          levels={levels}
          live
          status={candles.data?.status}
          sourceNote="NH WS FA trades → 1m candles (no interpolation) · FB quote mid"
          onInterval={(i) => set({ interval: i })}
        />
      )}
    </Panel>
  );
}

export default function Cockpit() {
  const desktop = useIsDesktop();
  const layout = useDefaultLayout({ id: 'thesis-cockpit-v1', storage: layoutStorage });
  const right = useDefaultLayout({ id: 'thesis-cockpit-right-v1', storage: layoutStorage });

  if (desktop === false) {
    // Mobile priority: connection (top bar) → chart → LLM decision → risk/position → signals → events
    return (
      <div className="flex flex-col gap-1.5 p-1.5" data-testid="cockpit-mobile">
        <div className="h-[46dvh] min-h-[300px]"><LiveChart /></div>
        <LlmDecisionCard />
        <ExecutionMonitor />
        <StrategySignals />
        <EventMonitor />
        <section className="flex h-[340px] flex-col rounded-sm border border-line bg-panel" data-testid="dock">
          <Blotter />
        </section>
      </div>
    );
  }

  return (
    <Group orientation="horizontal" className="h-full p-1" defaultLayout={layout.defaultLayout} onLayoutChanged={layout.onLayoutChanged} data-testid="cockpit">
      <RPanel id="left" defaultSize="20%" minSize="14%" collapsible className="min-w-0">
        <div className="h-full [&>section]:h-full"><EventMonitor /></div>
      </RPanel>
      <Separator className="w-1" />
      <RPanel id="center" defaultSize="50%" minSize="30%" className="min-w-0">
        <LiveChart />
      </RPanel>
      <Separator className="w-1" />
      <RPanel id="right" defaultSize="30%" minSize="20%" collapsible className="min-w-0">
        <Group orientation="vertical" className="h-full" defaultLayout={right.defaultLayout} onLayoutChanged={right.onLayoutChanged}>
          <RPanel id="signals" defaultSize="27%" minSize="10%" className="min-h-0"><div className="h-full [&>section]:h-full"><StrategySignals /></div></RPanel>
          <Separator className="h-1" />
          <RPanel id="llm" defaultSize="43%" minSize="15%" className="min-h-0"><div className="h-full [&>section]:h-full"><LlmDecisionCard /></div></RPanel>
          <Separator className="h-1" />
          <RPanel id="exec" defaultSize="30%" minSize="10%" className="min-h-0"><div className="h-full [&>section]:h-full"><ExecutionMonitor /></div></RPanel>
        </Group>
      </RPanel>
    </Group>
  );
}
