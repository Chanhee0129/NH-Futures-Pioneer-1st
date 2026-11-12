import { useEffect, useState } from "react";
import { loadReplay, type ReplayData } from "./data/schema";
import { StoreProvider, useStore } from "./state/store";
import { DashboardHeader } from "./components/DashboardHeader";
import { KPIBar } from "./components/KPIBar";
import { StrategyThesis } from "./components/StrategyThesis";
import { HybridDecisionGraph } from "./components/HybridDecisionGraph";
import { DecisionTimeline } from "./components/DecisionTimeline";
import { ReasoningInspector } from "./components/ReasoningInspector";
import { OutcomeComparison } from "./components/OutcomeComparison";
import { AuditTerminal, JsonDrawer } from "./components/AuditTerminal";

export function Dashboard() {
  return (
    <div className="app backdrop">
      <DashboardHeader />
      <KPIBar />
      <div className="main-grid">
        <StrategyThesis />
        <div className="flex min-h-0 min-w-0 flex-col gap-2">
          <HybridDecisionGraph />
          <DecisionTimeline />
        </div>
        <div className="flex min-h-0 min-w-0 flex-col gap-2">
          <ReasoningInspector />
          <OutcomeComparison />
        </div>
      </div>
      <AuditTerminal />
      <JsonDrawer />
    </div>
  );
}

/** URL 의 ?trade=T8 로 초기 선택을 지정 (없으면 데이터에서 고른 대표 거래) */
function InitialSelection({ label }: { label: string | null }) {
  const { data, dispatch } = useStore();
  useEffect(() => {
    const trade = label ? data.trades.find((t) => t.label === label.toUpperCase()) : null;
    if (trade) dispatch({ type: "SELECT_TRADE", id: trade.id });
  }, [label, data, dispatch]);
  return null;
}

function useStageScale(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const update = () => {
      const scale = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
      document.documentElement.style.setProperty("--stage-scale", String(scale));
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [enabled]);
}

/** 일반 모드: 창 폭이 설계 폭(1840px)보다 좁으면 전체 레이아웃을 비례 축소 */
function useFitZoom(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const update = () => {
      const zoom = Math.min(1, window.innerWidth / 1840);
      const root = document.documentElement.style;
      root.setProperty("--app-zoom", String(zoom));
      root.setProperty("--app-height", `${Math.round(window.innerHeight / zoom)}px`);
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [enabled]);
}

export default function App() {
  const params = new URLSearchParams(window.location.search);
  const presentation = params.get("mode") === "presentation";
  const isStatic = params.get("static") === "1";
  const day = params.get("day");
  const [data, setData] = useState<ReplayData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useStageScale(presentation);
  useFitZoom(!presentation);

  useEffect(() => {
    loadReplay()
      .then(setData)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  if (error)
    return (
      <div className="backdrop flex h-full flex-col items-center justify-center gap-2" data-testid="load-error">
        <div className="label !text-red">DATA NOT AVAILABLE</div>
        <div className="mono max-w-[720px] text-center text-[12px] text-mute">{error}</div>
        <div className="mono text-[11px] text-dim">python week03/dashboard/scripts/build_data.py 로 replay.json 을 생성하세요.</div>
      </div>
    );
  if (!data)
    return (
      <div className="backdrop flex h-full items-center justify-center">
        <span className="label">LOADING RECORDED DATA…</span>
      </div>
    );

  const body = (
    <StoreProvider data={data} presentation={presentation} initialDay={day && data.trades.some((t) => t.day === day) ? day : "ALL"}>
      <InitialSelection label={params.get("trade")} />
      <Dashboard />
    </StoreProvider>
  );

  return presentation ? (
    <div className={`stage-wrap ${isStatic ? "static" : ""}`}>
      <div className="stage" data-testid="stage">
        {body}
      </div>
    </div>
  ) : (
    <div className={`normal-root ${isStatic ? "static" : ""}`}>{body}</div>
  );
}
