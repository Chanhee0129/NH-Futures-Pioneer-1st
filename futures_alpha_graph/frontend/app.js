/* FUTURES ALPHA GRAPH — single-page research terminal. Every number comes from the backend API. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const PAGE = () => $("#page");
const CLASS_COLOR = { EQUITY_INDEX: "#6ea8fe", ENERGY: "#e39a5a", PRECIOUS_METALS: "#d9c35c", INDUSTRIAL_METALS: "#b48ead",
  RATES: "#5fb3b3", FX: "#88c0a0", AGRICULTURE: "#a3be8c", LIVESTOCK: "#c99a7a", SINGLE_STOCK: "#7c8799",
  VOLATILITY: "#d08770", OTHER_COMMODITY: "#8b96a8", OTHER: "#8b96a8" };
const STATE_CLASS = { OOS_PASSED: "ok", DEMO_APPROVED: "ok", VALIDATION_PASSED: "info", STATIC_PASSED: "info",
  GENERATED: "", DATA_UNAVAILABLE: "warn", FORMULA_INVALID: "bad", DUPLICATE: "warn",
  ECONOMIC_EVIDENCE_INSUFFICIENT: "warn", STATISTICAL_REJECTED: "bad", OOS_REJECTED: "bad", COST_REJECTED: "bad" };
let charts = [];
let cy = null;

/* Static snapshot mode: when data.js defines window.FAG_STATIC (exported by reports/build_static_site.py), every API
   response comes from that pre-exported map, so the site opens from a folder without the Python backend. */
function staticKey(path) {
  const [p, q] = path.split("?");
  const params = [...new URLSearchParams(q || "").entries()].filter(([k, v]) => v !== "" && !(p === "/api/pair" && ["start", "end", "entry_z", "exit_z", "lookback", "points"].includes(k)));
  params.sort((a, b) => (a[0] + "=" + a[1]).localeCompare(b[0] + "=" + b[1]));
  return params.length ? p + "?" + params.map(([k, v]) => `${k}=${v}`).join("&") : p;
}
function staticApi(path) {
  const S = window.FAG_STATIC.data;
  const [p, q] = path.split("?");
  const prm = new URLSearchParams(q || "");
  if (p === "/api/universe") {             // the full list is exported once; filters run in the browser
    const full = S["/api/universe"];
    const ql = (prm.get("q") || "").toLowerCase();
    const rows = full.rows.filter((r) => (!ql || r.code.toLowerCase().includes(ql) || (r.name || "").toLowerCase().includes(ql))
      && (!prm.get("asset_class") || r.asset_class === prm.get("asset_class")) && (!prm.get("exchange") || r.exchange === prm.get("exchange"))
      && (!prm.get("market") || r.market === prm.get("market")) && (!prm.get("research") || String(r.research) === prm.get("research"))
      && (!prm.get("tradable") || r.level === prm.get("tradable")));
    return { ...full, n: rows.length, rows: rows.slice(0, Number(prm.get("limit") || 1000)) };
  }
  const key = staticKey(path);
  if (key in S) return JSON.parse(JSON.stringify(S[key]));
  if (p === "/api/pair") {
    const swapped = staticKey(`/api/pair?a=${prm.get("b")}&b=${prm.get("a")}`);
    if (swapped in S) { const d = JSON.parse(JSON.stringify(S[swapped])); d.note = `정적 스냅샷: 저장된 방향(A=${d.a}, B=${d.b})으로 표시합니다. ` + d.note; return d; }
    const avail = Object.keys(S).filter((k) => k.startsWith("/api/pair?")).map((k) => { const u = new URLSearchParams(k.split("?")[1]); return u.get("a") + "|" + u.get("b"); });
    throw new Error(`정적 스냅샷에는 경제적 관계 페어와 |corr|≥0.6 통계 페어만 포함되어 있습니다. 포함된 페어: ${avail.join(", ")}`);
  }
  throw new Error("정적 스냅샷에 포함되지 않은 조회입니다 (" + key + "). 전체 기능은 백엔드 서버 실행 시 사용 가능합니다.");
}
async function api(path) {
  if (window.FAG_STATIC) return staticApi(path);
  const r = await fetch(path);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 2) => v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const fint = (v) => v === null || v === undefined ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
const usd = (v) => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v < 0 ? "−" : ""}$${fint(Math.abs(v))}</span>`;
const pill = (s, cls) => `<span class="pill ${cls ?? STATE_CLASS[s] ?? ""}">${esc(s)}</span>`;
const yes = (b) => b ? pill("YES", "ok") : pill("NO", "");
function tex(s) { try { return katex.renderToString(String(s || ""), { throwOnError: false, displayMode: true }); } catch (e) { return `<span class="code">${esc(s)}</span>`; } }
function empty(msg) { return `<div class="empty">${esc(msg)}</div>`; }
function setTitle(t, sub) {
  $("#title").textContent = t;
  $("#subtitle").textContent = (sub || "") + (window.FAG_STATIC ? `  ·  정적 스냅샷 ${window.FAG_STATIC.generated_at}` : "");
}
function clearCharts() { charts.forEach((c) => { try { c.remove(); } catch (e) {} }); charts = []; if (cy) { cy.destroy(); cy = null; } }
function mkChart(el, opts = {}) {
  const c = LightweightCharts.createChart(el, Object.assign({
    layout: { background: { color: "#121722" }, textColor: "#8b96a8", fontSize: 11 },
    grid: { vertLines: { color: "#1c2433" }, horzLines: { color: "#1c2433" } },
    rightPriceScale: { borderColor: "#263042" }, timeScale: { borderColor: "#263042", timeVisible: true },
    crosshair: { mode: 0 }, autoSize: true }, opts));
  charts.push(c); return c;
}

/* ============================================================================ router */
const ROUTES = { overview: pageOverview, universe: pageUniverse, graph: pageGraph, factors: pageFactors, portfolio: pagePortfolio, pair: pagePair,
  backtest: pageBacktest, live: pageLive, library: pageLibrary, discovery: (a) => pageDiscovery(a), kgraph: (a) => pageKGraph(a) };
async function route() {
  const [, p, arg] = (location.hash || "#/overview").split("/");
  const page = ROUTES[p] ? p : "overview";
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.p === page));
  clearCharts();
  PAGE().innerHTML = `<div class="empty">Loading…</div>`;
  try { await ROUTES[page](arg ? decodeURIComponent(arg) : null); }
  catch (e) { PAGE().innerHTML = empty("Failed to load: " + e.message); console.error(e); }
}
window.addEventListener("hashchange", route);
window.addEventListener("DOMContentLoaded", route);

/* ============================================================================ 01 overview */
async function pageOverview() {
  setTitle("Overview", "연구 진행 현황 — 모든 수치는 백엔드 집계");
  const [o, exp, T] = await Promise.all([api("/api/overview"), api("/api/backtest/summary"), tracks().catch(() => null)]);
  const u = o.universe || {};
  const g = exp.groups || {};
  const maxN = Math.max(...o.funnel.map((f) => f.n || 0), 1);
  const ctx = (exp.context || {});
  const sp = ctx.split || {};
  const CAO = await caData();
  PAGE().innerHTML = `${CAO ? caOverviewCard(CAO) : ""}${T ? overnightCard(T) : ""}
  <div class="grid g4">
    ${kpi("Discoverable", u.n_discoverable, "NH master + REST 상품")}
    ${kpi("Research Universe (v1)", u.n_research, `구 universe · 5분봉 품질 기준 통과 (${(u.trade_window_kst || []).join("–")} KST)`)}
    ${kpi("API-verified → Orderable qty read", (u.ladder || {}).API_VERIFIED, `주문가능수량 조회 ${(u.ladder || {}).ORDERABLE_QTY_READ ?? "—"} · 체결 검증 ${(u.ladder || {}).EXECUTION_VERIFIED ?? 0} (Tradable 미확정)`)}
    ${kpi("Economic relations", o.relations.llm, `LLM 추출 · brief ${o.relations.brief} · stat ${o.relations.statistical}`)}
    ${kpi("Factors generated", o.factors.total, `LLM 생성 ${o.factors.llm}`)}
    ${kpi("Validation passed", o.funnel.find((f) => f.stage === "Validation passed")?.n, "검증구간 통과 후 동결")}
    ${kpi("OOS passed", o.factors.by_state.OOS_PASSED || 0, "Holdout 1회 평가")}
    ${kpi("DEMO approved", o.funnel.find((f) => f.stage === "DEMO approved")?.n, "운영자 승인 파일 필요")}
  </div>
  <div class="grid g21" style="margin-top:12px">
    <div class="card"><h3>Research funnel</h3><div class="funnel">
      ${o.funnel.map((f) => `<div class="row"><span>${esc(f.stage)}</span><div class="bar" style="width:${100 * (f.n || 0) / maxN}%"></div><span class="num">${fint(f.n)}</span></div>`).join("")}
    </div></div>
    <div class="card"><h3>NH DEMO 실현손익</h3>
      <div class="kpi"><div class="v">${o.demo.orders_sent ? "see reconciliation" : "—"}</div>
      <div class="l">DEMO 주문 ${fint(o.demo.orders_sent)}건</div>
      <div class="d">백테스트 손익과 분리 표시. 주문이 없으면 실현손익은 없음.</div></div>
      <div class="note">연결 점검: ${o.demo.connected_check ? (o.demo.connected_check.all_ok ? pill("READ-ONLY OK", "ok") : pill("CHECK FAILED", "bad")) + " " + esc(o.demo.connected_check.checked_at) : pill("NOT CHECKED", "warn")}</div>
      <h3 style="margin-top:14px">LLM API 예산 (상한 $${fmt(o.llm_usage.budget_usd, 0)})</h3>
      <div class="funnel"><div class="row" style="grid-template-columns:90px 1fr 70px"><span class="small">누적 $${fmt(o.llm_usage.spent_usd, 2)}</span><div class="bar" style="width:${Math.min(100, 100 * o.llm_usage.spent_usd / o.llm_usage.budget_usd)}%;background:${o.llm_usage.essential_only ? "#e5697b" : o.llm_usage.report_threshold_reached ? "#e3b55a" : ""}"></div><span class="num small">잔여 $${fmt(o.llm_usage.remaining_usd, 2)}</span></div></div>
      <div class="kv"><span class="k">API calls</span><span class="mono">${fint(o.llm_usage.n_calls)}</span>
      ${Object.entries(o.llm_usage.by_model || {}).map(([m, v]) => `<span class="k">${esc(m)}</span><span class="mono small">in ${fint(v.input_tokens)} · out ${fint(v.output_tokens)} · $${fmt(v.cost_usd, 3)}</span>`).join("")}
      <span class="k">Guard</span><span class="small">$30 보고 · $40 필수 호출만 · $50 차단 (호출 전 추정)</span></div>
    </div>
  </div>
  <div class="card" style="margin-top:12px"><h3>Track B 비교 실험 (Phase 2 v2 · OOS = RETROSPECTIVE, 기본 비용) <a href="#/backtest">Backtest →</a></h3>
    ${groupTable(g)}
    <div class="note">Split: train ${esc(sp.train?.first)}~${esc(sp.train?.last)} (${sp.train?.n_days}d) · validation ${esc(sp.validation?.first)}~${esc(sp.validation?.last)} (${sp.validation?.n_days}d) · OOS ${esc(sp.oos?.first)}~${esc(sp.oos?.last)} (${sp.oos?.n_days}d) · embargo ${ctx.embargo_days}d</div>
  </div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>데이터 수집 상태</h3>${collectionCard(o.collection)}</div>
    <div class="card"><h3>최근 연구 기록</h3><div class="scroll" style="max-height:260px"><table>
      ${(o.research_log || []).map((r) => `<tr><td class="mono small faint">${esc((r.at || "").slice(0, 19))}</td><td>${esc(r.what)}</td></tr>`).join("") || "<tr><td>—</td></tr>"}
    </table></div></div>
  </div>`;
}
function kpi(l, v, d) { return `<div class="card kpi"><div class="l">${esc(l)}</div><div class="v">${v === undefined || v === null ? "—" : fint(v)}</div><div class="d">${esc(d || "")}</div></div>`; }
function collectionCard(c) {
  if (!c || !c.started) return empty("수집 기록 없음");
  const mc = c.minute_calls || {}, dc = c.daily_calls || {};
  return `<div class="kv"><span class="k">Started</span><span class="mono">${esc(c.started)}</span>
    <span class="k">Finished</span><span class="mono">${esc(c.finished)}</span>
    <span class="k">History since</span><span class="mono">${esc(c.since)}</span>
    <span class="k">Minute calls</span><span class="mono">${fint(mc.live_calls)} live / ${fint(mc.cached_calls)} cached</span>
    <span class="k">Daily calls</span><span class="mono">${fint((dc.overseas || {}).live_calls)} OV · ${fint((dc.domestic || {}).live_calls)} KR</span>
    <span class="k">Errors</span><span class="mono">${fint((mc.errors || []).length)}</span></div>`;
}
function groupTable(g) {
  const order = ["B0-REL", "B3", "B4", "PROPOSED", "BASELINE"];
  return `<div style="overflow-x:auto"><table><tr><th>Arm</th><th>Design</th><th class="num">Factors</th><th class="num">Trials</th><th class="num">Val pass</th><th class="num">OOS pass</th><th class="num">Portfolio val net</th><th class="num">Portfolio OOS net</th><th class="num">Best OOS net</th><th class="num">DSR (val best)</th><th class="num">WF dev net</th></tr>
  ${order.filter((k) => g[k]).map((k) => { const x = g[k]; const b = x.best_validated; return `<tr>
    <td class="mono">${k}</td><td class="muted">${esc(x.description)}</td><td class="num">${x.n_factors}</td><td class="num">${x.n_trials}</td>
    <td class="num">${x.validation_pass}</td><td class="num">${x.oos_pass}</td>
    <td class="num">${usd(x.portfolio.validation.net_pnl)}</td><td class="num">${usd(x.portfolio.oos.net_pnl)}</td>
    <td class="num">${b ? usd(b.oos.net_pnl) : "—"}</td><td class="num">${b && b.dsr ? fmt(b.dsr.dsr, 3) : "—"}</td>
    <td class="num">${x.walk_forward_dev ? usd(x.walk_forward_dev.net_pnl) : "—"}</td></tr>`; }).join("")}
  </table></div>`;
}

/* ============================================================================ 02 universe */
async function pageUniverse(code) {
  setTitle("Universe", "NH REST API · master 파일 기반 전체 선물상품");
  const [first, T, T1, KR1, LC] = await Promise.all([api("/api/universe?limit=1"), tracks().catch(() => null), api("/api/track1/summary").catch(() => null), api("/api/track1/kr").catch(() => null), api("/api/track1/lowcost").catch(() => null)]);
  const CNU = await chinaData();
  const CAU = await caData();
  const f = first.facets, s = first.summary || {}, b = first.build || {};
  PAGE().innerHTML = `
  <div class="grid g4" style="margin-bottom:12px">${kpi("Discoverable products", s.n_discoverable, `해외 ${b.n_products_overseas} · 국내 ${b.n_products_domestic}`)}
    ${kpi("Listed contracts", b.n_futures_contracts, "선물 월물 (스프레드 별도)")}${kpi("Research-eligible (v1)", s.n_research, "구 universe 5분봉 기준 · universe-v2는 아래 표")}${kpi("Orderable qty read", (first.ladder?.cumulative_counts || {}).ORDERABLE_QTY_READ, "체결 검증 0건 · Tradable 미확정")}</div>
  <div class="card" style="margin-bottom:12px"><h3>REST 접근성 단계 (읽기 전용 Probe ${esc((first.ladder?.probe_started || "").slice(0, 16))} · 주문 요청 0건)</h3>
    <div class="funnel">${(first.ladder?.levels || []).map((lv) => { const n = (first.ladder.cumulative_counts || {})[lv] || 0; return `<div class="row"><span>${esc(lv)}</span><div class="bar" style="width:${100 * n / Math.max(1, (first.ladder.cumulative_counts || {}).MASTER_ONLY || 1)}%"></div><span class="num">${fint(n)}</span></div>`; }).join("")}</div>
    <div class="note">${esc(first.ladder?.probe_note || "")} 주말 호가 공백은 OFF_HOURS_UNVERIFIED로 기록하며 거래 불가로 분류하지 않습니다. EXECUTION_VERIFIED는 실제 DEMO 체결이 있어야 하며 현재 0건입니다.</div></div>
  ${CAU ? caUniverseCard(CAU) : ""}${CNU ? chinaUniverseCard(CNU) : ""}${LC && LC.products ? lowcostUniverseCard(LC) : ""}${T ? universesCard(T) : ""}${KR1 && KR1.summary ? krUniverseCard(KR1) : ""}${T1 && T1.summary ? track1UniverseCard(T1) : ""}
  <div class="toolbar">
    <input id="uq" placeholder="상품 코드/이름 검색" style="width:200px">
    <select id="ucls"><option value="">전체 상품군</option>${f.asset_class.map((x) => `<option>${x}</option>`).join("")}</select>
    <select id="uex"><option value="">전체 거래소</option>${f.exchange.map((x) => `<option>${x}</option>`).join("")}</select>
    <select id="umk"><option value="">국내+해외</option><option value="overseas">해외</option><option value="domestic">국내</option></select>
    <select id="urs"><option value="">Research 전체</option><option value="true">Research only</option><option value="false">Excluded</option></select>
    <select id="utr"><option value="">전체 접근성 단계</option>${(f.level || []).map((x) => `<option>${x}</option>`).join("")}</select>
    <span class="muted" id="ucount"></span>
  </div>
  <div class="split"><div class="card" style="padding:0"><div class="scroll" style="max-height:calc(100vh - 260px)"><table id="utab"></table></div></div>
  <div class="card detail" id="udetail">${empty("상품을 선택하면 상세정보·월물·차트·연결 관계를 표시합니다.")}</div></div>`;
  const load = async () => {
    const q = new URLSearchParams({ q: $("#uq").value, asset_class: $("#ucls").value, exchange: $("#uex").value, market: $("#umk").value, research: $("#urs").value, tradable: $("#utr").value });
    const d = await api("/api/universe?" + q);
    $("#ucount").textContent = `${d.n}개`;
    $("#utab").innerHTML = `<tr><th>Code</th><th>Name</th><th>Class</th><th>Exch</th><th>Front</th><th class="num">Tick val</th><th class="num">Margin</th><th>History from</th><th>Access level</th><th>Probe errors</th></tr>` +
      d.rows.map((r) => `<tr class="click" data-c="${esc(r.code)}"><td class="mono">${esc(r.code)}</td><td>${esc(r.name)}</td>
      <td><span class="pill" style="color:${CLASS_COLOR[r.asset_class] || "#8b96a8"}">${esc(r.asset_class)}</span></td><td>${esc(r.exchange)}</td>
      <td class="mono small">${esc(r.front_contract)}</td><td class="num">${r.tick_value ? fmt(r.tick_value, 2) : "—"}</td><td class="num">${r.margin_per_contract ? fint(r.margin_per_contract) : "—"}</td>
      <td class="mono small">${esc((r.history_first || "").slice(0, 10)) || "—"}</td><td>${pill(r.level, { MASTER_ONLY: "", CHART_ACCESSIBLE: "", API_VERIFIED: "info", RESEARCH_ELIGIBLE: "ok", ORDERABLE_QTY_READ: "ok" }[r.level])}</td><td class="small mono faint">${esc(Object.entries(r.probe_errors || {}).map(([k, v]) => k + ":" + v).join(" ")) || ""}</td></tr>`).join("");
    document.querySelectorAll("#utab tr.click").forEach((tr) => tr.onclick = () => { document.querySelectorAll("#utab tr").forEach((x) => x.classList.remove("sel")); tr.classList.add("sel"); showProduct(tr.dataset.c); });
  };
  ["#uq", "#ucls", "#uex", "#umk", "#urs", "#utr"].forEach((s) => $(s).addEventListener(s === "#uq" ? "input" : "change", load));
  if ($("#uexq")) $("#uexq").oninput = () => { const q = $("#uexq").value.toUpperCase(); document.querySelectorAll("#uextab tr").forEach((tr) => tr.style.display = !q || tr.dataset.c.includes(q) ? "" : "none"); };
  await load();
  if (code) showProduct(code);
}
async function showProduct(code) {
  clearCharts();
  const d = await api("/api/universe/" + encodeURIComponent(code));
  const p = d.product;
  const q = p.quality || {};
  $("#udetail").innerHTML = `<h3>${esc(p.code)} · ${esc(p.name)} ${pill(p.level || "MASTER_ONLY", p.research ? "ok" : "")}</h3>
  <div class="kv"><span class="k">Exchange</span><span>${esc(p.exchange)} (${esc(p.nh_exch_cd)})</span><span class="k">Class</span><span>${esc(p.asset_class)}</span>
  <span class="k">Currency</span><span>${esc(p.currency || "—")}</span><span class="k">Contract unit</span><span class="mono">${p.contract_size ? fint(p.contract_size) : "—"}</span>
  <span class="k">Tick</span><span class="mono">${p.tick_size ?? "—"} = ${p.tick_value ?? "—"}</span><span class="k">Multiplier</span><span class="mono">${p.multiplier ? fmt(p.multiplier, 2) : "—"}</span>
  <span class="k">Margin/contract</span><span class="mono">${p.margin_per_contract ? fint(p.margin_per_contract) : "—"}</span>
  <span class="k">Hours (KST)</span><span class="mono">${esc(p.trading_hours_kst || "—")}</span><span class="k">Settlement</span><span class="mono">${esc(p.settlement_time_kst || "—")}</span>
  <span class="k">Front (volume)</span><span class="mono">${esc(p.front_contract)}</span><span class="k">Data</span><span class="mono small">${q.first ? esc(q.first.slice(0, 10)) + " → " + esc(q.last.slice(0, 10)) + ` · ${q.sessions} sessions · window-good ${q.window_good_days}d` : "minute history not collected"}</span>
  <span class="k">Source</span><span class="small muted">${esc(p.source)}</span>
  <span class="k">REST probe</span><span class="small mono">${p.probe ? `${esc(p.probe.probed_contract || "")} · daily ${p.probe.daily_ok ? "OK" : "✗"} · 5m ${p.probe.minute_ok ? "OK" : "✗"} · 호가 ${esc(p.probe.quote_state)} · 주문가능 ${p.probe.orderable_qty_buy ?? "—"}${Object.keys(p.probe.errors || {}).length ? " · 오류 " + esc(JSON.stringify(p.probe.errors)) : ""}` : "—"}</span>
  <span class="k">Tradable</span><span class="small">미확정 (DEMO 체결 검증 0건; 별도 승인 전 주문 금지)${p.spec_rules_ok ? " · 증거금·시간·호가단위 규칙 충족" : ""}</span></div>
  ${p.research_reasons?.length ? `<div class="note">Research 제외 사유: ${p.research_reasons.map(esc).join("; ")}</div>` : ""}
  ${p.tradable_reasons?.length && p.research ? `<div class="note">주문 규칙 미충족: ${p.tradable_reasons.map(esc).join("; ")}</div>` : ""}
  <h3 style="margin-top:12px">Price · <span class="seg"><button class="on" id="pc1">Daily</button><button id="pc2">30m (continuous)</button></span></h3>
  <div class="chart" id="pchart"></div>
  <h3 style="margin-top:12px">Contracts (${d.contracts.length})</h3><div class="scroll" style="max-height:200px"><table><tr><th>Symbol</th><th>Kind</th><th>Expiry</th><th>Front</th><th class="num">5m bars</th></tr>
  ${d.contracts.slice(0, 80).map((c) => `<tr><td class="mono">${esc(c.symbol)}</td><td class="small">${esc(c.kind)}</td><td class="mono small">${esc(c.expiry_date || c.expiry_yyyymm || "")}${c.expiry2_yyyymm ? "/" + esc(c.expiry2_yyyymm) : ""}</td><td>${c.front_by_volume ? "●" : ""}</td><td class="num">${(d.contract_quality[c.symbol] || {}).rows ?? "—"}</td></tr>`).join("")}</table></div>
  <h3 style="margin-top:12px">Economic relations (${d.relations.length})</h3>
  ${d.relations.length ? d.relations.map((r) => `<div class="small" style="margin:4px 0"><a href="#/graph/${esc(r.relation_id)}">${esc(r.relation_id)}</a> ${esc(r.source_product)} → ${esc(r.target_product)} ${pill(r.relationship_type)} <span class="muted">${esc((r.economic_mechanism || "").slice(0, 110))}</span></div>`).join("") : empty("연결된 관계 없음")}`;
  const draw = (mode) => {
    charts.forEach((c) => c.remove()); charts = [];
    const el = $("#pchart"); el.innerHTML = "";
    const data = mode === "daily" ? d.daily.filter((x) => x.open && x.close) : d.intraday_30m;
    if (!data.length) { el.innerHTML = empty("시세 데이터 없음"); return; }
    const c = mkChart(el);
    const s = c.addCandlestickSeries({ upColor: "#4fbf8b", downColor: "#e5697b", wickUpColor: "#4fbf8b", wickDownColor: "#e5697b", borderVisible: false });
    s.setData(data.map((x) => ({ time: x.time, open: x.open, high: x.high, low: x.low, close: x.close })));
    c.timeScale().fitContent();
  };
  $("#pc1").onclick = () => { $("#pc1").classList.add("on"); $("#pc2").classList.remove("on"); draw("daily"); };
  $("#pc2").onclick = () => { $("#pc2").classList.add("on"); $("#pc1").classList.remove("on"); draw("30m"); };
  draw("daily");
}

/* ============================================================================ 03 market graph */
// Korean display names (labels only; data comes from NH, whose Korean names arrive garbled)
const KO = { CL: "WTI 원유", CL_M2: "WTI 원유 차월물", HO: "난방유", HO_M2: "난방유 차월물", RB: "RBOB 휘발유", RB_M2: "휘발유 차월물",
  NG: "천연가스", NG_M2: "천연가스 차월물", MCL: "마이크로 WTI", MGC: "마이크로 금", GC: "금", SI: "은", HG: "구리", PL: "백금", PA: "팔라듐",
  MES: "마이크로 S&P500", ES: "E-mini S&P500", MNQ: "마이크로 나스닥100", NQ: "E-mini 나스닥100", SNK: "SGX 닛케이225", DX: "달러인덱스",
  M2K: "마이크로 러셀2000", MYM: "마이크로 다우", ZN: "미국 10년물", ZF: "미국 5년물", ZT: "미국 2년물", ZB: "미국 30년물", TN: "울트라 10년물",
  UB: "울트라 국채", SR3: "3개월 SOFR", FGBL: "독일 Bund", FGBM: "독일 Bobl", FGBS: "독일 Schatz", FGBX: "독일 Buxl", FOAT: "프랑스 OAT",
  "6E": "유로/달러", "6J": "엔/달러", "6B": "파운드/달러", "6A": "호주달러", "6C": "캐나다달러", "6S": "스위스프랑", "6M": "멕시코페소",
  "6N": "뉴질랜드달러", M6E: "마이크로 유로", HCUS: "달러/위안(HKEX)", SUC: "달러/위안(SGX)", ZC: "옥수수", ZS: "대두", ZM: "대두박",
  ZL: "대두유", ZW: "소맥", KW: "KC 소맥", LE: "생우", HE: "돈육", GF: "비육우", VX: "VIX" };
const CLUSTER_ORDER = [["ENERGY", "에너지"], ["PRECIOUS_METALS", "귀금속"], ["INDUSTRIAL_METALS", "산업금속"], ["EQUITY_INDEX", "주가지수"],
  ["RATES", "금리"], ["FX", "통화"], ["AGRICULTURE", "농산물"], ["LIVESTOCK", "축산물"], ["OTHER", "기타"]];
const CLUSTER_KO = Object.fromEntries(CLUSTER_ORDER);
const ko = (code) => KO[code] || KO[String(code).replace("_M2", "")] || "";
let GRAPH_POS = null;   // shared positions so a product keeps its place when switching tabs

function clusterLayout(allNodes) {
  const byCls = {};
  allNodes.forEach((n) => { const c = CLUSTER_KO[n.asset_class] ? n.asset_class : "OTHER"; (byCls[c] = byCls[c] || new Set()).add(n.id); });
  const pos = {}, boxes = {};
  const colW = 640, rowH = 520;   // generous gaps between asset-class clusters
  CLUSTER_ORDER.forEach(([cls], k) => {
    const ids = [...(byCls[cls] || [])].sort((a, b) => a.replace("_M2", "~").localeCompare(b.replace("_M2", "~")));
    if (!ids.length) return;
    const cx = (k % 3) * colW, cy = Math.floor(k / 3) * rowH;
    const cols = Math.max(2, Math.ceil(Math.sqrt(ids.length * 1.4)));
    ids.forEach((id, i) => { pos[id] = { x: cx + (i % cols) * 130 - (cols - 1) * 65, y: cy + Math.floor(i / cols) * 104 - 90 }; });
    boxes[cls] = { n: ids.length };
  });
  return pos;
}

async function pageGraph(relId) {
  setTitle("Market Graph", "Economic · Statistical · Predictive · Research Lineage — 표시 임계값은 시각화 필터이며 전략 선정과 무관");
  PAGE().innerHTML = `<div class="toolbar">
    <span class="seg" id="gview"><button data-v="economic" class="on">Economic</button><button data-v="statistical">Statistical</button><button data-v="predictive">Predictive</button><button data-v="lineage">Research Lineage</button></span>
    <select id="gcls"><option value="">전체 상품군</option></select><select id="gtype"><option value="">전체 관계유형</option></select><select id="gstat"><option value="">전체 상태</option></select>
    <span id="gextra"></span><button id="gfit">Fit</button><button id="greset">선택 해제</button></div>
  <div class="split"><div style="position:relative"><div id="cy"></div><div id="gtip" class="card" style="position:absolute;display:none;pointer-events:none;max-width:320px;font-size:11.5px;z-index:9;padding:8px 10px"></div>
    <div class="legend" id="glegend" style="margin-top:6px"></div></div>
  <div class="card detail" id="gdetail"></div></div>`;
  let view = "economic", data = null;
  const T = await tracks().catch(() => null);
  if (!GRAPH_POS) {
    const all = await Promise.all(["economic", "statistical", "predictive"].map((v) => api("/api/graph?view=" + v)));
    GRAPH_POS = clusterLayout(all.flatMap((d) => d.nodes));
  }
  document.querySelectorAll("#gview button").forEach((b) => b.onclick = () => { document.querySelectorAll("#gview button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); view = b.dataset.v; load(); });
  ["#gcls", "#gtype", "#gstat"].forEach((s) => $(s).onchange = () => applyFilter());
  $("#gfit").onclick = () => cy && cy.fit(cy.elements(":visible"), 30);
  $("#greset").onclick = () => { if (cy) { cy.elements().removeClass("dim hl").unselect(); } summaryPanel(); };

  async function load() {
    data = await api("/api/graph?view=" + view);
    if (view === "lineage") return drawLineage(data);
    const cls = [...new Set(data.nodes.map((n) => n.asset_class))].sort();
    const types = [...new Set(data.edges.map((e) => e.type))].sort();
    const sts = [...new Set(data.edges.map((e) => e.status || e.val_status).filter(Boolean))].sort();
    $("#gcls").innerHTML = `<option value="">전체 상품군</option>` + cls.map((c) => `<option value="${c}">${CLUSTER_KO[c] || c}</option>`).join("");
    $("#gtype").innerHTML = `<option value="">전체 관계유형</option>` + types.map((c) => `<option>${c}</option>`).join("");
    $("#gstat").innerHTML = `<option value="">전체 상태</option>` + sts.map((c) => `<option>${c}</option>`).join("");
    $("#gextra").innerHTML = view === "statistical"
      ? `|corr| ≥ <input id="gthr" type="range" min="0.2" max="0.95" step="0.05" value="0.6" style="width:110px;vertical-align:middle"> <span id="gthrv" class="mono">0.60</span> · Top-K <input id="gtopk" type="number" min="5" max="300" value="30" style="width:64px">`
      : view === "predictive" ? `|t| ≥ <input id="gthr" type="range" min="1" max="6" step="0.5" value="2" style="width:110px;vertical-align:middle"> <span id="gthrv" class="mono">2.0</span> <label class="small"><input id="gconf" type="checkbox"> 검증구간 확인된 관계만</label>`
      : `<label class="small"><input id="ghyp" type="checkbox" checked> HYPOTHESIS 포함</label> <label class="small"><input id="grej" type="checkbox"> 기각된 관계 포함</label>`;
    ["#gthr", "#gtopk", "#gconf", "#ghyp", "#grej"].forEach((s) => { const el = $(s); if (el) el.oninput = () => { if ($("#gthrv")) $("#gthrv").textContent = Number($("#gthr").value).toFixed(view === "statistical" ? 2 : 1); applyFilter(); }; });
    drawNetwork();
  }
  function edgeStyleData(e) {
    if (view === "statistical") { const a = Math.abs(e.weight); return { w: 0.6 + 7 * Math.max(0, a - 0.2) / 0.8, op: 0.25 + 0.75 * a, color: e.weight >= 0 ? "#5fb3b3" : "#e5697b" }; }
    if (view === "predictive") { const a = Math.min(Math.abs(e.t), 8); return { w: 0.6 + a * 0.7, op: 0.3 + a / 11, color: e.val_status === "CONFIRMED_IN_VALIDATION" ? "#e39a5a" : "#8a6a4a" }; }
    const st = e.strength;
    return { w: 1 + 3 * st, op: 0.35 + 0.6 * st, color: e.origin === "BRIEF" ? "#d9c35c" : String(e.status).startsWith("REJECTED") ? "#5b2c35" : e.status === "ECONOMIC_HYPOTHESIS_REVIEWED" ? "#6ea8fe" : "#4a6a9e" };
  }
  function drawNetwork() {
    if (cy) cy.destroy();
    const present = new Set(data.nodes.map((n) => CLUSTER_KO[n.asset_class] ? n.asset_class : "OTHER"));
    const parents = CLUSTER_ORDER.filter(([c]) => present.has(c)).map(([c, k]) => ({ data: { id: "C:" + c, label: k, isCluster: 1 } }));
    const nodes = data.nodes.map((n) => { const c = CLUSTER_KO[n.asset_class] ? n.asset_class : "OTHER";
      return { data: { id: n.id, parent: "C:" + c, label: n.label, cls: n.asset_class, color: CLASS_COLOR[n.asset_class] || "#8b96a8", raw: n }, position: { ...(GRAPH_POS[n.id] || { x: 0, y: 0 }) } }; });
    const edges = data.edges.map((e) => { const st = edgeStyleData(e); return { data: { id: "e:" + e.id, source: e.source, target: e.target, directed: e.directed ? 1 : 0, w: st.w, op: st.op, color: st.color, raw: e } }; });
    cy = cytoscape({ container: $("#cy"), elements: parents.concat(nodes, edges), layout: { name: "preset", padding: 30 }, wheelSensitivity: 0.25, minZoom: 0.2, maxZoom: 3,
      style: [
        { selector: "node[isCluster = 1]", style: { "background-color": "#131a26", "background-opacity": 0.6, "border-color": "#263042", "border-width": 1, label: "data(label)", "text-valign": "top", "text-halign": "center", color: "#8b96a8", "font-size": 13, "font-weight": 600, padding: 26, shape: "round-rectangle" } },
        { selector: "node[!isCluster]", style: { "background-color": "data(color)", label: "data(label)", color: "#d8dee9", "font-size": 9, "text-valign": "bottom", "text-halign": "center", "text-margin-y": 7, width: 12, height: 12, "border-width": 1, "border-color": "#0d1016", "text-background-color": "#121722", "text-background-opacity": 0.85, "text-background-padding": 2 } },
        { selector: "edge", style: { width: "data(w)", "line-color": "data(color)", opacity: "data(op)", "curve-style": "bezier" } },
        { selector: "edge[directed = 1]", style: { "target-arrow-shape": "triangle", "target-arrow-color": "data(color)", "arrow-scale": 0.9 } },
        { selector: ".hidden", style: { display: "none" } },
        { selector: ".dim", style: { opacity: 0.07 } },
        { selector: "edge.hl", style: { opacity: 1, "z-index": 9 } },
        { selector: "node:selected", style: { "border-color": "#fff", "border-width": 3 } },
        { selector: "edge:selected", style: { "line-color": "#ffffff", "target-arrow-color": "#ffffff", opacity: 1 } }] });
    // keep labels and nodes at a constant on-screen size (readable when fitted, not oversized when zoomed in)
    const rescale = () => {
      const z = cy.zoom();
      cy.batch(() => {
        cy.nodes("[!isCluster]").style({ "font-size": 10.5 / z, "text-margin-y": 6 / z, width: 11 / z, height: 11 / z,
          "text-background-padding": 2 / z, "border-width": 1 / z });
        cy.nodes("[isCluster = 1]").style({ "font-size": 13 / z, padding: 22 / z, "border-width": 1 / z });
        cy.edges().forEach((e) => e.style({ width: e.data("w") / Math.max(z, 0.35), "arrow-scale": 0.9 / Math.max(z, 0.5) }));
      });
    };
    cy.on("zoom", rescale);
    cy.on("dragfree", "node[!isCluster]", (ev) => { GRAPH_POS[ev.target.id()] = { ...ev.target.position() }; });
    cy.on("tap", "edge", (ev) => { focusEdge(ev.target); showEdge(ev.target.data("raw")); });
    cy.on("tap", "node[!isCluster]", (ev) => focusNode(ev.target));
    cy.on("tap", (ev) => { if (ev.target === cy) { cy.elements().removeClass("dim hl"); summaryPanel(); } });
    cy.on("mouseover", "edge", (ev) => tip(ev.target.data("raw"), ev.renderedPosition));
    cy.on("mouseout", "edge", () => { $("#gtip").style.display = "none"; });
    cy.on("mouseover", "node[!isCluster]", (ev) => {
      const n = ev.target.data("raw"), el = $("#gtip"), p = ev.renderedPosition;
      const deg = data.edges.filter((e) => (e.source === n.id || e.target === n.id) && visibleEdge(e)).length;
      el.innerHTML = `<b>${esc(n.label)}</b> · ${esc(ko(n.id))}<div class="muted">${esc(n.name || "")}</div><div class="small">${esc(CLUSTER_KO[n.asset_class] || n.asset_class)} · 표시 관계 ${deg}</div>`;
      el.style.left = Math.min(p.x + 14, $("#cy").clientWidth - 330) + "px"; el.style.top = (p.y + 10) + "px"; el.style.display = "block";
    });
    cy.on("mouseout", "node", () => { $("#gtip").style.display = "none"; });
    $("#glegend").innerHTML = legendHtml();
    applyFilter();
    cy.fit(cy.elements(":visible"), 30);
    rescale();
    if (relId) { const e = cy.getElementById("e:" + relId); if (e.nonempty()) { e.select(); focusEdge(e); showEdge(e.data("raw")); } }
  }
  function legendHtml() {
    const cls = CLUSTER_ORDER.map(([c, k]) => `<span><i style="background:${CLASS_COLOR[c] || "#8b96a8"}"></i>${k}</span>`).join("");
    const e = view === "statistical" ? `<span><i style="background:#5fb3b3"></i>양(+) 상관</span><span><i style="background:#e5697b"></i>음(−) 상관</span><span class="faint">두께·투명도 = |corr|</span>`
      : view === "predictive" ? `<span><i style="background:#e39a5a"></i>검증구간 재확인</span><span><i style="background:#8a6a4a"></i>학습구간만</span><span class="faint">화살표 = 선행→후행, 두께 = |t|</span>`
      : `<span><i style="background:#6ea8fe"></i>LLM 관계(독립검토 통과)</span><span><i style="background:#4a6a9e"></i>LLM 가설</span><span><i style="background:#d9c35c"></i>과제 정의(인간) 관계</span><span class="faint">화살표 = 방향성 있는 관계</span>`;
    return cls + `<span style="width:16px"></span>` + e;
  }
  function visibleEdge(e) {
    const c = $("#gcls").value, t = $("#gtype").value, s = $("#gstat").value;
    if (t && e.type !== t) return false;
    if (s && (e.status || e.val_status) !== s) return false;
    if (c) { const a = data.nodes.find((n) => n.id === e.source), b = data.nodes.find((n) => n.id === e.target); if (a?.asset_class !== c && b?.asset_class !== c) return false; }
    if (view === "statistical") return Math.abs(e.weight) >= Number($("#gthr").value);
    if (view === "predictive") return Math.abs(e.t) >= Number($("#gthr").value) && (!$("#gconf").checked || e.val_status === "CONFIRMED_IN_VALIDATION");
    if (view === "economic") { if (!$("#grej").checked && String(e.status).startsWith("REJECTED")) return false; if (!$("#ghyp").checked && e.status === "HYPOTHESIS") return false; }
    return true;
  }
  function applyFilter() {
    if (!cy || view === "lineage") return;
    let vis = data.edges.filter(visibleEdge);
    if (view === "statistical") vis = vis.sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, Number($("#gtopk").value) || 30);
    const ids = new Set(vis.map((e) => "e:" + e.id));
    cy.edges().forEach((e) => e.toggleClass("hidden", !ids.has(e.id())));
    const used = new Set(vis.flatMap((e) => [e.source, e.target]));
    cy.nodes("[!isCluster]").forEach((n) => n.toggleClass("hidden", view !== "economic" && !used.has(n.id())));
    cy.elements().removeClass("dim hl");
    summaryPanel(vis);
  }
  function focusNode(n) {
    cy.elements().addClass("dim").removeClass("hl");
    const hood = n.closedNeighborhood().filter(":visible");
    hood.removeClass("dim"); hood.edges().addClass("hl"); cy.nodes("[isCluster = 1]").removeClass("dim");
    showNode(n.id());
  }
  function focusEdge(e) {
    cy.elements().addClass("dim").removeClass("hl");
    e.removeClass("dim").addClass("hl"); e.connectedNodes().removeClass("dim"); cy.nodes("[isCluster = 1]").removeClass("dim");
  }
  function edgeLine(e) {
    if (view === "statistical") return `corr ${fmt(e.weight, 2)} · EG p ${fmt(e.eg_pvalue, 3)} · ADF p ${fmt(e.adf_pvalue, 3)} · 반감기 ${fmt(e.half_life_bars, 0)}봉`;
    if (view === "predictive") return `β ${fmt(e.weight, 3)} · 학습 t ${fmt(e.t, 2)} · 검증 t ${fmt(e.val_t, 2)} · ${esc(e.val_status || "")}`;
    return `${esc(e.type)} · ${esc(e.status)}${e.factors?.length ? ` · 팩터 ${e.factors.length}` : ""}`;
  }
  function tip(e, p) {
    const el = $("#gtip");
    el.innerHTML = `<b>${esc(e.source)} ${e.directed ? "→" : "↔"} ${esc(e.target)}</b> <span class="faint">${esc(ko(e.source))} / ${esc(ko(e.target))}</span><div>${edgeLine(e)}</div>${e.mechanism ? `<div class="muted">${esc(e.mechanism).slice(0, 160)}</div>` : ""}`;
    el.style.left = Math.min(p.x + 14, $("#cy").clientWidth - 330) + "px"; el.style.top = (p.y + 10) + "px"; el.style.display = "block";
  }
  function summaryPanel(vis) {
    if (!data) return;
    vis = vis || data.edges.filter(visibleEdge);
    const nodesVis = new Set(vis.flatMap((e) => [e.source, e.target]));
    const dist = {};
    vis.forEach((e) => { [e.source, e.target].forEach((id) => { const n = data.nodes.find((x) => x.id === id); const k = CLUSTER_KO[n?.asset_class] || "기타"; dist[k] = (dist[k] || 0) + 1; }); });
    const top = [...vis].sort((a, b) => (b.strength ?? 0) - (a.strength ?? 0)).slice(0, 10);
    const m = data.meta || {};
    const per = view === "statistical" ? `학습 구간 ${esc(m.period?.first)} ~ ${esc(m.period?.last)} (${m.period?.n_days}일, 5분 수익률)` : view === "predictive" ? `학습 ${esc((m.period?.train || []).join(" ~ "))} · 검증 ${esc((m.period?.validation || []).join(" ~ "))} (Holdout 미사용)` : "LLM 관계 추출 + 독립 검토 + 과제 정의 관계 (데이터 미사용)";
    $("#gdetail").innerHTML = `<h3>${esc({ economic: "Economic Graph", statistical: "Statistical Graph", predictive: "Predictive Graph" }[view])} 요약</h3>
      <div class="kv"><span class="k">표시 상품</span><span class="mono">${nodesVis.size} / ${data.nodes.length}</span><span class="k">표시 관계</span><span class="mono">${vis.length} / ${data.edges.length}</span>
      <span class="k">데이터 기준</span><span class="small">${per}</span><span class="k">필터</span><span class="small mono">${esc([$("#gcls").value && CLUSTER_KO[$("#gcls").value], $("#gtype").value, $("#gstat").value, $("#gthr") && ($("#gthr").value + (view === "statistical" ? " |corr|" : " |t|")), $("#gtopk") && ("Top-" + $("#gtopk").value)].filter(Boolean).join(" · ") || "없음")}</span>
      <span class="k">결과 기준</span><span class="small">${esc(m.generated_at || "")}</span></div>
      <h3 style="margin-top:10px">상품군별 관계 분포 (끝점 기준)</h3>${Object.entries(dist).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<div class="funnel"><div class="row" style="grid-template-columns:70px 1fr 30px"><span class="small">${esc(k)}</span><div class="bar" style="width:${100 * v / Math.max(...Object.values(dist))}%"></div><span class="num small">${v}</span></div></div>`).join("") || "<span class='muted'>—</span>"}
      <h3 style="margin-top:10px">주요 관계</h3>${top.map((e) => `<div class="small" style="margin:3px 0"><a href="javascript:void(0)" data-e="${esc(e.id)}">${esc(e.source)} ${e.directed ? "→" : "↔"} ${esc(e.target)}</a> <span class="muted">${edgeLine(e)}</span></div>`).join("") || "<span class='muted'>표시할 관계가 없습니다 (필터를 완화하세요).</span>"}
      ${view === "predictive" ? `<div class="note">${esc(m.note || "")}</div>` : ""}<div class="note">표시 임계값·Top-K는 화면 가독성 필터입니다. 연구 관계·팩터·전략 선정 기준을 바꾸지 않습니다.</div>${graphBasisNote(data, T, view)}`;
    $("#gdetail").querySelectorAll("a[data-e]").forEach((a) => a.onclick = () => { const el = cy.getElementById("e:" + a.dataset.e); el.select(); focusEdge(el); showEdge(el.data("raw")); });
  }
  async function showEdge(e) {
    const factorLinks = (fs) => (fs || []).map((f) => `<div class="small"><a href="#/factors/${esc(f.factor_id)}">${esc(f.factor_id)}</a> ${pill(f.state)} <span class="muted">${esc(f.group)} · val net ${f.val_net !== undefined && f.val_net !== null ? usd(f.val_net) : "—"}</span></div>`).join("");
    const pairBtn = `<a href="#/pair/${esc(e.source)}|${esc(e.target)}"><button>Pair Explorer →</button></a>`;
    if (view === "statistical") {
      const rel = await api("/api/graph?view=economic").then((d) => d.edges.filter((x) => (x.source === e.source && x.target === e.target) || (x.source === e.target && x.target === e.source)));
      $("#gdetail").innerHTML = `<h3>${esc(e.source)} ~ ${esc(e.target)} ${pill("STATISTICAL")}</h3><div class="muted small">${esc(ko(e.source))} · ${esc(ko(e.target))}</div>
        <div class="kv" style="margin-top:6px"><span class="k">상관계수 (5분 수익률)</span><span class="mono">${fmt(e.weight, 3)} ${e.weight >= 0 ? "(+)" : "(−)"}</span><span class="k">Engle-Granger p</span><span class="mono">${fmt(e.eg_pvalue, 3)}</span>
        <span class="k">ADF p (스프레드)</span><span class="mono">${fmt(e.adf_pvalue, 3)}</span><span class="k">정적 헤지비율</span><span class="mono">${fmt(e.hedge_ratio, 3)}</span><span class="k">반감기</span><span class="mono">${fmt(e.half_life_bars, 0)}봉 (${fmt((e.half_life_bars || 0) / 12, 1)}h)</span>
        <span class="k">분석 기간</span><span class="small">${esc(data.meta?.period?.first)} ~ ${esc(data.meta?.period?.last)} (학습 구간)</span></div>
        <h3 style="margin-top:10px">경제적 관계 대응</h3>${rel.length ? rel.map((r) => `<div class="small"><a href="#/graph/${esc(r.id)}">${esc(r.id)}</a> ${pill(r.type)} <span class="muted">${esc((r.mechanism || "").slice(0, 120))}</span></div>`).join("") : "<span class='muted small'>경제적 관계로 등록되지 않은 순수 통계 관계</span>"}
        <div class="note">상관관계는 인과관계가 아니며, 높은 상관이 미래 수익률 예측력을 뜻하지 않습니다.</div><div style="margin-top:6px">${pairBtn}</div>`;
      return;
    }
    if (view === "predictive") {
      $("#gdetail").innerHTML = `<h3>${esc(e.source)} → ${esc(e.target)} ${pill("PREDICTIVE")} ${pill(e.val_status || "", e.val_status === "CONFIRMED_IN_VALIDATION" ? "ok" : "warn")}</h3><div class="muted small">선행 ${esc(ko(e.source))} → 후행 ${esc(ko(e.target))}</div>
        <div class="kv" style="margin-top:6px"><span class="k">예측 시차</span><span class="mono">선행 ${e.k}봉 누적수익률 → 이후 ${e.h}봉 (각 5분)</span><span class="k">β (학습)</span><span class="mono">${fmt(e.weight, 4)}</span><span class="k">HAC t (학습)</span><span class="mono">${fmt(e.t, 2)} (n ${fint(e.n)})</span>
        <span class="k">β / t (검증)</span><span class="mono">${fmt(e.val_beta, 4)} / ${fmt(e.val_t, 2)}</span><span class="k">평가 기간</span><span class="small">${esc((data.meta?.period?.train || []).join(" ~ "))} · 검증 ${esc((data.meta?.period?.validation || []).join(" ~ "))}</span></div>
        <div class="note">통제변수: 후행 상품 자체 과거수익률, 미국 주가지수(MES). 통계적 예측력이며 경제적 인과관계를 의미하지 않습니다. Holdout 구간은 사용하지 않았습니다.</div><div>${pairBtn}</div>`;
      return;
    }
    const d = await api("/api/relations/" + encodeURIComponent(e.id));
    const r = d.relation, st = d.statistical, rv = r.review;
    $("#gdetail").innerHTML = `<h3>${esc(r.relation_id)} · ${esc(r.source_product)} ${r.directionality === "SOURCE_TO_TARGET" ? "→" : "↔"} ${esc(r.target_product)}</h3><div class="muted small">${esc(ko(e.source))} · ${esc(ko(e.target))}</div>
      <div style="margin-top:4px">${pill(r.relationship_type)} ${pill(r.status || "", r.status === "ECONOMIC_HYPOTHESIS_REVIEWED" ? "info" : String(r.status).startsWith("REJECTED") ? "bad" : "warn")} ${pill(r.origin || e.origin)}</div>
      <h3 style="margin-top:10px">금융공학적 메커니즘</h3><div>${esc(r.economic_mechanism)}</div>
      ${r.expected_effect ? `<h3 style="margin-top:10px">LLM 가설</h3><div>${esc(r.expected_effect)}</div>` : ""}
      ${r.applicability_conditions ? `<h3 style="margin-top:10px">적용 조건 / 실패 조건</h3><div class="small">${r.applicability_conditions.map(esc).join("; ")}</div><div class="small muted">${(r.potential_failure_conditions || []).map(esc).join("; ")}</div>` : ""}
      ${r.unit_note ? `<div class="note">단위: ${esc(r.unit_note)}</div>` : ""}
      <h3 style="margin-top:10px">근거 자료</h3>${(r.supporting_evidence || []).map((x) => { const ev = d.evidence.find((v) => v.id === x); return ev ? `<div class="small"><a href="${esc(ev.url)}" target="_blank" rel="noopener">${esc(x)} ${esc(ev.title)}</a> <span class="faint">${esc(ev.access)}</span></div>` : `<div class="small muted">${esc(x)}</div>`; }).join("") || "<span class='muted'>—</span>"}
      ${rv ? `<h3 style="margin-top:10px">독립 검토</h3><div class="small">${pill(rv.verdict)} evidence ${pill(rv.evidence_consistency)}</div><div class="small muted">${esc(rv.unit_check)}</div>` : ""}
      <h3 style="margin-top:10px">통계 검증 (학습 구간)</h3>${st ? `<div class="kv"><span class="k">corr</span><span class="mono">${fmt(st.corr_ret_5m, 3)}</span><span class="k">EG / ADF p</span><span class="mono">${fmt(st.eg_pvalue, 3)} / ${fmt(st.adf_pvalue, 3)}</span><span class="k">반감기</span><span class="mono">${fmt(st.half_life_bars, 0)}봉</span></div>` : "<span class='muted small'>측정값 없음</span>"}
      ${d.predictive.map((p) => `<div class="small mono">${esc(p.source)}→${esc(p.target)} β=${fmt(p.beta_src, 4)} t=${fmt(p.t_src, 2)}</div>`).join("")}
      <h3 style="margin-top:10px">관련 팩터 · 백테스트</h3>${factorLinks(e.factors) || "<span class='muted small'>—</span>"}
      <div style="margin-top:8px;display:flex;gap:6px"><a href="#/factors"><button>Factor Lab →</button></a>${pairBtn}</div>`;
  }
  function showNode(id) {
    const n = data.nodes.find((x) => x.id === id) || {};
    const es = data.edges.filter((e) => (e.source === id || e.target === id) && visibleEdge(e)).sort((a, b) => (b.strength ?? 0) - (a.strength ?? 0));
    $("#gdetail").innerHTML = `<h3>${esc(n.label)} · ${esc(ko(id))}</h3><div class="muted small">${esc(n.name || "")} · ${esc(CLUSTER_KO[n.asset_class] || n.asset_class)} · ${pill(n.level || "", n.research ? "ok" : "")}</div>
      <h3 style="margin-top:10px">연결 관계 (${es.length})</h3>${es.map((e) => `<div class="small" style="margin:3px 0"><a href="javascript:void(0)" data-e="${esc(e.id)}">${esc(e.source)} ${e.directed ? "→" : "↔"} ${esc(e.target)}</a> <span class="muted">${edgeLine(e)}</span></div>`).join("") || "<span class='muted'>—</span>"}
      <div style="margin-top:8px;display:flex;gap:6px"><a href="#/universe/${esc(String(id).replace("_M2", ""))}"><button>Universe 상세 →</button></a></div>`;
    $("#gdetail").querySelectorAll("a[data-e]").forEach((a) => a.onclick = () => { const el = cy.getElementById("e:" + a.dataset.e); el.select(); focusEdge(el); showEdge(es.find((x) => x.id === a.dataset.e)); });
  }
  function drawLineage(lin) {
    if (cy) cy.destroy();
    $("#gextra").innerHTML = `<label class="small"><input id="lstrat" type="checkbox" checked> 전략까지 이어진 계보만</label> <select id="larm"><option value="">전체 실험군</option>${[...new Set(lin.nodes.filter((n) => n.group).map((n) => n.group))].map((g) => `<option>${g}</option>`).join("")}</select>`;
    const COLS = { Evidence: 0, Mechanism: 1, Hypothesis: 2, Factor: 3, Validation: 4, Strategy: 5, Trade: 6 };
    const COLNAME = ["Paper / 공식 자료", "Economic Relationship", "Hypothesis", "Factor", "Validation", "Strategy", "Trade"];
    const colColor = { Evidence: "#d9c35c", Mechanism: "#b48ead", Hypothesis: "#88c0a0", Factor: "#e39a5a", Validation: "#8b96a8", Strategy: "#4fbf8b", Trade: "#6ea8fe" };
    const render = () => {
      if (cy) cy.destroy();
      let nodes = lin.nodes.filter((n) => n.type in COLS);
      let edges = lin.edges.filter((e) => nodes.some((n) => n.id === e.source) && nodes.some((n) => n.id === e.target));
      const arm = $("#larm").value;
      if (arm) { const keepF = new Set(nodes.filter((n) => n.type === "Factor" && n.group === arm).map((n) => n.label)); nodes = nodes.filter((n) => !["Hypothesis", "Factor", "Validation", "Strategy", "Trade"].includes(n.type) || keepF.has(n.id.split(":").slice(1).join(":")) || [...keepF].some((f) => n.id.endsWith(f))); }
      if ($("#lstrat").checked) {
        const ids = new Set(nodes.map((n) => n.id)); const adjIn = {}; edges.forEach((e) => { (adjIn[e.target] = adjIn[e.target] || []).push(e.source); });
        const keep = new Set(); const stack = nodes.filter((n) => n.type === "Trade" || n.type === "Strategy").map((n) => n.id);
        while (stack.length) { const x = stack.pop(); if (keep.has(x)) continue; keep.add(x); (adjIn[x] || []).forEach((p) => stack.push(p)); }
        nodes = nodes.filter((n) => keep.has(n.id));
      }
      const ids = new Set(nodes.map((n) => n.id));
      edges = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
      // barycentric ordering column by column to reduce crossings
      const y = {}, preds = {};
      edges.forEach((e) => { (preds[e.target] = preds[e.target] || []).push(e.source); });
      for (let c = 0; c <= 6; c++) {
        const col = nodes.filter((n) => COLS[n.type] === c);
        col.forEach((n, i) => { const ps = (preds[n.id] || []).filter((p) => p in y); n._b = ps.length ? ps.reduce((s, p) => s + y[p], 0) / ps.length : i; });
        col.sort((a, b) => a._b - b._b).forEach((n, i) => { y[n.id] = i; });
      }
      const maxRows = Math.max(...[0, 1, 2, 3, 4, 5, 6].map((c) => nodes.filter((n) => COLS[n.type] === c).length), 1);
      const els = nodes.map((n) => { const c = COLS[n.type]; const cnt = nodes.filter((m) => COLS[m.type] === c).length; const gap = Math.max(18, Math.min(40, 900 / cnt));
        return { data: { id: n.id, label: String(n.label || "").slice(0, 42), type: n.type, raw: n, color: n.type === "Validation" ? (STATE_CLASS[n.state] === "ok" ? "#4fbf8b" : STATE_CLASS[n.state] === "bad" ? "#e5697b" : STATE_CLASS[n.state] === "info" ? "#6ea8fe" : "#d9a35a") : colColor[n.type] },
          position: { x: c * 250, y: (y[n.id] - (cnt - 1) / 2) * gap } }; });
      const heads = COLNAME.map((t, c) => ({ data: { id: "H" + c, label: t, head: 1 }, position: { x: c * 250, y: -Math.max(...[0, 1, 2, 3, 4, 5, 6].map((k) => nodes.filter((n) => COLS[n.type] === k).length * Math.max(18, Math.min(40, 900 / Math.max(1, nodes.filter((n) => COLS[n.type] === k).length))) / 2)) - 40 }, locked: true }));
      cy = cytoscape({ container: $("#cy"), elements: heads.concat(els, edges.map((e, i) => ({ data: { id: "l" + i, source: e.source, target: e.target } }))), layout: { name: "preset" }, minZoom: 0.05, maxZoom: 3, wheelSensitivity: 0.25,
        style: [{ selector: "node", style: { shape: "round-rectangle", "background-color": "data(color)", label: "data(label)", "font-size": 9, color: "#d8dee9", "text-halign": "right", "text-valign": "center", "text-margin-x": 5, width: 9, height: 9 } },
          { selector: "node[head = 1]", style: { "background-opacity": 0, label: "data(label)", "font-size": 13, color: "#8b96a8", "text-halign": "center", "font-weight": 600 } },
          { selector: "edge", style: { width: 1, "line-color": "#3a4659", "curve-style": "unbundled-bezier", "control-point-distances": 0, "target-arrow-shape": "triangle", "target-arrow-color": "#3a4659", "arrow-scale": 0.5, opacity: 0.55 } },
          { selector: ".hl", style: { "line-color": "#fff", "target-arrow-color": "#fff", opacity: 1, width: 2 } }, { selector: ".dim", style: { opacity: 0.08 } }] });
      cy.fit(undefined, 20);
      const cnt = Object.fromEntries(Object.keys(COLS).map((k) => [k, nodes.filter((n) => n.type === k).length]));
      $("#gdetail").innerHTML = `<h3>Research Lineage 요약</h3><div class="kv">${Object.entries(cnt).map(([k, v]) => `<span class="k">${esc(k)}</span><span class="mono">${v}</span>`).join("")}<span class="k">연결</span><span class="mono">${edges.length}</span></div><div class="note">좌→우 계층형 DAG. 노드를 클릭하면 앞뒤 계보만 강조합니다. 모든 연결은 사전에 기록된 ID에 대응하며, Trade 노드는 백테스트 거래 수(DEMO 0건)를 표시합니다.</div>`;
      cy.on("tap", "node[!head]", (ev) => {
        const n = ev.target; cy.elements().addClass("dim").removeClass("hl"); cy.nodes("[head = 1]").removeClass("dim");
        const chain = n.predecessors().union(n.successors()).union(n); chain.removeClass("dim"); chain.edges().addClass("hl");
        const r = n.data("raw");
        $("#gdetail").innerHTML = `<h3>${esc(r.type)} · ${esc(r.id)}</h3><div>${esc(r.label)}</div>${r.text ? `<div class="note">${esc(r.text)}</div>` : ""}${r.state ? `<div>${pill(r.state)}</div>` : ""}
          ${r.type === "Factor" ? `<div style="margin-top:6px;display:flex;gap:6px"><a href="#/factors/${esc(r.label)}"><button>Factor Lab →</button></a><a href="#/backtest/${esc(r.label)}"><button>Backtest →</button></a><a href="#/library/${esc(r.label)}"><button>Trace →</button></a></div>` : ""}${r.access ? `<div class="small muted">${esc(r.access)}</div>` : ""}`;
      });
      cy.on("tap", (ev) => { if (ev.target === cy) cy.elements().removeClass("dim hl"); });
    };
    $("#lstrat").onchange = render; $("#larm").onchange = render;
    $("#glegend").innerHTML = Object.entries(colColor).map(([k, v]) => `<span><i style="background:${v}"></i>${k}</span>`).join("");
    render();
  }
  await load();
}

/* ============================================================================ 04 factor lab */
async function pageFactors(fid) {
  setTitle("Factor Lab", "LLM 생성 팩터 · 기존 금융 팩터 · 검증 상태와 탈락 사유");
  const d = await api("/api/factors");
  PAGE().innerHTML = `<div class="toolbar"><select id="fg"><option value="">전체 실험군</option>${d.groups.map((g) => `<option>${g}</option>`).join("")}</select>
    <select id="fo"><option value="">LLM + 기존</option><option value="LLM">LLM 생성</option><option value="TRADITIONAL">기존 금융 팩터</option><option value="BASELINE">Baseline</option></select>
    <select id="fs"><option value="">전체 상태</option>${d.states.map((s) => `<option>${s}</option>`).join("")}</select><input id="fq" placeholder="검색" style="width:160px"><span class="muted" id="fcount"></span></div>
  <div class="split"><div class="grid" id="flist" style="grid-template-columns:repeat(auto-fill,minmax(260px,1fr));align-content:start"></div><div class="card detail" id="fdetail">${empty("팩터를 선택하세요.")}</div></div>`;
  const render = () => {
    const g = $("#fg").value, o = $("#fo").value, s = $("#fs").value, q = $("#fq").value.toLowerCase();
    const rows = d.rows.filter((r) => (!g || r.group === g) && (!o || r.origin === o) && (!s || r.state === s) && (!q || (r.factor_id + r.factor_name + (r.factor_calculation || "")).toLowerCase().includes(q)));
    $("#fcount").textContent = `${rows.length}개`;
    $("#flist").innerHTML = rows.map((r) => `<div class="factor-card" data-f="${esc(r.factor_id)}"><div class="h"><span class="id">${esc(r.factor_id)}</span>${pill(r.state)}</div>
      <div class="nm">${esc(r.factor_name)}</div><div class="small muted">${esc(r.factor_category)} · ${esc(r.group)} · ${esc(r.origin)}${r.llm_model ? " · " + esc(r.llm_model) : ""}</div>
      <div class="small" style="margin-top:4px">target <span class="mono">${esc(r.target?.type === "pair" ? r.target.long_leg + " / " + r.target.short_leg : r.target?.product)}</span> · h=${r.selected_config?.horizon_bars ?? r.prediction_horizon} · val Sharpe <span class="mono">${fmt(r.val_sharpe)}</span></div>
      ${r.reasons?.length ? `<div class="small faint" style="margin-top:4px">${esc(r.reasons[0]).slice(0, 120)}</div>` : ""}</div>`).join("") || empty("조건에 맞는 팩터 없음");
    document.querySelectorAll(".factor-card").forEach((c) => c.onclick = () => { document.querySelectorAll(".factor-card").forEach((x) => x.classList.remove("sel")); c.classList.add("sel"); showFactor(c.dataset.f); });
  };
  ["#fg", "#fo", "#fs"].forEach((x) => $(x).onchange = render); $("#fq").oninput = render;
  render();
  if (fid) showFactor(fid);
}
async function showFactor(fid) {
  const d = await api("/api/factors/" + encodeURIComponent(fid));
  const f = d.factor, st = f.static || {}, sv = f.statistical || {};
  const m = (p) => p ? `<td class="num">${fint(p.n_trades)}</td><td class="num">${usd(p.gross_pnl)}</td><td class="num">${usd(p.net_pnl)}</td><td class="num">${fmt(p.sharpe)}</td><td class="num">${fmt(p.win_rate, 2)}</td><td class="num">${usd(p.max_drawdown_usd)}</td>` : `<td colspan="6" class="muted">—</td>`;
  $("#fdetail").innerHTML = `<h3>${esc(f.factor_id)} ${pill(f.state)}</h3><div style="font-weight:600">${esc(f.factor_name)}</div>
  <div class="small muted">${esc(f.factor_category)} · group ${esc(f.group)} · origin ${esc(f.origin)} ${f.llm_model ? "· " + esc(f.llm_model) : ""} · v${f.version || 1}</div>
  ${f.reasons?.length ? `<div class="note">${f.reasons.map(esc).join("<br>")}</div>` : ""}
  <div class="tabs"><button class="on" data-t="spec">Spec</button><button data-t="val">Validation</button><button data-t="llm">LLM record</button></div>
  <div id="ftab"></div>`;
  const tabs = {
    spec: () => `<h3>수학 공식</h3><div class="formula">${tex(f.mathematical_formula)}</div>
      <h3 style="margin-top:8px">DSL (실행된 식)</h3><div class="code">${esc(f.factor_calculation)}</div>
      <div class="kv" style="margin-top:8px"><span class="k">Target</span><span class="mono">${esc(JSON.stringify(f.target))}</span><span class="k">Direction</span><span class="mono">${f.expected_direction > 0 ? "+1 (high → up)" : "−1 (high → down / revert)"}</span>
      <span class="k">Horizon (proposed)</span><span class="mono">${f.prediction_horizon} bars</span><span class="k">Selected config</span><span class="mono">${f.selected_config ? `h=${f.selected_config.horizon_bars}, |z|≥${f.selected_config.threshold_z}` : "—"}</span>
      <span class="k">Required fields</span><span>${esc((f.required_fields || []).join(", ") || "—")}</span><span class="k">Lookback</span><span class="mono">${esc(f.feature_lookback ?? (st.parsed_info || {}).max_window ?? "—")}</span>
      <span class="k">Relations</span><span>${(f.relation_ids || []).map((r) => `<a href="#/graph/${esc(r)}">${esc(r)}</a>`).join(" ") || "—"}</span><span class="k">References</span><span>${esc((f.source_references || []).join(", ") || "—")}</span></div>
      <h3 style="margin-top:8px">경제적 근거</h3><div>${esc(f.economic_mechanism || "")}</div><h3 style="margin-top:8px">가설</h3><div>${esc(f.hypothesis || "")}</div>
      ${f.proposed_entry_rule ? `<div class="small muted" style="margin-top:6px">LLM 제안 진입: ${esc(f.proposed_entry_rule)}<br>LLM 제안 청산: ${esc(f.proposed_exit_rule)}<br>무효 조건: ${esc((f.invalidation_conditions || []).join("; "))}<br>비용 위험: ${esc(f.expected_transaction_cost_risk)} · 신규성: ${esc(f.novelty_against_existing_factors)}</div>` : ""}
      <div class="note">팩터(계산 지표)와 전략(주문 규칙)은 분리: 모든 팩터는 동일한 규칙(288봉 z-score, 임계값·보유기간은 검증구간에서 선택)으로 전략화됩니다.</div>`,
    val: () => `<h3>정적 검증</h3><div class="small">${pill(st.state || "—")} ${(st.warnings || []).map((w) => `<div class="small" style="color:var(--warn)">⚠ ${esc(w)}</div>`).join("")}</div>
      ${st.parsed_info ? `<div class="code small">${esc(JSON.stringify(st.parsed_info))}</div>` : ""}
      <h3 style="margin-top:8px">통계적 검증 (학습 구간)</h3><div class="code small">${esc(JSON.stringify(sv, null, 1))}</div>
      <h3 style="margin-top:8px">성과 (선택된 설정, 기본 비용)</h3><table><tr><th>Period</th><th class="num">Trades</th><th class="num">Gross</th><th class="num">Net</th><th class="num">Sharpe</th><th class="num">Win</th><th class="num">MDD</th></tr>
      <tr><td>Train</td>${m(f.train?.base)}</tr><tr><td>Validation</td>${m(f.validation?.base)}</tr><tr><td>Val stressed</td>${m(f.validation?.stressed)}</tr><tr><td>OOS</td>${m(f.oos?.base)}</tr><tr><td>OOS stressed</td>${m(f.oos?.stressed)}</tr></table>
      <div class="small muted">IC val ${fmt(f.ic_validation?.ic, 3)} (t ${fmt(f.ic_validation?.ic_t, 2)}) · IC OOS ${fmt(f.ic_oos?.ic, 3)} (t ${fmt(f.ic_oos?.ic_t, 2)})</div>
      ${f.grid ? `<h3 style="margin-top:8px">탐색 격자 (검증구간)</h3><div class="scroll" style="max-height:220px"><table><tr><th>h</th><th>|z|</th><th class="num">Train SR</th><th class="num">Val SR</th><th class="num">Val trades</th><th class="num">Val net</th><th class="num">Stressed</th></tr>${f.grid.map((g) => `<tr><td>${g.h}</td><td>${g.k}</td><td class="num">${fmt(g.train_sharpe)}</td><td class="num">${fmt(g.val_sharpe)}</td><td class="num">${g.val_trades}</td><td class="num">${usd(g.val_net)}</td><td class="num">${usd(g.val_net_stressed)}</td></tr>`).join("")}</table></div>` : ""}
      <h3 style="margin-top:8px">상태 이력</h3>${(f.state_history || []).map((h) => `<div class="small mono">${esc(h.at)} ${esc(h.state)}</div>`).join("")}
      ${f.strategy ? `<div class="note">Strategy ${esc(f.strategy.strategy_id)} frozen ${esc(f.strategy.frozen_at)} · sha ${esc(f.strategy.spec_sha256.slice(0, 16))}…</div>` : ""}
      <div style="margin-top:6px"><a href="#/backtest/${esc(f.factor_id)}">Backtest 상세 →</a> · <a href="#/library/${esc(f.factor_id)}">Trace →</a></div>`,
    llm: () => d.llm_call ? `<div class="kv"><span class="k">Call id</span><span class="mono">${esc(d.llm_call.call_id)}</span><span class="k">Model</span><span class="mono">${esc(d.llm_call.model_served)}</span>
      <span class="k">Time</span><span class="mono">${esc(d.llm_call.started)}</span><span class="k">Tokens</span><span class="mono">in ${fint(d.llm_call.usage?.input_tokens)} / out ${fint(d.llm_call.usage?.output_tokens)}</span><span class="k">Cost (est.)</span><span class="mono">$${fmt(d.llm_call.cost_usd_estimate, 4)}</span></div>
      <h3 style="margin-top:8px">System prompt</h3><div class="code" style="max-height:140px;overflow:auto">${esc(d.llm_call.system)}</div>
      <h3 style="margin-top:8px">User prompt (데이터·결과 미포함)</h3><div class="code" style="max-height:260px;overflow:auto">${esc(d.llm_call.user)}</div>
      <h3 style="margin-top:8px">Response</h3><div class="code" style="max-height:260px;overflow:auto">${esc(d.llm_call.response_text)}</div>` : empty(f.origin === "LLM" ? "LLM 호출 기록을 찾을 수 없음" : "LLM으로 생성된 팩터가 아님 (기존 금융 팩터 템플릿)") };
  const show = (t) => { $("#ftab").innerHTML = tabs[t](); document.querySelectorAll("#fdetail .tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === t)); };
  document.querySelectorAll("#fdetail .tabs button").forEach((b) => b.onclick = () => show(b.dataset.t));
  show("spec");
}

/* ============================================================================ portfolio lab (paper track) */
const pct = (v, d = 2) => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${(100 * v).toFixed(d)}%</span>`;
async function pagePortfolio(arg) {
  setTitle("Portfolio Lab", "원 논문 방식 Cross-sectional 팩터 포트폴리오 · 상위/하위 10% · Static/Dynamic · Long-only/Long-short");
  const S = await api("/api/paper/summary");
  if (!S.summary || !S.summary.generated_at) { PAGE().innerHTML = empty("Paper track 결과가 아직 없습니다 (python -m futures_alpha_graph.research.paper_track)."); return; }
  const sm = S.summary, sp = sm.splits || {};
  let book = "daily_oo", mode = "single";
  const CNP = await chinaData();
  const CAP = await caData();
  PAGE().innerHTML = `${CAP ? caPortfolioCard(CAP) : ""}${CNP ? chinaPortfolioCard(CNP) : ""}<div class="toolbar"><span class="seg" id="pltrack"><button data-t="A" class="on">Track A · universe-v2 (OV / KR)</button><button data-t="C">Track C · 일봉 순위 → 장중</button><button data-t="v1">v1 Paper track (구 37개, 이전 결과)</button></span></div>
  <div id="pltracks"></div><div id="plv1" style="display:none"><div class="card" style="margin-bottom:12px"><div class="note" style="margin:0">이 화면은 <b>v1 Paper-based Research Track</b>(holdout 포함 선정된 구 37개 universe, 동결 기록)입니다: 전체 Research Universe(${(sm.universe || []).length}개 대표 상품)를 매 결정 시점 팩터 점수로 순위화해 상위 10% 매수 / 하위 10% 매도. 장중 Economic Graph(페어·Lead-lag) 연구 결과와 섞지 않습니다. 연구용 동일가중 포트폴리오는 그대로 실행 가능하다고 가정하지 않으며, 정수 계약·증거금 반영 결과를 별도 표시합니다.
    Split: train ${esc(sp.train?.first)}~${esc(sp.train?.last)} · validation ${esc(sp.validation?.first)}~${esc(sp.validation?.last)} · OOS(holdout) ${esc(sp.oos?.first)}~${esc(sp.oos?.last)}<br><b>주의</b>: v1 표의 "ann."은 산술 연환산(일 평균×252)이라 −100% 미만이 나올 수 있으며 CAGR이 아닙니다. v1 산출물은 동결되어 재계산하지 않았습니다 (universe-v2 Track A는 CAGR·복리 MDD로 표시).</div></div>
  <div class="toolbar"><span class="seg" id="plbook"><button data-b="daily_oo" class="on">Daily · 다음 세션 시가 체결</button><button data-b="daily_cc">Daily · 종가 체결 (논문식, 낙관적)</button><button data-b="intraday">Intraday · 30분 리밸런스</button></span>
    <span class="seg" id="plmode"><button data-m="single" class="on">Single-Factor</button><button data-m="multi">Multi-Factor</button><button data-m="b1">원 논문 40개 팩터 감사</button><button data-m="ipca">IPCA-5</button></span></div>
  <div id="plbody"></div></div>`;
  const showTrack = async (t) => {
    document.querySelectorAll("#pltrack button").forEach((x) => x.classList.toggle("on", x.dataset.t === t));
    clearCharts();
    $("#plv1").style.display = t === "v1" ? "" : "none";
    $("#pltracks").style.display = t === "v1" ? "none" : "";
    if (t === "v1") return render();
    const T = await tracks();
    if (t === "A") return trackAPanel($("#pltracks"), T);
    return trackCPanel($("#pltracks"), T);
  };
  document.querySelectorAll("#pltrack button").forEach((b) => b.onclick = () => showTrack(b.dataset.t));
  const body = () => $("#plbody");
  document.querySelectorAll("#plbook button").forEach((b) => b.onclick = () => { document.querySelectorAll("#plbook button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); book = b.dataset.b; render(); });
  document.querySelectorAll("#plmode button").forEach((b) => b.onclick = () => { document.querySelectorAll("#plmode button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); mode = b.dataset.m; render(); });
  const armSummary = () => { const bk = S.books[book] || {}; return `<div class="card" style="margin-bottom:12px"><h3>실험군 (${book})</h3><table><tr><th>Arm</th><th>설명</th><th class="num">후보</th><th class="num">유효</th><th>상태</th></tr>${Object.entries(bk.arms || {}).map(([a, v]) => `<tr><td class="mono">${a}</td><td class="muted small">${{ B0: "기존 금융 팩터", B1: "원 논문 재현 가능 팩터 (Table B1)", B2: "원 논문 방식 Schema-only LLM 팩터", B0i: "기존 팩터 (장중)", B2i: "Schema-only LLM 팩터 (장중)" }[a] || ""}</td><td class="num">${v.n}</td><td class="num">${v.valid}</td><td class="small">${Object.entries(v.states).map(([s, n]) => `${esc(s)} ${n}`).join(" · ")}</td></tr>`).join("")}</table></div>`; };
  async function render() {
    clearCharts();
    if (mode === "b1") return renderB1();
    if (mode === "ipca") return renderIpca();
    if (mode === "multi") return renderMulti();
    const d = await api("/api/paper/factors?book=" + book);
    const rows = d.rows;
    body().innerHTML = armSummary() + `<div class="split"><div class="card" style="padding:0"><div class="scroll" style="max-height:calc(100vh - 330px)"><table id="pltab"><tr><th>Factor</th><th>Arm</th><th>State</th><th class="num">LS val Sharpe</th><th class="num">LS OOS ann.</th><th class="num">LS OOS Sharpe</th><th class="num">LO OOS ann.</th><th class="num">OOS stress LS</th><th class="num">Rank IC val</th><th class="num">Turnover</th></tr>
      ${rows.map((r) => { const p = r.perf || {}; return `<tr class="click" data-f="${esc(r.factor_id)}"><td class="mono small">${esc(r.factor_id)}</td><td>${esc(r.arm)}</td><td>${pill(r.state === "VALID" ? (r.status || "VALID") : r.state, r.state === "VALID" ? "info" : (r.state === "NOT_REPRODUCIBLE" ? "" : "warn"))}</td>
      <td class="num">${fmt(p.ls_base?.validation?.sharpe)}</td><td class="num">${pct(p.ls_base?.oos?.ann_return)}</td><td class="num">${fmt(p.ls_base?.oos?.sharpe)}</td><td class="num">${pct(p.lo_base?.oos?.ann_return)}</td><td class="num">${pct(p.ls_stressed?.oos?.ann_return)}</td><td class="num">${fmt(r.rank_ic?.validation?.mean, 3)}</td><td class="num">${fmt(r.turnover_ls, 2)}</td></tr>`; }).join("")}</table></div></div>
      <div class="card detail" id="pldetail">${empty("팩터를 선택하면 상품 순위·상위/하위 분위·누적 손익을 표시합니다.")}</div></div>`;
    document.querySelectorAll("#pltab tr.click").forEach((tr) => tr.onclick = async () => {
      document.querySelectorAll("#pltab tr").forEach((x) => x.classList.remove("sel")); tr.classList.add("sel");
      const x = await api(`/api/paper/factor/${encodeURIComponent(tr.dataset.f)}?book=${book}`);
      const f = x.factor;
      if (f.state !== "VALID") { $("#pldetail").innerHTML = `<h3>${esc(f.factor_id)} ${pill(f.state)}</h3><div class="note">${(f.reasons || []).map(esc).join("<br>")}</div>${f.paper_description ? `<div class="small muted">논문 설명: ${esc(f.paper_description)}</div>` : ""}`; return; }
      const rk = Object.entries(x.ranking_last || {}); const n = rk.length, k = Math.max(1, Math.floor(0.1 * n));
      $("#pldetail").innerHTML = `<h3>${esc(f.factor_id)} ${pill(f.status || f.origin || "VALID", "info")}</h3>
        ${f.paper_description ? `<div class="small muted">논문 설명 (Table B1): ${esc(f.paper_description)}</div>` : ""}${f.economic_meaning ? `<div class="small">${esc(f.economic_meaning)}</div>` : ""}
        ${f.implementation_note ? `<div class="note">구현: ${esc(f.implementation_note)}</div>` : ""}<div class="code small">${esc(f.expr)}</div>
        <h3 style="margin-top:8px">성과 (기본 비용, 연환산)</h3><table><tr><th></th><th class="num">Train</th><th class="num">Val</th><th class="num">OOS</th><th class="num">OOS MDD</th></tr>
        ${["ls_base", "lo_base", "ls_stressed"].map((kk) => `<tr><td class="small">${kk}</td><td class="num">${pct(f.perf[kk].train.ann_return)}</td><td class="num">${pct(f.perf[kk].validation.ann_return)}</td><td class="num">${pct(f.perf[kk].oos.ann_return)}</td><td class="num">${pct(f.perf[kk].oos.max_drawdown)}</td></tr>`).join("")}
        <tr><td class="small">LS gross</td><td class="num">${pct(f.gross_ls.train.ann_return)}</td><td class="num">${pct(f.gross_ls.validation.ann_return)}</td><td class="num">${pct(f.gross_ls.oos.ann_return)}</td><td></td></tr></table>
        <h3 style="margin-top:8px">누적 순수익률 (Long-short)</h3><div class="chart" id="plc"></div>
        ${book !== "intraday" ? `<h3 style="margin-top:8px">최근 결정일 상품 순위 (${n}개; 상위·하위 ${k}개 = 10%)</h3><div class="scroll" style="max-height:260px"><table>${rk.map(([c, v], i) => `<tr><td class="num faint">${i + 1}</td><td class="mono">${esc(c)}</td><td class="num">${fmt(v, 4)}</td><td>${i < k ? pill("LONG", "ok") : i >= n - k ? pill("SHORT", "bad") : ""}</td></tr>`).join("")}</table></div>` : ""}`;
      const c = mkChart($("#plc")); let cum = 0; const ser = (f.daily_ls || []).map((p) => { cum += p.net; return { time: Math.floor(Date.parse(p.t) / 1000), value: cum }; }).filter((p, i, a) => i === 0 || p.time > a[i - 1].time);
      c.addLineSeries({ color: "#6ea8fe", lineWidth: 2 }).setData(ser); c.timeScale().fitContent();
    });
  }
  async function renderMulti() {
    const arms = Object.keys((S.books[book] || {}).multi || {});
    if (!arms.length) { body().innerHTML = empty("이 북에 다중 팩터 결과가 없습니다."); return; }
    body().innerHTML = armSummary() + `<div class="toolbar">Arm <select id="pma">${arms.map((a) => `<option ${a === "B1+B2" ? "selected" : ""}>${a}</option>`).join("")}</select>
      <span class="seg" id="pmv"><button data-v="static" class="on">Static</button><button data-v="dynamic_ls">Dynamic (LS 기준)</button><button data-v="dynamic_lo">Dynamic (LO 기준)</button></span>
      <span class="seg" id="pms"><button data-s="ls" class="on">Long-short</button><button data-s="lo">Long-only</button></span></div>
      <div class="grid g21"><div class="grid"><div class="card"><h3>누적 순수익률 · Drawdown</h3><div class="chart tall" id="pmc"></div><div class="chart" id="pmd"></div></div></div><div class="card" id="pminfo"></div></div>
      <div class="card" style="margin-top:12px"><h3>전체 비교 (OOS, 기본 비용 연환산 · Sharpe)</h3>${multiCompare(S.books[book].multi)}</div>`;
    let v = "static", s = "ls";
    const draw = async () => {
      clearCharts();
      const m = await api(`/api/paper/multi?book=${book}&arm=${encodeURIComponent($("#pma").value)}&variant=${v}&side=${s}`);
      let cum = 0, peak = 0; const eq = [], dd = [];
      (m.series || []).forEach((p) => { cum += p.net; peak = Math.max(peak, cum); const t = Math.floor(Date.parse(p.t) / 1000); if (eq.length && eq[eq.length - 1].time >= t) return; eq.push({ time: t, value: cum }); dd.push({ time: t, value: cum - peak }); });
      const c1 = mkChart($("#pmc")), c2 = mkChart($("#pmd")); c1.addLineSeries({ color: "#6ea8fe", lineWidth: 2 }).setData(eq);
      c2.addAreaSeries({ lineColor: "#e5697b", topColor: "rgba(229,105,123,.05)", bottomColor: "rgba(229,105,123,.35)", lineWidth: 1 }).setData(dd); c1.timeScale().fitContent(); c2.timeScale().fitContent();
      const row = (o) => ["train", "validation", "oos"].map((p) => `<td class="num">${pct(o[p]?.ann_return)}</td><td class="num">${fmt(o[p]?.sharpe)}</td>`).join("");
      $("#pminfo").innerHTML = `<h3>${esc(m.arm)} · ${esc(v)} · ${s === "ls" ? "Long-short" : "Long-only"}</h3>
        <div style="overflow-x:auto"><table><tr><th></th><th class="num">Train ann</th><th class="num">SR</th><th class="num">Val ann</th><th class="num">SR</th><th class="num">OOS ann</th><th class="num">SR</th></tr><tr><td>base</td>${row(m.base)}</tr><tr><td>stressed</td>${row(m.stressed)}</tr></table></div>
        ${v === "static" ? `<div class="note">Static은 학습 구간의 Long-short 성과로 방향을 정하므로 학습 구간 수익률은 계산하지 않습니다(표시값 없음).</div>` : `<div class="note">Dynamic은 결정 시점까지 실현된 누적 수익률만으로 매 결정마다 방향을 갱신합니다.</div>`}
        <h3 style="margin-top:8px">팩터 방향 · 기여도</h3><table><tr><th>Factor</th><th class="num">Static 방향</th><th class="num">포지션 정렬 기여</th></tr>${(m.factors || []).map((f) => `<tr><td class="mono small">${esc(f)}</td><td class="num">${m.static_polarity?.[f] ?? "—"}</td><td class="num">${fmt(m.contrib?.[f], 3)}</td></tr>`).join("")}</table>
        <h3 style="margin-top:8px">최근 결정 포지션 (연구용 가중치)</h3><div class="small mono">${Object.entries(m.last_weights || {}).map(([c, w]) => `${esc(c)} ${w > 0 ? "+" : ""}${fmt(w, 3)}`).join(" · ") || "—"}</div>
        ${m.feasibility ? `<h3 style="margin-top:8px">NH 주문 가능 계약 포트폴리오 (정수 계약)</h3>${Object.entries(m.feasibility).map(([cap, x]) => `<div class="small"><b>$${fint(cap)}</b>: ${Object.entries(x.contracts).map(([c, n]) => `${esc(c)} ${n > 0 ? "+" : ""}${n}`).join(", ") || "모든 다리가 0계약으로 반올림"} · 가중치 오차 ${fmt(100 * x.relative_weight_error, 1)}% · 증거금 $${fint(x.margin_usd)}${x.products_rounded_to_zero.length ? ` · 0계약: ${esc(x.products_rounded_to_zero.join(", "))}` : ""}</div>`).join("")}<div class="note">연구용 동일가중 포트폴리오는 계약 승수·최소 1계약 때문에 소규모 자본에서 그대로 실행할 수 없습니다.</div>` : ""}`;
    };
    $("#pma").onchange = draw;
    document.querySelectorAll("#pmv button").forEach((b) => b.onclick = () => { document.querySelectorAll("#pmv button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); v = b.dataset.v; draw(); });
    document.querySelectorAll("#pms button").forEach((b) => b.onclick = () => { document.querySelectorAll("#pms button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); s = b.dataset.s; draw(); });
    await draw();
  }
  function multiCompare(multi) {
    const keys = ["static_ls_base", "dynamic_ls_ls_base", "dynamic_lo_ls_base", "static_lo_base", "dynamic_ls_lo_base", "dynamic_lo_lo_base"];
    return `<div style="overflow-x:auto"><table><tr><th>Arm</th>${keys.map((k) => `<th class="num">${k.replace("_base", "")}</th>`).join("")}</tr>${Object.entries(multi).map(([a, m]) => `<tr><td class="mono">${a}</td>${keys.map((k) => `<td class="num">${pct(m[k]?.oos?.ann_return, 1)} <span class="faint small">${fmt(m[k]?.oos?.sharpe, 1)}</span></td>`).join("")}</tr>`).join("")}</table></div>`;
  }
  async function renderB1() {
    const rows = await api("/api/paper/b1");
    const cnt = {}; rows.forEach((r) => cnt[r.status] = (cnt[r.status] || 0) + 1);
    body().innerHTML = `<div class="card"><h3>P01 Table B1 — 40개 팩터 재현 가능성 (${Object.entries(cnt).map(([k, v]) => `${k} ${v}`).join(" · ")})</h3>
      <div class="note">NH 해외선물 데이터에는 현물가·Basis·선물 프리미엄/디스카운트·시장 OI가 없고, 일봉 거래대금(amount)도 제공되지 않아 거래량×종가×승수로 대체했습니다. 원 논문은 Python 코드를 공개하지 않았고 Table B1은 문장 설명만 제공합니다.</div>
      <div class="scroll" style="max-height:calc(100vh - 300px)"><table><tr><th>#</th><th>Factor</th><th>Status</th><th>논문 설명</th><th>우리 구현 / 사유</th></tr>${rows.map((r) => `<tr><td class="num">${r.row}</td><td class="mono">${esc(r.abbr)}</td><td>${pill(r.status, r.status === "REPRODUCED" ? "ok" : r.status === "NOT_REPRODUCIBLE" ? "" : "warn")}</td><td class="small">${esc(r.paper_description || "")}</td><td class="small">${r.expr ? `<div class="code" style="font-size:10.5px">${esc(r.expr)}</div>` : ""}<span class="muted">${esc(r.implementation_note)}</span></td></tr>`).join("")}</table></div></div>`;
  }
  async function renderIpca() {
    const ip = (S.books.daily_oo || {}).ipca;
    if (!ip) { body().innerHTML = empty("IPCA 결과 없음"); return; }
    body().innerHTML = `<div class="grid g2"><div class="card"><h3>IPCA-K 적합 (학습 구간)</h3><div class="small muted">특성: ${esc(ip.characteristics.join(", "))} (단면 순위 → [−0.5, 0.5])</div><table><tr><th>Model</th><th>OK</th><th class="num">Train total R²</th><th class="num">Dates</th></tr>${Object.entries(ip.models).map(([k, m]) => `<tr><td class="mono">${k}</td><td>${m.ok ? pill("OK", "ok") : pill("FAIL", "bad")}</td><td class="num">${fmt(m.train_total_r2, 4)}</td><td class="num">${m.n_train_dates ?? esc(m.reason || "")}</td></tr>`).join("")}</table>
      <div class="note">원 논문은 GPT가 본 컬럼에 맞춘 특성으로 IPCA-1~5를 추정하고 IPCA-5를 벤치마크로 사용했습니다. 여기서는 동일 원리로 B0 특성을 사용했으나, 상품 ${(sm.universe || []).length}개·학습 ${sp.train?.n}일로는 추정 오차가 매우 큽니다 (실현 가능성 검토 수준).</div></div>
      <div class="card"><h3>IPCA-5 대비 알파 (연환산, HAC t)</h3><table><tr><th>Portfolio</th><th class="num">Alpha</th><th class="num">t</th><th class="num">n</th></tr>${Object.entries(ip.alphas).map(([k, a]) => `<tr><td class="mono small">${esc(k)}</td><td class="num">${pct(a.alpha_ann)}</td><td class="num">${fmt(a.t)}</td><td class="num">${a.n}</td></tr>`).join("")}</table></div></div>`;
  }
  await showTrack(arg === "C" ? "C" : arg === "v1" ? "v1" : "A");
}

/* ============================================================================ 05 pair explorer */
async function pagePair(arg) {
  setTitle("Pair Explorer", "상대가격 · 스프레드 · Z-score · 공적분 · 헤지 비율 · 반감기");
  const u = await api("/api/universe?research=true&market=overseas");
  const codes = u.rows.map((r) => r.code).sort();
  const [a0, b0] = arg ? arg.split("|") : ["MGC", "SI"];
  const opts = (sel) => codes.concat(codes.includes("MCL") ? ["MCL_M2"] : []).map((c) => `<option ${c === sel ? "selected" : ""}>${c}</option>`).join("");
  PAGE().innerHTML = `<div class="toolbar">A <select id="pa">${opts(a0)}</select> B <select id="pb">${opts(b0)}</select>
    from <input type="date" id="ps"> to <input type="date" id="pe"> entry |z| <input id="pz" type="number" step="0.25" value="2" style="width:70px"> <button id="pgo">Update</button>
    <span class="muted small">스프레드 = log A − (α + β log B), 576봉 이동 회귀</span></div>
  <div class="split"><div class="grid">
    <div class="card"><h3>정규화 가격 (시작=100)</h3><div class="chart" id="c1"></div></div>
    <div class="card"><h3>스프레드 (잔차)</h3><div class="chart" id="c2"></div></div>
    <div class="card"><h3>Z-score · 진입/청산 신호 (설명용, 주문 없음)</h3><div class="chart" id="c3"></div></div>
    <div class="card"><h3>Rolling correlation (288봉) · Hedge ratio</h3><div class="chart" id="c4"></div></div></div>
  <div class="card detail" id="pdetail"></div></div>`;
  const run = async () => {
    clearCharts();
    const q = new URLSearchParams({ a: $("#pa").value, b: $("#pb").value, entry_z: $("#pz").value });
    if ($("#ps").value) q.set("start", $("#ps").value); if ($("#pe").value) q.set("end", $("#pe").value);
    let d; try { d = await api("/api/pair?" + q); } catch (e) { $("#pdetail").innerHTML = empty(e.message); ["#c1", "#c2", "#c3", "#c4"].forEach((s) => $(s).innerHTML = ""); return; }
    const c1 = mkChart($("#c1")); c1.addLineSeries({ color: "#6ea8fe", lineWidth: 1, title: d.a }).setData(d.normalized_a); c1.addLineSeries({ color: "#e39a5a", lineWidth: 1, title: d.b }).setData(d.normalized_b);
    const c2 = mkChart($("#c2")); c2.addLineSeries({ color: "#b48ead", lineWidth: 1 }).setData(d.spread);
    const c3 = mkChart($("#c3")); const zs = c3.addLineSeries({ color: "#88c0a0", lineWidth: 1 }); zs.setData(d.zscore);
    const ez = Number($("#pz").value);
    [ez, -ez, 0].forEach((v) => zs.createPriceLine({ price: v, color: v === 0 ? "#3a4659" : "#5a4a22", lineWidth: 1, lineStyle: 2 }));
    zs.setMarkers(d.markers.map((m) => ({ time: m.time, position: m.type === "EXIT" ? "inBar" : m.z > 0 ? "aboveBar" : "belowBar", color: m.type === "EXIT" ? "#8b96a8" : m.z > 0 ? "#e5697b" : "#4fbf8b", shape: m.type === "EXIT" ? "circle" : m.z > 0 ? "arrowDown" : "arrowUp", text: "" })));
    const c4 = mkChart($("#c4")); c4.addLineSeries({ color: "#5fb3b3", lineWidth: 1, title: "corr" }).setData(d.rolling_corr); c4.addLineSeries({ color: "#d9c35c", lineWidth: 1, title: "β", priceScaleId: "left" }).setData(d.hedge_ratio);
    c4.applyOptions({ leftPriceScale: { visible: true, borderColor: "#263042" } });
    [c1, c2, c3, c4].forEach((c) => c.timeScale().fitContent());
    // keep the four time axes in sync for range selection
    const all = [c1, c2, c3, c4]; let lock = false;
    all.forEach((c) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (lock || !r) return; lock = true; all.forEach((o) => o !== c && o.timeScale().setVisibleLogicalRange(r)); lock = false; }));
    const co = d.cointegration_full_sample || {};
    $("#pdetail").innerHTML = `<h3>${esc(d.a)} vs ${esc(d.b)}</h3><div class="kv"><span class="k">Bars</span><span class="mono">${fint(d.n)}</span>
      <span class="k">EG p-value</span><span class="mono">${fmt(co.eg_pvalue, 3)}</span><span class="k">ADF p (spread)</span><span class="mono">${fmt(co.adf_pvalue, 3)}</span>
      <span class="k">Static hedge β</span><span class="mono">${fmt(co.hedge_ratio, 3)}</span><span class="k">Half-life</span><span class="mono">${fmt(d.half_life_bars, 1)} bars (${fmt((d.half_life_bars || 0) * 5 / 60, 1)} h)</span></div>
      <h3 style="margin-top:10px">거래비용 추정 (기본)</h3>${Object.entries(d.cost_estimate).map(([k, v]) => `<div class="small mono">${esc(k)}: tick $${fmt(v.tick_value)} → round trip ≈ $${fmt(v.round_trip_cost_usd_base)}</div>`).join("")}
      <h3 style="margin-top:10px">신호 해석</h3><div class="small">z &gt; +${ez}: 스프레드 고평가 → <b>${esc(d.a)} 매도 / ${esc(d.b)} 매수</b><br>z &lt; −${ez}: 스프레드 저평가 → <b>${esc(d.a)} 매수 / ${esc(d.b)} 매도</b><br>|z| → 0: 두 다리 청산</div>
      <div class="note">${esc(d.note)}</div><div class="small muted">신호 마커 ${d.markers.length}개 (최근 400개 표시)</div>`;
  };
  $("#pgo").onclick = run; await run();
}

/* ============================================================================ 06 backtest */
async function pageBacktest(fid) {
  setTitle("Backtest", "In-sample / Validation / OOS 분리 · 비교 실험 · 거래비용 전후");
  const [s, fl] = await Promise.all([api("/api/backtest/summary"), api("/api/factors")]);
  if (!s.groups) { PAGE().innerHTML = empty("백테스트 결과가 아직 없습니다."); return; }
  const withBt = fl.rows.filter((r) => r.val_sharpe !== null && r.val_sharpe !== undefined).sort((a, b) => (b.val_sharpe || 0) - (a.val_sharpe || 0));
  const failed = fl.rows.filter((r) => ["STATISTICAL_REJECTED", "OOS_REJECTED", "COST_REJECTED", "FORMULA_INVALID", "DUPLICATE", "DATA_UNAVAILABLE", "ECONOMIC_EVIDENCE_INSUFFICIENT"].includes(r.state));
  const comp = s.comparisons || [];
  const T = await tracks().catch(() => null);
  const LC = await api("/api/track1/lowcost").catch(() => null);
  const CNB = await chinaData();
  const CAB = await caData();
  PAGE().innerHTML = `${CAB ? caBacktestCard(CAB) : ""}${CNB ? chinaBacktestCard(CNB) : ""}${LC && LC.backtest ? lowcostBacktestCard(LC) : ""}${T ? crossTrackCard(T) : ""}<div class="card"><h3>Track B · 장중 graph-guided (Phase 2 v2 · OOS = RETROSPECTIVE) — 비교 실험군</h3>${groupTable(s.groups)}${T ? lowTurnTable(T) : ""}
    <div class="note">Portfolio = 검증 통과 후 동결된 전략의 동일가중 합 (전략당 자본 $${fint(s.config?.capital_usd_per_strategy)}). Sharpe = 일별 손익/자본, √252 연환산. WF dev = 개발구간(학습+검증) 내부 월별 walk-forward. DSR은 실험군 내 모든 시도(팩터×설정)의 검증 Sharpe 분산으로 계산.</div>
    <h3 style="margin-top:10px">질문별 비교</h3><table><tr><th>Question</th><th>A</th><th>B</th><th class="num">A OOS (portfolio)</th><th class="num">B OOS (portfolio)</th><th class="num">A WF dev</th><th class="num">B WF dev</th></tr>
    ${comp.map((c) => `<tr><td>${esc(c.question)}</td><td class="mono">${c.a}</td><td class="mono">${c.b}</td><td class="num">${usd(c.a_portfolio_oos_net)}</td><td class="num">${usd(c.b_portfolio_oos_net)}</td><td class="num">${usd(c.a_wf_dev_net)}</td><td class="num">${usd(c.b_wf_dev_net)}</td></tr>`).join("")}</table></div>
  <div class="toolbar" style="margin-top:12px">전략/팩터 <select id="bsel" style="max-width:420px">${withBt.map((r) => `<option value="${esc(r.factor_id)}" ${r.factor_id === fid ? "selected" : ""}>${esc(r.factor_id)} · ${esc(r.state)} · val SR ${fmt(r.val_sharpe)}</option>`).join("")}</select>
    <span class="seg" id="bper"><button data-p="all" class="on">All</button><button data-p="train">Train</button><button data-p="validation">Validation</button><button data-p="oos">OOS</button></span></div>
  <div class="grid g21"><div class="grid"><div class="card"><h3>누적 순손익 (USD) · 거래 마커</h3><div class="chart tall" id="b1"></div></div><div class="card"><h3>Drawdown</h3><div class="chart" id="b2"></div></div></div>
    <div class="card" id="binfo"></div></div>
  <div class="card" style="margin-top:12px"><h3>거래 내역 <span class="muted small" id="bcount"></span></h3><div class="scroll"><table id="btrades"></table></div></div>
  <div class="card" style="margin-top:12px"><h3>실패 전략 및 탈락 사유 (${failed.length})</h3><div class="scroll"><table><tr><th>Factor</th><th>Group</th><th>State</th><th>Reason</th></tr>
    ${failed.map((r) => `<tr class="click" onclick="location.hash='#/factors/${esc(r.factor_id)}'"><td class="mono">${esc(r.factor_id)}</td><td>${esc(r.group)}</td><td>${pill(r.state)}</td><td class="small">${esc((r.reasons || [])[0] || "")}</td></tr>`).join("")}</table></div></div>`;
  let cur = null, per = "all";
  const draw = () => {
    clearCharts();
    const d = cur; if (!d) return;
    const tr = d.trades.filter((t) => per === "all" || t.period === per);
    let cum = 0, peak = 0; const eq = [], dd = [];
    tr.sort((a, b) => a.exit_time.localeCompare(b.exit_time)).forEach((t) => { cum += t.net; peak = Math.max(peak, cum); const tm = Math.floor(Date.parse(t.exit_time) / 1000); if (eq.length && eq[eq.length - 1].time >= tm) return; eq.push({ time: tm, value: cum }); dd.push({ time: tm, value: cum - peak }); });
    const c1 = mkChart($("#b1")), c2 = mkChart($("#b2"));
    if (!eq.length) { $("#b1").innerHTML = empty("이 구간에 거래가 없습니다."); }
    else {
      const s1 = c1.addLineSeries({ color: "#6ea8fe", lineWidth: 2 }); s1.setData(eq);
      s1.setMarkers(tr.slice(-300).map((t) => ({ time: Math.floor(Date.parse(t.exit_time) / 1000), position: t.net >= 0 ? "aboveBar" : "belowBar", color: t.net >= 0 ? "#4fbf8b" : "#e5697b", shape: "circle", size: 0.4 })).filter((m, i, arr) => i === 0 || m.time > arr[i - 1].time));
      c2.addAreaSeries({ lineColor: "#e5697b", topColor: "rgba(229,105,123,.05)", bottomColor: "rgba(229,105,123,.35)", lineWidth: 1 }).setData(dd);
      c1.timeScale().fitContent(); c2.timeScale().fitContent();
    }
    $("#bcount").textContent = `${tr.length}건 (${per})`;
    $("#btrades").innerHTML = `<tr><th>Period</th><th>Signal</th><th>Entry</th><th>Exit</th><th class="num">z</th><th>Side</th><th>Legs (contract · qty · entry → exit)</th><th class="num">Gross</th><th class="num">Cost</th><th class="num">Net</th><th class="num">Hold</th></tr>` +
      tr.slice(-500).reverse().map((t) => `<tr><td>${esc(t.period)}</td><td class="mono small">${esc(t.signal_time.slice(0, 16))}</td><td class="mono small">${esc(t.entry_time.slice(5, 16))}</td><td class="mono small">${esc(t.exit_time.slice(5, 16))}</td>
      <td class="num">${fmt(t.z)}</td><td>${t.side > 0 ? "LONG" : "SHORT"}</td><td class="small mono">${t.legs.map((l) => `${l.contract} ${l.side > 0 ? "+" : "−"}${l.qty} ${fmt(l.entry, 4)}→${fmt(l.exit, 4)}`).join("<br>")}</td>
      <td class="num">${usd(t.gross)}</td><td class="num">${fmt(t.cost, 1)}</td><td class="num">${usd(t.net)}</td><td class="num">${fint(t.hold_min)}m</td></tr>`).join("");
    const m = (p) => p ? `<td class="num">${fint(p.n_trades)}</td><td class="num">${usd(p.gross_pnl)}</td><td class="num">${usd(p.net_pnl)}</td><td class="num">${fmt(p.sharpe)}</td><td class="num">${p.profit_factor ? fmt(p.profit_factor) : "—"}</td><td class="num">${p.win_rate !== null && p.win_rate !== undefined ? fmt(p.win_rate) : "—"}</td><td class="num">${p.avg_trade_net !== null && p.avg_trade_net !== undefined ? fmt(p.avg_trade_net, 1) : "—"}</td><td class="num">${usd(p.max_drawdown_usd)}</td><td class="num">${p.avg_hold_min ? fint(p.avg_hold_min) : "—"}</td>` : `<td colspan="9" class="muted">—</td>`;
    $("#binfo").innerHTML = `<h3>${esc(d.factor_id)} ${pill(d.state)}</h3>${(d.reasons || []).map((r) => `<div class="note">${esc(r)}</div>`).join("")}
      <div class="small">Config: ${d.selected_config ? `h=${d.selected_config.horizon_bars} bars, |z|≥${d.selected_config.threshold_z}, dir ${d.selected_config.direction}` : "—"}</div>
      <div style="overflow-x:auto"><table style="margin-top:8px"><tr><th></th><th class="num">N</th><th class="num">Gross</th><th class="num">Net</th><th class="num">SR</th><th class="num">PF</th><th class="num">Win</th><th class="num">Avg</th><th class="num">MDD</th><th class="num">Hold</th></tr>
      <tr><td>Train</td>${m(d.train?.base)}</tr><tr><td>Val</td>${m(d.validation?.base)}</tr><tr><td>Val (stress)</td>${m(d.validation?.stressed)}</tr><tr><td>OOS</td>${m(d.oos?.base)}</tr><tr><td>OOS (stress)</td>${m(d.oos?.stressed)}</tr></table></div>
      <div class="small muted">IC val ${fmt(d.ic_validation?.ic, 3)} · rank IC ${fmt(d.ic_validation?.rank_ic, 3)} · IC OOS ${fmt(d.ic_oos?.ic, 3)}</div>
      <div class="note">백테스트 손익이며 NH DEMO 실현손익과 섞지 않습니다. OOS 거래는 Holdout 이전에 동결된 전략에 대해서만 기록됩니다.</div>`;
  };
  const load = async () => { const id = $("#bsel").value; if (!id) { $("#binfo").innerHTML = empty("백테스트된 팩터 없음"); return; } cur = await api("/api/backtest/" + encodeURIComponent(id)); draw(); };
  $("#bsel").onchange = load;
  if (T) wireCrossTrack(T);
  document.querySelectorAll("#bper button").forEach((b) => b.onclick = () => { document.querySelectorAll("#bper button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); per = b.dataset.p; draw(); });
  await load();
}

/* ============================================================================ 07 live */
async function pageLive() {
  setTitle("Live Trading", "NH DEMO 모의투자 환경 — 실계좌 주문 기능 없음");
  const d = await api("/api/live");
  const ls = d.last_step || {};
  const cc = d.connection_check;
  const CNV = await chinaData();
  const CAV = await caData();
  PAGE().innerHTML = `${CAV ? caLiveCard(CAV) : ""}${CNV ? chinaLiveCard(CNV) : ""}<div class="card" style="margin-bottom:12px;border-color:#5a2a32"><b>NO-GO</b> · Overnight Track A/B/C 중 검증을 통과한 전략이 없어 승인된 전략이 없습니다. 백테스트(연구) 손익과 DEMO 실현손익은 분리되며, 가상 체결이나 가상 수익률을 생성하지 않습니다. 이번 단계 NH 주문 0건.</div>
  <div class="card" style="border-color:#5a4a22;background:#1f1b10"><b style="color:var(--warn)">${esc(d.environment)}</b> · 모드 ${pill(d.mode, d.mode === "DEMO_ORDERS" ? "warn" : "")} · Kill switch ${d.kill_switch ? pill("ON", "bad") : pill("off")} · 승인 ${d.approval.valid ? pill("APPROVED", "ok") : pill("NOT APPROVED", "")} <span class="small muted">${esc(d.approval.reason || "")}</span></div>
  <div class="grid g4" style="margin-top:12px">${kpi("현재 전략", null, ls.strategy || "실행 중인 전략 없음")}${kpi("실시간 팩터 z", null, ls.z !== undefined ? fmt(ls.z, 3) : "—")}${kpi("데이터 지연", null, ls.bar_delay_s !== undefined ? fmt(ls.bar_delay_s, 0) + " s" : "—")}${kpi("주문 전송", null, String((d.events || []).filter((e) => e.action && e.action.status === "SENT").length))}</div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>NH DEMO 연결 점검 (읽기 전용)</h3>${cc ? `<div class="small mono">${esc(cc.checked_at)} · account tag ${esc(cc.account_tag || "—")}</div><table>${cc.steps.map((s) => `<tr><td>${esc(s.step)}</td><td>${s.ok ? pill("OK", "ok") : pill("FAIL", "bad")}</td><td class="small muted">${esc(s.detail || (s.n_positions !== undefined ? `positions ${s.n_positions}` : s.n_orders_today !== undefined ? `orders today ${s.n_orders_today}` : ""))}</td></tr>`).join("")}</table>` : empty("연결 점검 기록 없음 (python -m futures_alpha_graph.trading.engine --check)")}</div>
    <div class="card"><h3>위험 한도 (LLM 변경 불가)</h3><div class="kv">${Object.entries(d.risk_limits).filter(([k]) => k !== "allowed_symbols").map(([k, v]) => `<span class="k">${esc(k)}</span><span class="mono">${esc(Array.isArray(v) ? v.join("–") : v)}</span>`).join("")}</div></div>
  </div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>보유 포지션 · 미체결 주문 · 손익</h3>${d.reconciliation ? `<div class="code small">${esc(JSON.stringify(d.reconciliation, null, 1))}</div>` : empty("NH 계좌 미연결 상태: 엔진이 실행되지 않았거나 주문이 없어 포지션/체결/실현·미실현 손익/증거금 기록이 없습니다.")}</div>
    <div class="card"><h3>페어 단일 Leg 체결 위험 정책</h3><div class="kv">${Object.entries(d.leg_risk_policy).map(([k, v]) => `<span class="k">${esc(k)}</span><span class="small">${esc(v)}</span>`).join("")}</div></div>
  </div>
  <div class="card" style="margin-top:12px"><h3>DEMO 후보 전략 (Holdout 이전 동결)</h3>${d.strategies.length ? `<table><tr><th>Strategy</th><th>Factor</th><th>Group</th><th>State</th><th>Config</th><th>Target</th><th>Spec sha</th></tr>${d.strategies.map((s) => `<tr><td class="mono">${esc(s.strategy_id)}</td><td><a href="#/factors/${esc(s.factor_id)}">${esc(s.factor_id)}</a></td><td>${esc(s.group)}</td><td>${pill(s.state)}</td><td class="mono small">h=${s.config.horizon_bars} |z|≥${s.config.threshold_z}</td><td class="mono small">${esc(JSON.stringify(s.target))}</td><td class="mono small">${esc(s.spec_sha256.slice(0, 12))}</td></tr>`).join("")}</table>` : empty("검증을 통과한 전략이 없어 DEMO 후보가 없습니다.")}
    <div class="note">DEMO 주문 조건: 상태 OOS_PASSED + 운영자 승인 파일(configs/demo_approval.json, spec hash 일치·유효시간) + FAG_ENABLE_DEMO_ORDERS=1 + --demo-orders + kill switch 없음 + 위험 검사 통과. 수익성 검증에 실패했거나 신호가 없으면 거래하지 않습니다.</div></div>
  <div class="card" style="margin-top:12px"><h3>엔진 이벤트 (신호·위험 검사·주문)</h3>${d.events.length ? `<div class="scroll"><table><tr><th>Time</th><th>Event</th><th>Strategy</th><th class="num">z</th><th>Signal</th><th>Action</th></tr>${d.events.slice().reverse().map((e) => `<tr><td class="mono small">${esc(e.at)}</td><td>${esc(e.event)}</td><td class="mono small">${esc(e.strategy || "")}</td><td class="num">${e.z !== undefined ? fmt(e.z, 2) : ""}</td><td>${e.signal ?? ""}</td><td class="small">${esc(typeof e.action === "object" ? (e.action.status + " " + (e.action.reason || "")) : (e.action || e.error || e.mode || ""))}</td></tr>`).join("")}</table></div>` : empty("엔진 이벤트 없음")}</div>`;
}

/* ============================================================================ 08 library */
async function pageLibrary(fid) {
  setTitle("Research Library", "Paper → Relation → Hypothesis → Factor → Validation → Strategy → Signal → Order → Fill → PnL");
  const [lib, fl, T1, KR1, P2, KL, PF] = await Promise.all([api("/api/library"), api("/api/factors"), api("/api/track1/summary").catch(() => null),
    api("/api/track1/kr").catch(() => null), api("/api/track1/phase2").catch(() => null), api("/api/track1/kr_llm").catch(() => null), api("/api/track1/paper40").catch(() => null)]);
  const cands = fl.rows.filter((r) => (r.relation_ids || []).length || r.origin === "LLM");
  const LCL = await api("/api/track1/lowcost").catch(() => null);
  const CNL = await chinaData();
  const CAL = await caData();
  PAGE().innerHTML = `${CAL ? caLibraryCard(CAL) : ""}${CNL ? chinaLibraryCard(CNL) : ""}${LCL && LCL.counts ? lowcostLibraryCard(LCL) : ""}${PF && PF.factors ? paper40Card(PF) : ""}${KL && KL.protocol ? krLlmLibraryCard(KL) : ""}${KR1 && KR1.summary ? krLibraryCard(KR1) : ""}${P2 && P2.databento ? phase2LibraryCard(P2) : ""}${T1 && T1.summary ? track1LibraryCard(T1) : ""}<div class="card"><h3>실제 확인한 선행연구 · 공식 문서</h3><table><tr><th>ID</th><th>Title</th><th>Access</th><th>사용한 방법론</th></tr>
    ${lib.evidence.map((e) => `<tr><td class="mono">${esc(e.id)}</td><td><a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title)}</a>${e.doi ? `<div class="small faint">doi:${esc(e.doi)}</div>` : ""}</td><td class="small">${esc(e.access)}</td><td class="small">${(e.used_for || []).map(esc).join("<br>")}</td></tr>`).join("")}</table>
    <div class="note">P02, P05는 초록만 확인했습니다. 세부 방법·수치는 인용하지 않으며 해당 아이디어를 쓴 부분은 우리 자체 설계로 표시합니다.</div></div>
  <div class="toolbar" style="margin-top:12px">근거 추적 <select id="lsel" style="max-width:480px"><option value="">팩터/전략 선택</option>${cands.map((r) => `<option value="${esc(r.factor_id)}" ${r.factor_id === fid ? "selected" : ""}>${esc(r.factor_id)} · ${esc(r.state)}</option>`).join("")}</select></div>
  <div id="ltrace">${empty("팩터를 선택하면 사전에 기록된 근거 사슬을 표시합니다.")}</div>`;
  const show = async () => {
    const id = $("#lsel").value; if (!id) return;
    const t = await api("/api/trace/" + encodeURIComponent(id));
    const step = (n, title, body) => `<div class="card" style="margin-bottom:8px"><h3><span class="mono faint">${n}</span> ${title}</h3>${body}</div>`;
    $("#ltrace").innerHTML =
      step("1", "Paper / Evidence", t.evidence.length ? t.evidence.map((e) => `<div class="small"><a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.id)} ${esc(e.title)}</a> <span class="faint">${esc(e.access)}</span></div>`).join("") : "<span class='muted'>논문 근거 미인용 (GENERAL_KNOWLEDGE)</span>") +
      step("2", "Economic Relationship", t.relations.length ? t.relations.map((r) => `<div><a href="#/graph/${esc(r.relation_id)}">${esc(r.relation_id)}</a> ${esc(r.source_product)} → ${esc(r.target_product)} ${pill(r.relationship_type)} ${pill(r.status || "")}<div class="small muted">${esc(r.economic_mechanism)}</div></div>`).join("") : "<span class='muted'>관계 없음 (baseline)</span>") +
      step("3", "Hypothesis", `<div>${esc(t.factor.hypothesis)}</div><div class="small muted">${esc(t.factor.economic_mechanism || "")}</div>`) +
      step("4", "Factor", `<div class="formula">${tex(t.factor.mathematical_formula)}</div><div class="code small">${esc(t.factor.factor_calculation)}</div>`) +
      step("5", "Validation", `${pill(t.factor.state)} ${(t.factor.reasons || []).map((r) => `<div class="small">${esc(r)}</div>`).join("")}`) +
      step("6", "Strategy", t.strategy ? `<div class="mono small">${esc(t.strategy.strategy_id)} v${t.strategy.version} frozen ${esc(t.strategy.frozen_at)}<br>sha256 ${esc(t.strategy.spec_sha256)}</div><div class="small">config h=${t.factor.selected_config.horizon_bars}, |z|≥${t.factor.selected_config.threshold_z}</div>` : "<span class='muted'>검증 미통과 → 전략 없음</span>") +
      step("7–10", "Signal → NH Order → Fill → PnL", t.signals.length ? `<table><tr><th>Time</th><th>z</th><th>Action</th></tr>${t.signals.map((s) => `<tr><td class="mono small">${esc(s.at)}</td><td class="num">${fmt(s.z, 2)}</td><td class="small">${esc(JSON.stringify(s.action))}</td></tr>`).join("")}</table>` : `<span class='muted'>NH DEMO 신호·주문·체결 기록 없음.</span> <span class="small faint">백테스트 거래 ${t.backtest_trades.length}건은 Backtest 페이지에서 확인 (모의 주문 아님).</span>`) +
      `<div class="note">${esc(t.note)}</div>`;
  };
  $("#lsel").onchange = show; if (fid) await show();
}

/* ============================================================================ overnight tracks (A / B / C) */
let TRK = null;
async function tracks() { if (!TRK) TRK = await api("/api/tracks/summary"); return TRK; }
const srv = (v, d = 2) => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${fmt(v, d)}</span>`;
const TA_LAST = { OV: "retrospective", KR: "test" };
const PER_SHORT = { train: "Train", validation: "Val", retrospective: "Retro", test: "Test" };
const PER_LABEL = { train: "Train", validation: "Validation", retrospective: "RETROSPECTIVE", test: "Test (국내 첫 평가)", dev: "Development", retro: "RETROSPECTIVE" };
function kpiT(l, v, d) { return `<div class="card kpi"><div class="l">${esc(l)}</div><div class="v" style="font-size:15px;line-height:1.35">${esc(v)}</div><div class="d">${esc(d || "")}</div></div>`; }
function segWire(id, cb) { document.querySelectorAll(`#${id} button`).forEach((b) => b.onclick = () => { document.querySelectorAll(`#${id} button`).forEach((x) => x.classList.remove("on")); b.classList.add("on"); cb(b.dataset.v); }); }
function equity(el, series, key = "net") {
  // compounded equity (1 + r) products; drawdown relative to the running peak of equity
  let w = 1, peak = 1; const eq = [], dd = [];
  series.forEach((p) => { w *= 1 + p[key]; peak = Math.max(peak, w); const t = Math.floor(Date.parse(p.t) / 1000); if (eq.length && eq[eq.length - 1].time >= t) return; eq.push({ time: t, value: w - 1 }); dd.push({ time: t, value: w / peak - 1 }); });
  return { eq, dd };
}

function overnightCard(T) {
  const c = T.comparison || {}, ta = c.track_a || {}, tc = c.track_c || {}, tb = c.track_b || {};
  const ovd = ta.dates?.OV || {}, krd = ta.dates?.KR || {};
  const arms = tc.arms || {};
  const rows = [
    ["Track A · 일봉 횡단면 (논문 방식)", `OV ${ovd.train?.first}~${ovd.retrospective?.last} · KR ${krd.train?.first}~${krd.test?.last}`, "OV 51 · KR 13 (시점별 편입)",
      `DSR(validation, 최고 LLM 팩터) OV ${fmt(ta.dsr_validation?.OV?.B2?.dsr, 2)} · KR ${fmt(ta.dsr_validation?.KR?.B2?.dsr, 2)}`, "기간 간 부호 불안정 · C4 스트레스에서 전부 손실"],
    ["Track B · 장중 graph-guided (Phase 2 v2)", "2026-07-02~11-27 5분봉", "37 대표 (구 universe, 동결)",
      `validation 통과: PROPOSED ${tb.v2_groups?.PROPOSED?.validation_pass ?? "—"} · B4 ${tb.v2_groups?.B4?.validation_pass ?? "—"} · B3 ${tb.v2_groups?.B3?.validation_pass ?? "—"}`, "페어 gross≈0 · 저회전 B-LT도 음수"],
    ["Track C · 일봉 순위 → 15–18 KST 1회", `dev ${(tc.dev || []).join("~")} · retro ${(tc.retro || []).join("~")}`, `${(tc.universe || []).length} (Daily ∩ Intraday)`,
      `dev 순 Sharpe (C3L): ${Object.entries(arms).map(([k, a]) => `${k} ${fmt(a.dev_C3L?.sharpe, 2)}`).join(" · ")}`, "Rank IC≈0 · LLM·그래프 < 단순 모멘텀"],
  ];
  return `<div class="card" style="margin-bottom:12px;border-color:#3a3150"><h3>Overnight Research Phase — Track A/B/C (탐색적 연구) ${pill(c.verdict || "—", "bad")}</h3>
   <div class="grid g4" style="margin-bottom:10px">${kpiT("신규 LLM 호출 (이번 단계)", `${c.llm?.new_calls_this_phase ?? 0}회 · $0`, `누적 $${fmt(c.llm?.spent_usd, 2)} / 상한 $50 · 정책상 신규 호출 차단`)}
   ${kpiT("NH 주문", `REAL ${c.nh_orders?.real ?? 0} · DEMO ${c.nh_orders?.demo ?? 0}`, "NH REST는 읽기 전용 조회만 사용")}
   ${kpiT("연구 버전", "universe-v2 · v2 동결 · forward 동결", "holdout 미사용 선정 + 시점별 편입 / 기존 스냅샷 SHA-256 검증")}
   ${kpiT("Forward Test", `${T.forward?.design_freeze?.forward_start || "2026-11-30"} 시작`, "동결 프로토콜 변경 없음 · 새 연구 결과로 덮어쓰지 않음")}</div>
   <div style="overflow-x:auto"><table><tr><th>Track</th><th>데이터 기간</th><th>Universe</th><th>핵심 수치</th><th>판정</th></tr>${rows.map((r) => `<tr><td>${esc(r[0])}</td><td class="small mono">${esc(r[1])}</td><td class="small">${esc(r[2])}</td><td class="small">${esc(r[3])}</td><td class="small">${esc(r[4])}</td></tr>`).join("")}</table></div>
   <div class="note">${esc(c.verdict_text || "")} 2026-10-23~11-27은 모든 트랙에서 RETROSPECTIVE(이미 개방된 holdout)입니다. 상세: <a href="#/backtest">Backtest</a> · <a href="#/portfolio">Portfolio Lab</a> · reports/CROSS_TRACK_COMPARISON.md</div></div>`;
}

function universesCard(T) {
  const u = T.universe_v2 || {}, ig = T.integrity || {};
  if (!u.OV_DAILY) return "";
  const pr = u.pit_rules || {};
  const tile = (name, list, desc, rule) => `<div class="card"><h3>${esc(name)} <span class="muted">${list.length}</span></h3><div class="small">${esc(desc)}</div><div class="small faint" style="margin:4px 0">${esc(rule)}</div><div class="mono small" style="line-height:1.7">${list.map((c) => `<a href="#/universe/${esc(c)}">${esc(c)}</a>`).join(" ")}</div></div>`;
  const ex = Object.entries(u.exclusion_reasons || {});
  const gc = {}; Object.values(ig.window_gap_summary || {}).forEach((o) => Object.entries(o).forEach(([k, v]) => gc[k] = (gc[k] || 0) + v));
  const dup = ig.session_boundary_duplicates || {};
  return `<div class="card" style="margin-bottom:12px"><h3>Research Universes (${esc(u.version)}) · 자격 판정 기간 ${esc(u.eligibility_window)}</h3>
   <div class="grid g4">${tile("Daily · 해외 (Track A OV)", u.OV_DAILY, `일봉 자격 ${u.raw_counts?.ov_daily_eligible}개 → 노출군당 1개`, `시점별 편입: 직전 ${pr.daily?.window_sessions}세션 중 거래량≥100이 ${pr.daily?.min_sessions_volume_ge_100}세션 이상 (당일 제외)`)}
   ${tile("Intraday · 해외 (15–18 KST)", u.OV_INTRADAY, `장중 자격 ${u.raw_counts?.ov_intraday_eligible}개 → 결제통화 미보고(SUC)·동일 노출군(GC) 제외`, `시점별 편입: 직전 ${pr.intraday?.window_sessions}일 중 ${pr.intraday?.min_days_80pct_window_bars}일 이상 창 80%↑, 중위 ≥${pr.intraday?.min_median_window_volume_per_bar}계약/봉`)}
   ${tile("Common · Track C", u.TRACK_C, "Daily ∩ Intraday 교집합", "일봉 편입 ∧ 장중 편입이 모두 참인 날만 거래")}
   ${tile("Daily · 국내 (Track A KR)", u.KR_DAILY, "국내 연결선물 — 해외와 섞지 않음", `시점별 편입: 직전 ${pr.kr_daily?.window_sessions}세션 중 ${pr.kr_daily?.min_sessions_volume_ge_100}세션 이상`)}</div>
   <div class="note"><b>구 37개 universe 문제</b>: v1/v2 장중 대표 37개는 holdout(2026-10-23~11-27)을 포함한 전체 표본으로 선정되었습니다. universe-v2는 holdout 이전 데이터로만 자격을 판정합니다. 장중 자격에서 빠진 구 37개 상품: ${esc((u.old_37_issue?.dropped_from_intraday || []).join(", "))}. v1/v2 결과는 동결 기록으로 유지하며 깨끗한 결과로 재표기하지 않습니다. 국내 주식선물은 분봉 이력이 짧아 별도 universe로 분리(미사용).</div>
   <div class="grid g2" style="margin-top:10px"><div><h3>데이터 무결성</h3><div class="kv"><span class="k">세션 경계 중복</span><span class="small">${fint(dup.session_boundary_duplicates)}건 (${esc(Object.entries(dup.by_exchange || {}).map(([k, v]) => k + " " + v).join(", "))}) — 영업일·세션으로 구분, 타임스탬프만으로 삭제하지 않음. 해당 상품은 Intraday/Track C에 없음</span>
     ${Object.entries(gc).map(([k, v]) => `<span class="k">${esc(k)}</span><span class="mono">${fint(v)}</span>`).join("")}</div>
     <div class="small muted">15–18 KST 창 분류 (Intraday 상품 × 일): COMPLETE = 36봉 · PARTIAL_THIN = 거래 없음 가능성 · *_UNVERIFIED = 원인 미확인 (가격을 채워 넣지 않음). 원월물 저유동성은 봉 거래량 계층 비용 C3L(≥50: 1틱, 10–49: 2틱, &lt;10: 3틱)로 반영.</div></div>
   <div><h3>제외 상품 및 사유 (${ex.length})</h3><input id="uexq" placeholder="코드 검색" style="width:140px;margin-bottom:6px"><div class="scroll" style="max-height:230px"><table id="uextab">${ex.map(([c, r]) => `<tr data-c="${esc(c)}"><td class="mono">${esc(c)}</td><td class="small">${esc(r.join("; "))}</td></tr>`).join("")}</table></div></div></div></div>`;
}

function graphBasisNote(data, T, view) {
  if (!data || !T || !T.universe_v2) return "";
  const u = T.universe_v2, inC = new Set(u.TRACK_C || []), inD = new Set(u.OV_DAILY || []);
  const ids = data.nodes.map((n) => n.id);
  const base = (c) => String(c).replace("_M2", "");
  const c = ids.filter((x) => inC.has(base(x))), d = ids.filter((x) => !inC.has(base(x)) && inD.has(base(x))), out = ids.filter((x) => !inD.has(base(x)));
  const edgeRule = { economic: "LLM 관계 추출 + 독립 검토 + 과제 정의 관계 (가격 데이터 미사용)", statistical: "학습 구간 5분 수익률 상관 (Holdout 미사용)", predictive: "학습/검증 구간 lead-lag 회귀 t값 (Holdout 미사용)" }[view] || "사전 기록된 연구 ID";
  return `<div class="note"><b>노드·관계 선정 기준</b>: 노드는 v1/v2 관계북의 대표 상품(구 37개 universe, holdout 포함 선정)과 M2 월물입니다. 관계: ${esc(edgeRule)}.
    universe-v2 기준 — Track C 포함 ${c.length}개, Daily 전용 ${d.length}개, universe-v2 제외 ${out.length}개${out.length ? ` (${esc(out.join(", "))})` : ""}. 그래프는 설명·탐색 도구이며 Track B/C에서 성과 개선 증거가 없었습니다.</div>`;
}

/* ---- Portfolio Lab: Track A */
async function trackAPanel(el, T) {
  const books = Object.keys(T.track_a || {});
  if (!books.length) { el.innerHTML = empty("Track A 결과 없음 (python -m futures_alpha_graph.research.track_a)"); return; }
  let book = books[0], arm = "B1+B2", variant = "static_ls";
  el.innerHTML = `<div class="toolbar"><span class="seg" id="tabook">${books.map((b, i) => `<button data-v="${b}" class="${i ? "" : "on"}">${b === "OV" ? "해외 OV_DAILY" : "국내 KR_DAILY"}</button>`).join("")}</span>
    <select id="taarm">${["B0", "B1", "B2", "B1+B2", "ALL"].map((a) => `<option ${a === arm ? "selected" : ""}>${a}</option>`).join("")}</select>
    <span class="seg" id="tavar">${[["static_ls", "Static LS"], ["static_lo", "Static LO"], ["dynamic_ls_ls", "Dynamic LS"], ["dynamic_lo_ls", "Dynamic (LO 기준) LS"], ["dynamic_ls_lo", "Dynamic LO"]].map(([k, l], i) => `<button data-v="${k}" class="${i ? "" : "on"}">${l}</button>`).join("")}</span>
    <span class="muted small">상위/하위 10% · 다음 세션 시가 체결 · B0 전통 / B1 논문 / B2 LLM</span></div>
    <div class="grid g21"><div class="grid"><div class="card"><h3>복리 누적 순수익률 (C3, 연구용 연속 비중) · Drawdown</h3><div class="chart tall" id="tac"></div><div class="chart" id="tad"></div></div></div><div class="card" id="tainfo"></div></div>
    <div class="card" style="margin-top:12px" id="tafac"></div>`;
  const draw = async () => {
    clearCharts();
    const S = T.track_a[book], sm = S.summary, m = (S.multi[arm] || {})[variant] || {};
    const sr = await api(`/api/tracks/series?track=A&book=${book}&arm=${encodeURIComponent(arm)}&variant=${variant}`);
    const from = variant.startsWith("static") ? sm.dates?.validation?.first : null;   // static: no train-period returns
    const { eq, dd } = equity(null, (sr.series || []).filter((p) => !from || p.t.slice(0, 10) >= from));
    const c1 = mkChart($("#tac")), c2 = mkChart($("#tad"));
    const s1 = c1.addLineSeries({ color: "#6ea8fe", lineWidth: 2 }); s1.setData(eq);
    const last = TA_LAST[book], lastStart = sm.dates?.[last]?.first, valStart = sm.dates?.validation?.first;
    const marks = [[valStart, "validation"], [lastStart, last === "test" ? "test" : "retro"]].filter(([d]) => d).map(([d, t]) => ({ time: Math.floor(Date.parse(d) / 1000), position: "aboveBar", color: "#e3b55a", shape: "arrowDown", text: t }));
    const tset = new Set(eq.map((p) => p.time)); s1.setMarkers(marks.map((mk) => ({ ...mk, time: eq.find((p) => p.time >= mk.time)?.time })).filter((mk) => mk.time && tset.has(mk.time)));
    c2.addAreaSeries({ lineColor: "#e5697b", topColor: "rgba(229,105,123,.05)", bottomColor: "rgba(229,105,123,.35)", lineWidth: 1 }).setData(dd);
    c1.timeScale().fitContent(); c2.timeScale().fitContent();
    const pers = Object.keys(sm.dates || {}).filter((p) => p !== "train" || !variant.startsWith("static"));
    const row = (lbl, o) => `<tr><td class="small">${lbl}</td>${pers.map((p) => `<td class="num">${pct(o?.[p]?.cagr, 1)}</td><td class="num">${srv(o?.[p]?.sharpe)}</td><td class="num">${pct(o?.[p]?.max_drawdown, 1)}</td>`).join("")}</tr>`;
    const w = Object.entries(m.last_weights || {}).sort((a, b) => b[1] - a[1]);
    $("#tainfo").innerHTML = `<h3>${esc(book)} · ${esc(arm)} · ${esc(variant)}</h3>
      <div class="small muted">${pers.map((p) => `${PER_LABEL[p]} ${esc(sm.dates[p].first)}~${esc(sm.dates[p].last)} (${sm.dates[p].n}일)`).join(" · ")}</div>
      <div style="overflow-x:auto"><table style="margin-top:6px"><tr><th>비용</th>${pers.map((p) => `<th class="num">${PER_SHORT[p]} CAGR</th><th class="num">SR</th><th class="num">MDD</th>`).join("")}</tr>
      ${["C0", "C1a", "C1b", "C2", "C3", "C4"].map((k) => row(k, m[k])).join("")}${row("정수계약 C3", m.contracts_C3)}</table></div>
      <div class="small muted">일 회전율 ${fmt(m.turnover, 2)} · C1a 0.025%/편도 · C1b 0.025% 왕복 · C3 수수료+호가+슬리피지 · C4 adverse stress. CAGR은 복리(−100% 하한), Sharpe는 일 수익률 √252.</div>
      <h3 style="margin-top:8px">마지막 결정일 신호 (연구용 비중, 다음 세션 시가 체결 예정 · 선정 근거 = 합성 점수 순위)</h3><div class="small mono">${w.map(([c, x]) => `${x > 0 ? pill("LONG " + c, "ok") : pill("SHORT " + c, "bad")} ${fmt(x, 2)}`).join(" ") || "—"}</div>
      <div class="small">직전 결정(마지막으로 체결된 포지션)의 정수 계약 ($1M): ${Object.entries(m.contracts_last || {}).map(([c, n]) => `${esc(c)} ${n > 0 ? "+" : ""}${n}`).join(", ") || "기록 없음 (기간 성과는 위 정수계약 C3 행)"}</div>
      <div class="note">${book === "KR" ? "국내 13개 중 주가지수·섹터지수가 8개라 Long-only와 일부 Long-short 결과는 주식시장 방향(베타)에 지배됩니다." : "OV 학습 구간의 편입 상품은 평균 3.6개로 얇아 Static 극성 추정이 불안정합니다."} 연구용 비중 결과와 NH 정수 계약 결과를 구분해 표시합니다. 탐색적 결과이며 전략으로 승인되지 않았습니다.</div>`;
    const f = S.factors || [];
    const lp = last;
    $("#tafac").innerHTML = `<h3>단일 팩터 (${esc(book)}, Long-short 상위/하위 10%) — 상태·DSR</h3>
      <div class="small muted">DSR(validation 최고): ${Object.entries(sm.dsr_validation || {}).map(([g, d]) => `${g} ${esc(d.best_factor)} ${fmt(d.dsr, 2)} (시도 ${d.n_trials})`).join(" · ")} — 0.95 미만은 우연과 구분되지 않음</div>
      <div class="scroll" style="max-height:340px"><table><tr><th>Factor</th><th>Arm</th><th>State</th><th class="num">Val SR C0</th><th class="num">Val SR C3</th><th class="num">Val SR C4</th><th class="num">${PER_LABEL[lp]} SR C3</th><th class="num">LO Val SR C3</th><th class="num">Rank IC val (t)</th><th class="num">회전율</th></tr>
      ${f.map((r) => { const p = r.perf || {}; const ic = r.rank_ic_oo?.validation || {}; return `<tr><td class="mono small">${esc(r.factor_id)}</td><td>${esc(r.arm)}</td><td>${pill(r.state, r.state === "VALID" ? "info" : "")}</td><td class="num">${srv(p.ls_C0?.validation?.sharpe)}</td><td class="num">${srv(p.ls_C3?.validation?.sharpe)}</td><td class="num">${srv(p.ls_C4?.validation?.sharpe)}</td><td class="num">${srv(p.ls_C3?.[lp]?.sharpe)}</td><td class="num">${srv(p.lo_C3?.validation?.sharpe)}</td><td class="num">${fmt(ic.mean, 3)} <span class="faint small">${fmt(ic.t, 1)}</span></td><td class="num">${fmt(r.turnover_ls, 2)}</td></tr>`; }).join("")}</table></div>`;
  };
  segWire("tabook", (v) => { book = v; draw(); });
  segWire("tavar", (v) => { variant = v; draw(); });
  $("#taarm").onchange = () => { arm = $("#taarm").value; draw(); };
  await draw();
}

/* ---- Portfolio Lab: Track C */
async function trackCPanel(el, T) {
  const c = T.track_c;
  if (!c || !c.arms) { el.innerHTML = empty("Track C 결과 없음 (python -m futures_alpha_graph.research.track_c)"); return; }
  const desc = { C0: "일봉 모멘텀 (B0-MOM20)", C1: "LLM schema-only 일봉 팩터 합성 (B2)", C2: "경제 그래프 이웃 5세션 모멘텀", C3: "C1 + 비용 중위 이하 상품만" };
  const ic = c.ic_dev || {};
  el.innerHTML = `<div class="card" style="margin-bottom:12px"><h3>Track C 실험군 (필터는 development C3 순 Sharpe로 선택 · 동일 실행 규칙: 15:00 시가 진입 → 18:00 전 종가 청산)</h3>
    <div style="overflow-x:auto"><table><tr><th>Arm</th><th>설명</th><th>필터</th><th class="num">거래</th><th class="num">Gross/거래</th><th class="num">비용 C3L/거래</th><th class="num">Dev C0</th><th class="num">Dev C3L</th><th class="num">Dev SR C3L</th><th class="num">Dev SR C4L</th><th class="num">Retro C3L</th><th class="num">Retro SR</th><th class="num">DSR dev</th><th class="num">IC 다음 세션</th><th class="num">IC 15–18시</th></tr>
    ${Object.entries(c.arms).map(([k, a]) => { const s = a.filters[a.filter_selected_on_dev]; return `<tr><td class="mono">${k}</td><td class="small" style="min-width:170px">${esc(desc[k] || "")}</td><td>${esc(a.filter_selected_on_dev)}</td><td class="num">${s.n_trades}</td><td class="num">${srv(s.gross_ret_mean_bp, 2)}bp</td><td class="num">${fmt(s.cost_C3L_mean_bp, 2)}bp</td><td class="num">${pct(s.dev_C0?.total, 1)}</td><td class="num">${pct(s.dev_C3L?.total, 1)}</td><td class="num">${srv(s.dev_C3L?.sharpe)}</td><td class="num">${srv(s.dev_C4L?.sharpe)}</td><td class="num">${pct(s.retro_C3L?.total, 1)}</td><td class="num">${srv(s.retro_C3L?.sharpe)}</td><td class="num">${fmt(a.dsr_dev?.dsr, 2)}</td><td class="num">${fmt(ic[k]?.next_full_session?.mean, 3)}</td><td class="num">${fmt(ic[k]?.window_15_18?.mean, 3)}</td></tr>`; }).join("")}</table></div>
    <div class="note">일봉 점수는 15:00 KST 시점에 완료된 세션(거래일 &lt; 당일)만 사용합니다. 당일 결측 분류는 창 종료 후에야 알 수 있어 거래 선택에 쓰지 않습니다. Development ${esc((c.dev || []).join("~"))} · RETROSPECTIVE ${esc((c.retro || []).join("~"))}.</div></div>
  <div class="toolbar"><span class="seg" id="tcarm">${Object.keys(c.arms).map((k, i) => `<button data-v="${k}" class="${i ? "" : "on"}">${k}</button>`).join("")}</span><span class="muted small">일별 Long/Short 선정 (점수 상위 k / 하위 k, k = max(1, ⌊0.1n⌋))</span></div>
  <div class="grid g21"><div class="card"><h3>복리 누적 순수익률 (C3L, 1/k 비중)</h3><div class="chart tall" id="tcc"></div></div><div class="card" id="tcinfo"></div></div>`;
  const draw = async (arm) => {
    clearCharts();
    const d = await api(`/api/tracks/series?track=C&arm=${arm}`);
    const tr = d.trades || [];
    const byDay = {}; tr.forEach((t) => { byDay[t.d] = (byDay[t.d] || 0) + t.ret_C3L / t.k; });
    const ser = Object.keys(byDay).sort().map((k) => ({ t: k, net: byDay[k] }));
    const { eq } = equity(null, ser);
    const c1 = mkChart($("#tcc")); c1.addLineSeries({ color: "#88c0a0", lineWidth: 2 }).setData(eq); c1.timeScale().fitContent();
    const recent = tr.slice(-40).reverse();
    $("#tcinfo").innerHTML = `<h3>${esc(arm)} 최근 선정 (${tr.length}건 중 40)</h3><div class="scroll" style="max-height:420px"><table><tr><th>거래일</th><th>점수 기준일</th><th>상품</th><th>방향</th><th class="num">점수</th><th class="num">k/n</th><th class="num">수익 C3L</th><th class="num">1계약 USD C3L</th><th></th></tr>
      ${recent.map((t) => `<tr><td class="mono small">${esc(t.d)}</td><td class="mono small faint">${esc(t.score_date)}</td><td class="mono">${esc(t.code)}</td><td>${t.side > 0 ? pill("LONG", "ok") : pill("SHORT", "bad")}</td><td class="num">${fmt(t.score, 3)}</td><td class="num">${t.k}/${t.n}</td><td class="num">${pct(t.ret_C3L, 2)}</td><td class="num">${usd(t.pnl1c_C3L)}</td><td>${t.unverified_day ? pill("미확인일", "warn") : ""}</td></tr>`).join("")}</table></div>
      <div class="note">연구용 수익률(1/k 비중)과 이름당 1계약 USD 손익은 계약 명목 차이 때문에 부호가 다를 수 있습니다. 승인된 전략이 아니며 주문하지 않습니다.</div>`;
  };
  segWire("tcarm", draw);
  await draw(Object.keys(c.arms)[0]);
}

/* ---- Backtest: cross-track comparison */
function crossTrackCard(T) {
  const c = T.comparison || {}, ta = c.track_a || {}, tc = c.track_c || {};
  const a = (u, p, k) => ta.multi_C3?.[u]?.[p]?.[k] || {};
  const rowsA = [["OV", "validation"], ["OV", "retrospective"], ["KR", "validation"], ["KR", "test"]];
  return `<div class="card" style="margin-bottom:12px"><h3>트랙 비교 — Track A / B / C · 탐색적 연구 ${pill(c.verdict || "—", "bad")}</h3>
    <div class="toolbar" style="margin:0 0 8px"><span class="seg" id="xtrack"><button data-v="A" class="on">Track A 일봉</button><button data-v="B">Track B 장중 (v2)</button><button data-v="C">Track C 일봉→장중</button></span><span class="muted small">일봉은 명목 대비 비율, 장중 v2는 USD — 단위·기간이 달라 누적손익으로 우열을 판단하지 않습니다</span></div>
    <div id="xbody"></div>
    <div class="note">Retrospective = 이미 개방된 holdout(2026-10-23~11-27) 재평가로 독립 증거가 아닙니다. Forward = 2026-11-30부터 동결 프로토콜로 새 데이터에서만 평가 (아직 결과 없음). 상세 수치: reports/CROSS_TRACK_COMPARISON.md</div></div>`;
}
function wireCrossTrack(T) {
  const c = T.comparison || {}, ta = c.track_a || {}, tc = c.track_c || {}, tb = T.track_b || {};
  const bodyA = () => {
    const rows = [];
    for (const [u, pers] of [["OV", ["validation", "retrospective"]], ["KR", ["validation", "test"]]]) {
      for (const k of ["B0:static_ls", "B1:static_ls", "B2:static_ls", "B1+B2:static_ls", "ALL:static_ls", "B1+B2:static_lo", "ALL:dynamic_ls_ls"]) {
        rows.push(`<tr><td class="mono">${u}</td><td class="mono small">${esc(k)}</td>${pers.map((p) => { const x = ta.multi_C3?.[u]?.[p]?.[k] || {}; return `<td class="num">${pct(x.cagr, 1)}</td><td class="num">${srv(x.sharpe)}</td><td class="num">${pct(x.mdd, 1)}</td>`; }).join("")}</tr>`);
      }
    }
    return `<div style="overflow-x:auto"><table><tr><th>Universe</th><th>조합</th><th class="num">Validation CAGR</th><th class="num">SR</th><th class="num">MDD</th><th class="num">Retro / Test CAGR</th><th class="num">SR</th><th class="num">MDD</th></tr>${rows.join("")}</table></div>
      <div class="small muted">C3 비용, 연구용 연속 비중. B0 전통 · B1 논문 · B2 LLM. KR B0:static_ls의 Test +568%는 국내 주식 급락기의 KOSDAQ150 매도·3년 국채 매수 단일 베팅(같은 조합 Validation −77%)으로 팩터 성과로 보지 않습니다. 전체 조합·비용(C0~C4)·정수 계약 결과는 <a href="#/portfolio">Portfolio Lab</a>에서 선택.</div>`;
  };
  const bodyB = () => {
    const g = tb.verify_v2?.groups || {}, rc = tb.recost_v2 || {};
    return `<div style="overflow-x:auto"><table><tr><th>그룹</th><th>상태</th><th class="num">시도</th><th class="num">Val 통과</th><th class="num">Retro 통과</th></tr>${Object.entries(g).map(([k, x]) => `<tr><td class="mono">${k}</td><td class="small">${esc(Object.entries(x.by_state).map(([s, n]) => `${s} ${n}`).join(" · "))}</td><td class="num">${x.n_trials}</td><td class="num">${x.validation_pass}</td><td class="num">${x.oos_pass}</td></tr>`).join("")}</table></div>
      <div class="small muted">유동성 계층 재비용(C3L) 월별 평균 편도 틱: ${esc(Object.entries(rc.mean_ticks_per_side_by_month || {}).map(([m, v]) => `${m} ${v}`).join(" · "))}. 아래 표에서 v2 팩터별 거래·손익, 저회전 변형(B-LT v1) 결과를 확인합니다.</div>`;
  };
  const bodyC = () => `<div style="overflow-x:auto"><table><tr><th>Arm</th><th class="num">Dev C0</th><th class="num">Dev C3L</th><th class="num">SR</th><th class="num">MDD</th><th class="num">Dev C4L SR</th><th class="num">Retro C3L</th><th class="num">SR</th><th class="num">거래</th><th class="num">DSR</th></tr>
    ${Object.entries(tc.arms || {}).map(([k, a]) => `<tr><td class="mono">${k}</td><td class="num">${pct(a.dev_C0?.total, 1)}</td><td class="num">${pct(a.dev_C3L?.total, 1)}</td><td class="num">${srv(a.dev_C3L?.sharpe)}</td><td class="num">${pct(a.dev_C3L?.max_drawdown, 1)}</td><td class="num">${srv(a.dev_C4L?.sharpe)}</td><td class="num">${pct(a.retro_C3L?.total, 1)}</td><td class="num">${srv(a.retro_C3L?.sharpe)}</td><td class="num">${a.n_trades}</td><td class="num">${fmt(a.dsr_dev?.dsr, 2)}</td></tr>`).join("")}</table></div>
    <div class="small muted">C0 모멘텀 · C1 LLM 일봉 팩터 · C2 경제 그래프 이웃 · C3 비용 제약. 일별 선정 내역은 <a href="#/portfolio/C">Portfolio Lab → Track C</a>.</div>`;
  const show = (v) => { $("#xbody").innerHTML = v === "A" ? bodyA() : v === "B" ? bodyB() : bodyC(); };
  segWire("xtrack", show); show("A");
}
function lowTurnTable(T) {
  const lt = T.track_b?.lowturn?.by_group_book || {};
  if (!Object.keys(lt).length) return "";
  return `<h3 style="margin-top:10px">저회전 변형 B-LT v1 (사전 등록 · 새 전략 버전, v2 동결 결과는 변경하지 않음)</h3>
    <div style="overflow-x:auto"><table><tr><th>그룹 · Book</th><th class="num">팩터</th><th class="num">Train n</th><th class="num">Train net C3</th><th class="num">Val n</th><th class="num">Val net C3</th><th class="num">(v2 Val net)</th><th class="num">Retro n</th><th class="num">Retro net C3</th><th class="num">Retro net C3L</th></tr>
    ${Object.entries(lt).map(([k, a]) => `<tr><td class="mono small">${esc(k)}</td><td class="num">${a.factors}</td><td class="num">${fint(a.train_n)}</td><td class="num">${usd(a.train_net_C3)}</td><td class="num">${fint(a.validation_n)}</td><td class="num">${usd(a.validation_net_C3)}</td><td class="num faint">${usd(a.validation_v2_net)}</td><td class="num">${fint(a.oos_n)}</td><td class="num">${usd(a.oos_net_C3)}</td><td class="num">${usd(a.oos_net_C3L)}</td></tr>`).join("")}</table></div>
    <div class="small muted">규칙: 진입 임계값 +0.5σ, 예정 청산 시점에 같은 방향 신호가 유지되면 청산·재진입 없이 연장, 창 종료 시 청산. 회전율 감소가 손실을 줄였지만 수익으로 바꾸지 못했습니다.</div>`;
}


/* ============================================================================ Track 1 dataset audit (separate study) */
function track1UniverseCard(T1) {
  const v = T1.summary.variants || {}, rx = T1.summary.research_execution || {};
  const row = (k, lab) => { const x = v[k] || {}; return `<tr><td>${esc(lab)}</td><td class="mono small">${esc(x.first_date_with_any || "—")}</td><td class="num">${fint(x.days)}</td><td class="num">${fmt(x.median_series, 0)}</td><td class="num"><b>${fmt(x.median_underlyings, 0)}</b></td><td class="num">${fmt(x.p10_underlyings, 0)}</td><td class="num">${fint(x.total_valid_obs)}</td></tr>`; };
  const years = {};
  (T1.yearly || []).forEach((r) => { (years[r.year] = years[r.year] || {})[r.variant] = r.und_median; });
  const ys = Object.keys(years).filter((y) => y >= 2010).sort();
  const cols = ["PAPER_LISTING_UPPER_BOUND", "D1_OV_CLOSE", "D1_OV_FULL", "D1_OVKR_FULL"];
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 데이터셋 감사 — NH 연결선물 (별도 연구, 기존 universe-v2·Track A/B/C 결과와 분리) ${pill("DATA NO-GO", "bad")}</h3>
   <div class="note" style="margin-top:0">NH 해외 일봉 <span class="mono">cidx_yn=1</span>(연결선물)은 CME 계열에서 1997–2003년부터 이어집니다. 단 2021-10 이전 OHLC는 퇴화, 2011 이전 종가는 롤 조정 왜곡 → 완전 OHLCV 2021-10~, 종가·거래량 2011~만 사용. 만기 계약·차주력·실측 거래대금은 여전히 없습니다.</div>
   <div style="overflow-x:auto"><table><tr><th>구성 (시점별 편입, 노출군당 1개)</th><th>첫 편입일</th><th class="num">편입 일수</th><th class="num">일별 시계열 중앙</th><th class="num">일별 기초자산 중앙</th><th class="num">10% 분위</th><th class="num">시계열×일</th></tr>
   ${row("D1_OV_FULL", "해외 완전 OHLCV")}${row("D1_OVKR_FULL", "해외 + 국내 비주식")}${row("D1_OV_CLOSE", "해외 종가·거래량 (2011~)")}${row("D1_KR_STOCK", "국내 개별주식선물 (별도)")}${row("PAPER_LISTING_UPPER_BOUND", "원 논문 상한 (상장일 기준, 실측 아님)")}</table></div>
   <div style="overflow-x:auto;margin-top:8px"><table><tr><th>연도별 기초자산 중앙</th>${ys.map((y) => `<th class="num">${y}</th>`).join("")}</tr>
   ${cols.map((c) => `<tr><td class="mono small">${c}</td>${ys.map((y) => `<td class="num">${years[y][c] !== undefined ? fmt(Number(years[y][c]), 0) : "—"}</td>`).join("")}</tr>`).join("")}</table></div>
   <div class="kv" style="margin-top:8px"><span class="k">Research ∩ NH Executable</span><span class="small">${fint(rx.both_series)} 시계열 / ${fint(rx.both_underlyings)} 노출군 (주문가능수량 조회 기준, 체결 검증 0)</span>
   <span class="k">무료 현물 매핑</span><span class="small">${esc((T1.summary.spot_families || []).join(", "))}</span></div>
   <div class="small muted">상세: reports/track1_dataset_audit/ (EXECUTIVE_SUMMARY.md, DATA_QUALITY_REPORT.md) · 원시 NH 데이터는 저장소에 포함하지 않음</div></div>`;
}
function track1LibraryCard(T1) {
  const fr = T1.factor_recovery || [];
  const cnt = (col) => { const c = {}; fr.forEach((r) => { const k = String(r[col] || "").split(" ")[0].split(":")[0]; c[k] = (c[k] || 0) + 1; }); return Object.entries(c).map(([k, n]) => `${k} ${n}`).join(" · "); };
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 — 원 논문 데이터셋 재현 가능성 감사 ${pill("DATA NO-GO", "bad")}</h3>
   <div class="small">${esc(T1.verdict_text)}</div>
   <div style="overflow-x:auto;margin-top:6px"><table><tr><th>논문 변수</th><th>NH-only</th><th>NH + 무료</th><th>NH + 전문</th><th class="num">편입 행 확보율 (D2)</th></tr>
   ${(T1.schema || []).slice(0, 12).map((r) => `<tr><td class="mono small">${esc(r.paper_variable)}</td><td class="small">${esc(r.D1_NH_only)}</td><td class="small">${esc(r.D2_NH_plus_free)}</td><td class="small">${esc(r.D3_NH_plus_professional)}</td><td class="num">${fmt(Number(r.coverage_share_eligible_rows_D2) * 100, 0)}%</td></tr>`).join("")}</table></div>
   <div class="kv" style="margin-top:8px"><span class="k">논문 팩터 40개 (NH-only)</span><span class="small">${esc(cnt("D1_NH_only"))}</span>
   <span class="k">NH + 무료</span><span class="small">${esc(cnt("D2_NH_plus_free"))}</span><span class="k">NH + 전문</span><span class="small">${esc(cnt("D3_NH_plus_professional"))}</span></div>
   <h3 style="margin-top:10px">NH vs 외부(Massive) 교차 검증</h3><table><tr><th>상품</th><th>계약</th><th class="num">겹친 날</th><th class="num">NH = 정산가</th><th>NH가 그 계약에 있던 기간</th><th>계약 마지막 세션</th></tr>
   ${(T1.reconciliation || []).map((r) => `<tr><td class="mono">${esc(r.product)}</td><td class="mono">${esc(r.contract)}</td><td class="num">${esc(r.overlap_days)}</td><td class="num">${esc(r.days_nh_equals_contract_settlement)}</td><td class="mono small">${esc(r.first_day_on_contract)} ~ ${esc(r.last_day_on_contract)}</td><td class="mono small">${esc(r.contract_last_session)}</td></tr>`).join("")}</table>
   <div class="small muted" style="margin-top:6px">보고서: ${(T1.reports || []).map(esc).join(" · ")} (reports/track1_dataset_audit/). 신규 LLM 호출 0회 · NH 주문 0건 · 결제 0건.</div></div>`;
}


/* ============================================================================ Track 1 domestic re-scope (KRX via data.go.kr) */
function krVerdictPill(v) { return pill(v || "—", /GO/.test(v || "") && !/NO-GO/.test(v || "") ? "ok" : "bad"); }
function krUniverseCard(K) {
  const s = K.summary, g = K.gates || {}, cov = s.coverage_ok_rows || {};
  const yr = (K.by_year || []).map((r) => `<tr><td class="mono">${esc(r.date)}</td><td class="num">${fmt(Number(r.n_series), 0)}</td><td class="num">${fmt(Number(r.n_main), 0)}</td><td class="num">${fmt(Number(r.n_second), 0)}</td><td class="num">${fmt(Number(r.n_main_non_stock), 0)}</td></tr>`).join("");
  const cls = Object.entries(s.products_by_class || {}).map(([k, v]) => `${k} ${v}`).join(" · ");
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 국내 선물 데이터셋 — KRX (공공데이터포털 금융위원회_파생상품시세정보) ${krVerdictPill(g.verdict)}</h3>
   <div class="note" style="margin-top:0">${esc(s.first_date)} ~ ${esc(s.last_date)} (${fmt(s.years, 1)}년), 만기 지난 계약 포함 전 월물 일봉. 주력 = 전일 미결제약정 최대, 차주력 = 그 다음 만기 중 전일 미결제약정 최대. 수익률은 같은 계약 안에서만 계산(롤 가격차 제외). 현물 = API sptPrc, 거래대금 = 거래소 보고 trPrc(실측). 원시 행은 저장소·웹사이트에 포함하지 않음(공공누리 4유형).</div>
   <div class="kv"><span class="k">명목 상품 / 시계열</span><span class="small">${fint(s.products_nominal)} 상품 / ${fint(s.series_nominal)} 시계열 (주력+차주력)</span>
   <span class="k">실제 유효 시계열 (한 번이라도 편입)</span><span class="small"><b>${fint(s.series_ever_eligible)}</b> (주력 ${fint(s.main_ever_eligible)} · 차주력 ${fint(s.second_ever_eligible)})</span>
   <span class="k">일별 유효 시계열 중앙</span><span class="small"><b>${fmt(s.median_daily_series_eligible, 0)}</b> (주력 ${fmt(s.median_daily_main_eligible, 0)} · 차주력 ${fmt(s.median_daily_second_eligible, 0)} · 주식 외 주력 ${fmt(s.median_daily_main_non_stock, 0)})</span>
   <span class="k">상품 구성</span><span class="small">${esc(cls)}</span>
   <span class="k">변수 확보율 (유효 행)</span><span class="small">OHLC ${fmt(cov.ohlc * 100, 0)}% · 현물 ${fmt(cov.spot_price * 100, 0)}% · 거래대금 ${fmt(cov.amount_gt0 * 100, 0)}% · 미결제약정 ${fmt(cov.open_interest * 100, 0)}% · 정산가 ${fmt(cov.settlement * 100, 0)}%</span>
   <span class="k">제거한 stale 행</span><span class="small">${fint(s.stale_rows_dropped)} (만기 후 값이 고정된 채 반복 제공되는 행)</span></div>
   <div style="overflow-x:auto;margin-top:8px"><table><tr><th>연도</th><th class="num">일별 유효 시계열</th><th class="num">주력</th><th class="num">차주력</th><th class="num">주식 외 주력</th></tr>${yr}</table></div>
   <div class="small muted" style="margin-top:6px">주의: 일별 유효 시계열의 약 90%가 개별주식선물이다. 원 논문(중국)은 52개 중 48개가 원자재 — 구조와 규모는 비슷하지만 경제적 구성은 다르다. 상세: reports/track1_dataset_audit/KR_DATASET_REPORT.md</div></div>`;
}
function krLibraryCard(K) {
  const g = K.gates || {}, f = K.factors || {}, plan = g.llm_plan || {};
  const val = (x) => x && typeof x === "object" ? Object.entries(x).map(([k, v]) => `${k.replace("_gt0", "").replace("_price", "")} ${typeof v === "number" ? fmt(v * 100, 0) + "%" : v}`).join(", ") : x;
  const gate = (o) => Object.entries(o || {}).map(([k, v]) => `<tr><td class="mono small">${esc(k)}</td><td class="small" style="word-break:break-word">${esc(val(v.value))}</td><td>${pill(v.pass ? "PASS" : "FAIL", v.pass ? "ok" : "bad")}</td></tr>`).join("");
  const chk = (K.audit && K.audit.checks || []).map((c) => `<tr><td class="small">${esc(c.check)}</td><td class="num">${typeof c.value === "number" ? fmt(c.value, c.value > 10 ? 0 : 5) : esc(c.value)}</td></tr>`).join("");
  const causes = (K.failure_causes || []).map((r) => `<tr><td class="small">${esc(r.failure_cause)}</td><td class="small">${esc(r.nh_only)}</td><td class="small">${esc(r.data_go_kr)}</td></tr>`).join("");
  const p40 = {};
  (K.paper40 || []).forEach((r) => { const k = String(r.kr_class).split(" ")[0]; p40[k] = (p40[k] || 0) + 1; });
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 국내 재설계 — Gate 재판정 (사전 등록 기준 그대로) ${krVerdictPill(g.verdict)}</h3>
   <div class="small">해외(NH) 판정은 DATA NO-GO 그대로 유지. 국내 KRX 데이터는 Gate B(축소 연구) 조건을 모두 충족하고 Gate C에 해당하지 않음. Gate A(원 논문 수준)는 기간 15년·차주력 폭·모델 cutoff 이후 독립 평가에서 미충족.</div>
   <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:10px;margin-top:6px">
   <div style="overflow-x:auto"><b class="small">Gate B — Adapted</b><table>${gate(g.gate_b)}</table></div><div style="overflow-x:auto"><b class="small">Gate A — Paper-level</b><table>${gate(g.gate_a)}</table></div></div>
   <h3 style="margin-top:10px">데이터 무결성 (KRX)</h3><table>${chk}</table>
   <h3 style="margin-top:10px">기존 실패 원인 해결 여부</h3><div style="overflow-x:auto"><table><tr><th>원인</th><th>NH-only</th><th>공공데이터포털 (KRX)</th></tr>${causes}</table></div>
   <div class="kv" style="margin-top:8px"><span class="k">기존 43개 팩터</span><span class="small">KRX 패널에서 ${fint(f.factors_43_computed)}개 계산 · 미래정보 검사 통과 ${fint(f.factors_43_lookahead_pass)}개 (성과는 계산하지 않음)</span>
   <span class="k">원 논문 40개 팩터</span><span class="small">${esc(Object.entries(p40).map(([k, v]) => `${k} ${v}`).join(" · "))} — 데이터는 40개 모두 확보, 23개는 수식 미공개</span>
   <span class="k">신규 LLM 40개 생성 (미실행)</span><span class="small">예상 ${fmt(plan.cost_usd_est, 2)} USD (재시도 포함 상한 ${fmt(plan.cost_usd_upper_with_retries_x1_5, 2)}), 파일럿 5개 ${fmt(plan.pilot_5_factors_usd_est, 2)} USD · 사용자 승인 전 호출 0회</span></div></div>`;
}
function phase2LibraryCard(P) {
  const agg = (P.databento && P.databento.aggregate) || [];
  const rows = agg.map((r) => `<tr><td class="mono small">${esc(r.universe)}</td><td class="mono small">${esc(r.period)}</td><td class="num">${fint(r.n_roots)}</td><td class="num">${fmt(r.all_contracts_total_usd, 2)}</td><td class="num">${fmt(r.cont_v01_total_usd, 2)}</td></tr>`).join("");
  const ra = P.roll_audit || {}, fe = P.factor_eval || {};
  const fagg = Object.entries(fe.aggregate || {}).map(([k, v]) => `<tr><td class="mono small">${esc(k)}</td><td class="num">${fint(v.factors_evaluated)}</td><td class="num">${fmt(v.median_sharpe_ls_C3, 2)}</td><td class="num">${fint(v.n_positive_t_gt_2_ls_C3)}</td><td class="num">${fint(v.n_negative_t_lt_minus2_ls_C3)}</td><td class="num">${fmt(v.best_sharpe_ls_C3, 2)}</td><td class="num">${fmt(v.best_dsr && v.best_dsr.dsr, 3)}</td></tr>`).join("");
  return `<div class="card" style="margin-bottom:12px"><h3>Track 1 Phase 2 (해외) — Databento 견적 · NH 연결선물 무결성 · 43개 팩터 재평가 ${pill("DATA NO-GO 유지", "bad")}</h3>
   <div class="small">Databento: 계정·키·다운로드·결제 0 (공개 견적). Standard 요금제 $199/월에는 아래 요청이 모두 포함(견적의 Standard 비용 $0), 신규 크레딧 $125. 구매는 보류.</div>
   <div style="overflow-x:auto;margin-top:6px"><table><tr><th>Universe</th><th>기간</th><th class="num">루트</th><th class="num">전 월물 USD</th><th class="num">연속 v.0+v.1 USD</th></tr>${rows}</table></div>
   <div class="kv" style="margin-top:8px"><span class="k">정산가 일치 (I1)</span><span class="small">평균 ${fmt((ra.I1 || {}).mean_matched_share_non_roll * 100, 1)}%, 최소 ${fmt((ra.I1 || {}).min_matched_share_non_roll * 100, 1)}% (Massive 15개 상품, 롤일 제외)</span>
   <span class="k">롤 날짜 식별 (I2)</span><span class="small">검증 ${fint(((ra.I2 || {}).verified_products || []).length)}개 상품 · ${esc(JSON.stringify((ra.I2 || {}).status_counts || {}))} — 에너지·곡물 대부분·축산은 롤 시점이 거래량에 따라 달라 제외</span>
   <span class="k">거래량 정의 (I3)</span><span class="small">${esc(JSON.stringify(ra.I3_volume || {}))} — 지수만 단일 주력 계약, 나머지는 여러 월물 합산에 가까움</span>
   <span class="k">교차 엔드포인트 (I4)</span><span class="small">${fmt((ra.I4 || {}).pooled_matched_share * 100, 2)}%</span></div>
   <div style="overflow-x:auto;margin-top:6px"><table><tr><th>구간:Universe</th><th class="num">팩터</th><th class="num">L/S 중앙 Sharpe (C3)</th><th class="num">t&gt;2</th><th class="num">t&lt;-2</th><th class="num">최고 Sharpe</th><th class="num">최고 DSR</th></tr>${fagg}</table></div>
   <div class="small muted" style="margin-top:6px">원자재 Universe는 롤이 검증된 6개 노출군(금·은·구리·백금·팔라듐·대두유)뿐. 결과는 기술 통계이며 판정을 바꾸지 않음. 보고서: PHASE2_OVERSEAS_REPORT.md, DATABENTO_COST_QUOTE.md</div></div>`;
}


/* ============================================================================ Track 1 domestic LLM factor discovery */
function krLlmLibraryCard(K) {
  const pr = K.protocol || {}, ex = K.exec_audit || {}, ev = K.eval || {}, pl = K.pilot || {}, plan = K.plan || {};
  const n = (v, d = 2) => (v === null || v === undefined || v === "" ? "—" : fmt(Number(v), d));
  const armRows = Object.entries(ev.aggregate || {}).filter(([k]) => k.endsWith("KR_PAPER")).map(([k, v]) =>
    `<tr><td class="mono">${esc(k.split(":")[0])}</td><td class="num">${fint(v.factors)}</td><td class="num">${n(v.full.median_sharpe_ls_C0)}</td><td class="num">${fint(v.full.n_t_gt_2_C0)}</td><td class="num">${n(v.full.median_sharpe_ls_CKR)}</td><td class="num">${n(v.post_gpt4o_cutoff.median_sharpe_ls_CKR)}</td><td class="num">${fint(v.full.n_t_gt_2_CKR)}</td><td class="num">${n(v.median_turnover_ls)}</td></tr>`).join("");
  const perf = {};
  (K.factor_rows || []).forEach((r) => { perf[r.factor_id] = r; });
  const pf = (pl.factors || []).map((f) => { const r = perf[f.factor_id] || {};
    return `<tr><td class="mono small">${esc(f.factor_id)}</td><td class="small">${esc(f.factor_name)}</td><td class="mono small" style="word-break:break-all">${esc(f.expr)}</td><td>${pill(f.technically_valid ? "VALID" : "INVALID", f.technically_valid ? "ok" : "bad")}</td><td class="num">${n(f.missing_rate_eligible * 100, 1)}%</td><td class="num">${n(f.coverage_median_series, 0)}</td><td class="small">${esc(f.lookahead_prefix_test)}</td><td class="num">${n(f.max_abs_rank_corr_existing)}</td><td class="num">${n(r.ls_primary_C0_full_sharpe)}</td><td class="num">${n(r.ls_primary_CKR_full_sharpe)}</td></tr>`; }).join("");
  const cost = (ex.E3_costs || {}).per_side_median_by_class || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 국내 LLM 팩터 발굴 — 프로토콜 동결 · 43개 재검증 · GPT 파일럿 ${pill("파일럿 완료 · 본 실험 승인 대기", "warn")}</h3>
   <div class="kv"><span class="k">동결</span><span class="small">${esc(pr.version)} · 데이터 해시 ${esc(((K.freeze || {}).files || {})["artifacts/track1_dataset/kr/kr_panel.parquet"] ? ((K.freeze.files["artifacts/track1_dataset/kr/kr_panel.parquet"].sha256) || "").slice(0, 12) : "—")} · 결과 계산 전 고정</span>
   <span class="k">신호 시점</span><span class="small">공공데이터포털 D 데이터는 D+1 13:00 공개 → D+1 종가 진입, D+2 종가까지 보유(기본). NH는 D 장 마감 후 사용 가능 → D+1 시가 진입은 민감도</span>
   <span class="k">포트폴리오·비용</span><span class="small">일별 상위 10% 매수 / 하위 10% 매도, 동일 가중 · 비용 C_KR = 수수료 0.0025% + 1틱(편도), 편도 중앙 ${esc(Object.entries(cost).map(([k, v]) => `${k} ${fmt(v * 100, 3)}%`).join(" · "))}</span>
   <span class="k">구간</span><span class="small">역사(gpt-4o cutoff 전) 2020-01~2023-09 · cutoff 후 2023-10~2026-11 · claude cutoff 후 2026-06~ · Forward 2026-11-27~ (수집 시 추가)</span>
   <span class="k">기업행위·배당</span><span class="small">수익률 결측 처리 ${fint((ex.E5_corporate_actions || {}).masked_series_days)}건(선물·현물 수익률 차 > 15% 또는 승수 변경) · 12월 마지막 3세션에 상위 1% 프리미엄 급변의 ${n(((ex.E6_dividends || {}).share_of_top1pct_jumps_in_december_last3 || 0) * 100, 0)}% (배당락)</span></div>
   <h3 style="margin-top:10px">같은 데이터·같은 기준 재검증 (KR_PAPER, Long-Short)</h3>
   <div style="overflow-x:auto"><table><tr><th>Arm</th><th class="num">팩터</th><th class="num">비용 전 Sharpe 중앙</th><th class="num">비용 전 t&gt;2</th><th class="num">비용 후 Sharpe 중앙</th><th class="num">cutoff 후 (비용 후)</th><th class="num">비용 후 t&gt;2</th><th class="num">일 회전율</th></tr>${armRows}</table></div>
   <div class="small muted">B1R = 현물·Basis·프리미엄을 복원한 논문 변형 공식 7개 (B1과 별도 관리). 비용 후 유의한 양(+) 팩터는 어느 Arm에도 없음.</div>
   <h3 style="margin-top:10px">GPT 파일럿 5개 (${esc(pl.model)}, 비용 $${n(pl.pilot_cost_usd, 4)}, 수익률로 선택·수정하지 않음)</h3>
   <div style="overflow-x:auto"><table><tr><th>ID</th><th>이름</th><th>DSL</th><th>기술 검증</th><th class="num">결측</th><th class="num">일별 커버리지</th><th>미래정보</th><th class="num">기존과 최대 |ρ|</th><th class="num">비용 전 Sharpe</th><th class="num">비용 후 Sharpe</th></tr>${pf}</table></div>
   <div class="kv" style="margin-top:8px"><span class="k">40개 본 실험 (미실행)</span><span class="small">기본 스키마 약 $${n((plan.G1_default_40 || {}).cost_usd_est, 2)} · 확장 스키마(미결제약정·차주력 가격) 약 $${n((plan.G1X_extended_40 || {}).cost_usd_est, 2)} · 둘 다 재시도 포함 상한 $${n(plan.both_with_retries_x1_5_usd, 2)} — 사용자 승인 필요</span>
   <span class="k">누적 LLM 비용</span><span class="small">$${n(((pl.budget_after || {}).project_total_usd), 4)} / $50 (Claude ${n((pl.budget_after || {}).claude_usd, 4)} · Track 2 GPT ${n((pl.budget_after || {}).track2_gpt_usd, 4)} · 이번 GPT ${n((pl.budget_after || {}).track1_gpt_usd, 4)})</span></div></div>`;
}


/* ============================================================================ Track 1 Paper-40 fidelity audit */
function paper40Card(P) {
  const n = (v, d = 2) => (v === null || v === undefined || v === "" ? "—" : fmt(Number(v), d));
  const conds = ["E1", "E2", "E3", "E4", "E4_NH", "E4_PAPER"];
  const label = { E1: "E1 같은 종가 (진단)", E2: "E2 NH 다음날 시가", E3: "E3 공공 다음날 종가", E4: "E4 E3+KRX 비용", E4_NH: "E4_NH E2+KRX 비용", E4_PAPER: "E4_PAPER E3+2.5bp" };
  const bc = P.by_condition || {};
  const condRows = conds.filter((c) => bc[c]).map((c) => `<tr><td class="small">${esc(label[c])}</td><td class="num">${n(bc[c].median_sharpe_LS_eval)}</td><td class="num">${fint(bc[c].n_t_gt_2)}</td><td class="num">${fint(bc[c].n_t_lt_minus2)}</td><td class="num">${n(bc[c].median_sharpe_trainsign_eval)}</td><td class="num">${n(bc[c].median_rank_ic_eval, 3)}</td></tr>`).join("");
  const mrow = (g, p) => { const r = {}; (P.multi || []).filter((x) => x.group === g && x.portfolio === p).forEach((x) => { r[x.condition] = x.evaluation_sharpe; });
    return `<tr><td class="mono small">${esc(g)} ${esc(p)}</td>${conds.map((c) => `<td class="num">${n(r[c])}</td>`).join("")}</tr>`; };
  const multi = ["static_LS", "dynamic_LS_refLS", "static_LO", "dynamic_LO_refLO"].map((p) => mrow("MULTI_AB", p)).join("") + mrow("MULTI_ALL", "static_LS");
  const dg = (P.diagnostics || []).filter((r) => r.portfolio === "static_LS").map((r) => `<tr><td class="small">${esc(r.condition)} · ${esc(r.universe)}</td><td class="num">${n(r.gross_sharpe_eval)}</td><td class="num">${n(r.breakeven_cost_per_side_bp, 1)}</td><td class="num">${n(r.median_CKR_per_side_bp_of_traded, 1)}</td><td class="num">${n(r.net_sharpe_eval_CKR)}</td><td class="num">${n(r.net_sharpe_eval_paper_cost)}</td></tr>`).join("");
  const clsName = { A: "A 명시", B: "B 근사(소)", C: "C 근사(대)", D: "D 재현 불가" };
  const fac = (P.factors || []).map((f) => `<tr><td class="num">${esc(f.row)}</td><td class="mono">${esc(f.abbr)}</td><td>${pill(clsName[f.class] || f.class, f.class === "A" ? "ok" : f.class === "D" ? "bad" : f.class === "C" ? "warn" : "info")}</td><td class="small">${esc(f.assumptions)}</td><td class="small">${esc(f.vs_existing)}</td><td class="small">${esc(f.validation)}</td>${["E1", "E3", "E4"].map((c) => `<td class="num">${n((f.sharpe_eval || {})[c])}</td>`).join("")}</tr>`).join("");
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 — 원 논문 40개 팩터 충실도 감사 (paper40-1.0, 성과 계산 전 동결) ${pill("39/40 구현 · 실행 가능 순수익 없음", "warn")}</h3>
   <div class="small">Table B1 40개를 원문 근거로 재분류: A 명시 3 · B 근사(소) 23 · C 근사(대) 13 · D 재현 불가 1(DMP). FCSR(close/spot−1)은 이전에 "수식 미공개"로 잘못 분류돼 있었다. 저자 코드는 공개되지 않아 어떤 구현도 저자 구현과 같다고 주장하지 않는다.</div>
   <h3 style="margin-top:10px">조건별 단일 팩터 (평가 구간 2023-01~2026-11, Long-Short)</h3>
   <div style="overflow-x:auto"><table><tr><th>조건</th><th class="num">Sharpe 중앙</th><th class="num">t&gt;2</th><th class="num">t&lt;−2</th><th class="num">학습 부호 적용 중앙</th><th class="num">Rank IC 중앙</th></tr>${condRows}</table></div>
   <h3 style="margin-top:10px">원 논문 방식 Multi-Factor (평가 구간 Sharpe)</h3>
   <div style="overflow-x:auto"><table><tr><th>포트폴리오</th>${conds.map((c) => `<th class="num">${esc(c)}</th>`).join("")}</tr>${multi}</table></div>
   <h3 style="margin-top:10px">손익분기 비용 진단 (Static LS, A+B)</h3>
   <div style="overflow-x:auto"><table><tr><th>조건 · 범위</th><th class="num">비용 전 Sharpe</th><th class="num">손익분기 편도 (bp)</th><th class="num">KRX 1틱 편도 (bp)</th><th class="num">KRX 비용 후</th><th class="num">논문 2.5bp 후</th></tr>${dg}</table></div>
   <div class="small muted" style="margin-top:4px">E1은 같은 종가 체결을 가정한 진단값(실행 불가). E2(NH 자료로 다음날 시가 진입)는 비용 전 Sharpe 3.4지만 손익분기 편도 8.7bp가 KRX 1틱 비용(약 11bp)보다 낮아 비용 후 음수. E3(공공데이터 공개 시점)는 비용 전에도 ≈ 0.</div>
   <h3 style="margin-top:10px">40개 팩터</h3>
   <div style="overflow-x:auto;max-height:520px"><table><tr><th class="num">행</th><th>약어</th><th>분류</th><th>가정</th><th>기존 구현과 차이</th><th>검증</th><th class="num">E1</th><th class="num">E3</th><th class="num">E4</th></tr>${fac}</table></div>
   <div class="small muted" style="margin-top:6px">보고서: reports/track1_dataset_audit/PAPER40_FIDELITY_AUDIT.md · 신규 LLM 호출 0 · NH 주문 0</div></div>`;
}


/* ============================================================================ Track 1 low-cost KRX universe */
const LC_CLASS = { EQUITY_INDEX: "주가지수", RATES: "국채·금리", FX: "통화", PRECIOUS_METALS: "금", VOLATILITY: "변동성", ETF: "ETF", SINGLE_STOCK: "개별주식" };
function lcNum(v, d = 2) { return v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? "—" : fmt(Number(v), d); }
const LC_STATUS = {TRADABLE: "거래 가능", FAMILY_DEDUPED: "동일 기초자산 중복", LISTED_U0_NH_UNMAPPED: "NH 매핑 없음", LISTED_U0_NH_NO_QTY: "NH 수량 없음",
  LISTED_ILLIQUID: "유동성 부족", NOT_TRADED_LAST_SESSION: "최근 세션 거래 없음", NOT_LISTED: "비상장"};
const lcStatus = (r) => String(r.status_reason || "").split(":")[0];
function lowcostUniverseCard(L) {
  const counts = (L.counts || []).map((r) => `<tr><td class="mono">${esc(r.universe)}</td><td class="small">${esc(r.rule)}</td><td class="num">${fint(r.products_ever)}</td><td class="num">${lcNum(r.daily_valid_median, 0)}</td><td class="num">${lcNum(r.median_last_60d, 0)}</td><td class="num">${lcNum(r.median_last_1y, 0)}</td><td class="num">${lcNum(r.cost_C3_bp_median)}</td><td class="num">${fint(r.nh_tradable_products)}</td></tr>`).join("");
  const html = `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>국내 선물 거래비용 · 저비용 Universe (lowcost-1.0, NH 공식 수수료 + 실측 호가단위)</h3>
   <div class="small">편도 비용 = NH 온라인 수수료(지수 0.0098%, 개별주식 0.0095%, 변동성 0.014%, 섹터 0.010%; 국채·통화·금·ETF는 표에 없어 지수 요율로 가정) + 호가단위(체결가 기준 최소 가격 간격). C3 = 수수료 + 1틱. 증거금은 확인하지 못함.</div>
   <div class="toolbar" style="margin-top:6px">자산군 <select id="lcCls"><option value="">전체</option>${Object.entries(LC_CLASS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
     비용 구간 <select id="lcCost"><option value="">전체</option><option value="2.5">≤ 2.5bp</option><option value="5">≤ 5bp</option><option value="8.7">≤ 8.7bp</option><option value="10">≤ 10bp</option><option value="99">10bp 초과</option></select>
     NH <select id="lcNh"><option value="">전체</option><option value="True">주문가능수량 조회됨</option></select>
     상태 <select id="lcSt"><option value="">전체</option>${Object.entries(LC_STATUS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
     <label class="small"><input type="checkbox" id="lcListed" checked> 현재 상장</label> <span class="small muted" id="lcN"></span></div>
   <div style="overflow-x:auto;max-height:420px"><table id="lcTab"></table></div>
   <h3 style="margin-top:10px">Universe별 상품 수 (시점별 편입, 같은 기초자산 1개)</h3>
   <div style="overflow-x:auto"><table><tr><th>U</th><th>규칙</th><th class="num">상품(누적)</th><th class="num">일별 중앙</th><th class="num">최근 60일</th><th class="num">최근 1년</th><th class="num">C3 중앙 (bp)</th><th class="num">NH 주문가능</th></tr>${counts}</table></div>
   <div class="small muted" style="margin-top:4px">주력 기준 표. 차주력 시계열 수는 LOW_COST_UNIVERSE_COUNTS.csv. 출처: reports/track1_lowcost/KR_FUTURES_COST_AUDIT.md</div></div>`;
  setTimeout(() => lowcostWire(L), 0);
  return html;
}
function lowcostWire(L) {
  const tab = document.getElementById("lcTab");
  if (!tab) return;
  const draw = () => {
    const c = document.getElementById("lcCls").value, b = document.getElementById("lcCost").value, nh = document.getElementById("lcNh").value, li = document.getElementById("lcListed").checked, st = document.getElementById("lcSt").value;
    const rows = (L.products || []).filter((r) => (!c || r.asset_class === c) && (!nh || r.nh_orderable_qty_read === nh) && (!li || r.listed_now === "True")
      && (!st || lcStatus(r) === st) && (!b || (b === "99" ? Number(r.C3_bp_60d) > 10 : Number(r.C3_bp_60d) <= Number(b))));
    document.getElementById("lcN").textContent = `${rows.length}개`;
    tab.innerHTML = `<tr><th>상품</th><th>자산군</th><th class="num">호가단위</th><th class="num">승수</th><th class="num">틱가치 (원)</th><th class="num">1계약 명목 (원)</th><th class="num">1틱 (bp)</th><th class="num">수수료 (bp)</th><th class="num">C2</th><th class="num">C3</th><th class="num">C4</th><th class="num">스냅샷 호가차 (틱)</th><th class="num">거래대금 중앙 60일 (억원)</th><th>NH</th><th>상태</th></tr>`
      + rows.slice(0, 400).map((r) => `<tr><td>${esc(r.product)}</td><td class="small">${esc(LC_CLASS[r.asset_class] || r.asset_class)}</td><td class="num">${lcNum(r.tick_latest, 3)}</td><td class="num">${fint(Number(r.multiplier))}</td><td class="num">${fint(Number(r.tick_value_krw_latest))}</td><td class="num">${fint(Number(r.notional_krw_latest))}</td><td class="num">${lcNum(r.tick_bp_median_60d)}</td><td class="num">${lcNum(r.C1_bp)}</td><td class="num">${lcNum(r.C2_bp_60d)}</td><td class="num"><b>${lcNum(r.C3_bp_60d)}</b></td><td class="num">${lcNum(r.C4_bp_60d)}</td><td class="num">${lcNum(r.snapshot_spread_ticks, 0)}</td><td class="num">${lcNum(Number(r.amount_median_60d_krw) / 1e8, 0)}</td><td class="small">${r.nh_orderable_qty_read === "True" ? "주문가능" : "—"}</td><td class="small" title="${esc(r.status_reason || "")}">${esc(LC_STATUS[lcStatus(r)] || "—")}</td></tr>`).join("");
  };
  ["lcCls", "lcCost", "lcNh", "lcListed", "lcSt"].forEach((id) => document.getElementById(id).addEventListener("change", draw));
  draw();
}
function lcSensSvg(L, port) {
  const s = (L.sensitivity || []).filter((r) => r.portfolio === port && r.timing === "E2" && (r.method === "P0" || r.method === "P3"));
  const series = {};
  s.forEach((r) => { const k = `${r.universe} ${r.method}`; (series[k] = series[k] || []).push([Number(r.cost_per_side_bp), Number(r.net_sharpe_eval)]); });
  const keys = Object.keys(series).filter((k) => /^(U0|U3|U5|U6|U8) /.test(k)).sort();
  const W = 640, H = 240, x = (v) => 40 + v / 15 * (W - 60), y = (v) => 20 + (4 - Math.max(-4, Math.min(4, v))) / 8 * (H - 40);
  const pal = ["#4c9be8", "#e8a33c", "#5cc28a", "#d65c5c", "#a77fe0", "#58c4c4", "#c8c85a", "#e07fb0", "#9aa0a6", "#ffffff"];
  const lines = keys.map((k, i) => `<polyline fill="none" stroke="${pal[i % pal.length]}" stroke-width="1.6" stroke-dasharray="${k.endsWith("P3") ? "4 3" : ""}" points="${series[k].sort((a, b) => a[0] - b[0]).map(([a, b]) => `${x(a).toFixed(1)},${y(b).toFixed(1)}`).join(" ")}"/><text x="${W - 14}" y="${30 + i * 13}" fill="${pal[i % pal.length]}" font-size="10" text-anchor="end">${esc(k)}</text>`).join("");
  const grid = [0, 2.5, 5, 8.7, 10, 12.5, 15].map((v) => `<line x1="${x(v)}" x2="${x(v)}" y1="20" y2="${H - 20}" stroke="#333" /><text x="${x(v)}" y="${H - 6}" fill="#888" font-size="10" text-anchor="middle">${v}</text>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px">${grid}<line x1="40" x2="${W - 20}" y1="${y(0)}" y2="${y(0)}" stroke="#777" /><text x="34" y="${y(0) + 3}" fill="#888" font-size="10" text-anchor="end">0</text><text x="34" y="${y(2) + 3}" fill="#888" font-size="10" text-anchor="end">2</text><text x="34" y="${y(-2) + 3}" fill="#888" font-size="10" text-anchor="end">-2</text>${lines}</svg>`;
}
function lcBtRows(L, grp) {
  return (L.backtest || []).filter((x) => x.group === grp && x.timing === "E2" && x.portfolio === "static_LS").map((x) => `<tr><td class="mono">${esc(x.universe)}</td><td class="mono">${esc(x.method)}${x.paper_reproduction === "True" ? " (논문)" : " (확장)"}</td><td class="num">${lcNum(x.positions_mean, 1)}</td><td class="num">${lcNum(x.gross_sharpe_eval)}</td><td class="num">${lcNum(x.net_sharpe_PAPER_OW)}</td><td class="num">${lcNum(x.net_sharpe_C1)}</td><td class="num"><b>${lcNum(x.net_sharpe_C3)}</b></td><td class="num">${lcNum(x.turnover_daily)}</td><td class="num">${lcNum(x.breakeven_cost_per_side_bp, 1)}</td><td class="num">${lcNum(x.avg_C3_per_side_bp_traded, 1)}</td><td class="num">${lcNum(Number(x.net_pnl_krw_per_year_C3) / 1e8, 2)}</td></tr>`).join("");
}
function lowcostBacktestCard(L) {
  setTimeout(() => { const g = document.getElementById("lcGrp"); if (g) g.addEventListener("change", () => { document.getElementById("lcBtBody").innerHTML = lcBtRows(L, g.value); }); }, 0);
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>저비용 Universe별 Paper-40 Multi-Factor (Static Long-Short, E2 = NH 다음날 시가) ${pill("탐색적 · 검증된 전략 아님", "warn")}</h3>
   <div class="toolbar">팩터 그룹 <select id="lcGrp"><option value="MULTI_AB">A+B 26개 (주)</option><option value="MULTI_AB_NH">A+B 중 NH 계산 가능 23개</option></select></div>
   <div style="overflow-x:auto"><table><thead><tr><th>U</th><th>방식</th><th class="num">평균 포지션</th><th class="num">비용 전 Sharpe</th><th class="num">논문 2.5bp</th><th class="num">NH 수수료만</th><th class="num">KRX C3</th><th class="num">일 회전율</th><th class="num">손익분기 편도 (bp)</th><th class="num">실제 C3 편도 (bp)</th><th class="num">C3 순손익 (억원/년, 10억 기준)</th></tr></thead><tbody id="lcBtBody">${lcBtRows(L, "MULTI_AB")}</tbody></table></div>
   <h3 style="margin-top:10px">거래비용 민감도 (편도 비용 bp → 순 Sharpe, Static LS, E2; 실선 P0 논문 · 점선 P3 저회전)</h3>${lcSensSvg(L, "static_LS")}
   <div class="small muted">평가 구간 2023-01~2026-11, 이미 본 데이터의 탐색적 분석. 144개 조합 중 비용 후 양수 다수는 다중검정 기대 범위 안. 상세: reports/track1_lowcost/LOW_COST_FACTOR_REPORT.md</div></div>`;
}
function lowcostLibraryCard(L) {
  const ms = L.matrix_summary || {}, q = ms.counts_latest_60d_listed || ms.counts_latest_60d || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#2f4a3a"><h3>Track 1 — 국내 저비용 선물 Universe 재평가 ${pill("검증된 순수익 전략 없음", "bad")}</h3>
   <div class="kv"><span class="k">편도 C3 ≤ 2.5bp</span><span class="small">${fint(q["C3_le_2.5"])}개 (지수·통화·국채·금·일부 ETF) · ≤ 8.7bp ${fint(q["C3_le_8.7"])}개</span>
   <span class="k">핵심 결과</span><span class="small">비용 전 예측력은 거래비용이 큰 개별주식선물에 있고, 저비용 상품(지수·통화·국채)에서는 비용 전에도 Sharpe ≈ 0. 저회전(P3)은 회전율을 1/3 줄이지만 전체 Universe 비용 후는 여전히 음수.</span>
   <span class="k">NH 실행</span><span class="small">33/39 팩터는 NH 자료로 다음날 시가 전에 계산 가능(현물은 장 마감 후 스냅샷 저장 필요), 거래대금을 쓰는 6개는 불가. DEMO 주문가능 약 1억 원(백테스트 10억 원 가정).</span></div>
   <div class="small muted">보고서: reports/track1_lowcost/FINAL_RECOMMENDATION.md · 신규 LLM 0 · NH 주문 0</div></div>`;
}
