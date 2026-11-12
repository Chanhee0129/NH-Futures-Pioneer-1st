import { useCallback, useEffect, useState } from "react";
import { loadReplay, type ReplayData } from "./data/schema";
import { StoreProvider, useStore } from "./state/store";
import { AppHeader, ReloadContext } from "./components/AppHeader";
import { SideNav } from "./components/SideNav";
import { ActivityTimeline } from "./components/ActivityTimeline";
import { EventDetailPanel } from "./components/EventDetailPanel";
import { CenterPane } from "./components/HybridReview";

function useMediaQuery(query: string) {
  const get = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [match, setMatch] = useState(get);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(query);
    const on = () => setMatch(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [query]);
  return match;
}

/** EventExplorerPage: 좌측 필터 · 중앙 이벤트 로그 · 우측 상세 */
export function EventExplorerPage() {
  const { selected, presentation } = useStore();
  const narrow = useMediaQuery("(max-width: 1279px)") && !presentation;
  const [drawer, setDrawer] = useState(false);
  useEffect(() => {
    if (narrow && selected) setDrawer(true);
  }, [narrow, selected]);

  if (presentation)
    // 발표 모드: 필터·타임라인 축소, 로그 8행 + 실제 실행 관계 | 판단 근거
    return (
      <div className="app">
        <AppHeader />
        <div className="px-4">
          <ActivityTimeline compact />
        </div>
        <div className="grid min-h-0 grid-cols-[minmax(0,47fr)_minmax(0,53fr)] gap-3 px-4 pb-3" data-testid="presentation-layout">
          <CenterPane compact />
          <EventDetailPanel variant="presentation" />
        </div>
      </div>
    );

  return (
    <div className="app">
      <AppHeader />
      <div className="px-4">
        <ActivityTimeline />
      </div>
      <div className="workspace">
        <SideNav />
        <CenterPane />
        {!narrow && <EventDetailPanel />}
      </div>
      {narrow && drawer && (
        <div className="fixed inset-0 z-50 flex justify-end bg-[#111a32]/30" onClick={() => setDrawer(false)} data-testid="drawer">
          <div className="h-full w-[min(760px,94vw)] overflow-auto bg-bg p-3 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <EventDetailPanel onClose={() => setDrawer(false)} />
          </div>
        </div>
      )}
    </div>
  );
}

function useStageScale(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const update = () => document.documentElement.style.setProperty("--stage-scale", String(Math.min(window.innerWidth / 1920, window.innerHeight / 1080)));
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [enabled]);
}

export default function App() {
  const presentation = new URLSearchParams(window.location.search).get("mode") === "presentation";
  const [data, setData] = useState<ReplayData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [version, setVersion] = useState(0);
  useStageScale(presentation);

  const reload = useCallback(() => {
    setLoading(true);
    loadReplay()
      .then((d) => {
        setData(d);
        setError(null);
        setVersion((v) => v + 1);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, []);
  useEffect(reload, [reload]);

  if (error && !data)
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2" data-testid="load-error">
        <div className="text-[15px] font-bold text-veto">DATA NOT AVAILABLE</div>
        <div className="mono max-w-[720px] text-center text-[12.5px] text-mute">{error}</div>
        <div className="text-[12.5px] text-mute">python week03/dashboard/scripts/build_data.py 로 replay.json 을 생성하세요.</div>
      </div>
    );
  if (!data)
    return (
      <div className="flex h-full items-center justify-center text-mute">
        <span className="eyebrow">Loading recorded data…</span>
      </div>
    );

  const page = (
    <ReloadContext.Provider value={{ reload, loading }}>
      <StoreProvider key={version} data={data} presentation={presentation}>
        <EventExplorerPage />
      </StoreProvider>
    </ReloadContext.Provider>
  );
  return presentation ? (
    <div className="stage-wrap">
      <div className="stage" data-testid="stage">
        {page}
      </div>
    </div>
  ) : (
    page
  );
}
