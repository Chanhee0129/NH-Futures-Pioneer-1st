/* EVENT-TO-ALPHA research terminal. Every number comes from the API; missing data is shown as missing. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const PAGE = () => $("#page");
const ASSET_LABEL = { MINI_KOSPI200: "미니코스피200", KTB3: "3년 국채", KTB10: "10년 국채", USDKRW: "미국달러" };
const LAYER_COLOR = { 1: "#d08770", 2: "#b48ead", 3: "#6ea8fe" };
const FAMILY_COLOR = { EQUITY_INDEX: "#e3b55a", RATES: "#5fb3b3", FX: "#88c0a0" };
const DIR_COLOR = { "+": "#4fbf8b", "-": "#e5697b" };
let charts = [], cy = null, GSTATE = { date: null, edgeView: "all", shocks: new Set(["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"]), fam: new Set(["EQUITY_INDEX", "RATES", "FX"]) };

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
const post = (p, body) => api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 2) => v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const fint = (v) => v === null || v === undefined ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
const sgn = (v, d = 2, suf = "") => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${fmt(v, d)}${suf}</span>`;
const krw = (v) => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v < 0 ? "−" : ""}₩${fint(Math.abs(v))}</span>`;
const pill = (s, cls) => `<span class="pill ${cls || ""}">${esc(s)}</span>`;
const stPill = (s) => pill(s, /TRADEABLE|VALIDATED$|PASS|OK|UP/.test(s || "") && !/NOT|FAIL/.test(s || "") ? "ok" : /RESEARCH|NOT_RUN|INSUFF|UNVERIFIED|EXPLOR|HYPOTHESIS/.test(s || "") ? "warn" : /FAIL|REJECT|NOT_VALID|DOWN|BLOCK/.test(s || "") ? "bad" : "info");
const empty = (m) => `<div class="empty">${esc(m)}</div>`;
const kpi = (l, v, d) => `<div class="card kpi"><div class="l">${esc(l)}</div><div class="v">${v ?? "—"}</div><div class="d">${d || ""}</div></div>`;
function setTitle(t, s) { $("#title").textContent = t; $("#subtitle").textContent = s || ""; }
function clearAll() { charts.forEach((c) => { try { c.remove(); } catch (e) {} }); charts = []; if (cy) { cy.destroy(); cy = null; } }
function mkChart(el) {
  const c = LightweightCharts.createChart(el, { layout: { background: { color: "#121722" }, textColor: "#8b96a8", fontSize: 11 },
    grid: { vertLines: { color: "#1c2433" }, horzLines: { color: "#1c2433" } }, rightPriceScale: { borderColor: "#263042" },
    timeScale: { borderColor: "#263042" }, crosshair: { mode: 0 }, autoSize: true });
  charts.push(c); return c;
}
function table(rows, cols, opts = {}) {
  if (!rows || !rows.length) return empty(opts.emptyMsg || "데이터 없음");
  return `<div class="tablewrap ${opts.scroll ? "scroll" : ""}"><table><thead><tr>${cols.map((c) => `<th>${esc(c[1])}</th>`).join("")}</tr></thead><tbody>${rows.map((r, i) =>
    `<tr ${opts.click ? `class="click" data-i="${i}"` : ""}>${cols.map((c) => `<td class="${c[3] || ""}">${c[2] ? c[2](r[c[0]], r) : esc(r[c[0]])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function mdToHtml(md) {
  const lines = md.split(/\r?\n/); let out = "", inTable = false, inCode = false, inList = false;
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  for (const ln of lines) {
    if (ln.startsWith("```")) { out += inCode ? "</pre>" : '<pre class="code">'; inCode = !inCode; continue; }
    if (inCode) { out += esc(ln) + "\n"; continue; }
    if (/^\|/.test(ln)) {
      if (/^\|[\s:-|]+\|$/.test(ln)) continue;
      const cells = ln.split("|").slice(1, -1).map((c) => inline(c.trim()));
      if (!inTable) { out += "<div class='tablewrap'><table><tr>" + cells.map((c) => `<th>${c}</th>`).join("") + "</tr>"; inTable = true; }
      else out += "<tr>" + cells.map((c) => `<td>${c}</td>`).join("") + "</tr>";
      continue;
    } else if (inTable) { out += "</table></div>"; inTable = false; }
    if (/^\s*[-*] /.test(ln)) { if (!inList) { out += "<ul>"; inList = true; } out += `<li>${inline(ln.replace(/^\s*[-*] /, ""))}</li>`; continue; }
    else if (inList) { out += "</ul>"; inList = false; }
    const h = ln.match(/^(#{1,4}) (.*)/);
    if (h) out += `<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`; else if (ln.trim()) out += `<p>${inline(ln)}</p>`;
  }
  if (inTable) out += "</table></div>"; if (inList) out += "</ul>";
  return out;
}

const ROUTES = { overview: pOverview, events: pEvents, graph: pGraph, query: pQuery, basket: pBasket, backtest: pBacktest,
  attribution: pAttribution, api: pApi, live: pLive, library: pLibrary };
async function route() {
  const [, p, arg] = (location.hash || "#/overview").split("/");
  const page = ROUTES[p] ? p : "overview";
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.p === page));
  clearAll(); PAGE().innerHTML = empty("Loading…");
  try { await ROUTES[page](arg ? decodeURIComponent(arg) : null); } catch (e) { PAGE().innerHTML = empty("Failed to load: " + e.message); console.error(e); }
}
window.addEventListener("hashchange", route);
window.addEventListener("DOMContentLoaded", route);
let OV = null;
async function overview() { if (!OV) OV = (await api("/api/ui/overview")).data; return OV; }

/* ------------------------------------------------------------------ 01 overview */
async function pOverview() {
  setTitle("Overview", "미국 금융 이벤트 → 경제적 메커니즘 → 국내 금융선물 · 연구 프로토콜 e2a-1.0");
  const o = await overview(); const st = (await api("/system/status")).data;
  const R = o.results || {}; const B = o.baseline || [];
  const nTrade = B.filter((r) => r.gate === "TRADEABLE_CANDIDATE").length;
  const sig = (o.event_study || []).filter((r) => r.significant_holm_5pct);
  const man = o.coverage || {};
  PAGE().innerHTML = `
  <div class="card" style="margin-bottom:12px"><h3>프로젝트 목적 · 타깃 고객</h3>
    <div class="small">비정형 미국 금융 뉴스와 공식 발표를 <b>근거 기반 경제 가설</b>로 구조화하고, Cross-Market Graph로 국내 금융선물 4종(미니코스피200·3년/10년 국채·미국달러)의 투자 후보를 선정한 뒤 통계·비용·위험 검증을 거쳐 퀀트 데이터 상품으로 제공한다.
    1차 고객 가설: 중소형 자산운용사·매크로 퀀트 리서치팀 (수요 미검증 — 고객 인터뷰 없음).</div></div>
  <div class="grid g4">
    ${kpi("최종 상태", R.any_tradeable_candidate ? "DEMO APPROVAL REQUIRED" : "RESEARCH ONLY", "사전등록 거래 게이트 통과 arm 수: " + nTrade)}
    ${kpi("뉴스 확보 거래일", fint(man.news?.days_ok), `GDELT GFG ${fint(man.news?.events_by_source?.GDELT_GFG_FRONTPAGE)} + GKG ${fint(man.news?.events_by_source?.GDELT_GKG_FALLBACK)} · 사전등록 표본 ${fint(man.news?.days_planned)}일 중`)}
    ${kpi("공식 발표 이벤트", fint(man.official?.n_events), "CPI·PPI·PCE·NFP·청구·GDP·FOMC")}
    ${kpi("LLM 이벤트 레코드", fint((o.news_days || []).length), "Qwen3-8B 로컬 · 근거 ID 검증")}
    ${kpi("검증된 전략", nTrade, "TRADEABLE_CANDIDATE (net C3, CI>0, 양 반기)")}
    ${kpi("H1–H3 유의 결과 (Holm)", sig.length + " / 24", "가격 반응(gap) vs 진입 후(oc) 분리")}
    ${kpi("KRX 데이터 최신일", esc(o.latest_date), "data.go.kr D+1 13:00 공개")}
    ${kpi("주문 상태", "BLOCKED", "REAL/DEMO 주문 전송 없음")}
  </div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>B0–B4 비교 (C3 비용, 자본 10억)</h3>${table(B, [["sample", "Sample"], ["arm", "Arm"], ["net_sharpe", "Net Sharpe", (v) => sgn(v), "num"],
      ["sharpe_ci90_lo", "CI90 lo", (v) => fmt(v), "num"], ["sharpe_ci90_hi", "CI90 hi", (v) => fmt(v), "num"], ["trades", "Trades", fint, "num"],
      ["oos_r2", "OOS R²", (v) => fmt(v, 4), "num"], ["gate", "Gate", (v) => stPill(v)]])}</div>
    <div class="card"><h3>H1–H3 이벤트 스터디 (Holm 보정 유의)</h3>${table(sig, [["hypothesis", "가설"], ["asset", "자산", (v) => esc(ASSET_LABEL[v] || v)], ["target", "구간"],
      ["slope_event_bp_per_unit", "기울기 bp", (v) => sgn(v, 3), "num"], ["p_holm", "p(Holm)", (v) => fmt(v, 4), "num"], ["interpretation", "해석"]], { emptyMsg: "Holm 보정 후 유의한 결과 없음" })}
    <div class="note">gap(전일 종가→시가)은 진입 전에 이미 반영된 가격 반응이며 전략 수익으로 계산하지 않는다.</div></div>
  </div>
  <div class="card" style="margin-top:12px"><h3>시스템</h3><div class="kv">
    <span class="k">LLM 서버</span><span>${stPill(st.llm.status)} ${esc(st.llm.url)}</span>
    <span class="k">NH 연동</span><span>${stPill(st.nh_readonly?.status || "NOT_CHECKED")} 읽기 전용 · 주문 ${pill("BLOCKED", "bad")}</span>
    <span class="k">프로토콜</span><span class="mono">${esc(st.protocol)} (사전등록 커밋 2d03a99, 수정 A1·A2)</span></div></div>`;
}

/* ------------------------------------------------------------------ 02 events */
async function pEvents(id) {
  setTitle("Event Explorer", "날짜별 미국 금융 헤드라인 · 공식 발표 · LLM 구조화 분석 · 근거와 상충 정보");
  const list = (await api("/events")).data;
  if (!list.length) { PAGE().innerHTML = empty("LLM 이벤트 레코드가 없습니다 (뉴스 표본 미처리)."); return; }
  const cur = id || list[list.length - 1].event_id;
  PAGE().innerHTML = `<div class="split"><div class="card"><h3>이벤트 레코드 <span class="small">${list.length}일</span></h3>
    <div class="toolbar"><select id="shk"><option value="">모든 충격</option>${["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"].map((s) => `<option>${s}</option>`).join("")}</select></div>
    <div id="evlist" class="scroll" style="max-height:calc(100vh - 220px)"></div></div><div class="card detail" id="evd"></div></div>`;
  const render = () => {
    const f = $("#shk").value;
    const rows = list.filter((r) => !f || r.shocks.some((s) => s.shock_type === f)).slice().reverse();
    $("#evlist").innerHTML = table(rows, [["kr_date", "KR 거래일"], ["primary_shock", "주 충격", (v) => stPill(v)],
      ["shocks", "충격", (v) => v.map((s) => `${esc(s.shock_type.slice(0, 5))}${s.direction === "UP" ? "↑" : s.direction === "DOWN" ? "↓" : "~"}`).join(" ")],
      ["official_event_ids", "공식", (v) => esc((v || []).map((x) => x.split(":")[0]).join(", "))], ["n_headlines", "헤드라인", fint, "num"]], { click: true });
    $("#evlist").querySelectorAll("tr.click").forEach((tr) => tr.onclick = () => { location.hash = "#/events/" + rows[tr.dataset.i].event_id; });
  };
  $("#shk").onchange = render; render();
  const e = (await api("/events/" + encodeURIComponent(cur))).data;
  const ev = Object.fromEntries((e.evidence || []).map((x) => [x.evidence_id, x]));
  const cite = (ids) => (ids || []).map((i) => `<span class="pill" title="${esc(ev[i]?.text || "존재하지 않는 근거")}">${esc(i)}</span>`).join(" ");
  const v = e.validation || {};
  $("#evd").innerHTML = `<h3>${esc(e.event_id)} ${stPill(e.analysis_status)}</h3>
    <div class="kv"><span class="k">KR 거래일</span><span class="mono">${esc(e.kr_date)} (정보 기준 08:30 KST)</span>
    <span class="k">공개 시각</span><span class="mono">${esc(e.available_at)}</span><span class="k">주 충격</span><span>${stPill(e.primary_shock)} · 위험심리 ${esc(e.risk_sentiment)} · 불확실성 ${esc(e.uncertainty)}</span>
    <span class="k">검증</span><span>근거 참조 ${fint(v.n_evidence_refs)} · 무효 ${fint(v.n_invalid_refs)} · 수치 근거 ${fint(v.n_numbers_grounded)}/${fint(v.n_numbers)}</span></div>
    <h3 style="margin-top:12px">충격 (가설)</h3>${table(e.shocks, [["shock_type", "유형"], ["direction", "방향"], ["intensity", "강도"], ["mechanism", "메커니즘"], ["evidence_ids", "근거", cite]])}
    <h3 style="margin-top:12px">관찰 사실</h3>${(e.observed_facts || []).map((f) => `<div class="ev-h">${esc(f.fact)} ${cite(f.evidence_ids)}</div>`).join("") || empty("없음")}
    <h3 style="margin-top:12px">상충 근거 · 대안 설명 · 무효화 조건</h3>
    ${(e.contradicting_evidence || []).map((c) => `<div class="ev-h">⚠ ${esc(c.note)} ${cite(c.evidence_ids)}</div>`).join("")}
    ${(e.alternative_explanations || []).map((c) => `<div class="ev-h">↔ ${esc(c)}</div>`).join("")}
    ${(e.invalidation_conditions || []).map((c) => `<div class="ev-h">✕ ${esc(c)}</div>`).join("")}
    <div class="note">결측: ${esc((e.missing_information || []).join(" · "))}</div>
    <h3 style="margin-top:12px">조건부 가설 · 그래프 후보</h3>${(e.conditional_hypotheses || []).map((c) => `<div class="ev-h">${esc(c)}</div>`).join("")}
    <div class="chips" style="margin:6px 0">${(e.affected_asset_candidates || []).map((c) => `<span class="chip on">${esc(ASSET_LABEL[c.asset])} ${esc(c.hypothesized_sign_for_up_shock)}</span>`).join("")}</div>
    <a href="#/graph/${esc(e.kr_date)}">→ 이 날짜의 Cross-Market Graph</a> · <a href="#/basket/${esc(e.kr_date)}">→ Basket</a>
    <h3 style="margin-top:12px">공식 발표</h3>${table(e.official_releases, [["event_type", "유형"], ["release_date", "발표일"], ["release_time_et", "ET"], ["change_vs_prev", "이전 대비", (v) => sgn(v)], ["unit", "단위"],
      ["source_url", "출처", (v) => v ? `<a href="${esc(v)}" target="_blank" rel="noopener">link</a>` : ""]], { emptyMsg: "이 날 매핑된 공식 발표 없음" })}
    <h3 style="margin-top:12px">근거 (헤드라인은 제목만 · 출판사 저작권)</h3>
    ${(e.evidence || []).map((x) => { const it = (e.news_items || []).find((n) => n.evidence_id === x.evidence_id);
      return `<div class="ev-h"><span class="id">${esc(x.evidence_id)}</span>${esc(x.text)} ${it ? `<a href="${esc(it.source_url)}" target="_blank" rel="noopener" class="small">${esc(it.source.replace(/https?:\/\/(www\.)?/, ""))}</a> <span class="faint small">×${it.n_frontpages}</span>` : ""}</div>`; }).join("")}
    <h3 style="margin-top:12px">국내 선물 결과 (장 마감 후 확인)</h3>${table(e.kr_outcomes_after_close, [["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["gap_ret", "gap bp (진입 전 반영)", (v) => sgn(v * 1e4, 1), "num"], ["oc_ret", "시가→종가 bp", (v) => sgn(v * 1e4, 1), "num"]])}`;
}

/* ------------------------------------------------------------------ 03 graph */
async function pGraph(date) {
  setTitle("Cross-Market Graph", "US Event → Mechanism → US Market Variable → Korean Futures · 점선=미검증 가설, 실선=데이터 추정");
  const o = await overview();
  const days = o.news_days || [];
  GSTATE.date = date || GSTATE.date || days[days.length - 1] || o.latest_date;
  PAGE().innerHTML = `<div class="card" id="gsum" style="margin-bottom:10px"></div>
  <div class="toolbar">
    <input type="date" id="gdate" value="${esc(GSTATE.date)}"> <button id="gprev">◀ 이전 뉴스일</button><button id="gnext">다음 뉴스일 ▶</button><button id="gplay">▶ Replay</button>
    <span class="seg">${[["all", "전체"], ["hyp", "가설"], ["obs", "관측 연관"], ["pred", "예측 검증"]].map(([k, l]) => `<button data-ev="${k}" class="${GSTATE.edgeView === k ? "on" : ""}">${l}</button>`).join("")}</span>
    <button id="gfit">Fit</button><button id="greset">Reset</button></div>
  <div class="toolbar"><span class="small muted">충격</span><span class="chips" id="fshock">${["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"].map((s) => `<span class="chip ${GSTATE.shocks.has(s) ? "on" : ""}" data-s="${s}">${s}</span>`).join("")}</span>
    <span class="small muted">상품군</span><span class="chips" id="ffam">${["EQUITY_INDEX", "RATES", "FX"].map((s) => `<span class="chip ${GSTATE.fam.has(s) ? "on" : ""}" data-f="${s}">${s}</span>`).join("")}</span>
    <span class="legend"><span><i style="background:${LAYER_COLOR[1]}"></i>US 이벤트</span><span><i style="background:${LAYER_COLOR[2]}"></i>메커니즘</span><span><i style="background:${LAYER_COLOR[3]}"></i>US 시장변수</span>
    <span><i style="background:${FAMILY_COLOR.EQUITY_INDEX}"></i>지수</span><span><i style="background:${FAMILY_COLOR.RATES}"></i>금리</span><span><i style="background:${FAMILY_COLOR.FX}"></i>통화</span>
    <span><i style="background:#4fbf8b"></i>상승 가설</span><span><i style="background:#e5697b"></i>하락 가설</span><span><i style="background:#8b96a8"></i>불확실/관망</span></span></div>
  <div class="gwrap"><div id="cy"></div><div class="card detail" id="gdetail"></div></div>
  <div class="card" style="margin-top:12px" id="gbasket"></div>`;
  const go = (d) => { location.hash = "#/graph/" + d; };
  const idx = days.indexOf(GSTATE.date);
  $("#gdate").onchange = (e) => go(e.target.value);
  $("#gprev").onclick = () => { const p = days.filter((d) => d < GSTATE.date); if (p.length) go(p[p.length - 1]); };
  $("#gnext").onclick = () => { const n = days.find((d) => d > GSTATE.date); if (n) go(n); };
  $("#gplay").onclick = () => { let i = Math.max(0, idx); const t = setInterval(() => { if (!location.hash.startsWith("#/graph") || i >= days.length - 1) { clearInterval(t); return; } i++; go(days[i]); }, 2500); };
  document.querySelectorAll("[data-ev]").forEach((b) => b.onclick = () => { GSTATE.edgeView = b.dataset.ev; route(); });
  document.querySelectorAll("#fshock .chip").forEach((c) => c.onclick = () => { GSTATE.shocks.has(c.dataset.s) ? GSTATE.shocks.delete(c.dataset.s) : GSTATE.shocks.add(c.dataset.s); route(); });
  document.querySelectorAll("#ffam .chip").forEach((c) => c.onclick = () => { GSTATE.fam.has(c.dataset.f) ? GSTATE.fam.delete(c.dataset.f) : GSTATE.fam.add(c.dataset.f); route(); });
  let g;
  try { g = (await api("/graph?date=" + GSTATE.date)).data; } catch (e) { $("#gsum").innerHTML = empty(`${GSTATE.date}: ${e.message}`); return; }
  const day = g.day || {};
  const act = day.active_shocks || [];
  $("#gsum").innerHTML = `<h3>${esc(GSTATE.date)} 오늘의 이벤트 ${day.event_id ? `<a href="#/events/${esc(day.event_id)}">${esc(day.event_id)}</a>` : pill("LLM 레코드 없음 (공식 캘린더만)", "warn")}</h3>
    <div class="chips">${act.map((s) => `<span class="chip on">${esc(s.shock_type)} ${s.direction === "UP" ? "↑" : s.direction === "DOWN" ? "↓" : esc(s.direction)} ${esc(s.intensity || "")}</span>`).join("") || '<span class="muted small">활성 충격 없음 → 모든 상품 관망 후보</span>'}
    ${(day.official || []).map((x) => `<span class="chip">${esc(x.event_type)} ${x.change_vs_prev != null ? "Δ" + fmt(x.change_vs_prev) : ""}</span>`).join("")}</div>`;
  // ---- build elements
  const famOf = Object.fromEntries(g.nodes.filter((n) => n.layer === 4).map((n) => [n.id, n.family]));
  const shockNode = { EV_INFLATION: "INFLATION", EV_GROWTH: "GROWTH", EV_MONETARY: "MONETARY_POLICY", EV_OTHER: "OTHER" };
  const visibleNode = (n) => (n.layer !== 1 || GSTATE.shocks.has(shockNode[n.id])) && (n.layer !== 4 || GSTATE.fam.has(n.family));
  const byLayer = { 1: [], 2: [], 3: [], 4: [] }; g.nodes.forEach((n) => byLayer[n.layer].push(n));
  const W = 1100, H = 560, els = [];
  Object.entries(byLayer).forEach(([L, ns]) => ns.forEach((n, i) => {
    const color = n.layer === 4 ? FAMILY_COLOR[n.family] : LAYER_COLOR[n.layer];
    let lab = n.label; if (n.value !== undefined && n.value !== null) lab += `\n${n.value > 0 ? "+" : ""}${fmt(n.value, n.unit === "bp" ? 0 : 2)}${n.unit}`;
    if (n.layer === 4 && n.gap_bp_priced_before_entry !== undefined) lab += `\ngap ${fmt(n.gap_bp_priced_before_entry, 0)}bp`;
    els.push({ group: "nodes", data: { id: n.id, label: lab, color, raw: n, active: n.active_today ? 1 : 0 },
      position: { x: (Number(L) - 1) * (W / 3), y: (i + 0.5) * (H / ns.length) }, classes: (visibleNode(n) ? "" : "hidden") + (n.active_today ? " act" : "") });
  }));
  const keep = (e) => {
    if (GSTATE.edgeView === "hyp") return e.relation_type === "ECONOMIC_HYPOTHESIS";
    if (GSTATE.edgeView === "obs") return e.relation_type === "OBSERVED_ASSOCIATION";
    if (GSTATE.edgeView === "pred") return /PREDICTIVE/.test(e.relation_type);
    return e.relation_type !== "PREDICTIVE_TEST_FAILED" && !(e.relation_type === "ECONOMIC_HYPOTHESIS" && famOf[e.target_node]);
  };
  const stdc = (e) => e.standardized_coefficient != null ? e.standardized_coefficient : null;
  const maxCoef = Math.max(0.05, ...g.edges.filter((e) => stdc(e) != null).map((e) => Math.abs(stdc(e))));
  g.edges.filter(keep).forEach((e) => {
    const dir = e.hypothesized_direction;
    const est = e.estimated_coefficient;
    const sig = e.validation_status === "OBSERVED_SIGNIFICANT" || e.validation_status === "VALIDATED";
    const color = est != null ? (est > 0 ? DIR_COLOR["+"] : DIR_COLOR["-"]) : (DIR_COLOR[dir] || "#8b96a8");
    const w = stdc(e) != null ? 1 + 7 * Math.abs(stdc(e)) / maxCoef : 1.4;   // width only from estimated standardized coefficients
    els.push({ group: "edges", data: { id: "e:" + e.edge_id, source: e.source_node, target: e.target_node, color: sig ? color : (est != null ? "#8b96a8" : color), w, raw: e },
      classes: (sig ? "solid" : "dashed") + (e.active_today ? " act" : "") });
  });
  cy = cytoscape({ container: $("#cy"), elements: els, layout: { name: "preset", padding: 40 }, wheelSensitivity: 0.25, minZoom: 0.3, maxZoom: 3,
    style: [
      { selector: "node", style: { "background-color": "data(color)", label: "data(label)", color: "#d8dee9", "font-size": 10, "text-wrap": "wrap", "text-max-width": 150,
          "text-valign": "bottom", "text-margin-y": 5, width: 16, height: 16, "border-width": 0 } },
      { selector: "node.act", style: { "border-width": 3, "border-color": "#fff", width: 22, height: 22 } },
      { selector: "edge", style: { width: "data(w)", "line-color": "data(color)", "target-arrow-color": "data(color)", "target-arrow-shape": "triangle", "curve-style": "bezier", opacity: 0.55, "arrow-scale": 0.8 } },
      { selector: "edge.dashed", style: { "line-style": "dashed", "line-dash-pattern": [5, 4] } },
      { selector: "edge.act", style: { opacity: 0.95 } },
      { selector: ".hidden", style: { display: "none" } },
      { selector: ".dim", style: { opacity: 0.08 } }, { selector: "edge.hl", style: { opacity: 1, width: "mapData(w, 0, 8, 3, 9)" } } ] });
  cy.fit(cy.elements(":visible"), 30);
  $("#gfit").onclick = () => cy.fit(cy.elements(":visible"), 30);
  $("#greset").onclick = () => { cy.elements().removeClass("dim hl"); summary(); };
  const summary = () => { $("#gdetail").innerHTML = `<h3>근거 패널</h3><div class="small muted">노드나 연결선을 클릭하면 근거·통계·선행연구가 표시됩니다.</div>
    <div class="note">실선: 데이터에서 추정되어 유의한 관계(학습 구간 HAC 95% CI). 점선: 경제적 가설 또는 비유의 관계. 선 두께는 추정 계수에서만 계산하며, 추정값이 없는 가설 선은 동일 두께입니다.</div>
    <div class="kv"><span class="k">활성 경로</span><span>${cy.edges(".act").length}개</span><span class="k">후보 상품</span><span>${(day.candidates || []).map((c) => esc(ASSET_LABEL[c.asset])).join(", ") || "없음"}</span></div>`; };
  summary();
  cy.on("tap", "node", async (ev) => {
    const n = ev.target.data("raw"); const hood = ev.target.closedNeighborhood();
    cy.elements().addClass("dim").removeClass("hl"); hood.removeClass("dim"); hood.edges().addClass("hl");
    const ins = g.edges.filter((e) => e.target_node === n.id), outs = g.edges.filter((e) => e.source_node === n.id);
    let extra = "";
    if (n.layer === 1 && day.event_id) { const e = (await api("/events/" + day.event_id)).data; const sh = (e.shocks || []).filter((s) => shockNode[n.id] === s.shock_type);
      const evm = Object.fromEntries(e.evidence.map((x) => [x.evidence_id, x]));
      extra = sh.map((s) => `<div class="ev-h">${esc(s.shock_type)} ${esc(s.direction)} (${esc(s.intensity)}) · ${esc(s.mechanism)}</div>` + s.evidence_ids.map((i) => {
        const it = (e.news_items || []).find((x) => x.evidence_id === i); return `<div class="ev-h small"><span class="id">${esc(i)}</span>${esc(evm[i]?.text)} ${it ? `<a target="_blank" rel="noopener" href="${esc(it.source_url)}">원문</a>` : ""}</div>`; }).join("")).join("") || empty("이 날 이 유형의 충격 없음"); }
    $("#gdetail").innerHTML = `<h3>${esc(n.label)} ${pill("Layer " + n.layer)}</h3>
      ${n.value != null ? `<div class="kv"><span class="k">당일 값</span><span>${sgn(n.value, 2, n.unit)}</span></div>` : ""}
      ${n.gap_bp_priced_before_entry != null ? `<div class="kv"><span class="k">gap (진입 전 반영)</span><span>${sgn(n.gap_bp_priced_before_entry, 1, "bp")}</span><span class="k">시가→종가 (장후)</span><span>${sgn(n.oc_bp_realised_after_close, 1, "bp")}</span></div>` : ""}
      ${extra}<h3 style="margin-top:10px">연결 (${ins.length} in / ${outs.length} out)</h3>
      ${table(ins.concat(outs), [["edge_id", "edge", (v) => `<a data-e="${esc(v)}">${esc(v)}</a>`], ["relation_type", "유형"], ["validation_status", "상태", (v) => stPill(v)]])}`;
    $("#gdetail").querySelectorAll("a[data-e]").forEach((a) => a.onclick = () => showEdge(a.dataset.e));
  });
  cy.on("tap", "edge", (ev) => { cy.elements().addClass("dim").removeClass("hl"); ev.target.removeClass("dim").addClass("hl"); ev.target.connectedNodes().removeClass("dim"); showEdge(ev.target.data("raw").edge_id); });
  cy.on("tap", (ev) => { if (ev.target === cy) { cy.elements().removeClass("dim hl"); summary(); } });
  async function showEdge(id) {
    const r = (await api("/graph/edges/" + encodeURIComponent(id))).data; const e = r.edge;
    $("#gdetail").innerHTML = `<h3>${esc(e.edge_id)} ${stPill(e.validation_status)}</h3><div class="kv">
      <span class="k">유형</span><span>${esc(e.relation_type)}</span><span class="k">메커니즘</span><span>${esc(e.economic_mechanism)}</span>
      <span class="k">가설 방향</span><span>${esc(e.hypothesized_direction)}</span>
      <span class="k">추정 계수</span><span>${e.estimated_coefficient != null ? fmt(e.estimated_coefficient, 3) + " " + esc(e.coefficient_unit || "") : "없음 (가설)"}</span>
      <span class="k">표준화 계수</span><span>${e.standardized_coefficient != null ? fmt(e.standardized_coefficient, 3) : "—"}</span><span class="k">95% CI</span><span>${e.confidence_interval ? "[" + e.confidence_interval.map((x) => fmt(x, 3)).join(", ") + "]" : "—"}</span>
      ${e.oos_r2 !== undefined ? `<span class="k">OOS R²</span><span>${fmt(e.oos_r2, 5)} · CW t ${fmt(e.clark_west_t)} · p(Holm) ${fmt(e.p_holm, 3)}</span>` : ""}
      <span class="k">보유 구간</span><span>${esc(e.holding_horizon || "—")}</span><span class="k">추정 시점</span><span>${esc(e.available_at)}</span>
      ${e.train_window ? `<span class="k">학습 구간</span><span class="mono">${esc(e.train_window.join(" ~ "))} (n=${fint(e.n_obs)})</span>` : ""}</div>
      ${e.note ? `<div class="note">${esc(e.note)}</div>` : ""}
      <h3 style="margin-top:10px">선행연구</h3>${(r.papers || []).map((p) => `<div class="ev-h"><b>${esc(p.ref_id)}</b> ${esc(p.authors || "")} — ${esc(p.title || "")} <span class="faint">${esc(p.venue || "")}</span> ${p.doi_or_url ? `<a target="_blank" rel="noopener" href="${esc(p.doi_or_url)}">link</a>` : ""}<div class="small muted">${esc(p.evidence_type || "")} · ${esc(p.key_finding || "")}</div></div>`).join("") || empty("없음")}
      <h3 style="margin-top:10px">같은 노드 쌍의 다른 관계</h3>${table(r.related_edges, [["edge_id", "edge"], ["relation_type", "유형"], ["validation_status", "상태", (v) => stPill(v)]])}`;
  }
  // bottom: basket candidates
  const b = (await api("/baskets?date=" + GSTATE.date)).data;
  const tr = (await api("/api/ui/event-trades?date=" + GSTATE.date)).data;
  $("#gbasket").innerHTML = `<h3>투자 후보 (${esc(b.model)}) ${stPill(b.validation)} <a href="#/basket/${esc(GSTATE.date)}">Basket Lab →</a></h3>` + basketTable(b)
    + `<h3 style="margin-top:12px">이 이벤트로 발생한 가상 거래·손익 (백테스트)</h3>` + table(tr, [["model", "모델"], ["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["side", "방향"],
      ["contracts", "계약", fint, "num"], ["gross_pnl", "총손익", krw, "num"], ["cost", "비용", krw, "num"], ["net_pnl", "순손익", krw, "num"]], { emptyMsg: "이 날 거래 없음 (관망)" });
}
function basketTable(b) {
  return table(b.assets, [["label", "상품"], ["graph_candidate", "그래프 후보", (v) => v === null ? "—" : v ? pill("YES", "ok") : pill("NO", "")],
    ["graph_sign_for_up_shock", "그래프 부호", (v) => esc(v || "—")], ["graph_paths", "경로", (v) => v && v.length ? `<span title="${esc(v.join(" | "))}">${v.length}개 경로</span>` : "—"], ["forecast_bp", "예상 bp", (v) => sgn(v, 2), "num"], ["roundtrip_cost_bp", "왕복비용 bp", (v) => fmt(v), "num"],
    ["decision", "판단", (v) => stPill(v)], ["contracts", "계약", fint, "num"], ["margin_per_contract", "증거금/계약", (v) => krw(v), "num"], ["reason", "사유"],
    ["realised_oc_bp_after_close", "실현 bp(장후)", (v) => sgn(v, 1), "num"]]);
}

/* ------------------------------------------------------------------ 04 query */
async function pQuery() {
  setTitle("Query Lab", "자연어 가설 → 제한된 Query Spec → 고정 코드 실행 (LLM 생성 코드 실행 없음)");
  const ex = ["미국 고용시장 둔화 이벤트 이후 국내 국채선물의 수익률을 분석해 줘.", "미국 인플레이션 충격 이후 달러선물과 국채선물로 바스켓을 구성해 줘.",
    "미국 기술주 하락이 국내 지수선물에 미치는 영향을 거래비용까지 포함해 검증해 줘."];
  PAGE().innerHTML = `<div class="card"><h3>질의</h3><textarea id="q">${esc(ex[0])}</textarea>
    <div class="toolbar" style="margin-top:8px"><button id="run" class="on">실행</button>${ex.map((e, i) => `<button data-x="${i}">예시 ${i + 1}</button>`).join("")}
    <label class="small"><input type="checkbox" id="usellm" checked> LLM 파서 사용 (실패 시 규칙 파서)</label></div></div>
    <div class="grid g2" style="margin-top:12px"><div class="card"><h3>Query Spec</h3><div id="spec">${empty("실행 전")}</div></div><div class="card"><h3>결과</h3><div id="res"></div></div></div>
    <div class="card" style="margin-top:12px"><h3>전략 누적 (이벤트일, net bp)</h3><div id="qc" class="chart"></div></div>`;
  document.querySelectorAll("[data-x]").forEach((b) => b.onclick = () => { $("#q").value = ex[b.dataset.x]; });
  $("#run").onclick = async () => {
    $("#res").innerHTML = empty("실행 중…");
    const r = (await post("/research/query", { question: $("#q").value, use_llm: $("#usellm").checked }));
    const d = r.data, res = d.result;
    $("#spec").innerHTML = `<div class="small muted">파서: ${esc(d.parser)}</div><pre class="code">${esc(JSON.stringify(d.spec, null, 2))}</pre>`;
    if (res.status !== "OK") { $("#res").innerHTML = `${stPill(res.status)} <div class="note">${esc(res.reason || (res.errors || []).join(", "))}</div>`; return; }
    $("#res").innerHTML = `${stPill(r.meta.validation_status)} <div class="note">${esc(res.label)} · 이벤트 출처: ${esc(res.event_source)} · 이벤트일 ${fint(res.n_event_days)} · 목표 ${esc(res.target)}</div>
      ${table(res.by_asset, [["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["event_days", "N", fint, "num"], ["mean_bp_event", "이벤트일 평균bp", (v) => sgn(v), "num"],
        ["mean_bp_other", "기타일 bp", (v) => sgn(v), "num"], ["diff_bp", "차이", (v) => sgn(v), "num"], ["t_hac", "t(HAC)", (v) => fmt(v), "num"], ["mean_gap_bp_event", "gap bp(진입 전)", (v) => sgn(v), "num"], ["status", ""]])}
      ${res.strategy ? (res.strategy.status ? `<div class="note">${stPill(res.strategy.status)} ${esc(res.strategy.reason)}</div>` : `<div class="kv" style="margin-top:8px"><span class="k">방향 규칙</span><span>${esc(res.strategy.direction_rule)}</span>
        <span class="k">거래</span><span>${fint(res.strategy.trades)} (${fint(res.strategy.days)}일)</span><span class="k">평균 net/gross bp</span><span>${sgn(res.strategy.mean_net_bp_per_trade)} / ${sgn(res.strategy.mean_gross_bp_per_trade)}</span>
        <span class="k">적중률</span><span>${fmt(res.strategy.hit_rate, 3)}</span></div>${res.strategy.warning ? `<div class="note">${esc(res.strategy.warning)}</div>` : ""}`) : ""}`;
    clearAll(); if (res.strategy && res.strategy.cumulative) { const c = mkChart($("#qc")); c.addLineSeries({ color: "#6ea8fe", lineWidth: 2 }).setData(res.strategy.cumulative.map((x) => ({ time: x.date, value: x.cum_net_bp }))); c.timeScale().fitContent(); }
  };
}

/* ------------------------------------------------------------------ 05 basket */
async function pBasket(date) {
  setTitle("Basket Lab", "고정 Universe 4종 · 이벤트 기반 후보 · 제외 사유 · 정수 계약 · 증거금");
  const o = await overview(); const days = o.news_days || [];
  date = date || days[days.length - 1] || o.latest_date;
  PAGE().innerHTML = `<div class="toolbar"><input type="date" id="bd" value="${esc(date)}"><select id="cap">${[1e8, 1e9, 1e10].map((c) => `<option value="${c}" ${c === 1e9 ? "selected" : ""}>자본 ${fint(c / 1e8)}억</option>`).join("")}</select>
    <select id="nd"><option value="">뉴스 표본일 선택</option>${days.slice().reverse().map((d) => `<option>${d}</option>`).join("")}</select></div><div id="bb"></div>`;
  const load = async () => {
    const d = $("#bd").value, cap = $("#cap").value;
    try {
      const b = (await api(`/baskets?date=${d}&capital=${cap}`)).data;
      const tr = (await api("/api/ui/event-trades?date=" + d)).data;
      $("#bb").innerHTML = `<div class="card"><h3>${esc(d)} · ${esc(b.model)} ${stPill(b.validation)} ${b.event_id ? `<a href="#/events/${esc(b.event_id)}">${esc(b.event_id)}</a>` : ""}</h3>${basketTable(b)}
        <div class="note">비중·수량은 Python이 결정: 목표 1일 1σ 손익 = 자본의 0.25%, 총 레버리지 ≤3배, 증거금 ≤50%. 증거금률은 KRX 2026-05 공시 스냅샷(NH 계좌 미검증). 예측값이 왕복비용 이하이면 관망하며 음수 예측이라는 이유로 매도하지 않는다.</div></div>
        <div class="card" style="margin-top:12px"><h3>이 날 백테스트 체결 (가상)</h3>${table(tr, [["model", "모델"], ["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["side", "방향"], ["contracts", "계약", fint, "num"], ["gross_pnl", "총손익", krw, "num"], ["cost", "비용", krw, "num"], ["net_pnl", "순손익", krw, "num"]], { emptyMsg: "거래 없음 (관망)" })}</div>`;
    } catch (e) { $("#bb").innerHTML = empty(e.message); }
  };
  $("#bd").onchange = load; $("#cap").onchange = load; $("#nd").onchange = (e) => { if (e.target.value) { $("#bd").value = e.target.value; load(); } };
  load();
}

/* ------------------------------------------------------------------ 06 backtest */
async function pBacktest() {
  setTitle("Backtest", "B0–B4 · Gross/Net · 비용 민감도 · Walk-forward · 통계 검증 (시가 경매 진입→종가 청산, 거래소 시가·종가 기반 진단)");
  const [base, cost, cmp, wf, cap, reg] = await Promise.all(["BASELINE_COMPARISON", "TRANSACTION_COST_SENSITIVITY", "NESTED_COMPARISONS", "WALK_FORWARD_RESULTS", "CAPITAL_FEASIBILITY", "NIGHT_MARKET_REGIME_RESULTS"].map((n) => api("/api/ui/tables/" + n).then((r) => r.data)));
  PAGE().innerHTML = `<div class="toolbar"><select id="bs"><option>NEWS_COMMON</option><option>FULL_QUANT</option></select><span class="seg" id="arms">${["B0", "B1", "B2", "B3", "B4"].map((a) => `<button data-a="${a}">${a}</button>`).join("")}</span></div>
    <div class="card"><h3>누적 수익률 % of capital (net 실선, gross 점선)</h3><div id="eq" class="chart tall"></div></div>
    <div class="grid g2" style="margin-top:12px"><div class="card"><h3>실험군 비교 (C3)</h3>${table(base, [["sample", "Sample"], ["arm", "Arm"], ["days", "Days", fint, "num"], ["trades", "Trades", fint, "num"], ["no_trade_ratio", "관망비율", (v) => fmt(v, 2), "num"],
      ["net_return", "Net ret", (v) => sgn(v * 100, 2, "%"), "num"], ["gross_return", "Gross", (v) => sgn(v * 100, 2, "%"), "num"], ["net_sharpe", "Sharpe", (v) => sgn(v), "num"],
      ["max_drawdown", "MDD", (v) => fmt(v * 100, 2) + "%", "num"], ["break_even_bp_per_side", "BE bp/side", (v) => fmt(v), "num"], ["gate", "Gate", (v) => stPill(v)]])}</div>
    <div class="card"><h3>중첩 비교 (Clark-West · Sharpe 차 블록 부트스트랩 90%)</h3>${table(cmp, [["sample", "Sample"], ["base", "기준"], ["candidate", "후보"], ["question", "질문"], ["clark_west_p", "CW p", (v) => fmt(v, 3), "num"],
      ["sharpe_diff_c3", "ΔSharpe", (v) => sgn(v), "num"], ["sharpe_diff_ci90_lo", "lo", (v) => fmt(v), "num"], ["sharpe_diff_ci90_hi", "hi", (v) => fmt(v), "num"]])}</div></div>
    <div class="grid g2" style="margin-top:12px"><div class="card"><h3>비용 민감도 (Net Sharpe)</h3><div id="costt"></div></div>
    <div class="card"><h3>야간시장(2025-06-09) 전후</h3>${table(reg, [["sample", "Sample"], ["arm", "Arm"], ["period", "구간"], ["days", "Days", fint, "num"], ["trades", "Trades", fint, "num"], ["net_sharpe", "Sharpe", (v) => sgn(v), "num"], ["net_return", "Net", (v) => sgn(v * 100, 2, "%"), "num"]])}</div></div>
    <div class="grid g2" style="margin-top:12px"><div class="card"><h3>Walk-forward (자산 × 전체)</h3>${table(wf.filter((r) => r.year === "ALL"), [["sample", "Sample"], ["arm", "Arm"], ["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["n", "N", fint, "num"], ["oos_r2_vs_zero", "OOS R²", (v) => fmt(v, 4), "num"], ["hit_rate", "Hit", (v) => fmt(v, 3), "num"], ["corr", "Corr", (v) => fmt(v, 3), "num"]], { scroll: true })}</div>
    <div class="card"><h3>자본 규모별 실행 가능성</h3>${table(cap, [["sample", "Sample"], ["arm", "Arm"], ["capital_krw", "자본", (v) => fint(v / 1e8) + "억", "num"], ["trades", "체결", fint, "num"], ["zero_contract_signals", "0계약 신호", fint, "num"], ["net_sharpe", "Sharpe", (v) => sgn(v), "num"]], { scroll: true })}</div></div>`;
  const pivot = {}; cost.forEach((r) => { const k = r.sample + "/" + r.arm; (pivot[k] = pivot[k] || { k })[r.cost] = r.net_sharpe; });
  $("#costt").innerHTML = table(Object.values(pivot), [["k", "Arm"], ...["C0", "C1", "C2", "C3", "C4"].map((c) => [c, c, (v) => sgn(v), "num"])]);
  let arm = "B3";
  const draw = async () => {
    document.querySelectorAll("#arms button").forEach((b) => b.classList.toggle("on", b.dataset.a === arm));
    charts.forEach((c) => c.remove()); charts = [];
    const s = (await api(`/api/ui/series?sample=${$("#bs").value}&arm=${arm}`)).data;
    const c = mkChart($("#eq"));
    if (!s.net) { $("#eq").innerHTML = empty("이 표본에서 계산되지 않음"); return; }
    c.addLineSeries({ color: "#6ea8fe", lineWidth: 2, title: "net" }).setData(s.net);
    c.addLineSeries({ color: "#8b96a8", lineWidth: 1, lineStyle: 2, title: "gross" }).setData(s.gross);
    c.timeScale().fitContent();
  };
  $("#bs").onchange = () => { if ($("#bs").value === "FULL_QUANT" && !["B0", "B1"].includes(arm)) arm = "B1"; draw(); };
  document.querySelectorAll("#arms button").forEach((b) => b.onclick = () => { arm = b.dataset.a; draw(); });
  draw();
}

/* ------------------------------------------------------------------ 07 attribution */
async function pAttribution() {
  setTitle("Attribution", "상품별·충격별·방향별 손익 · 거래비용 · 위험 기여도 (합계 = 포트폴리오 손익 검증)");
  const opts = ["NEWS_COMMON/B3", "NEWS_COMMON/B4", "FULL_QUANT/B1"];
  PAGE().innerHTML = `<div class="toolbar"><select id="am">${opts.map((o) => `<option>${o}</option>`).join("")}</select></div><div id="ab"></div>`;
  const load = async () => {
    const r = await api("/attribution?arm=" + encodeURIComponent($("#am").value));
    const a = r.data;
    if (!a.pnl) { $("#ab").innerHTML = empty("거래 없음 또는 미실행: " + JSON.stringify(a)); return; }
    const p = a.pnl, k = a.risk;
    $("#ab").innerHTML = `<div class="grid g4">${kpi("Net P&L", krw(p.total_net_pnl), "가상 · 자본 10억")}${kpi("Gross P&L", krw(p.total_gross_pnl), "")}${kpi("거래비용", krw(p.total_cost), "C3")}${kpi("합계 검증", p.check_asset_sums_to_total && p.check_primary_shock_sums_to_total ? "PASS" : "FAIL", "상품·충격·방향 합 = 총손익")}</div>
      <div class="grid g3" style="margin-top:12px"><div class="card"><h3>상품별</h3>${table(p.by_asset, [["asset", "자산", (v) => esc(ASSET_LABEL[v])], ["trades", "N", fint, "num"], ["gross_pnl", "Gross", krw, "num"], ["cost", "Cost", krw, "num"], ["net_pnl", "Net", krw, "num"]])}</div>
      <div class="card"><h3>충격 유형별</h3>${table(p.by_primary_shock, [["primary_shock", "충격"], ["trades", "N", fint, "num"], ["net_pnl", "Net", krw, "num"]])}</div>
      <div class="card"><h3>매수·매도별</h3>${table(p.by_side, [["side", "방향"], ["trades", "N", fint, "num"], ["net_pnl", "Net", krw, "num"]])}</div></div>
      <div class="grid g2" style="margin-top:12px"><div class="card"><h3>위험 기여도 (Euler, 일별 손익 공분산)</h3>${table(Object.entries(k.vol_contribution_share || {}).map(([a, v]) => ({ a, v })), [["a", "자산", (v) => esc(ASSET_LABEL[v])], ["v", "변동성 기여 비중", (v) => fmt(v * 100, 1) + "%", "num"]])}
        <div class="kv"><span class="k">금리위험 DV01</span><span>평균 ${krw(k.rate_risk_dv01_krw_per_bp?.mean_abs)} / 최대 ${krw(k.rate_risk_dv01_krw_per_bp?.max_abs)} per bp</span>
        <span class="k">달러 노출</span><span>평균 ${krw(k.fx_delta_krw?.mean_abs)}</span><span class="k">주가지수 노출</span><span>평균 ${krw(k.equity_delta_krw?.mean_abs)}</span>
        <span class="k">총명목/자본</span><span>평균 ${fmt(k.gross_notional_over_capital?.mean)} · 최대 ${fmt(k.gross_notional_over_capital?.max)}</span>
        <span class="k">증거금 사용률</span><span>거래일 평균 ${fmt((k.margin_util?.mean_active_days || 0) * 100, 1)}% · 최대 ${fmt((k.margin_util?.max || 0) * 100, 1)}%</span><span class="k">집중도 HHI</span><span>${fmt(k.concentration_hhi_mean, 3)}</span></div></div>
      <div class="card"><h3>이벤트별 손익 (클릭 → 그래프)</h3><div id="evp"></div></div></div>`;
    const rows = (p.by_event_id || []).slice().sort((x, y) => Math.abs(y.net_pnl) - Math.abs(x.net_pnl));
    $("#evp").innerHTML = table(rows, [["event_id", "이벤트"], ["trades", "N", fint, "num"], ["net_pnl", "Net", krw, "num"]], { click: true, scroll: true });
    $("#evp").querySelectorAll("tr.click").forEach((tr) => tr.onclick = () => { const id = rows[tr.dataset.i].event_id; if (id.startsWith("E2A-")) location.hash = `#/graph/${id.slice(4, 8)}-${id.slice(8, 10)}-${id.slice(10, 12)}`; });
  };
  $("#am").onchange = load; load();
}

/* ------------------------------------------------------------------ 08 api */
async function pApi() {
  setTitle("Data API", "고객용 Quant Data API · OpenAPI /docs · 모든 응답에 메타데이터 포함");
  const dq = (await api("/data-quality")).data; const oa = await api("/openapi.json");
  const paths = Object.entries(oa.paths).flatMap(([p, m]) => Object.entries(m).map(([k, v]) => ({ method: k.toUpperCase(), path: p, summary: v.summary })));
  const cov = dq.news_coverage || [];
  const ok = cov.filter((r) => r.status === "OK" || r.status === "CACHED").length;
  PAGE().innerHTML = `<div class="grid g2"><div class="card"><h3>엔드포인트 <a href="/docs" target="_blank">Swagger /docs</a></h3>${table(paths, [["method", "Method"], ["path", "Path", (v) => `<span class="mono">${esc(v)}</span>`], ["summary", "설명"]])}
    <h3 style="margin-top:12px">요청 예제</h3><pre class="code">curl "http://127.0.0.1:8797/signals?date=2026-11-26"
curl "http://127.0.0.1:8797/graph?date=2024-08-05"
curl -X POST http://127.0.0.1:8797/research/query -H "Content-Type: application/json" \\
  -d '{"question":"미국 인플레이션 충격 이후 달러선물과 국채선물로 바스켓을 구성해 줘."}'</pre>
    <h3>응답 메타데이터</h3><pre class="code">{"meta": {"data_sources": [...], "analysis_cutoff": "08:30 KST", "model_version": "ridge-wf-1.0",
 "protocol_version": "e2a-protocol-1.0", "validation_status": "RESEARCH_ONLY", "missing": [...], "generated_at": "..."},
 "data": ...}</pre></div>
    <div class="card"><h3>데이터 커버리지 · 품질</h3><div class="kv"><span class="k">뉴스 표본</span><span>${fint(ok)} / ${fint(cov.length)} 거래일 수집 (GDELT GFG 22:00 UTC 스냅샷)</span></div>
    ${table(dq.point_in_time_audit, [["check", "점검"], ["variable", "변수"], ["violations", "위반", fint, "num"], ["status", "상태", (v) => stPill(v)]])}
    <h3 style="margin-top:12px">이용 제한 · 라이선스</h3>${table(Object.entries(dq.licences).map(([k, v]) => ({ k, v })), [["k", "출처"], ["v", "조건"]])}
    <div class="note">KRX 원시 데이터(공공누리 4유형), 헤드라인 원문, S&P/NASDAQ 지수값은 재배포하지 않는다. API는 연구용 로컬 서비스이며 상업적 재배포 권한은 확보되지 않았다.</div></div></div>`;
}

/* ------------------------------------------------------------------ 09 live */
async function pLive() {
  setTitle("Live Signal", "최신 시장 데이터 · 현재 이벤트 · 그래프 후보 · 거래 가능 상태 · 주문 승인 상태");
  const st = (await api("/system/status")).data; const sig = await api("/signals");
  const nh = st.nh_readonly || {};
  PAGE().innerHTML = `<div class="grid g4">${kpi("최신 KRX 일자", esc(st.krx_last_date), "data.go.kr (D+1 13:00)")}${kpi("NH 읽기 전용", nh.status || "NOT_CHECKED", esc(nh.checked_at || ""))}${kpi("거래 가능", sig.data.tradeable ? "YES" : "NO", esc(sig.meta.validation_status))}${kpi("주문", "BLOCKED", "DEMO는 별도 사용자 승인 필요")}</div>
    <div class="card" style="margin-top:12px"><h3>최신 신호 (${esc(sig.data.date)} · ${esc(sig.data.model)})</h3>${Array.isArray(sig.data.signals) ? table(sig.data.signals, [["label", "상품"], ["decision", "판단", (v) => stPill(v)], ["forecast_bp", "예상bp", (v) => sgn(v), "num"], ["contracts", "계약", fint, "num"]]) : `<div class="kpi"><div class="v">NO_SIGNAL</div></div>`}<div class="note">${esc(sig.data.note)}</div></div>
    <div class="card" style="margin-top:12px"><h3>NH 실행 준비 점검</h3>${nh.checks ? table(nh.checks, [["item", "항목"], ["status", "상태", (v) => stPill(v)], ["detail", "내용"]]) : empty("NH 점검 결과 없음")}</div>`;
}

/* ------------------------------------------------------------------ 10 library */
async function pLibrary(doc) {
  setTitle("Research Library", "선행연구 · 프로토콜 · Track 1 실패 원인 · 결과 · Whitepaper · PRD");
  const docs = ["FINAL_REPORT", "WHITEPAPER", "PRD", "PRODUCT_STRATEGY", "LITERATURE_REVIEW", "ECONOMIC_HYPOTHESES", "TRACK1_FAILURE_ANALYSIS", "DATA_SOURCE_AUDIT", "STATISTICAL_VALIDATION",
    "NH_EXECUTION_READINESS", "DEMO_RUNBOOK", "FORWARD_TEST_PROTOCOL", "REPRODUCTION_COMMANDS"];
  doc = doc || "FINAL_REPORT";
  const papers = (await api("/api/ui/tables/PAPER_EVIDENCE")).data;
  PAGE().innerHTML = `<div class="split"><div class="card md" id="md"></div><div class="detail"><div class="card"><h3>문서</h3>${docs.map((d) => `<div><a href="#/library/${d}" class="${d === doc ? "pos" : ""}">${d}</a></div>`).join("")}</div>
    <div class="card" style="margin-top:12px"><h3>핵심 선행연구</h3>${papers.map((p) => `<div class="ev-h"><b>${esc(p.ref_id)}</b> ${esc(p.title)} <span class="faint small">${esc(p.venue)}</span> ${pill(p.evidence_type || "", "info")} ${pill(p.verification_status || "", /VERIFIED/.test(p.verification_status) && !/UN/.test(p.verification_status) ? "ok" : "warn")}</div>`).join("")}</div></div></div>`;
  try { const r = (await api("/api/ui/docs/" + doc)).data; $("#md").innerHTML = mdToHtml(r.markdown); } catch (e) { $("#md").innerHTML = empty(doc + ": " + e.message); }
}
