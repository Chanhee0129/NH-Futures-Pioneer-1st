/* Cost-aware LLM factor discovery for Korean futures (caf-1.0).
   Pages: Factor Discovery Lab (#/discovery), Financial Knowledge Graph (#/kgraph); cards for Overview, Universe,
   Backtest, Portfolio Lab, Live Trading and Research Library. Data: GET /api/cost_aware (computed results only). */
let CADATA = null;
async function caData() { if (!CADATA) CADATA = await api("/api/cost_aware").catch(() => null); return CADATA; }
const caN = (v, d = 2) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? "—" : fmt(Number(v), d));
const caP = (v, d = 0) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? "—" : fmt(Number(v) * 100, d) + "%");
const CA_CLASS = { A: "주가지수선물", B: "국채선물", C: "통화선물", D: "개별주식선물" };
const CA_GROUP = { B0: "B0 전통 팩터", B1: "B1 Paper-40", B2: "B2 Vanilla LLM", B3: "B3 Finance-aware", B4: "B4 Cost-aware", R0: "R0 무작위 대조" };
const CA_POL = { P0: "P0 매일", P1_5: "P1 5일", P1_10: "P1 10일", P1_20: "P1 20일", P2: "P2 진입·유지 버퍼", P3: "P3 비용 인식", P4: "P4 시계열 3상태" };
function caVerdictPill(v) { return pill(v || "—", /^GO/.test(v || "") ? "ok" : /CONDITIONAL|RESEARCH|LIMITED/.test(v || "") ? "warn" : "bad"); }
function caSig(v) { const x = Number(v); return Number.isNaN(x) || v === null ? "" : (x >= 0.5 ? "pos" : x < 0 ? "neg" : ""); }
const caMed = (a) => { const b = a.filter((x) => x !== null && x !== undefined && !Number.isNaN(Number(x))).map(Number).sort((x, y) => x - y); return b.length ? (b.length % 2 ? b[(b.length - 1) / 2] : (b[b.length / 2 - 1] + b[b.length / 2]) / 2) : null; };

/* ---------------------------------------------------------------- Overview */
function caOverviewCard(C) {
  const V = C.validation || [], L = V.filter((v) => ["B2", "B3", "B4"].includes(v.experiment_group));
  const val = (g) => V.filter((v) => v.experiment_group === g && v.valid === "True").length;
  const t = C.tests || {}, h2 = (t.H2 || {}).primary_net_sharpe_C3_P0_ITT || {}, vd = C.verdict || {};
  const sel = (C.selection || {}).portfolio || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#2c4366"><h3>Track 1 v2 · Cost-aware LLM Factor Discovery (국내 선물) ${caVerdictPill(vd.verdict)}</h3>
   <div class="grid g4">${kpi("생성 LLM 팩터", L.length, "B2·B3·B4 각 40 (상품군별 10) · 로컬 qwen3:8b · $0")}
   ${kpi("유효 팩터 (V1–V6)", L.filter((v) => v.valid === "True").length, `B2 ${val("B2")} · B3 ${val("B3")} · B4 ${val("B4")}`)}
   ${kpiT("H2 (B4 vs B3, 비용 후)", h2.p_one_sided === undefined ? "—" : `중앙값 차 ${caN(h2.diff)} · p=${caN(h2.p_one_sided, 3)}`, "ITT 순 Sharpe (E4·C3·P0)")}
   ${kpiT("선정 포트폴리오 (역사적 평가)", sel.net_sharpe_C3 === undefined ? "선정 없음" : `순 Sharpe ${caN(sel.net_sharpe_C3)} · 후보 ${sel.candidate ? "충족" : "미충족"}`, "walk-forward, 검증 구간만으로 선정")}</div>
   <div class="small muted" style="margin-top:6px">${esc(vd.summary || "")} NH 주문 0건 (REAL·DEMO). 역사적 평가(2023–2026)는 과거 연구에서 이미 사용된 기간이므로 독립 Test가 아닙니다.</div></div>`;
}

/* ---------------------------------------------------------------- Universe */
function caUniverseCard(C) {
  const U = C.universe || [];
  const html = `<div class="card" style="margin-bottom:12px;border-color:#2c4366"><h3>국내 금융상품 Universe (Cost-aware 연구) · ${U.length}개 상품</h3>
   <div class="toolbar"><span class="seg" id="caUg">${["A", "B", "C", "D", "기타"].map((g, i) => `<button data-g="${g}" class="${i === 0 ? "on" : ""}">${CA_CLASS[g] || "기타·중복"}</button>`).join("")}</span></div><div id="caUbody"></div>
   <div class="small muted">유동성 기준(직전 60세션 거래량 중앙값 ≥100계약, 거래대금 중앙값 ≥10억원)은 시점별로 적용. 미니 KOSPI200은 KOSPI200과 같은 기초자산이므로 연구에서 제외하고 실행 계약으로만 사용. 증거금은 조회하지 않음(NOT FOUND).</div></div>`;
  setTimeout(() => {
    const draw = (g) => {
      document.querySelectorAll("#caUg button").forEach((b) => b.classList.toggle("on", b.dataset.g === g));
      const r = U.filter((x) => (g === "기타" ? !["A", "B", "C", "D"].includes(x.study_group) : x.study_group === g));
      const el = document.getElementById("caUbody"); if (!el) return;
      el.innerHTML = `<div style="overflow-x:auto;max-height:380px"><table><tr><th>상품</th><th>유형</th><th>데이터 기간</th><th class="num">적격 세션</th><th class="num">1틱 bp</th><th class="num">수수료+1틱 bp</th><th class="num">계약 명목(원)</th><th class="num">거래량(60일 중앙)</th><th>NH</th></tr>`
        + r.map((x) => `<tr><td>${esc(x.product)}</td><td class="small">${esc(x.asset_class)}</td><td class="mono small">${esc(x.first_date || "—")} ~ ${esc(x.last_date || "—")}</td><td class="num">${caN(x.eligible_sessions, 0)}</td><td class="num">${caN(x.tick_bp_median_60d)}</td><td class="num">${caN(x.C3_bp_60d)}</td><td class="num">${caN(x.notional_krw_latest, 0)}</td><td class="num">${caN(x.volume_median_60d, 0)}</td><td class="small">${x.nh_connected_series === "True" ? pill("NH 연결", "ok") : pill("미연결", "")}</td></tr>`).join("") + `</table></div>`;
    };
    document.querySelectorAll("#caUg button").forEach((b) => b.addEventListener("click", () => draw(b.dataset.g)));
    draw("A");
  }, 0);
  return html;
}

/* ---------------------------------------------------------------- Factor Discovery Lab (page) */
async function pageDiscovery(arg) {
  setTitle("Factor Discovery Lab", "LLM이 생성한 120개 팩터와 비교군 전체 — 실패 팩터 포함, 모든 수치는 실제 계산");
  const C = await caData();
  if (!C || !(C.validation || []).length) { PAGE().innerHTML = empty("cost-aware 결과가 아직 없습니다"); return; }
  const V = C.validation, F = Object.fromEntries((C.factors || []).map((f) => [f.factor_id, f]));
  const B = (C.backtest || []), IC = Object.fromEntries((C.ic || []).map((x) => [x.factor_id, x]));
  const p0 = Object.fromEntries(B.filter((b) => b.policy === "P0").map((b) => [b.factor_id, b]));
  const p2 = Object.fromEntries(B.filter((b) => b.policy === "P2").map((b) => [b.factor_id, b]));
  PAGE().innerHTML = `<div class="card" style="margin-bottom:12px"><div class="toolbar">
    <span class="seg" id="dGrp">${["LLM", "B2", "B3", "B4", "B0", "B1", "R0", "ALL"].map((g, i) => `<button data-g="${g}" class="${i === 0 ? "on" : ""}">${g === "LLM" ? "LLM 120" : g === "ALL" ? "전체" : g}</button>`).join("")}</span>
    <span class="seg" id="dCls">${["*", "A", "B", "C", "D"].map((g, i) => `<button data-c="${g}" class="${i === 0 ? "on" : ""}">${g === "*" ? "전 상품군" : CA_CLASS[g]}</button>`).join("")}</span>
    <span class="seg" id="dVal"><button data-v="*" class="on">전체</button><button data-v="True">유효</button><button data-v="False">실패</button></span>
    <span class="small muted" id="dCnt"></span></div>
    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(420px,1fr))"><div style="overflow:auto;max-height:640px" id="dList"></div><div id="dDetail" class="small"></div></div></div>`;
  let st = { g: "LLM", c: "*", v: "*" };
  const draw = () => {
    const r = V.filter((x) => (st.g === "ALL" || (st.g === "LLM" ? ["B2", "B3", "B4"].includes(x.experiment_group) : x.experiment_group === st.g))
      && (st.c === "*" || x.class === st.c) && (st.v === "*" || String(x.valid) === st.v));
    document.getElementById("dCnt").textContent = `${r.length}개 · 유효 ${r.filter((x) => x.valid === "True").length}`;
    document.getElementById("dList").innerHTML = `<table><tr><th>ID</th><th>이름</th><th>상품군</th><th>검증</th><th class="num">Rank IC</th><th class="num">총 Sharpe P0</th><th class="num">순 Sharpe P0</th><th class="num">순 Sharpe P2</th><th class="num">회전율</th></tr>`
      + r.map((x) => { const f = F[x.factor_id] || {}, a = p0[x.factor_id] || {}, b = p2[x.factor_id] || {}, ic = IC[x.factor_id] || {};
        return `<tr class="clk" data-id="${esc(x.factor_id)}" style="cursor:pointer"><td class="mono small" style="white-space:nowrap">${esc(x.factor_id)}</td><td class="small">${esc(String(f.factor_name || "").slice(0, 34))}</td><td class="small">${esc(CA_CLASS[x.class])}</td><td>${x.valid === "True" ? pill("VALID", "ok") : pill(x.fail_stage || "FAIL", "bad")}</td>
          <td class="num">${caN(ic.hist_rank_ic, 3)}</td><td class="num ${caSig(a.sharpe_gross)}">${caN(a.sharpe_gross)}</td><td class="num ${caSig(a.sharpe_C3)}">${caN(a.sharpe_C3)}</td><td class="num ${caSig(b.sharpe_C3)}">${caN(b.sharpe_C3)}</td><td class="num">${caN(a.turnover, 3)}</td></tr>`; }).join("") + `</table>`;
    document.querySelectorAll("#dList tr.clk").forEach((tr) => tr.addEventListener("click", () => detail(tr.dataset.id)));
  };
  const detail = (id) => {
    const v = V.find((x) => x.factor_id === id) || {}, f = F[id] || {}, ic = IC[id] || {};
    const rows = B.filter((b) => b.factor_id === id);
    const dec = (C.decay || []).filter((d) => d.factor_id === id);
    const hz = [1, 3, 5, 10, 20].map((h) => ({ h, ic: caMed(dec.filter((d) => Number(d.horizon) === h).map((d) => d.rank_ic)) }));
    const maxa = Math.max(0.02, ...hz.map((x) => Math.abs(x.ic || 0)));
    document.getElementById("dDetail").innerHTML = `<div class="card"><h3 class="mono">${esc(id)} ${v.valid === "True" ? pill("VALID", "ok") : pill("FAIL " + (v.fail_stage || ""), "bad")}</h3>
      <div><b>${esc(f.factor_name || "")}</b> · ${esc(CA_GROUP[v.experiment_group] || v.experiment_group)} · ${esc(CA_CLASS[v.class])}${["B2", "B3", "B4"].includes(v.experiment_group) ? " · 생성 LLM qwen3:8b-q4_K_M" : ""}</div>
      <div style="margin-top:6px"><b>경제적 가설</b> ${esc(f.economic_hypothesis || "—")}</div>
      <div><b>메커니즘</b> ${esc(f.economic_mechanism || "—")}</div>
      <div style="margin-top:6px"><b>공식</b> <span class="mono">${esc(v.formula_dsl || f.formula_dsl)}</span></div>
      <div class="muted">LLM 선언: 방향 ${esc(f.declared_direction || "—")} · 예측 구간 ${esc(f.declared_horizon ?? "—")}일 · 권장 보유 ${esc(f.suggested_holding_days ?? "—")}일 · 지속성 ${esc(f.expected_signal_persistence || "—")} (가설, 실측 아님)</div>
      <div class="muted">비용 고려(LLM 서술): ${esc(String(f.transaction_cost_considerations || "—").slice(0, 220))}</div>
      <div class="muted">실패 조건: ${esc(String(f.failure_conditions || "—").slice(0, 220))} · 참고: ${esc(String(f.related_research || "—").slice(0, 160))}</div>
      <div style="margin-top:6px"><b>검증</b> V1 ${esc(v.V1 || "—")} ${esc(v.V1_reason || "")} · V2 ${esc(v.V2 || "—")} ${esc(v.V2_reason || "")} · V3 ${esc(v.V3 || "—")} · V4 ${esc(v.V4 || "—")} ${esc(v.V4_duplicate_of || "")} · V5 ${esc(v.V5 || "—")} · V6 ${esc(v.V6 || "—")} (coverage ${caN(v.coverage_share)})</div>
      <div class="muted">NH 계산 가능성: ${esc(v.nh_computability || "—")} · 실행 시점 E4 = ${esc(v.execution_timing_E4 || "—")} · B1 최대 상관 ${caN(v.V4_max_abs_corr_B1)}</div>
      ${rows.length ? `<div style="overflow-x:auto"><table style="margin-top:6px"><tr><th>정책</th><th class="num">총 Sharpe</th><th class="num">순 C3</th><th class="num">순 C4</th><th class="num">회전율</th><th class="num">보유일</th><th class="num">손익분기 bp</th><th class="num">양(+) 폴드</th></tr>`
        + rows.map((b) => `<tr><td>${esc(CA_POL[b.policy] || b.policy)}</td><td class="num ${caSig(b.sharpe_gross)}">${caN(b.sharpe_gross)}</td><td class="num ${caSig(b.sharpe_C3)}">${caN(b.sharpe_C3)}</td><td class="num">${caN(b.sharpe_C4)}</td><td class="num">${caN(b.turnover, 3)}</td><td class="num">${caN(b.holding_days, 1)}</td><td class="num">${caN(b.breakeven_bp, 1)}</td><td class="num">${caN(b.folds_positive_C3, 0)}/3</td></tr>`).join("") + `</table></div>` : `<div class="muted" style="margin-top:6px">평가되지 않음 (검증 실패)</div>`}
      ${dec.length ? `<div style="margin-top:8px"><b>신호 지속성</b> (테스트 폴드 Rank IC 중앙값, 방향 적용)<div style="display:flex;gap:10px;align-items:flex-end;height:70px;margin-top:4px">${hz.map((x) => `<div style="text-align:center;width:44px"><div style="height:${Math.round(50 * Math.abs(x.ic || 0) / maxa)}px;background:${(x.ic || 0) >= 0 ? "#2f8f68" : "#a8434f"}"></div><div class="mono">${x.h}d</div><div class="mono">${caN(x.ic, 3)}</div></div>`).join("")}</div></div>` : ""}
      <div class="muted" style="margin-top:4px">Hist IC ${caN(ic.hist_ic, 3)} · ICIR ${caN(ic.hist_icir)} · 적중률 ${caP(ic.hist_hit, 1)} · 신호 자기상관 ${caN(ic.signal_autocorr_lag1)} · 방향 일치(선언 vs 학습) ${caP(ic.direction_agreement_share)}</div></div>`;
  };
  const bind = (sel, key, attr) => document.querySelectorAll(sel + " button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(sel + " button").forEach((x) => x.classList.toggle("on", x === b)); st[key] = b.dataset[attr]; draw(); }));
  bind("#dGrp", "g", "g"); bind("#dCls", "c", "c"); bind("#dVal", "v", "v");
  draw();
  if (arg) detail(arg);
}

/* ---------------------------------------------------------------- Financial Knowledge Graph (page) */
const CA_KG_REL = [ // [source, target, label, asset class] — economic relations from the literature review (ESTABLISHED)
  ["bok", "krwrate", "정책금리 → 단기금리", "B"], ["krwrate", "yld", "단기금리 기대 → 국채 수익률", "B"], ["yld", "KTB", "수익률 ↑ → 국채선물 가격 ↓", "B"],
  ["us10y", "ktb10y", "미국 금리 → 국내 장기금리", "B"], ["ktb3y", "slope", "수준·기울기", "B"], ["ktb10y", "slope", "수준·기울기", "B"], ["slope", "KTB", "Roll-down·기간 프리미엄", "B"],
  ["krwrate", "irdiff", "금리 차", "C"], ["us3m", "irdiff", "금리 차", "C"], ["irdiff", "carry", "CIP: 선물-현물 = 금리차", "C"], ["dxy", "FX", "글로벌 달러 사이클", "C"], ["carry", "FX", "Currency carry", "C"], ["usdkrw", "FX", "현물환율", "C"],
  ["krwrate", "fair", "금융비용", "A"], ["div", "fair", "배당(미확보)", "A"], ["kospi", "fair", "현물지수", "A"], ["fair", "prem", "이론가 괴리", "A"], ["prem", "IDX", "차익거래로 괴리 축소", "A"], ["vkospi", "IDX", "변동성 위험 프리미엄", "A"], ["flows", "IDX", "외국인 수급(미확보)", "A"],
  ["spot", "STK", "현물-선물 정보 전달", "D"], ["mom", "STK", "모멘텀·반전", "D"], ["kospi", "rel", "시장 대비 상대강도", "D"], ["rel", "STK", "상대강도", "D"], ["oi", "STK", "미결제약정·거래량", "D"]];
const CA_KG_LABEL = { bok: "BOK 기준금리", krwrate: "KRW 단기금리(내재)", yld: "KTB 내재수익률", KTB: "국채선물", us10y: "미국 10년", ktb10y: "KTB 10년", ktb3y: "KTB 3년", slope: "수익률곡선 기울기",
  us3m: "미국 3개월", irdiff: "금리차", carry: "선물 프리미엄(carry)", dxy: "달러지수", FX: "통화선물", usdkrw: "USD/KRW 현물", fair: "지수선물 이론가", div: "배당(미확보)", kospi: "KOSPI200",
  prem: "선물 괴리율", IDX: "주가지수선물", vkospi: "VKOSPI", flows: "투자자 수급(미확보)", spot: "기초주식 가격", STK: "개별주식선물", mom: "과거 수익률", rel: "상대강도", oi: "미결제약정" };
async function pageKGraph() {
  setTitle("Financial Knowledge Graph", "경제적 관계(선행연구) ↔ LLM 제안 팩터 — 검증된 관계와 미검증 관계를 구분");
  const C = await caData();
  if (!C) { PAGE().innerHTML = empty("데이터 없음"); return; }
  const V = (C.validation || []).filter((v) => ["B2", "B3", "B4"].includes(v.experiment_group));
  const B = Object.fromEntries((C.backtest || []).filter((b) => b.policy === "P0").map((b) => [b.factor_id, b]));
  PAGE().innerHTML = `<div class="card"><div class="toolbar"><span class="seg" id="kgArm"><button data-a="B4" class="on">B4</button><button data-a="B3">B3</button><button data-a="B2">B2</button></span>
    <span class="small muted">실선 = 선행연구로 확인된 경제적 관계 · 점선 = LLM이 팩터에서 사용한 변수 연결(미검증) · 팩터 색: 초록 = 유효하고 역사적 평가 순 Sharpe > 0, 회색 = 유효·음(-), 빨강 = 검증 실패</span></div>
    <div id="cy" style="height:640px;background:#10141d;border-radius:6px"></div><div class="small muted" id="kgInfo"></div></div>`;
  const ACC2NODE = { bok: "bok", krwrate: "krwrate", yld: "yld", us10y: "us10y", ktb10y: "ktb10y", ktb3y: "ktb3y", us3m: "us3m", dxy: "dxy", usdkrw: "usdkrw", kospi: "kospi", vkospi: "vkospi",
    prem: "prem", carry: "carry", basis: "prem", spot: "spot", oi: "oi", ret: "mom", cl: "mom", cumret: "mom", term: "carry", vix: "vkospi", us2y: "us3m", dte: "carry" };
  const CLS2NODE = { A: "IDX", B: "KTB", C: "FX", D: "STK" };
  const draw = (arm) => {
    document.querySelectorAll("#kgArm button").forEach((b) => b.classList.toggle("on", b.dataset.a === arm));
    if (cy) { cy.destroy(); cy = null; }
    const nodes = Object.entries(CA_KG_LABEL).map(([id, l]) => ({ data: { id, label: l, kind: ["KTB", "FX", "IDX", "STK"].includes(id) ? "asset" : (["div", "flows"].includes(id) ? "missing" : "var") } }));
    const edges = CA_KG_REL.map(([s, t, l], i) => ({ data: { id: "r" + i, source: s, target: t, label: l, kind: "est" } }));
    V.filter((v) => v.experiment_group === arm).forEach((v) => {
      const b = B[v.factor_id] || {};
      const col = v.valid !== "True" ? "bad" : (Number(b.sharpe_C3) > 0 ? "good" : "flat");
      nodes.push({ data: { id: v.factor_id, label: v.factor_id, kind: "factor", col } });
      edges.push({ data: { id: "c" + v.factor_id, source: v.factor_id, target: CLS2NODE[v.class], kind: "llm" } });
      const acc = String(v.accessors || "").split(";").filter(Boolean);
      [...new Set(acc.map((a) => ACC2NODE[a]).filter(Boolean))].forEach((n) => edges.push({ data: { id: "u" + v.factor_id + n, source: n, target: v.factor_id, kind: "llm" } }));
    });
    cy = cytoscape({ container: document.getElementById("cy"), elements: nodes.concat(edges), layout: { name: "cose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 70 }, wheelSensitivity: 0.25,
      style: [{ selector: "node", style: { label: "data(label)", color: "#c9d2e0", "font-size": 9, "background-color": "#3b6ea8", width: 14, height: 14 } },
        { selector: "node[kind='asset']", style: { "background-color": "#c79a3a", width: 26, height: 26, "font-size": 11 } },
        { selector: "node[kind='missing']", style: { "background-color": "#555", "border-width": 1, "border-color": "#999", "border-style": "dashed" } },
        { selector: "node[kind='factor']", style: { shape: "round-rectangle", width: 10, height: 10, "font-size": 7 } },
        { selector: "node[col='good']", style: { "background-color": "#2f8f68" } }, { selector: "node[col='flat']", style: { "background-color": "#6b7488" } }, { selector: "node[col='bad']", style: { "background-color": "#a8434f" } },
        { selector: "edge", style: { width: 1, "line-color": "#41506a", "curve-style": "bezier" } },
        { selector: "edge[kind='est']", style: { width: 2, "line-color": "#c79a3a", label: "data(label)", "font-size": 7, color: "#9aa6b8", "target-arrow-shape": "triangle", "target-arrow-color": "#c79a3a" } },
        { selector: "edge[kind='llm']", style: { "line-style": "dashed", "line-color": "#3a4458" } }] });
    cy.on("tap", "node[kind='factor']", (e) => { location.hash = "#/discovery/" + encodeURIComponent(e.target.id()); });
    const vv = V.filter((v) => v.experiment_group === arm);
    document.getElementById("kgInfo").textContent = `${arm}: ${vv.length}개 팩터 · 유효 ${vv.filter((v) => v.valid === "True").length} · 팩터 클릭 → Factor Discovery Lab 상세`;
  };
  document.querySelectorAll("#kgArm button").forEach((b) => b.addEventListener("click", () => draw(b.dataset.a)));
  draw("B4");
}

/* ---------------------------------------------------------------- Backtest */
function caBacktestCard(C) {
  const G = C.groups || [], CL = C.classes || [], B = C.backtest || [], T = C.timing || [];
  const order = ["B0", "B1", "B2", "B3", "B4", "R0"];
  const grp = (pol) => order.map((g) => G.find((x) => x.experiment_group === g && x.policy === pol)).filter(Boolean);
  const med = (g, pol, k) => caMed(B.filter((b) => b.group === g && b.policy === pol).map((b) => b[k]));
  const tmed = (g, tm) => caMed(T.filter((b) => b.group === g && b.policy === "P0" && b.timing === tm).map((b) => b.sharpe_gross));
  const sel = (C.selection || {}).portfolio || {};
  const html = `<div class="card" style="margin-bottom:12px;border-color:#2c4366"><h3>Cost-aware 실험 B0–B4 비교 (역사적 평가 2023-01~2026-11, E4 실행 시점)</h3>
   <div class="toolbar"><span class="seg" id="caBp"><button data-p="P0" class="on">P0 매일</button><button data-p="P2">P2 버퍼</button></span></div><div id="caBg"></div>
   <div class="grid g2" style="margin-top:8px"><div><b class="small">비용 민감도 — 순 Sharpe 중앙값 (P0, 평가된 팩터)</b><table><tr><th>실험군</th>${["gross", "C1", "C2", "C3", "C4"].map((c) => `<th class="num">${c === "gross" ? "C0" : c}</th>`).join("")}</tr>
     ${order.map((g) => `<tr><td>${esc(CA_GROUP[g])}</td>${["sharpe_gross", "sharpe_C1", "sharpe_C2", "sharpe_C3", "sharpe_C4"].map((k) => `<td class="num ${caSig(med(g, "P0", k))}">${caN(med(g, "P0", k))}</td>`).join("")}</tr>`).join("")}</table></div>
   <div><b class="small">체결 시점 — 총 Sharpe 중앙값 (P0)</b><table><tr><th>실험군</th><th class="num">E0 당일(진단)</th><th class="num">E1 같은 종가</th><th class="num">E2 다음 시가</th><th class="num">E3 다음 종가</th></tr>
     ${order.map((g) => `<tr><td>${esc(CA_GROUP[g])}</td>${["E0", "E1", "E2", "E3"].map((t) => `<td class="num ${caSig(tmed(g, t))}">${caN(tmed(g, t))}</td>`).join("")}</tr>`).join("")}</table></div></div>
   <div style="margin-top:8px"><b class="small">상품군 × 실험군 — 순 Sharpe 중앙값 (ITT, C3, P0)</b><table><tr><th>상품군</th>${order.map((g) => `<th class="num">${g}</th>`).join("")}</tr>
     ${["A", "B", "C", "D"].map((c) => `<tr><td>${CA_CLASS[c]}</td>${order.map((g) => { const r = CL.find((x) => x.class === c && x.experiment_group === g && x.policy === "P0"); return `<td class="num ${caSig(r && r.median_net_sharpe_C3_ITT)}">${caN(r && r.median_net_sharpe_C3_ITT)}</td>`; }).join("")}</tr>`).join("")}</table></div>
   <div style="margin-top:8px"><b class="small">Walk-forward 선정 포트폴리오 (검증 구간만으로 선정 → 테스트 연도에 적용)</b> · 순 Sharpe ${caN(sel.net_sharpe_C3)} · 총 ${caN(sel.gross_sharpe)} · C4 ${caN(sel.net_sharpe_C4)} · 양(+) 폴드 ${caN(sel.folds_positive_F1_F3, 0)}/3 · DSR ${caN(sel.deflated_sharpe, 3)} · 후보 ${sel.candidate ? pill("충족", "ok") : pill("미충족", "bad")}
   <div id="caCurve" style="height:220px;margin-top:6px"></div></div></div>`;
  setTimeout(() => {
    const drawG = (pol) => {
      document.querySelectorAll("#caBp button").forEach((b) => b.classList.toggle("on", b.dataset.p === pol));
      const el = document.getElementById("caBg"); if (!el) return;
      el.innerHTML = `<table><tr><th>지표</th>${grp(pol).map((r) => `<th class="num">${esc(r.experiment_group)}</th>`).join("")}</tr>`
        + [["생성/평가 팩터 수", "factors", 0], ["유효 팩터 수", "valid", 0], ["평균 Rank IC (유효)", "mean_rank_ic_valid", 4], ["총 Sharpe 중앙값 (ITT)", "median_gross_sharpe_ITT", 2],
           ["순 Sharpe 중앙값 (ITT, C3)", "median_net_sharpe_C3_ITT", 2], ["순 연수익 중앙값 (유효)", "median_net_ann_return_C3_valid", 3], ["회전율 중앙값 (유효)", "median_turnover_valid", 3],
           ["평균 보유기간 (일)", "median_holding_days_valid", 1], ["손익분기 비용 bp", "median_breakeven_bp_valid", 1], ["MDD 중앙값", "median_mdd_C3_valid", 3],
           ["순 Sharpe>0 비율 (ITT)", "share_positive_net_C3_ITT", 2], ["NH 실행 가능 유효 팩터", "nh_computable_valid", 0]]
          .map(([l, k, d]) => `<tr><td>${l}</td>${grp(pol).map((r) => `<td class="num">${caN(r[k], d)}</td>`).join("")}</tr>`).join("") + `</table>`;
    };
    document.querySelectorAll("#caBp button").forEach((b) => b.addEventListener("click", () => drawG(b.dataset.p)));
    drawG("P0");
    const cv = (C.selection || {}).curves || {}, el = document.getElementById("caCurve");
    if (el && Object.keys(cv).length && typeof LightweightCharts !== "undefined") {
      const ch = mkChart(el); const s1 = ch.addLineSeries({ color: "#2f8f68", lineWidth: 2, title: "순(C3)" }), s2 = ch.addLineSeries({ color: "#6b7488", lineWidth: 1, title: "총" });
      let off3 = 0, offg = 0; const a = [], b = [];
      Object.keys(cv).sort().forEach((f) => { const c = cv[f]; c.dates.forEach((d, i) => { a.push({ time: d, value: off3 + c.C3[i] }); b.push({ time: d, value: offg + c.gross[i] }); }); off3 += c.C3[c.C3.length - 1] || 0; offg += c.gross[c.gross.length - 1] || 0; });
      s1.setData(a); s2.setData(b); ch.timeScale().fitContent();
    } else if (el) el.innerHTML = `<div class="small muted">선정된 포트폴리오 없음 — 검증 구간 기준(순 Sharpe ≥ 0.5)을 통과한 팩터가 없는 폴드는 비어 있습니다.</div>`;
  }, 0);
  return html;
}

/* ---------------------------------------------------------------- Portfolio Lab */
function caPortfolioCard(C) {
  const S = (C.selected || {}).factors || [], nh = C.nh || {}, last = nh.last_session || [], picks = nh.picks || [];
  const sel = (C.selection || {}).final_fold_selection || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#2c4366"><h3>Cost-aware 포트폴리오 (최종 폴드 F4 선정 · Forward Test 설정) ${(C.selected || {}).candidate_status ? pill("후보", "ok") : pill("후보 기준 미충족 — 연구용 설정", "warn")}</h3>
   ${S.length ? `<table><tr><th>상품군</th><th>팩터</th><th>실험군</th><th>정책</th><th>공식</th><th>실행</th><th>NH</th></tr>${S.map((f) => `<tr><td>${CA_CLASS[f.class]}</td><td class="mono small"><a href="#/discovery/${encodeURIComponent(f.factor_id)}">${esc(f.factor_id)}</a></td><td>${esc(f.group)}</td><td>${esc(CA_POL[f.policy] || f.policy)}</td><td class="mono small">${esc(String(f.formula_dsl).slice(0, 70))}</td><td>${esc(f.timing)}</td><td class="small">${esc(f.nh_computability)}</td></tr>`).join("")}</table>
     <div class="small muted">상품군 가중치(학습 구간 변동성 역수): ${esc(Object.entries(sel.class_weights_inverse_train_vol || {}).map(([k, v]) => `${CA_CLASS[k]} ${caP(v)}`).join(" · ") || "—")}</div>` : `<div class="small">최종 폴드에서 검증 구간 기준을 통과한 팩터가 없어 선정된 포트폴리오가 없습니다.</div>`}
   <div style="margin-top:8px"><b class="small">정수 계약 점검 (자본 1억원, 실제 DEMO 규모)</b>${picks.length ? `<table><tr><th>팩터</th><th>근거</th><th class="num">순 Sharpe (비율 포지션)</th><th class="num">순 Sharpe (정수 계약 1억)</th><th class="num">계약 0개인 날</th><th class="num">보유 계약 중앙값</th></tr>${picks.map((p) => `<tr><td class="mono small">${esc(p.factor_id)}</td><td class="small">${esc(String(p.basis).slice(0, 40))}</td><td class="num">${caN(p.net_sharpe_C3_fractional_1bn_scale)}</td><td class="num">${caN(p.net_sharpe_C3_integer_100M)}</td><td class="num">${caP(p.days_with_zero_contracts_share)}</td><td class="num">${caN(p.median_contracts_held, 1)}</td></tr>`).join("")}</table>` : `<div class="small muted">—</div>`}</div>
   ${last.length ? `<div style="margin-top:8px"><b class="small">마지막 세션(2026-11-26) 신호 → 계약 수</b><table><tr><th>팩터</th><th>상품</th><th>실행 계약</th><th class="num">비중</th><th class="num">명목(원)</th><th class="num">비율 계약</th><th class="num">정수 계약</th></tr>${last.slice(0, 40).map((x) => `<tr><td class="mono small">${esc(x.factor_id)}</td><td>${esc(x.instrument)}</td><td>${esc(x.execution_contract)}</td><td class="num">${caN(x.weight, 4)}</td><td class="num">${caN(x.notional_krw, 0)}</td><td class="num">${caN(x.fractional_contracts)}</td><td class="num">${caN(x.integer_contracts, 0)}</td></tr>`).join("")}</table></div>` : ""}</div>`;
}

/* ---------------------------------------------------------------- Live Trading */
function caLiveCard(C) {
  const f = C.features || {}, vd = C.verdict || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#5a2a32"><h3>Cost-aware 전략 · Live Trading 상태 ${pill("주문 차단", "bad")}</h3>
   <div class="grid g4">${kpiT("NH 연결", "이번 연구에서 NH 호출 0회", "기존 읽기 전용 감사 재사용 (토큰 재발급 없음)")}${kpiT("데이터 신선도", `KRX 패널 마지막 ${esc((f.dates || [])[1] || "—")}`, "공공데이터포털 D+1 13:00 · NH 일봉 15:45 이후")}
   ${kpiT("판정", vd.verdict || "—", "DEMO 주문은 별도 사용자 승인 전까지 금지")}${kpiT("주문", "REAL 0 · DEMO 0", "승인 전에는 주문 기능 비활성")}</div>
   <div class="small muted" style="margin-top:6px">실행 구조: 시장 데이터 → Feature Engine → Factor Engine → 신호 → 거래비용 필터(P3) → 위험 관리 → NH DEMO Executor(차단). LLM은 팩터 설계에만 사용되며 실시간 주문 판단에 쓰이지 않습니다. 현재 팩터 값과 계약 수는 Portfolio Lab 카드 참조.</div></div>`;
}

/* ---------------------------------------------------------------- Research Library */
function caLibraryCard(C) {
  const P = C.papers || [], cfg = C.config || {}, t = C.tests || {};
  const hrow = (k, lab, x) => `<tr><td>${k}</td><td class="small">${esc(lab)}</td><td class="num">${caN(x && x.median_a)}</td><td class="num">${caN(x && x.median_b)}</td><td class="num">${caN(x && x.diff)}</td><td class="num">${caN(x && x.p_one_sided, 3)}</td></tr>`;
  return `<div class="card" style="margin-bottom:12px;border-color:#2c4366"><h3>Track 1 v2 · Cost-aware LLM Factor Discovery — 연구 자료</h3>
   <div class="small">프로토콜 ${esc(cfg.version || "—")} (사전등록 커밋 f8acca5, configs/cost_aware_factors.json) · 모델 ${esc(((cfg.generation || {}).model) || "—")} · 보고서: reports/cost_aware_factors/ (FINAL_REPORT.md, FINAL_RECOMMENDATION.md, LITERATURE_REVIEW.md, FINANCIAL_KNOWLEDGE_BASE.md, RESEARCH_HYPOTHESES.md, RESEARCH_METHOD.md)</div>
   <table style="margin-top:6px"><tr><th>가설</th><th>비교</th><th class="num">A 중앙값</th><th class="num">B 중앙값</th><th class="num">차이</th><th class="num">p (단측)</th></tr>
   ${hrow("H1", "B3 vs B2 총 Sharpe (ITT)", (t.H1 || {}).primary_gross_sharpe_ITT)}${hrow("H2", "B4 vs B3 순 Sharpe C3 P0 (ITT) — 주가설", (t.H2 || {}).primary_net_sharpe_C3_P0_ITT)}
   ${hrow("H2", "B4 vs B3 회전율 (낮을수록, 유효)", (t.H2 || {}).turnover_P0_valid_lower)}${hrow("H2", "B4 vs B3 손익분기 bp (유효)", (t.H2 || {}).breakeven_P0_valid_higher)}
   ${hrow("H3", "상품군 특화 vs Paper-40 순 Sharpe P2", (t.H3 || {}).net_sharpe_C3_P2_valid)}</table>
   <details style="margin-top:6px"><summary class="small">선행연구 ${P.length}편 (검증된 서지정보)</summary><div style="max-height:320px;overflow:auto"><table><tr><th>ID</th><th>제목</th><th>저자</th><th>게재</th><th>연도</th><th>DOI/arXiv</th><th>검증</th></tr>
   ${P.map((p) => `<tr><td class="mono small">${esc(p.paper_id)}</td><td class="small">${esc(p.title)}</td><td class="small">${esc(String(p.authors).slice(0, 40))}</td><td class="small">${esc(p.venue)}</td><td>${caN(p.year, 0)}</td><td class="mono small">${esc(p.doi_or_arxiv)}</td><td>${esc(p.verified)}</td></tr>`).join("")}</table></div></details></div>`;
}
