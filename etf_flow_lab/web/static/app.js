/* ETF Flow Lab — front end. Renders research artifacts from /api/*; computes nothing financial except the clearly
   labelled scenario calculator (deterministic L(L-1)·A·r arithmetic on user inputs). */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const cache = {};
async function api(path, opts) {
  if (!opts && cache[path]) return cache[path];
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok && !(opts && opts.allowError)) throw new Error((j && j.detail) || ("HTTP " + r.status));
  if (!opts) cache[path] = j;
  return opts && opts.allowError ? {status: r.status, body: j} : j;
}
const nf = (v, d = 0) => (v === null || v === undefined || v === "" || Number.isNaN(+v)) ? "NO DATA" :
  (+v).toLocaleString("ko-KR", {minimumFractionDigits: d, maximumFractionDigits: d});
const pct = (v, d = 2) => (v === null || v === undefined || v === "" || Number.isNaN(+v)) ? "NO DATA" : (100 * v).toFixed(d) + "%";
const signCls = v => (+v > 0 ? "pos" : +v < 0 ? "neg" : "");
function pill(t, kind) {
  const k = kind || (/(NO-GO|FAIL|BLOCK|NOT_REPL|ERROR|NOT ELIGIBLE)/i.test(t) ? "bad" :
    /(LIMITED|PARTIAL|UNVERIFIED|NOT EVALUATED|MANAGER|WARN|ESTIMATED|PERMITTED)/i.test(t) ? "warn" :
    /(REPLICATED|VERIFIED|OK|PASS|CORRECT|DISCLOSED)/i.test(t) ? "ok" : "info");
  return `<span class="pill ${k}">${esc(t)}</span>`;
}
function kpi(label, value, sub) {
  return `<div class="card kpi"><div class="l">${esc(label)}</div><div class="v">${value}</div><div class="d">${sub || ""}</div></div>`;
}
function table(cols, rows, opts = {}) {
  const head = cols.map(c => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("");
  const body = rows.map((r, i) => `<tr class="${opts.click ? "click" : ""}" data-i="${i}">` + cols.map(c => {
    const v = c.f ? c.f(r) : esc(r[c.key]);
    return `<td class="${c.num ? "num" : ""} ${c.cls ? c.cls(r) : ""}">${v ?? ""}</td>`;
  }).join("") + "</tr>").join("");
  return `<div class="wrapx ${opts.scroll ? "scroll" : ""}"><table><thead><tr>${head}</tr></thead><tbody>${body ||
    `<tr><td colspan="${cols.length}" class="muted">NO DATA</td></tr>`}</tbody></table></div>`;
}
function bindRows(el, rows, fn) {
  el.querySelectorAll("tr.click").forEach(tr => tr.addEventListener("click", () => {
    el.querySelectorAll("tr.sel").forEach(x => x.classList.remove("sel"));
    tr.classList.add("sel"); fn(rows[+tr.dataset.i]);
  }));
}
function bars(items, opts = {}) {     // items: [{label, value(0..1 or signed), text}]
  const mx = opts.max || Math.max(1e-9, ...items.map(i => Math.abs(i.value || 0)));
  return items.map(i => `<div class="bar-row"><div class="muted">${esc(i.label)}</div><div class="bar-track">
    <div class="bar-fill ${i.value < 0 ? "neg" : ""}" style="width:${Math.min(100, 100 * Math.abs(i.value || 0) / mx)}%"></div></div>
    <div class="num">${i.text ?? nf(i.value, 3)}</div></div>`).join("");
}
const ymdToTime = s => { s = String(s).slice(0, 10).replace(/-/g, ""); return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`; };
function lineChart(el, seriesList, opts = {}) {
  el.innerHTML = "";
  if (!window.LightweightCharts) { el.innerHTML = '<div class="empty">chart library missing</div>'; return; }
  const ch = LightweightCharts.createChart(el, {
    layout: {background: {color: "#121722"}, textColor: "#8b96a8", fontSize: 11},
    grid: {vertLines: {color: "#1d2533"}, horzLines: {color: "#1d2533"}},
    rightPriceScale: {borderColor: "#263042"}, timeScale: {borderColor: "#263042", timeVisible: !!opts.intraday, secondsVisible: false},
    autoSize: true, crosshair: {mode: 0}});
  seriesList.forEach(s => {
    const ser = s.type === "hist" ? ch.addHistogramSeries({color: s.color, priceScaleId: s.scale || "right", priceFormat: {type: "volume"}})
      : ch.addLineSeries({color: s.color, lineWidth: 2, title: s.title || "", priceScaleId: s.scale || "right",
        lineStyle: s.dashed ? 2 : 0});
    if (s.scale === "left") ch.priceScale("left").applyOptions({visible: true, borderColor: "#263042"});
    if (s.scale === "vol") ch.priceScale("vol").applyOptions({scaleMargins: {top: 0.75, bottom: 0}});
    const seen = new Set();
    ser.setData(s.data.filter(p => p.value !== null && p.value !== undefined && !Number.isNaN(p.value) && !seen.has(p.time) && seen.add(p.time)));
  });
  ch.timeScale().fitContent();
  return ch;
}
function scatter(el, pts, opts = {}) {      // pts: [{x, y, c}]
  const W = el.clientWidth || 520, H = 260, P = 34;
  if (!pts.length) { el.innerHTML = '<div class="empty">NO DATA</div>'; return; }
  const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const sx = v => P + (W - 2 * P) * (v - x0) / ((x1 - x0) || 1), sy = v => H - P - (H - 2 * P) * (v - y0) / ((y1 - y0) || 1);
  let g = `<svg class="svgchart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
  g += `<line x1="${P}" y1="${H - P}" x2="${W - P}" y2="${H - P}" stroke="#263042"/><line x1="${P}" y1="${P}" x2="${P}" y2="${H - P}" stroke="#263042"/>`;
  if (x0 < 0 && x1 > 0) g += `<line x1="${sx(0)}" y1="${P}" x2="${sx(0)}" y2="${H - P}" stroke="#2f3b51" stroke-dasharray="3 3"/>`;
  if (y0 < 0 && y1 > 0) g += `<line x1="${P}" y1="${sy(0)}" x2="${W - P}" y2="${sy(0)}" stroke="#2f3b51" stroke-dasharray="3 3"/>`;
  if (opts.diag) g += `<line x1="${sx(Math.max(x0, y0))}" y1="${sy(Math.max(x0, y0))}" x2="${sx(Math.min(x1, y1))}" y2="${sy(Math.min(x1, y1))}" stroke="#e3b55a" stroke-dasharray="4 3"/>`;
  pts.forEach(p => g += `<circle cx="${sx(p.x)}" cy="${sy(p.y)}" r="3" fill="${p.c || "#6ea8fe"}" fill-opacity=".75"><title>${esc(p.t || "")}</title></circle>`);
  g += `<text x="${W - P}" y="${H - 8}" text-anchor="end">${esc(opts.xl || "x")}</text><text x="6" y="${P - 10}">${esc(opts.yl || "y")}</text>`;
  g += `<text x="${P}" y="${H - P + 12}">${x0.toFixed(2)}</text><text x="${W - P}" y="${H - P + 12}" text-anchor="end">${x1.toFixed(2)}</text>`;
  g += `<text x="${P - 4}" y="${sy(y1) + 4}" text-anchor="end">${y1.toFixed(2)}</text><text x="${P - 4}" y="${sy(y0)}" text-anchor="end">${y0.toFixed(2)}</text></svg>`;
  el.innerHTML = g;
}
const PAGES = {};
const TITLES = {overview: ["Overview", "연구 전체 현황 · 검증 상태"], universe: ["ETF Universe", "단일종목 레버리지·인버스 ETF 16종 · 연구 적격성"],
  disclosure: ["Disclosure Lab", "공식 문서 → 규칙 추출 (규칙 파서 · GPT · 로컬 LLM) · 원문 근거"],
  graph: ["Flow Graph", "운용사 → ETF → 기초지수 → 선물상품 → 월물 → 운용 규칙 (문서·공시 근거만)"],
  rebalance: ["Rebalancing Lab", "H1 · Daily Reset 수요 추정과 장 후반 선물 수익률"], roll: ["Roll Analysis", "H2 · 월물 교체 규칙과 Calendar Spread"],
  backtest: ["Backtest", "논문 재현 · Daily Reset · Contract Roll · LLM 기여도"], live: ["Live Monitor", "읽기 전용 관찰 모드 · 주문 서버측 차단"],
  library: ["Research Library", "논문 · 선행연구 · 가설 · 보고서"],
  phase2: ["Phase 2", "데이터 복구 · 가격 교차검증 · H3 반전 가설 (탐색적) · H1-v2/H2-v2 설계"],
  phase3: ["Phase 3", "공공데이터포털 ETF 순자산·상장좌수 · 2020년 이후 주식선물 월물 · H1-v2/H2-v2/R0 확장 (탐색적)"]};

async function route() {
  const p = (location.hash.replace("#/", "") || "overview").split("?")[0];
  const page = PAGES[p] ? p : "overview";
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.p === page));
  $("#title").textContent = TITLES[page][0]; $("#subtitle").textContent = TITLES[page][1];
  const el = $("#page"); el.innerHTML = '<div class="empty">Loading…</div>';
  try { await PAGES[page](el); } catch (e) { el.innerHTML = `<div class="status-banner">페이지 로드 실패: ${esc(e.message)}</div>`; console.error(e); }
}
window.addEventListener("hashchange", route);

/* ---------------------------------------------------------------- 1 Overview */
PAGES.overview = async el => {
  const s = await api("/api/summary");
  const k = s.kpi || {}, L = s.ledger || {};
  const ext = s.extraction || {};
  const best = Object.entries(ext).filter(([m]) => !m.startsWith("local")).map(([m, v]) => [m, v.all?.field_accuracy]);
  el.innerHTML = `
  <div class="status-banner">결론 (2026-11-29): 원 논문의 종가 괴리 현상은 재현(R0)되었으나, H1(Daily Reset) 전략은 검증·테스트 구간에서 모두 손실, H2(월물 교체)는 이벤트 9건으로 DATA LIMITED. Gate 4 통과 전략 0개 → NH DEMO 후보 없음 (NO-GO).</div>
  <div class="grid g4">
    ${kpi("분석 대상 ETF", `${k.etfs_with_data ?? "–"} / ${k.etfs_total ?? "–"}`, "공시 데이터 확보 / 전체 상장 단일종목 ETF")}
    ${kpi("확인된 선물 계약", nf(k.futures_contracts_mapped), "NH 실계약 코드 매핑 (2 기초자산 × 6 월물)")}
    ${kpi("검증된 운용 규칙", nf(k.rules_verified_fields), "Source-verified 필드 (8 ETF × 12) · Human 검수 아님")}
    ${kpi("문서 커버리지", esc(k.doc_coverage || "NO DATA"), "투자설명서 파싱 완료 ETF")}
    ${kpi("예상 순선물 주문 압력", '<a href="#/phase3">Phase 3</a>', "AUM 이력 확보 (data.go.kr 16개 ETF) → H1-v2 · 비용 후 수익 전략 없음")}
    ${kpi("유효한 전략", `<span class="neg">${nf(k.valid_strategies)}</span>`, "Gate 4 통과 전략 수")}
    ${kpi("LLM 사용", `${nf(k.external_llm_calls)} GPT 호출`, esc(k.local_llm || ""))}
    ${kpi("외부 API 누적 비용", "$" + nf(k.external_llm_usd, 4), "정가 기준 · 무료 토큰 적용 미확인 · 한도 $0.50")}
  </div>
  <div class="grid g21" style="margin-top:12px">
    <div class="card"><h3>최신 공시 바스켓 (선물 노출) <span class="muted">${esc((s.latest_baskets || [])[0]?.pdf_date || "")}</span></h3>
      ${table([{label: "ETF", key: "etf_code"}, {label: "배율", key: "leverage", num: 1},
        {label: "선물 노출 FE", num: 1, f: r => nf(r.fe, 3), cls: r => signCls(r.fe)}, {label: "현물 비중", num: 1, f: r => nf(r.stock_w, 3)},
        {label: "근월물", f: r => esc(r.c0_contract || "")}, {label: "근월 비중", num: 1, f: r => nf(r.c0_w, 3)},
        {label: "차월물", f: r => esc(r.c1_contract || "–")}, {label: "CU 가치 (KRW)", num: 1, f: r => nf(r.cu_value)}], s.latest_baskets || [])}
      <div class="faint" style="margin-top:6px">FE = 공시 바스켓의 선물 명목금액 / CU 가치 (부호 포함). 공시 바스켓 ≠ 실제 체결·실시간 포지션.</div></div>
    <div class="card"><h3>연구 Gate</h3><div class="kv">
      ${Object.entries(s.gates || {}).map(([g, v]) => `<div class="k">${esc(g)}</div><div>${pill(v)}</div>`).join("")}
      <div class="k">R0 논문 재현</div><div>${pill(s.r0_verdict || "NO DATA")}</div>
      <div class="k">H2 상태</div><div>${pill(s.h2_status || "NO DATA")}</div></div>
      <h3 style="margin-top:14px">다음 월물 교체 이벤트</h3><div class="mono">2026-12 만기 · 교체창 D-3..D = 12-07 ~ 12-10 (Forward 관찰)</div></div>
  </div>
  <div class="grid g3" style="margin-top:12px">
    <div class="card"><h3>ETF Flow Graph 요약</h3><div class="kv">
      <div class="k">정적 노드 / 엣지</div><div class="mono">${nf(s.graph_index?.static_nodes)} / ${nf(s.graph_index?.static_edges)}</div>
      <div class="k">일별 스냅샷</div><div class="mono">${nf((s.graph_index?.snapshot_dates || []).length)}일</div>
      <div class="k">최신</div><div class="mono">${esc(s.graph_index?.latest || "")}</div></div>
      <div style="margin-top:8px"><a href="#/graph">Flow Graph 열기 →</a></div></div>
    <div class="card"><h3>규칙 추출 정확도 (96 사례)</h3>${bars(best.map(([m, v]) => ({label: m, value: v, text: pct(v, 1)})), {max: 1})}</div>
    <div class="card"><h3>R0 핵심 결과</h3>${(() => { const w = s.r0?.tests?.within_stock_date?.main; return w ?
      `<div class="kv"><div class="k">기울기 (기대 −1)</div><div class="mono">${nf(w.slope, 3)}</div><div class="k">95% CI</div><div class="mono">[${nf(w.ci95[0], 2)}, ${nf(w.ci95[1], 2)}]</div>
       <div class="k">R²</div><div class="mono">${nf(w.r2, 3)}</div><div class="k">표본</div><div class="mono">${w.n} 거래일</div></div>
       <div class="faint" style="margin-top:6px">NAV·15:45 선물가는 ETF 종가 이후 정보 → 거래 신호 아님</div>` : '<div class="empty">NO DATA</div>'; })()}</div>
  </div>`;
};

/* ---------------------------------------------------------------- 2 Universe */
PAGES.universe = async el => {
  const u = await api("/api/universe");
  const rows = u.rows;
  const opts = k => [...new Set(rows.map(r => r[k]))].sort().map(v => `<option>${esc(v)}</option>`).join("");
  el.innerHTML = `<div class="toolbar">
      <select id="fM"><option value="">운용사 전체</option>${opts("brand")}</select>
      <select id="fU"><option value="">기초자산 전체</option>${opts("underlying")}</select>
      <select id="fL"><option value="">배율 전체</option>${opts("target_leverage")}</select>
      <select id="fF"><option value="">선물 활용 전체</option>${opts("futures_usage_type")}</select>
      <span class="muted" id="cnt"></span></div>
    <div class="split"><div class="card" id="tbl"></div><div class="card detail" id="det"><div class="empty">ETF를 선택하세요</div></div></div>
    <div class="card" style="margin-top:12px"><h3>NH 선물 계약 매핑</h3>${table([{label: "기초자산", key: "name"}, {label: "월물", key: "contract_month"},
      {label: "NH 코드", key: "nh_code"}, {label: "만기", key: "expiry_nh_master"}, {label: "일봉", key: "daily_rows", num: 1},
      {label: "1분봉", key: "minute_rows", num: 1}, {label: "1분봉 시작", key: "minute_first"}, {label: "상태", f: r => pill(r.status.split(":")[0], r.status.startsWith("LIVE") ? "ok" : "warn") + ` <span class="faint">${esc(r.status.split(":").slice(1).join(":"))}</span>`}], u.mapping, {scroll: 1})}</div>`;
  const draw = () => {
    const f = {brand: $("#fM").value, underlying: $("#fU").value, target_leverage: $("#fL").value, futures_usage_type: $("#fF").value};
    const rs = rows.filter(r => Object.entries(f).every(([k, v]) => !v || r[k] === v));
    $("#cnt").textContent = `${rs.length} / ${rows.length}`;
    $("#tbl").innerHTML = table([{label: "ETF명", key: "etf_name"}, {label: "코드", key: "code"}, {label: "운용사", key: "brand"},
      {label: "기초자산", key: "underlying"}, {label: "배율", key: "target_leverage", num: 1}, {label: "순자산", f: () => '<span class="faint">NO DATA</span>'},
      {label: "공시 선물 노출", num: 1, f: r => r.latest_futures_exposure ? nf(r.latest_futures_exposure, 3) : '<span class="faint">NO DATA</span>'},
      {label: "근월·차월 비중", f: r => r.latest_near_weight ? `${nf(r.latest_near_weight, 2)} / ${r.latest_far_weight ? nf(r.latest_far_weight, 2) : "–"}` : '<span class="faint">NO DATA</span>'},
      {label: "데이터 기간", f: r => esc(r.data_period || "–")}, {label: "NH 연결", f: r => pill("NH 주식선물", "info")},
      {label: "규칙", f: r => pill(r.rule_status.split(" ")[0])}, {label: "연구 적격성", f: r => pill(r.research_eligibility)}], rs, {click: 1});
    bindRows($("#tbl"), rs, showEtf);
  };
  ["#fM", "#fU", "#fL", "#fF"].forEach(s => $(s).addEventListener("change", draw));
  draw();
};
async function showEtf(r) {
  const d = $("#det");
  d.innerHTML = `<h3>${esc(r.etf_name)} ${pill(r.code, "info")}</h3>
    <div class="kv"><div class="k">운용사</div><div>${esc(r.manager)}</div><div class="k">ISIN</div><div class="mono">${esc(r.isin)} ${pill(r.isin_status)}</div>
    <div class="k">상장일</div><div>${esc(r.listed)}</div><div class="k">목표 배율</div><div class="mono">${esc(r.target_leverage)} <span class="faint">(${esc(r.leverage_source)})</span></div>
    <div class="k">기초지수</div><div>${esc(r.benchmark)} ${pill(r.benchmark_type, "info")}</div><div class="k">CU</div><div class="mono">${nf(r.creation_unit)}</div>
    <div class="k">선물 활용</div><div>${esc(r.futures_usage_type)}</div><div class="k">데이터 출처</div><div>${esc(r.data_source)}</div>
    <div class="k">최신 관측</div><div class="mono">${esc(r.latest_pdf_date || "NO DATA")}</div></div>
    <div id="detc" style="margin-top:10px"></div>`;
  if (!+r.pdf_days) { $("#detc").innerHTML = '<div class="empty">공시 데이터 출처 차단 · NO DATA</div>'; return; }
  const e = await api("/api/etf/" + r.code);
  $("#detc").innerHTML = `<h3>공시 선물 노출 FE · 현물 비중</h3><div class="chart" id="fec"></div>
    ${e.nav.length ? '<h3 style="margin-top:10px">종가 vs NAV 괴리 (%)</h3><div class="chart" id="gapc"></div>' : ""}
    <h3 style="margin-top:10px">최신 바스켓 (CU 기준)</h3>${table([{label: "종목", key: "item_name"}, {label: "구분", key: "kind"},
      {label: "수량/CU", num: 1, f: x => nf(x.qty_per_cu, 2)}, {label: "비중%", num: 1, f: x => nf(x.weight_pct, 2)}], e.latest_holdings)}`;
  lineChart($("#fec"), [{title: "FE", color: "#e39a5a", data: e.exposure.map(x => ({time: ymdToTime(x.pdf_date), value: x.fe}))},
    {title: "stock", color: "#88c0a0", data: e.exposure.map(x => ({time: ymdToTime(x.pdf_date), value: x.stock_w}))}]);
  if (e.nav.length) lineChart($("#gapc"), [{title: "gap%", color: "#6ea8fe", data: e.nav.map(x => ({time: ymdToTime(x.date), value: 100 * (x.close / x.nav - 1)}))}]);
}

/* ---------------------------------------------------------------- 3 Disclosure Lab */
PAGES.disclosure = async el => {
  const D = await api("/api/disclosures");
  const labels = D.labels.labels, fields = Object.keys(D.labels._meta.fields);
  const methods = [...new Set(D.extractions.map(x => x.method))];
  const S = D.summary;
  const led = D.ledger.totals || {};
  el.innerHTML = `<div class="status-banner info">GPT-first 정책: 공개 공시 문서만 전송 · 정가 기준 비용 기록 · 무료 토큰 적용 여부 ${esc(led.free_tokens_status || "UNVERIFIED")} · 파일럿 한도 $${nf(led.caps?.pilot, 2)} · 상위 모델(Terra/Sol) 호출 0회 (Luna 치명 오류 0건 → escalation 조건 미충족)</div>
  <div class="g3d"><div class="card"><h3>문서</h3><div class="doc-list" id="docs"></div></div>
    <div class="card"><h3><span id="dtitle">문서를 선택하세요</span><span><button id="pp">◀</button> <span id="pg" class="mono"></span> <button id="pn">▶</button></span></h3>
      <div class="doctext" id="dtext"><div class="empty">원문은 로컬 검증용으로만 표시 (저작권 · 재배포 안 함)</div></div></div>
    <div class="card"><h3>추출된 운용 규칙 <select id="msel">${["REFERENCE", ...methods].map(m => `<option>${esc(m)}</option>`).join("")}</select></h3><div id="rules" class="scroll" style="max-height:calc(100vh - 260px)"></div></div></div>
  <div class="card" style="margin-top:12px"><h3>모델별 성능 (Source-verified reference, 8 ETF × 12 필드 = 96 사례)</h3>
    ${table([{label: "방법", f: r => esc(r[0])}, {label: "필드 정확도", num: 1, f: r => pct(r[1].all?.field_accuracy, 1)},
      {label: "Eval split", num: 1, f: r => pct(r[1].eval?.field_accuracy, 1)}, {label: "숫자", num: 1, f: r => pct(r[1].all?.numeric_accuracy, 1)},
      {label: "날짜·조건", num: 1, f: r => pct(r[1].all?.date_condition_accuracy, 1)}, {label: "근거 페이지", num: 1, f: r => pct(r[1].all?.evidence_page_accuracy, 1)},
      {label: "인용 일치", num: 1, f: r => pct(r[1].all?.quote_grounding_rate, 1)}, {label: "누락률", num: 1, f: r => pct(r[1].all?.omission_rate, 1)},
      {label: "근거 없는 생성", num: 1, f: r => pct(r[1].all?.unsupported_generation_rate, 1)}, {label: "치명 오류", num: 1, f: r => nf(r[1].all?.critical_rule_errors)},
      {label: "평균 지연(s)", num: 1, f: r => nf(r[1].mean_latency_s, 2)}, {label: "입력/출력 토큰", num: 1, f: r => `${nf(r[1].tokens_in)} / ${nf(r[1].tokens_out)}`},
      {label: "비용 $ (정가)", num: 1, f: r => nf(r[1].usd_list_price, 4)}], Object.entries(S))}
    <div class="faint" style="margin-top:6px">D0 v1.0 (스키마 정렬 전): ${pct(D.summary_d0_v10?.D0?.all?.field_accuracy, 1)}. D0 v1.1은 전체 라벨을 본 뒤 어휘·정의를 정렬 — eval split도 노출되었음을 명시. Human-verified Gold 아님.</div></div>`;
  const docs = D.documents;
  $("#docs").innerHTML = docs.map((d, i) => `<div class="doc-item" data-i="${i}"><div><b>${esc(d.etf_code)}</b> ${pill(d.doc_type, "info")}</div>
    <div class="faint mono">${esc((d.dates_on_cover || []).join(" · "))} · ${d.pages}p · ${esc(d.split || "")}</div></div>`).join("") +
    `<div class="doc-item"><div><b>KRX</b> ${pill("INDEX_METHODOLOGY", "info")}</div><div class="faint">seq 267 (2026.04) · 텍스트 추출본</div></div>` +
    (D.failures || []).map(f => `<div class="doc-item"><div class="neg">${esc(f.etf)} ${esc(f.doc_type)}</div><div class="faint">FAILED ${esc(f.status)}</div></div>`).join("") +
    Object.entries(D.skipped_sources || {}).map(([k, v]) => `<div class="doc-item"><div class="warn">${esc(k)}</div><div class="faint">${esc(v)}</div></div>`).join("");
  let cur = null, page = 1, highlights = [];
  async function loadPage() {
    if (!cur) return;
    $("#pg").textContent = `${page}/${cur.pages}`;
    try {
      const p = await api(`/api/doc/${cur.doc_id}/page/${page}`);
      let html = esc(p.text);
      highlights.filter(h => h.page === page && h.quote).forEach(h => {
        const q = esc(h.quote).slice(0, 40);
        const loose = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").split("").join("\\s*");
        try { html = html.replace(new RegExp(loose), m => `<mark title="${esc(h.field)}">${m}</mark>`); } catch (e) {}
      });
      $("#dtext").innerHTML = html;
    } catch (e) { $("#dtext").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }
  function drawRules() {
    if (!cur) return;
    const etf = cur.etf_code, m = $("#msel").value, lab = labels[etf];
    const isLabeledDoc = lab && cur.doc_id.startsWith(lab.doc);
    if (!isLabeledDoc) { $("#rules").innerHTML = '<div class="empty">평가 대상 문서가 아님 (투자설명서만 평가)</div>'; highlights = []; return; }
    const ex = D.extractions.find(x => x.method === m && x.etf_code === etf);
    const ev = D.eval_rows.filter(r => r.method === m && r.etf_code === etf);
    highlights = [];
    $("#rules").innerHTML = table([{label: "필드", key: "f"}, {label: "Reference", f: r => `<span class="mono">${esc(JSON.stringify(r.ref))}</span>`},
      {label: m === "REFERENCE" ? "page" : "추출값", f: r => m === "REFERENCE" ? `p${esc(r.refp ?? "–")}` : `<span class="mono">${esc(JSON.stringify(r.val))}</span> <span class="faint">p${esc(r.page ?? "–")}</span>`},
      {label: "판정", f: r => m === "REFERENCE" ? "" : pill(r.outcome || "–")}], fields.map(f => {
        const v = ex?.fields?.[f];
        if (v?.quote) highlights.push({page: v.page, quote: v.quote, field: f});
        if (m === "REFERENCE" && lab[f][1]) highlights.push({page: lab[f][1], quote: null, field: f});
        return {f, ref: lab[f][0], refp: lab[f][1], val: v?.value ?? null, page: v?.page, outcome: ev.find(r => r.field === f)?.outcome};
      }), {click: 1}) + (ex?.model_proposed_hypotheses?.length ? `<h3 style="margin-top:10px">모델 제안 가설 (사실 아님)</h3><ul>${ex.model_proposed_hypotheses.map(h => `<li class="muted">${esc(h)}</li>`).join("")}</ul>` : "")
      + (ex?.exceptions?.length ? `<h3>예외 조건</h3><ul>${ex.exceptions.map(x => `<li>${esc(x.condition)} <span class="faint">p${esc(x.page)}</span></li>`).join("")}</ul>` : "");
    $("#rules").querySelectorAll("tr.click").forEach((tr, i) => tr.addEventListener("click", () => {
      const f = fields[i]; const v = ex?.fields?.[f]; const pg = (m === "REFERENCE" ? lab[f][1] : v?.page);
      if (pg) { page = pg; loadPage(); }
    }));
  }
  $("#docs").querySelectorAll(".doc-item[data-i]").forEach(it => it.addEventListener("click", () => {
    $("#docs").querySelectorAll(".sel").forEach(x => x.classList.remove("sel")); it.classList.add("sel");
    cur = docs[+it.dataset.i]; page = 1; $("#dtitle").textContent = `${cur.doc_id}`; drawRules(); loadPage();
  }));
  $("#msel").addEventListener("change", () => { drawRules(); loadPage(); });
  $("#pp").addEventListener("click", () => { if (cur && page > 1) { page--; loadPage(); } });
  $("#pn").addEventListener("click", () => { if (cur && page < cur.pages) { page++; loadPage(); } });
};

/* ---------------------------------------------------------------- 4 Flow Graph */
const KIND_COL = {AssetManager: 0, ETF: 1, BenchmarkIndex: 2, RebalancingRule: 2.6, UnderlyingStock: 3.3, FuturesProduct: 3.3,
  FuturesContract: 4.3, RollRule: 5.2, DisclosureDocument: 6.2};
const KIND_COLOR = {AssetManager: "#b48ead", ETF: "#6ea8fe", BenchmarkIndex: "#d9c35c", UnderlyingStock: "#88c0a0", FuturesProduct: "#e39a5a",
  FuturesContract: "#e39a5a", RebalancingRule: "#5fb3b3", RollRule: "#5fb3b3", DisclosureDocument: "#8b96a8"};
PAGES.graph = async el => {
  const g0 = await api("/api/graph");
  const dates = g0.index.dates;
  const kinds = ["MANAGES", "TRACKS", "RESETS_DAILY", "USES_FUTURES", "HOLDS", "DISCLOSED_EXPOSURE", "EXPECTED_DEMAND", "ROLLS_TO", "GOVERNED_BY", "EVIDENCED_BY", "REFERENCES", "LISTS"];
  const defaultOn = new Set(["MANAGES", "TRACKS", "DISCLOSED_EXPOSURE", "HOLDS", "ROLLS_TO", "GOVERNED_BY", "EXPECTED_DEMAND", "LISTS"]);
  el.innerHTML = `<div class="toolbar"><select id="gd">${dates.slice().reverse().map(d => `<option>${d}</option>`).join("")}</select>
    <select id="gu"><option value="">기초자산 전체</option><option value="005930">삼성전자</option><option value="000660">SK하이닉스</option></select>
    <select id="gm"><option value="">운용사 전체</option></select>
    <span class="legend">${kinds.map(k => `<label><input type="checkbox" class="ek" value="${k}" ${defaultOn.has(k) ? "checked" : ""}> ${k}</label>`).join(" ")}</span>
    <button id="gfit">Fit</button></div>
    <div class="legend" style="margin-bottom:8px">${Object.entries(KIND_COLOR).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")}
      <span>— 실선: 문서·공시 근거</span><span>- - 점선: 추정치 (ESTIMATED) · 허용 조건 (PERMITTED)</span></div>
    <div class="split"><div id="cy" class="cy"></div><div class="card detail" id="gdet"><div class="empty">노드를 클릭하면 연결 Edge와 근거를 표시합니다</div></div></div>`;
  let cy = null;
  async function draw() {
    const g = await api("/api/graph?date=" + $("#gd").value);
    const snap = g.snapshot;
    const mgrs = [...new Set(snap.nodes.filter(n => n.kind === "AssetManager").map(n => n.id))];
    if ($("#gm").options.length === 1) $("#gm").innerHTML += mgrs.map(m => `<option value="${m}">${m.replace("MGR:", "")}</option>`).join("");
    const und = $("#gu").value, mg = $("#gm").value;
    const on = new Set([...document.querySelectorAll(".ek:checked")].map(x => x.value));
    let edges = snap.edges.filter(e => on.has(e.kind));
    let nodes = snap.nodes;
    const etfOk = n => (!und || n.underlying === und);
    const keepEtf = new Set(nodes.filter(n => n.kind === "ETF" && etfOk(n)).map(n => n.id).filter(id => !mg ||
      snap.edges.some(e => e.kind === "MANAGES" && e.source === mg && e.target === id)));
    const touch = new Set();
    edges = edges.filter(e => {
      const a = e.source, b = e.target;
      const etfSide = a.startsWith("ETF:") ? a : (b.startsWith("ETF:") ? b : null);
      if (etfSide && !keepEtf.has(etfSide)) return false;
      if (und && (a.includes("STK:") || a.includes("FUTP:") || a.includes("FUTC:")) && !(a.includes(und) || (a.startsWith("FUTC:") && a.slice(5, 8) === (und === "005930" ? "A11" : "A50")))) return false;
      return true;
    });
    edges.forEach(e => { touch.add(e.source); touch.add(e.target); });
    keepEtf.forEach(id => touch.add(id));
    nodes = nodes.filter(n => touch.has(n.id));
    const cols = {};
    nodes.forEach(n => { const c = KIND_COL[n.kind] ?? 6; (cols[c] = cols[c] || []).push(n); });
    const pos = {};
    Object.entries(cols).forEach(([c, ns]) => {
      ns.sort((a, b) => (a.underlying || a.code || a.id).localeCompare(b.underlying || b.code || b.id));
      ns.forEach((n, i) => pos[n.id] = {x: +c * 240, y: (i - (ns.length - 1) / 2) * (n.kind === "DisclosureDocument" ? 46 : 62)});
    });
    const els = nodes.map(n => ({data: {id: n.id, label: n.label.length > 30 ? n.label.slice(0, 29) + "…" : n.label, kind: n.kind, raw: n},
      position: pos[n.id]})).concat(edges.map(e => ({data: {id: e.id + Math.random().toString(36).slice(2, 6), source: e.source, target: e.target,
      kind: e.kind, status: e.status, w: Math.min(8, 1 + 4 * Math.abs(e.weight || 0)), raw: e}})));
    if (cy) cy.destroy();
    cy = cytoscape({container: $("#cy"), elements: els, layout: {name: "preset"}, wheelSensitivity: 0.25, minZoom: 0.15, maxZoom: 3,
      style: [{selector: "node", style: {"background-color": e => KIND_COLOR[e.data("kind")] || "#888", label: "data(label)", color: "#d8dee9",
        "font-size": 10, "text-valign": "center", "text-halign": "right", "text-margin-x": 6, width: 14, height: 14,
        "text-background-color": "#121722", "text-background-opacity": .85, "text-background-padding": 2}},
        {selector: "edge", style: {width: "data(w)", "line-color": "#3a4a66", "target-arrow-color": "#3a4a66", "target-arrow-shape": "triangle",
          "curve-style": "bezier", "arrow-scale": .7, opacity: .7}},
        {selector: 'edge[status = "ESTIMATED"], edge[status = "PERMITTED"]', style: {"line-style": "dashed", "line-color": "#6b5a2a", "target-arrow-color": "#6b5a2a"}},
        {selector: 'edge[kind = "DISCLOSED_EXPOSURE"]', style: {"line-color": "#a8683a", "target-arrow-color": "#a8683a"}},
        {selector: ".dim", style: {opacity: .12}}, {selector: "node:selected", style: {"border-width": 3, "border-color": "#fff"}}]});
    cy.fit(undefined, 30);
    cy.on("tap", "node", ev => {
      const n = ev.target; cy.elements().addClass("dim"); n.closedNeighborhood().removeClass("dim");
      const raw = n.data("raw");
      const es = n.connectedEdges().map(e => e.data("raw"));
      $("#gdet").innerHTML = `<h3>${esc(raw.label)} ${pill(raw.kind, "info")}</h3><div class="code">${esc(JSON.stringify(raw, null, 1))}</div>
        <h3 style="margin-top:10px">연결 Edge (${es.length})</h3>${table([{label: "관계", key: "kind"}, {label: "상대", f: e => esc(e.source === raw.id ? e.target : e.source)},
        {label: "상태", f: e => pill(e.status)}, {label: "근거", f: e => `<span class="faint">${esc(e.evidence)}</span>`},
        {label: "값", f: e => e.weight !== undefined ? nf(e.weight, 3) : (e.krw_per_cu_per_1pct ? nf(e.krw_per_cu_per_1pct) + " KRW/CU/1%" : "")}], es)}`;
    });
    cy.on("tap", ev => { if (ev.target === cy) cy.elements().removeClass("dim"); });
  }
  ["#gd", "#gu", "#gm"].forEach(s => $(s).addEventListener("change", draw));
  document.querySelectorAll(".ek").forEach(x => x.addEventListener("change", draw));
  $("#gfit").addEventListener("click", () => cy && cy.fit(undefined, 30));
  await draw();
};

/* ---------------------------------------------------------------- 5 Rebalancing Lab */
PAGES.rebalance = async el => {
  const R = await api("/api/rebalance");
  const latest = R.baskets.filter(b => b.pdf_date === R.baskets.map(x => x.pdf_date).sort().slice(-1)[0]);
  const f = R.features;
  el.innerHTML = `<div class="status-banner warn">실제 시장 관측치(아래 표·차트)와 가상 시나리오(계산기)를 분리합니다. 펀드 순자산(AUM) 이력이 없으므로 펀드 단위 예상 주문량은 NO DATA이며, CU(설정단위) 기준 추정만 표시합니다.</div>
  <div class="grid g21"><div class="card"><h3>최신 공시 기준 CU당 리셋 수요 (기초자산 +1% 가정, 관측 바스켓)</h3>
    ${table([{label: "ETF", key: "etf_code"}, {label: "기초자산", key: "underlying"}, {label: "배율 L", key: "leverage", num: 1},
      {label: "CU 가치 A", num: 1, f: r => nf(r.cu_value)}, {label: "L(L−1)", num: 1, f: r => r.leverage * (r.leverage - 1)},
      {label: "ΔE / CU (KRW)", num: 1, f: r => nf(r.leverage * (r.leverage - 1) * r.cu_value * 0.01), cls: () => "pos"},
      {label: "공시 선물 비중", num: 1, f: r => nf(r.fut_share, 3)}, {label: "펀드 전체", f: () => '<span class="faint">NO DATA (AUM)</span>'}], latest)}
    <div class="faint" style="margin-top:6px">ΔE = L(L−1)·A·r 는 자금 유출입·기집행 거래·추적오차를 무시한 회계적 근사. +2x·−2x 모두 L(L−1)>0 → 수요 방향은 항상 당일 수익률과 같은 부호(모멘텀 방향).</div></div>
  <div class="card calc"><h3>가상 시나리오 계산기 ${pill("SCENARIO", "warn")}</h3>
    <div class="row"><span class="muted">ETF 순자산 A (억원)</span><input id="cA" type="number" value="1000"></div>
    <div class="row"><span class="muted">목표 배율 L</span><select id="cL"><option>2</option><option>-1</option><option>-2</option><option>3</option></select></div>
    <div class="row"><span class="muted">당일 수익률 r (%)</span><input id="cR" type="number" value="3" step="0.1"></div>
    <div class="row"><span class="muted">선물 집행 비중 (%)</span><input id="cS" type="number" value="50" step="5"></div>
    <div class="row"><span class="muted">선물 가격 (KRW)</span><input id="cP" type="number" value="179700"></div>
    <div class="row"><span class="muted">기준 거래량 (계약)</span><input id="cV" type="number" value="500000"></div>
    <div class="code" id="cOut" style="margin-top:8px"></div></div></div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>15:00 시점 당일 수익률 r_day vs 15:01→15:33 선물 수익률 (관측)</h3><div id="sc1"></div>
      <div class="faint">파랑 삼성전자 · 주황 SK하이닉스 · 점 1개 = 거래일</div></div>
    <div class="card"><h3>유동성 대비 압력 비율 (B1 proxy, 과거 20일 중앙값 대비)</h3><div class="chart" id="pr"></div></div></div>
  <div class="card" style="margin-top:12px"><h3>장중 분석 <select id="iu"><option value="005930">삼성전자</option><option value="000660">SK하이닉스</option></select>
    <select id="idt">${[...new Set(f.map(x => x.date))].reverse().map(d => `<option>${d}</option>`).join("")}</select></h3>
    <div class="grid g21"><div class="chart tall" id="ich"></div><div id="isig"></div></div></div>
  <div class="card" style="margin-top:12px"><h3>정보계수 (IC) · 증분 회귀 (사전 등록 설계 efl-design-v1)</h3>${(() => {
    const rows = []; Object.entries(R.h1.underlyings).forEach(([u, v]) => Object.entries(v.ic_r_day_fwd || {}).forEach(([s, x]) =>
      rows.push({u, s, n: x.n, p: x.pearson, sp: x.spearman, pp: v.ic_pressure_fwd?.[s]?.spearman})));
    return table([{label: "기초자산", key: "u"}, {label: "구간", key: "s"}, {label: "N", key: "n", num: 1}, {label: "IC r_day", num: 1, f: r => nf(r.p, 3), cls: r => signCls(r.p)},
      {label: "Rank IC r_day", num: 1, f: r => nf(r.sp, 3), cls: r => signCls(r.sp)}, {label: "Rank IC 압력", num: 1, f: r => nf(r.pp, 3), cls: r => signCls(r.pp)}], rows);
  })()}<div class="faint">증분 회귀 (fwd ~ r_day + 압력): ${Object.entries(R.h1.underlyings).map(([u, v]) => `${u} t(압력)=${nf(v.incremental_regression_all?.t_pressure, 2)}`).join(" · ")} — 모멘텀 대비 추가 예측력 없음.</div></div>`;
  const calc = () => {
    const A = +$("#cA").value * 1e8, L = +$("#cL").value, r = +$("#cR").value / 100, s = +$("#cS").value / 100, P = +$("#cP").value, V = +$("#cV").value;
    const dE = L * (L - 1) * A * r, k = dE * s / (P * 10);
    $("#cOut").textContent = `ΔE = L(L−1)·A·r = ${L}·${L - 1}·${nf(A)}·${(r * 100).toFixed(2)}% = ${nf(dE)} KRW\n선물 집행분 = ${nf(dE * s)} KRW\n계약 수 = ${nf(dE * s)} / (${nf(P)}×10) = ${nf(k, 1)} 계약\n유동성 대비 = ${V ? (100 * k / V).toFixed(3) + "%" : "NO DATA"}\n※ 가상 시나리오 · 실제 기관 주문과 동일시하지 않음`;
  };
  el.querySelectorAll(".calc input, .calc select").forEach(x => x.addEventListener("input", calc)); calc();
  scatter($("#sc1"), f.map(x => ({x: 100 * x.r_day, y: 100 * x.fwd, c: x.underlying === "005930" ? "#6ea8fe" : "#e39a5a", t: `${x.date} ${x.underlying}`})), {xl: "r_day %", yl: "fwd %"});
  lineChart($("#pr"), ["005930", "000660"].map(u => ({title: u, color: u === "005930" ? "#6ea8fe" : "#e39a5a",
    data: f.filter(x => x.underlying === u).map(x => ({time: ymdToTime(x.date), value: x.pressure_ratio}))})));
  async function intr() {
    const u = $("#iu").value, d = $("#idt").value;
    try {
      const b = (await api(`/api/intraday/${u}/${d}`)).bars;
      const t = x => Math.floor(Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8), +x.hhmm.slice(0, 2), +x.hhmm.slice(2)) / 1000);
      lineChart($("#ich"), [{title: "price", color: "#e39a5a", data: b.map(x => ({time: t(x), value: x.close}))},
        {type: "hist", color: "#2f3b51", scale: "vol", data: b.map(x => ({time: t(x), value: x.volume}))}], {intraday: 1});
      const row = f.find(x => x.date === d && x.underlying === u);
      $("#isig").innerHTML = row ? `<div class="kv"><div class="k">r_day @15:00</div><div class="mono ${signCls(row.r_day)}">${pct(row.r_day)}</div>
        <div class="k">누적 거래량 to 15:00</div><div class="mono">${nf(row.vol_to_T)}</div><div class="k">압력 비율</div><div class="mono">${nf(row.pressure_ratio, 2)}</div>
        <div class="k">진입 15:01 시가</div><div class="mono">${nf(row.entry)}</div><div class="k">청산 15:33 종가</div><div class="mono">${nf(row.exit)}</div>
        <div class="k">fwd</div><div class="mono ${signCls(row.fwd)}">${pct(row.fwd)}</div><div class="k">구간</div><div>${pill(row.split, "info")}</div></div>
        <div class="faint" style="margin-top:6px">시각은 KST 봉 시작 시각(차트 축은 KST를 UTC 표기로 표시). 15:35–15:44 단일가 구간은 봉 없음, 15:45 봉 = 종가 단일가.</div>` : '<div class="empty">제외일 (만기일/익일) 또는 결측</div>';
    } catch (e) { $("#ich").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }
  $("#iu").addEventListener("change", intr); $("#idt").addEventListener("change", intr); intr();
};

/* ---------------------------------------------------------------- 6 Roll Analysis */
PAGES.roll = async el => {
  const R = await api("/api/roll");
  const ev = R.events, sched = R.schedule;
  const fut = [{near: "A116C000", far: "A1171000", ltd: "2026-12-10", underlying: "005930", future: 1}, {near: "A506C000", far: "A5071000", ltd: "2026-12-10", underlying: "000660", future: 1}];
  const all = ev.filter(e => e.ltd <= "2026-11-30").concat(fut);
  el.innerHTML = `<div class="status-banner warn">검증 가능한 이벤트 ${R.h2.n_events_with_spread}건 (사전 기준 ${R.h2.min_events_for_inference}건 미만) → ${esc(R.h2.status)}. 스프레드는 펀드 바스켓에 공시된 실제 월물 종가(전 거래일 종가, NH와 대조 확인)로 계산 · 조정 연속선물 미사용 · 종가 단일가 체결은 미검증.</div>
  <div class="card"><h3>월물 교체 캘린더 (클릭)</h3><div class="cal">${all.map((e, i) => `<div class="ev ${e.future ? "future" : ""}" data-i="${i}">
    <div class="mono">${esc(e.ltd)}</div><div>${e.underlying === "005930" ? "삼성전자" : "SK하이닉스"} ${esc(e.near)}→${esc(e.far)}</div>
    <div class="faint">${e.future ? "Forward 관찰 예정" : (e.d_spread_bps !== undefined && e.d_spread_bps !== null && e.d_spread_bps !== "" ? `Δspread ${nf(e.d_spread_bps, 1)} bp` : "스프레드 결측")}</div></div>`).join("")}</div></div>
  <div class="grid g2" style="margin-top:12px"><div class="card"><h3>선택 이벤트: 근월·차월 가격과 스프레드</h3><div class="chart tall" id="rc"></div><div id="rinfo"></div></div>
    <div class="card"><h3>공시된 펀드별 교체 일정 (근월물 잔존 비중, 거래일 오프셋)</h3><div id="rsch"></div></div></div>
  <div class="grid g2" style="margin-top:12px"><div class="card"><h3>ETF별 교체 규칙</h3>${table([{label: "그룹", key: "g"}, {label: "규칙", key: "r"}, {label: "근거", key: "s"}], [
      {g: "선물지수 추종 (1Q, KIWOOM, PLUS −2x, SOL −2x)", r: "D-3..D 4거래일, 일 25% (근월 0.75/0.50/0.25/0)", s: "PLUS −2x 투자설명서 p6 · KRX 방법론"},
      {g: "ACE (현물지수)", r: "만기 3영업일 전부터 분할 실행 (종료일 미기재)", s: "ACE 투자설명서 p11"},
      {g: "TIGER (현물지수)", r: "만기 시 차기물 대체 (일정 미기재)", s: "TIGER 투자설명서 p22"},
      {g: "PLUS +2x (현물지수)", r: "차기 선물 재투자 (일반 위험고지)", s: "PLUS 투자설명서 p12"},
      {g: "KODEX, RISE, SOL +2x", r: "UNKNOWN (문서 미확보)", s: "—"}])}</div>
    <div class="card"><h3>거래 제약 · 비용</h3><div class="kv"><div class="k">만기일 거래</div><div>08:45–15:20, 종가 단일가 없음</div>
      <div class="k">스프레드 거래</div><div>2회 진입 + 2회 청산 (양 다리)</div><div class="k">Leg risk</div><div>한쪽만 체결 시 방향성 노출 — 차월물 거래량이 근월의 1% 수준 (예: 11-27 Jan 86계약 vs Dec 31,270계약/분)</div>
      <div class="k">R0 결과 (C0)</div><div class="mono">${nf(R.h2.R0_calendar_spread_research_only?.C0?.net_krw)} KRW / ${R.h2.R0_calendar_spread_research_only?.C0?.n} 이벤트</div>
      <div class="k">R0 결과 (C3)</div><div class="mono neg">${nf(R.h2.R0_calendar_spread_research_only?.C3?.net_krw)} KRW</div>
      <div class="k">Δspread 평균</div><div class="mono">${nf(R.h2.d_spread_bps?.mean, 1)} bp, 95% CI [${nf(R.h2.d_spread_bps?.block_ci95_mean?.[0], 1)}, ${nf(R.h2.d_spread_bps?.block_ci95_mean?.[1], 1)}]</div></div></div></div>`;
  const etfs = [...new Set(sched.map(s => s.etf_code))];
  function showEvent(e) {
    const px = R.prices.filter(p => p.contract === e.near || p.contract === e.far);
    const lo = new Date(e.ltd); lo.setDate(lo.getDate() - 30); const los = lo.toISOString().slice(0, 10);
    const near = px.filter(p => p.contract === e.near && p.trade_date >= los), far = px.filter(p => p.contract === e.far && p.trade_date >= los);
    const fm = Object.fromEntries(far.map(p => [p.trade_date, p.px]));
    lineChart($("#rc"), [{title: e.near, color: "#e39a5a", data: near.map(p => ({time: p.trade_date, value: p.px}))},
      {title: e.far, color: "#6ea8fe", data: far.map(p => ({time: p.trade_date, value: p.px}))},
      {title: "spread", color: "#e3b55a", scale: "left", data: near.filter(p => fm[p.trade_date] !== undefined).map(p => ({time: p.trade_date, value: fm[p.trade_date] - p.px}))}]);
    $("#rinfo").innerHTML = `<div class="faint">근월 종가는 바스켓 보유일에만, 차월 종가는 보유일 또는 NH 상장 계약(Dec/Jan)에서만 관측됨 · ${e.future ? "미래 이벤트: 관측 전" : ""}</div>`;
    const rows = etfs.map(code => { const o = {etf: code}; [-6, -5, -4, -3, -2, -1, 0].forEach(k => {
      const s = sched.find(x => x.etf_code === code && x.near === e.near && +x.offset === k); o[k] = s ? s.near_share : null; }); return o; });
    $("#rsch").innerHTML = table([{label: "ETF", key: "etf"}].concat([-6, -5, -4, -3, -2, -1, 0].map(k => ({label: k === 0 ? "D" : "D" + k, num: 1,
      f: r => r[k] === null || r[k] === undefined || r[k] === "" ? '<span class="faint">–</span>' : nf(r[k], 2), cls: r => (r[k] !== null && +r[k] < .999 ? "warn" : "")}))), rows) +
      `<div class="faint">값 = 근월물 명목 / (근월+차월). 1.00 → 교체 전. 거래일 = 공시일의 전 거래일 종가 기준.</div>`;
  }
  el.querySelectorAll(".cal .ev").forEach(it => it.addEventListener("click", () => {
    el.querySelectorAll(".cal .sel").forEach(x => x.classList.remove("sel")); it.classList.add("sel"); showEvent(all[+it.dataset.i]);
  }));
  const first = el.querySelectorAll(".cal .ev")[5]; if (first) first.click();
};

/* ---------------------------------------------------------------- 7 Backtest */
PAGES.backtest = async el => {
  const B = await api("/api/backtest");
  el.innerHTML = `<div class="tabs"><button data-t="r0" class="on">Paper Replication</button><button data-t="h1">Daily Reset Strategy</button>
    <button data-t="h2">Contract Roll Strategy</button><button data-t="llm">LLM Contribution</button></div><div id="bt"></div>`;
  const T = {};
  T.r0 = () => {
    const t = B.r0.tests, w = t.within_stock_date;
    const rows = Object.entries(t).flatMap(([k, v]) => Object.entries(v).filter(([kk, x]) => x && typeof x === "object" && "slope" in x).map(([kk, x]) => ({k, kk, ...x})));
    $("#bt").innerHTML = `<div class="status-banner info">논문 재현(R0)은 현상 설명이며 거래 수익률이 아님. 공식 NAV와 15:45 선물가는 ETF 종가(15:30) 이후 정보 → 사전 거래 신호로 사용 불가. 판정: ${pill(B.r0.verdict)}</div>
      <div class="grid g2"><div class="card"><h3>종가 괴리 (%) vs 예측 −FE×r_post (%)</h3><div id="r0s"></div><div class="faint">파랑 PLUS +2x (0193K0) · 빨강 PLUS −2x (0193L0) · 점선 = 45°</div></div>
      <div class="card"><h3>회귀 결과 (HAC, Newey–West 5)</h3>${table([{label: "검정", f: r => esc(r.k)}, {label: "변형", f: r => esc(r.kk)}, {label: "N", key: "n", num: 1},
        {label: "기울기", num: 1, f: r => nf(r.slope, 3)}, {label: "95% CI", f: r => r.ci95 ? `[${nf(r.ci95[0], 2)}, ${nf(r.ci95[1], 2)}]` : ""}, {label: "R²", num: 1, f: r => nf(r.r2, 3)}], rows, {scroll: 1})}
        <div class="faint">within_stock_date 블록 부트스트랩 CI: [${nf(w?.main?.block_bootstrap_slope_ci95?.[0], 2)}, ${nf(w?.main?.block_bootstrap_slope_ci95?.[1], 2)}] · 표본 ${esc(B.r0.sample.first)}–${esc(B.r0.sample.last)}</div></div></div>`;
    scatter($("#r0s"), B.r0_panel.filter(p => p.gap !== null && p.x !== null).map(p => ({x: -100 * p.x, y: 100 * p.gap, c: p.etf_code === "0193K0" ? "#6ea8fe" : "#e5697b", t: `${p.date} ${p.etf_code}`})), {xl: "predicted %", yl: "gap %", diag: 1});
  };
  T.h1 = () => {
    const comp = B.comparison.filter(r => r.study === "H1 daily reset" && r.cost_model);
    $("#bt").innerHTML = `<div class="status-banner">Gate 4: ${Object.entries(B.h1.gate4).map(([a, v]) => `${a} ${v.passed ? "PASS" : "FAIL"}`).join(" · ")} → NO-GO. 파라미터는 train 구간에서만 선택 (${Object.entries(B.h1.selection).map(([a, v]) => `${a}: θ=${v.theta}, κ=${v.kappa}`).join(" · ")}).</div>
      <div class="toolbar"><select id="hc">${["C0", "C1", "C2", "C3", "C4"].map(c => `<option ${c === "C3" ? "selected" : ""}>${c}</option>`).join("")}</select><span class="muted">비용 모델</span></div>
      <div class="grid g2"><div class="card"><h3>누적 손익 (KRW, 1계약, 시간순 · 구간 연결)</h3><div class="chart tall" id="hcum"></div></div>
      <div class="card"><h3>실험군 비교</h3><div id="htab"></div></div></div>
      <div class="card" style="margin-top:12px"><h3>거래 기록</h3><div id="htr" class="scroll"></div></div>`;
    const draw = () => {
      const cm = $("#hc").value, rows = comp.filter(r => r.cost_model === cm);
      $("#htab").innerHTML = table([{label: "Arm", key: "arm"}, {label: "기초", key: "underlying"}, {label: "구간", key: "split"}, {label: "거래", key: "trades", num: 1},
        {label: "Gross", num: 1, f: r => nf(r.gross_krw), cls: r => signCls(r.gross_krw)}, {label: "Net", num: 1, f: r => nf(r.net_krw), cls: r => signCls(r.net_krw)},
        {label: "승률", num: 1, f: r => pct(r.win_rate, 0)}, {label: "Sharpe", num: 1, f: r => nf(r.sharpe_ann, 2)}, {label: "MDD", num: 1, f: r => nf(r.max_dd_krw)},
        {label: "거래당 비용", num: 1, f: r => nf(r.cost_per_trade)}, {label: "평균 net 95% CI", f: r => esc(r.mean_net_ci95)}], rows, {scroll: 1});
      const tr = B.h1_trades;
      const series = ["B0", "B1", "B2"].flatMap(a => ["005930", "000660"].map(u => {
        let c = 0; const d = tr.filter(t => t.arm === a && String(t.underlying) === u).sort((x, y) => String(x.date).localeCompare(String(y.date)));
        return {title: `${a} ${u}`, color: {B0: "#6ea8fe", B1: "#e39a5a", B2: "#88c0a0"}[a], dashed: u === "000660",
          data: d.map(t => ({time: ymdToTime(t.date), value: (c += +t["net_" + cm])}))};
      }));
      lineChart($("#hcum"), series);
      $("#htr").innerHTML = table([{label: "일자", key: "date"}, {label: "Arm", key: "arm"}, {label: "기초", key: "underlying"}, {label: "구간", key: "split_name"},
        {label: "방향", num: 1, f: t => t.side > 0 ? "매수" : "매도"}, {label: "r_day", num: 1, f: t => pct(t.r_day)}, {label: "진입", num: 1, f: t => nf(t.entry)},
        {label: "청산", num: 1, f: t => nf(t.exit)}, {label: "Gross", num: 1, f: t => nf(t.gross), cls: t => signCls(t.gross)},
        {label: "Net " + cm, num: 1, f: t => nf(t["net_" + cm]), cls: t => signCls(t["net_" + cm])}], tr);
    };
    $("#hc").addEventListener("change", draw); draw();
  };
  T.h2 = () => {
    const rows = B.comparison.filter(r => r.study === "H2 contract roll");
    $("#bt").innerHTML = `<div class="status-banner warn">H2: ${esc(B.h2.status)} — 이벤트 ${B.h2.n_events_with_spread}건 · 종가 단일가 체결 모형 미검증 → 연구용 수치, 거래 근거 아님</div>
      <div class="card">${table([{label: "Arm", key: "arm"}, {label: "비용", key: "cost_model"}, {label: "이벤트", key: "trades", num: 1},
      {label: "Gross", num: 1, f: r => r.gross_krw ? nf(r.gross_krw) : "", cls: r => signCls(r.gross_krw)}, {label: "Net", num: 1, f: r => r.net_krw ? nf(r.net_krw) : "", cls: r => signCls(r.net_krw)},
      {label: "상태", f: r => pill(r.status || "")}], rows)}</div>`;
  };
  T.llm = () => {
    const s = B.extraction;
    $("#bt").innerHTML = `<div class="grid g2"><div class="card"><h3>추출 정확도 vs 전략 성과 (분리 평가)</h3>${bars(Object.entries(s).map(([m, v]) => ({label: m, value: v.all?.field_accuracy, text: pct(v.all?.field_accuracy, 1)})), {max: 1})}</div>
      <div class="card"><h3>LLM 기여 판정</h3><div class="kv"><div class="k">추가 정보 발견</div><div>1Q 펀드 "차근월물 또는 원월물" 교체 대상(D0 누락) · 생성형 근거 없는 값 0</div>
      <div class="k">전략 입력 변화</div><div>${pill("없음", "warn")} H1은 레버리지 목록, H2는 실제 공시 바스켓 기반 → D0/D2 동일</div>
      <div class="k">전략 성과 차이</div><div class="mono">0 KRW (동일 신호)</div><div class="k">결론</div><div>LLM 없이도 동일 성과 — 그대로 보고</div></div></div></div>`;
  };
  el.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
    el.querySelectorAll(".tabs button").forEach(x => x.classList.remove("on")); b.classList.add("on"); T[b.dataset.t]();
  }));
  T.r0();
};

/* ---------------------------------------------------------------- 8 Live Monitor */
PAGES.live = async el => {
  const L = await api("/api/live");
  el.innerHTML = `<div class="status-banner">기본 읽기 전용 관찰 모드 · 검증된 전략 없음 → NO-GO · 주문은 서버(order_guard)에서 차단 (UI 비활성화만으로 보호하지 않음) · LLM 호출 없음</div>
  <div class="grid g4">${kpi("거래 세션", esc(L.session.state), L.session.expiry_day ? "만기일" : "")}${kpi("NH 연결", esc(L.nh_connection), "읽기 전용 시세 조회만")}
    ${kpi("공시 갱신", esc(L.disclosure.latest_pdf_date), `${L.disclosure.funds_reporting}개 펀드 · ${L.disclosure.stale_days}일 경과`)}${kpi("전략 승인", '<span class="neg">NO-GO</span>', "Gate 4 미통과")}</div>
  <div class="grid g21" style="margin-top:12px"><div class="card"><h3>실제 계약 · 마지막 확인 시세 <button id="lref">NH 시세 새로고침 (읽기 전용)</button></h3>
    ${table([{label: "기초", key: "name"}, {label: "구분", key: "role"}, {label: "코드", key: "code"}, {label: "만기", key: "expiry"}, {label: "마지막 봉", key: "last_bar"},
      {label: "종가", num: 1, f: r => nf(r.last_close)}, {label: "호가단위", num: 1, f: r => nf(r.tick)}, {label: "C3 손익분기 (tick)", num: 1, f: r => nf(r.breakeven_ticks_C3, 2)}], L.contracts)}
    <div id="lq" style="margin-top:8px"></div></div>
  <div class="card"><h3>신호 · 수급 상태</h3><div class="kv"><div class="k">H1</div><div>${esc(L.signals.H1)}</div><div class="k">H2</div><div>${esc(L.signals.H2)}</div>
    <div class="k">다음 교체창</div><div class="mono">${esc(L.signals.next_roll_window.join(", "))}</div><div class="k">예상 순수급</div><div class="faint">NO DATA (AUM 미확보)</div></div>
    <h3 style="margin-top:12px">주문 (차단 테스트)</h3><button id="lord">DEMO 주문 요청 보내기</button><div class="code" id="lordo" style="margin-top:8px">서버가 403 BLOCKED를 반환해야 정상</div></div></div>`;
  $("#lref").addEventListener("click", async () => {
    $("#lq").innerHTML = '<div class="muted">조회 중…</div>';
    const r = await api("/api/live/refresh", {method: "POST", allowError: true});
    $("#lq").innerHTML = `<div class="code">${esc(JSON.stringify(r.body, null, 1)).slice(0, 4000)}</div>`;
  });
  $("#lord").addEventListener("click", async () => {
    const r = await api("/api/orders", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({symbol: "A116C000", side: "BUY", qty: 1, env: "DEMO"}), allowError: true});
    $("#lordo").textContent = `HTTP ${r.status}\n${JSON.stringify(r.body, null, 1)}`;
  });
};

/* ---------------------------------------------------------------- 9 Library */
PAGES.library = async el => {
  const L = await api("/api/library");
  const P = L.papers;
  el.innerHTML = `<div class="grid g2"><div class="card"><h3>핵심 논문</h3>${P.core.map(c => `<div style="margin-bottom:10px"><div><b>${esc(c.title)}</b></div>
      <div class="muted">${esc(c.authors)} · ${esc(c.venue)} · <a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.url)}</a> ${pill(c.access, "warn")}</div>
      ${c.verified_findings.length ? `<div class="faint" style="margin-top:4px">논문에서 검증 (초록 기준)</div><ul>${c.verified_findings.map(f => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
      <div class="faint">논문이 확인하지 않은 것</div><ul>${c.not_established.map(f => `<li class="muted">${esc(f)}</li>`).join("")}</ul></div>`).join("")}</div>
    <div class="card"><h3>우리의 신규 가설 (논문 아님)</h3>${table([{label: "ID", key: "id"}, {label: "가설", key: "statement"}, {label: "상태", f: r => pill(r.status)}], P.our_hypotheses)}
      <h3 style="margin-top:12px">관련 선행연구</h3>${table([{label: "연구", key: "ref"}, {label: "핵심 발견", key: "finding"}], P.related)}
      <h3 style="margin-top:12px">연구 버전</h3><div class="kv">${Object.entries(P.versions).map(([k, v]) => `<div class="k">${esc(k)}</div><div class="mono">${esc(v)}</div>`).join("")}</div></div></div>
  <div class="grid g21" style="margin-top:12px"><div class="card"><h3 id="rtitle">보고서</h3><div class="md" id="rtext"><div class="empty">왼쪽 목록에서 보고서를 선택하세요</div></div></div>
    <div class="card"><h3>실험 보고서 · 재현 방법 · 한계</h3>${L.reports.map(r => `<div class="doc-item" data-n="${esc(r.name)}">${esc(r.name)} ${r.exists ? "" : pill("MISSING", "bad")}</div>`).join("")}</div></div>`;
  el.querySelectorAll(".doc-item[data-n]").forEach(it => it.addEventListener("click", async () => {
    el.querySelectorAll(".doc-item.sel").forEach(x => x.classList.remove("sel")); it.classList.add("sel");
    const r = await fetch("/api/report/" + it.dataset.n); $("#rtitle").textContent = it.dataset.n;
    $("#rtext").textContent = r.ok ? await r.text() : "NOT AVAILABLE";
  }));
};

/* ---------------------------------------------------------------- 10 Phase 2 */
PAGES.phase2 = async el => {
  const d = await api("/api/phase2");
  const X = d.crosscheck.nh_cont_1min || {}, H3 = d.h3 || {}, F = d.flow || {};
  const keyTxt = d.keys.krx_auth_key_present ? pill("KRX KEY PRESENT", "ok") : pill("KRX KEY MISSING", "warn");
  const v = H3.verdict || {};
  const h1s = (F.h1v2 || {}).status || "NOT RUN", h2s = (F.h2v2 || {}).status || "NOT RUN";
  const short = s => String(s).split(" — ")[0].split(" (")[0];
  const items = [
    ["1", "KRX Open API 필드·과거 범위 확인", "VERIFIED (공개 명세)", "ETF·주식선물(유가)·유가증권 일별매매정보 필드 확인, 2010-01-04부터, 키당 10,000회/일"],
    ["2", "ETF 순자산·NAV·상장좌수 확보", (F.h1v2 || {}).etf_coverage ? "DONE (data.go.kr)" : (d.keys.krx_auth_key_present || d.keys.datagokr_key_present ? "KEY PRESENT" : "WAITING FOR KEY"), "data.go.kr 증권상품시세정보 16개 ETF 상장일~ · KRX Open API는 서비스 승인 대기 → Phase 3 페이지"],
    ["3", "16개 ETF 과거 PDF (KRX 공식 경로)", "NOT AVAILABLE", "Open API 미제공 · [13108] 화면 로그인 필요 · 약관상 자동수집 금지"],
    ["4", "만기 선물 실제 일봉 vs 바스켓 역산", X.pairs ? `VERIFIED ${X.pairs} pairs` : "NO DATA", typeof d.crosscheck.krx_openapi === "object" ? `NH 1분봉 + 공식 종가·정산가 ${d.crosscheck.krx_openapi.pairs}쌍 전부 일치 (data.go.kr)` : "NH 연속 1분봉(만기 월물 포함)으로 교차검증 · 공식 정산가 비교는 키 필요"],
    ["5", "실제 자산규모 반영 H1-v2", short(h1s), "efl-h1v2-design-v1 그대로 실행 (탐색적) · 확장 군은 Phase 3 페이지"],
    ["6", "H2 월물 교체 이벤트 확대", short(h2s), "data.go.kr 2020-01-02 이후 전 월물 → 상장 전/후 · 대조 8종목 DiD (efl-h2v2-design-v1)"],
    ["7", "H3 반전 가설 · 선행연구", v.label || "NOT RUN", "DOI 검증 문헌 + 처치/대조 × 상장 전/후 DiD"],
    ["8", "모멘텀·일반 반전 통제군", H3.strategies ? "INCLUDED" : "NOT RUN", "S_MOM · S_REV vs S_H3"],
    ["9", "원 논문 전문 합법 경로", "IDENTIFIED", "SSRN 무료 제출본 · 도서관 · 상호대차 · 저자 요청 (PAPER_ACCESS.md)"],
    ["10", "웹사이트 반영", "DONE", "이 페이지"]];
  const tests = Object.entries(H3.tests || {}).map(([k, t]) => ({k, ...t, p1: (H3.one_sided_p_negative || {})[k], holm: (H3.holm || {})[k]}));
  const cellsKey = ["treated_pre", "treated_post", "control_pre", "control_post"];
  const strat = Object.entries(H3.strategies || {}).flatMap(([k, s]) => cellsKey.filter(c => s[c]).map(c => ({k, c, ...s[c]})));
  const bycon = Object.entries(X.by_contract || {}).map(([c, r]) => ({c, ...r}));
  const ci = a => a && a[0] !== null && a[0] !== undefined ? `[${nf(a[0], 3)}, ${nf(a[1], 3)}]` : "";
  el.innerHTML = `
  <div class="status-banner">Phase 2는 기존 동결 연구(efl-design-v1)와 분리된 탐색적 연구입니다. 이미 평가한 구간의 성과는 탐색적 결과이며, 추가 LLM API 호출과 NH REAL/DEMO 주문은 없습니다.</div>
  <div class="grid g4">${kpi("KRX 인증키", keyTxt, "값은 표시하지 않음 · secrets/krx.env")}
    ${kpi("가격 교차검증", X.pairs ? pct(X.exact_share, 1) : "NO DATA", `${nf(X.pairs)} 쌍 · 만기 월물 ${(X.expired_contracts_checked || []).length}개`)}
    ${kpi("H3 (탐색적)", pill(v.label || "NOT RUN"), "처치 2 · 대조 8 종목 · 상장 전/후")}
    ${kpi("H1-v2 / H2-v2", pill(short(h1s)), esc(short(h2s)))}</div>
  <div class="card" style="margin-top:12px"><h3>요청 항목별 상태</h3>${table([{label: "#", f: r => esc(r[0])}, {label: "항목", f: r => esc(r[1])}, {label: "상태", f: r => pill(r[2])}, {label: "근거", f: r => `<span class="muted">${esc(r[3])}</span>`}], items)}</div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>H3 · DiD 회귀 (처치×상장후)</h3>
      <div class="faint">β_DiD = 처치 종목·상장 후 구간에서 추가되는 기울기. H3 예측: T1 &gt; 0 (압력), T2/T3 &lt; 0 (반전). 날짜 군집 표준오차 · 날짜 블록 부트스트랩.</div>
      ${table([{label: "검정", key: "k"}, {label: "β_DiD", num: 1, f: r => nf(r.beta_did, 3), cls: r => signCls(r.beta_did)},
        {label: "95% CI", num: 1, f: r => ci(r.ci95)}, {label: "부트스트랩 CI", num: 1, f: r => ci(r.bootstrap_ci95)},
        {label: "p (단측)", num: 1, f: r => r.p1 === undefined ? "—" : nf(r.p1, 3)},
        {label: "Holm", num: 1, f: r => r.holm === undefined || r.holm === null ? "—" : nf(r.holm, 3)},
        {label: "n", num: 1, f: r => nf(r.n)}], tests, {scroll: true})}
      <div class="faint" style="margin-top:8px">표본(종목·일): ${esc(Object.entries((H3.audit || {}).by_cell || {}).map(([k, n]) => k + " " + n).join(" · "))}</div></div>
    <div class="card"><h3>장 마감 압력(press) vs 익일 시가 반전(rev_on)</h3><div id="h3sc"></div>
      <div class="faint">파랑: 대조 종목 · 회색: 처치 종목 상장 전 · 주황: 처치 종목 상장 후 (삼성전자·SK하이닉스). 단위 %.</div></div></div>
  <div class="card" style="margin-top:12px"><h3>H3 전략 vs 통제군 (1계약, 비용 C3)</h3>
    <div class="faint">S_MOM = 모멘텀(15:19→동시호가) · S_REV = 일반 반전(마감 움직임의 역방향, 동시호가→익일) · S_H3 = 리셋 방향 역포지션(|r|&gt;θ). 동시호가 체결가 가정이므로 연구용입니다.</div>
    ${table([{label: "전략", key: "k"}, {label: "구간", f: r => pill(r.c, r.c === "treated_post" ? "warn" : "info")}, {label: "거래", num: 1, f: r => nf(r.trades)},
      {label: "평균 총수익 bp", num: 1, f: r => nf(r.mean_gross_bp, 1), cls: r => signCls(r.mean_gross_bp)},
      {label: "95% CI bp", num: 1, f: r => r.mean_gross_bp_ci95 && r.mean_gross_bp_ci95[0] !== null ? `[${nf(r.mean_gross_bp_ci95[0], 1)}, ${nf(r.mean_gross_bp_ci95[1], 1)}]` : ""},
      {label: "순 C3 bp", num: 1, f: r => nf(r.mean_net_C3_bp, 1), cls: r => signCls(r.mean_net_C3_bp)},
      {label: "순 C3 KRW", num: 1, f: r => nf(r.net_C3_krw), cls: r => signCls(r.net_C3_krw)}], strat, {scroll: true})}</div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>바스켓 역산 가격 vs NH 실제 종가 (만기 월물 포함)</h3>
      <div class="faint">바스켓 t일 평가가격 = t-1 거래일 최근월물 종가(15:45 동시호가). 월물 교체일과 그 익일은 제외.</div>
      ${table([{label: "월물", key: "c"}, {label: "기간", f: r => `${esc(r.first)} → ${esc(r.last)}`}, {label: "쌍", num: 1, f: r => nf(r.pairs)},
        {label: "일치", num: 1, f: r => nf(r.exact)}, {label: "최대 차이(틱)", num: 1, f: r => nf(r.max_abs_ticks, 3)}], bycon, {scroll: true})}
      <div class="faint" style="margin-top:6px">KRX 종가/정산가 비교: ${esc(typeof d.crosscheck.krx_openapi === "string" ? d.crosscheck.krx_openapi : JSON.stringify(d.crosscheck.krx_openapi || "NOT RUN"))}</div></div>
    <div class="card"><h3>H1-v2 · H2-v2 (사전등록 · 결과는 Phase 3 페이지)</h3>
      <div class="kv"><div class="k">H1-v2</div><div>${pill(short(h1s))}</div>
      <div class="k">수요 추정</div><div class="mono">${esc((d.designs.h1v2_design.signal || {}).demand_contracts || "")}</div>
      <div class="k">확증 구간</div><div>${esc(((d.designs.h1v2_design.periods || {}).confirmatory_forward || []).join(" → "))}</div>
      <div class="k">H2-v2</div><div>${pill(short(h2s))}</div>
      <div class="k">결과변수</div><div class="mono">${esc((d.designs.h2v2_design.outcomes || {}).d_spread_bp || "")}</div>
      <div class="k">비교군</div><div>상장 전 월물 교체 (설계 2010~ · 실제 data.go.kr 2020-01-02~) · 대조 8종목</div></div>
      <h3 style="margin-top:12px">KRX 인증키 신청 (사용자 조치)</h3><ol class="muted"><li>openapi.krx.co.kr 회원가입 → 인증키 신청</li>
      <li>서비스별 API 이용신청: ETF 일별매매정보 · 주식선물(유가) 일별매매정보 · 유가증권 일별매매정보 (12M · 개인 연구)</li>
      <li>승인 후 secrets/krx.env 에 KRX_AUTH_KEY= 입력 → 수집 명령 실행 (KRX_DATA_ACCESS.md)</li></ol></div></div>`;
  const pts = (d.h3_panel || []).map(r => ({x: 100 * r.press, y: 100 * r.rev_on,
    c: r.treat ? (r.post ? "#e3a03a" : "#8b96a8") : "#6ea8fe", t: `${r.stock} ${r.date}`}));
  scatter($("#h3sc"), pts, {xl: "press % (15:20→동시호가)", yl: "rev_on % (동시호가→익일 시가)"});
};

PAGES.phase3 = async el => {
  const d = await api("/api/phase3");
  const R = d.results || {}, H = R.h1v2_ext || {}, R0 = R.r0_ext || {}, H3 = R.h3v2 || {};
  const F = d.flow || {}, H1 = F.h1v2 || {}, H2 = F.h2v2 || {}, K = (d.crosscheck || {}).krx_openapi || {};
  const cov = R.etf_coverage || {}, fc = d.futures_cov || {};
  const ci = (a, k = 3) => a && a[0] !== null && a[0] !== undefined ? `[${nf(a[0], k)}, ${nf(a[1], k)}]` : "";
  const short = s => String(s || "NOT RUN").split(" — ")[0].split(" (")[0];
  if (!R.h1v2_ext) { el.innerHTML = '<div class="empty">Phase 3 결과 없음 — python -m etf_flow_lab.research.phase3</div>'; return; }
  const keyTxt = [d.keys.datagokr_key_present ? pill("DATA.GO.KR KEY", "ok") : pill("DATA.GO.KR MISSING", "warn"),
    d.keys.krx_auth_key_present ? pill("KRX KEY (승인 대기)", "warn") : pill("KRX MISSING", "warn")].join(" ");
  const cuRows = Object.entries(cov.cu_seed_vs_observed || {}).map(([c, v]) => ({c, ...v,
    aum: (cov.aum_last_krw || {})[c], cr: (cov.net_creation_krw_total || {})[c]}));
  const align = Object.entries(cov.aum_alignment || {}).map(([k, v]) => ({k, ...v}));
  const inc = Object.entries(H.incremental || {}).filter(([k, v]) => v.beta_r_T !== undefined).map(([k, v]) => {
    const a = k.split(":").pop(), u = k.split(":")[0];
    return {k, n: v.n, br: v.beta_r_T, tr: v.t_r_T, bp: v["beta_p_" + a], tp: v["t_p_" + a],
            p1: (H.one_sided_p || {})[k], holm: (H.holm || {})[k], corr: (H.corr_with_r_T || {})[u + ":" + a]};});
  const arms = Object.entries(H.arms || {}).map(([k, v]) => ({k, ...v}));
  const cells = Object.entries(H2.cells || {}).map(([k, v]) => ({k, ...v}));
  const h2t = ["T1", "T1_settle", "T2"].filter(t => H2[t]).map(t => ({...H2[t], name: t}));
  const r0f = Object.entries(R0.per_fund || {}).map(([c, v]) => ({c, ...v}));
  const r0p = Object.entries(R0).filter(([k]) => k.startsWith("pooled")).map(([k, v]) => ({k, ...v}));
  const h3t = Object.entries(H3.tests || {}).map(([k, v]) => ({k, ...v, p1: (H3.one_sided_p || {})[k], holm: (H3.holm || {})[k]}));
  const st = H2.spread_trade_post_treated || {};
  el.innerHTML = `
  <div class="status-banner">Phase 3 (efl-phase3-explore-v1, 설계 SHA-256 ${esc(String(R.design_sha256 || "").slice(0, 12))}…)는 공공데이터포털 데이터로 수행한 <b>탐색적(Retrospective)</b> 연구입니다. 확증은 2026-11-30 이후 신규 데이터(Forward)로만 합니다. 신규 LLM 호출 0건 · NH 주문 0건.</div>
  <div class="grid g4">${kpi("인증키", keyTxt, "값은 표시하지 않음 · secrets/krx.env")}
    ${kpi("ETF 데이터", `${nf(cov.funds)}개 · ${nf(cov.rows)}행`, `${esc(cov.first)} → ${esc(cov.last)} · NAV·순자산·상장좌수·거래량`)}
    ${kpi("주식선물 월물", `${nf(fc.rows)}행`, `${esc(fc.first)} → ${esc(fc.last)} · ${nf(fc.contract_months)} 월물 · 10종목`)}
    ${kpi("공식 가격 교차검증", K.pairs ? pct(K.exact_close, 1) : "NO DATA", K.pairs ? `${nf(K.pairs)}쌍 · ${nf(K.contracts)} 월물 · 종가=정산가 일치` : "")}</div>
  <div class="grid g4" style="margin-top:12px">${kpi("H1-v2 (등록 설계)", pill(short(H1.status)), "efl-h1v2-design-v1 · B0/B3/B4")}
    ${kpi("H1-v2 확장 군", pill(short(H.verdict)), "삼성전자 E3만 Holm 유의 · 비용 후 수익 군 없음")}
    ${kpi("H2-v2", pill(short(H2.status)), `처치·상장후 ${nf(H2.post_treated_events)} 이벤트 · 가격효과 없음 · OI 이동 빠름`)}
    ${kpi("R0 확장 / H3-v2", pill(short(R0.verdict)), esc(short(H3.verdict)))}</div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>기초자산별 ETF 순자산 합계 (KRW bn)</h3><div id="aumc" style="height:260px"></div>
      <div class="faint">data.go.kr 순자산총액(nPptTotAmt). 삼성전자/SK하이닉스 × 레버리지/인버스. 출처: 금융위원회, 공공데이터포털(증권상품시세정보·파생상품시세정보), 공공누리 제4유형 — 집계 통계만 표시.</div></div>
    <div class="card"><h3>추정 순설정·환매 (KRW bn, 사후)</h3><div id="crc" style="height:260px"></div>
      <div class="faint">추정값 = (상장좌수<sub>t+1</sub> − 상장좌수<sub>t</sub>) × NAV<sub>t</sub>. 실제 설정·환매 내역이 아닌 추정이며 신호로 사용하지 않습니다.</div></div></div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>설정단위(CU) · 순자산</h3>
      ${table([{label: "ETF", key: "c"}, {label: "CU 시드", num: 1, f: r => r.seed === null ? "—" : nf(r.seed)},
        {label: "CU 관측(gcd)", num: 1, f: r => nf(r.observed), cls: r => r.seed && r.observed && r.seed !== r.observed ? "neg" : ""},
        {label: "정수 CU 비율", num: 1, f: r => pct(r.integer_share, 1)}, {label: "순자산 bn", num: 1, f: r => nf((r.aum || 0) / 1e9, 1)},
        {label: "Σ순설정 bn", num: 1, f: r => nf((r.cr || 0) / 1e9, 1), cls: r => signCls(r.cr)}], cuRows, {scroll: true})}
      <div class="faint">PLUS 인버스(0193L0)는 상장좌수 변화가 20,000좌 단위 — 시드(25,000)와 다르고 기존 GPT 추출값(20,000)과 같습니다.</div></div>
    <div class="card"><h3>순자산총액은 어느 시점의 상장좌수와 맞는가</h3>
      ${table([{label: "정렬", key: "k"}, {label: "n", num: 1, f: r => nf(r.n)}, {label: "±0.5% 이내", num: 1, f: r => pct(r["within_0.5pct"], 1)},
        {label: "±2% 이내", num: 1, f: r => pct(r.within_2pct, 1)}], align)}
      <div class="faint">순자산<sub>t</sub> ≈ 상장좌수<sub>t+1</sub> × NAV<sub>t</sub>: t일 설정·환매가 t일 순자산에 이미 반영되고 상장좌수는 t+1에 반영됩니다(T+1 상장). 그래서 H1-v2 신호는 t−1 순자산만 사용합니다(t일 13시 이후 공개, 15:00 신호 이전).</div></div></div>
  <div class="card" style="margin-top:12px"><h3>H1-v2 확장 · 증분 예측력 (r_T 대비)</h3>
    <div class="faint">${esc((d.design.h1v2_ext || {}).key_fact || "")} 표준화 계수(bp / 1 표준편차), HAC(5). E0 모멘텀 · E1 규모 · E2 공시 선물비중 · E3 당일 유동성 · E4 GPT 운용규칙.</div>
    ${table([{label: "기초:y:군", key: "k"}, {label: "n", num: 1, f: r => nf(r.n)}, {label: "β r_T", num: 1, f: r => nf(r.br, 1), cls: r => signCls(r.br)},
      {label: "t", num: 1, f: r => nf(r.tr, 2)}, {label: "β 압력", num: 1, f: r => nf(r.bp, 1), cls: r => signCls(r.bp)}, {label: "t", num: 1, f: r => nf(r.tp, 2)},
      {label: "p (단측)", num: 1, f: r => nf(r.p1, 3)}, {label: "Holm", num: 1, f: r => nf(r.holm, 3), cls: r => r.holm < 0.05 ? "pos" : ""},
      {label: "corr(압력, r_T)", num: 1, f: r => nf(r.corr, 3)}], inc, {scroll: true})}</div>
  <div class="card" style="margin-top:12px"><h3>H1-v2 확장 · 거래 군 (15:01 시가 → 15:33 종가, 1계약)</h3>
    ${table([{label: "기초:군", key: "k"}, {label: "거래", num: 1, f: r => nf(r.trades)}, {label: "적중률", num: 1, f: r => pct(r.hit_rate, 0)},
      {label: "평균 총 bp", num: 1, f: r => nf(r.mean_gross_bp, 1), cls: r => signCls(r.mean_gross_bp)},
      {label: "평균 순 C3 bp", num: 1, f: r => nf(r.mean_net_C3_bp, 1), cls: r => signCls(r.mean_net_C3_bp)},
      {label: "순 C1 KRW", num: 1, f: r => nf(r.net_C1_krw), cls: r => signCls(r.net_C1_krw)},
      {label: "순 C3 KRW", num: 1, f: r => nf(r.net_C3_krw), cls: r => signCls(r.net_C3_krw)},
      {label: "평균 순 C3 KRW 95% CI", num: 1, f: r => ci(r.mean_net_C3_krw_ci95, 0)}], arms, {scroll: true})}
    <div class="faint">모멘텀보다 손실이 작은 군은 거래일이 적기 때문일 수 있습니다(phase3_tables.md의 E0 대비 차이 참고).</div></div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>H2-v2 · 월물 교체 (D-4 → D-1)</h3>
      ${table([{label: "셀", key: "k"}, {label: "이벤트", num: 1, f: r => nf(r.n)}, {label: "평균 Δ스프레드 bp", num: 1, f: r => nf(r.mean, 2), cls: r => signCls(r.mean)},
        {label: "근월 OI 비중 D-2", num: 1, f: r => nf(r.oi_D2, 3)}], cells)}
      ${table([{label: "검정", key: "name"}, {label: "n", num: 1, f: r => nf(r.n)}, {label: "β 처치×상장후", num: 1, f: r => nf(r.beta_treat_post, 3), cls: r => signCls(r.beta_treat_post)},
        {label: "t", num: 1, f: r => nf(r.t, 2)}, {label: "95% CI", num: 1, f: r => ci(r.ci95)}], h2t)}
      <div class="faint">T1 = 스프레드 변화(가격) · T2 = 근월 미결제약정 비중(포지션 이동). 캘린더 스프레드 거래(상장 후 처치 ${nf(st.events)}건): 총 ${nf(st.gross_krw)} KRW · 순 C3 ${nf(st.net_C3_krw)} KRW.</div></div>
    <div class="card"><h3>H2-v2 이벤트: 스프레드 변화 vs 근월 OI 비중</h3><div id="h2sc"></div>
      <div class="faint">파랑: 대조 · 회색: 처치 상장 전 · 주황: 처치 상장 후. x = 근월 OI 비중(D-2), y = Δ스프레드 bp.</div></div></div>
  <div class="grid g2" style="margin-top:12px">
    <div class="card"><h3>R0 확장 · 종가 괴리 ~ FE × 장후 수익률</h3>
      ${table([{label: "ETF", key: "c"}, {label: "n", num: 1, f: r => nf(r.n)}, {label: "기울기", num: 1, f: r => r.main ? nf(r.main.slope, 3) : esc(r.note || ""), cls: r => r.main ? signCls(r.main.slope) : ""},
        {label: "95% CI", num: 1, f: r => r.main ? ci(r.main.ci95) : ""}, {label: "R²", num: 1, f: r => r.main ? nf(r.main.r2, 3) : ""},
        {label: "위약 기울기", num: 1, f: r => r.placebo_pre_close ? nf(r.placebo_pre_close.slope, 3) : ""}], r0f)}
      ${table([{label: "통합 (펀드 FE)", key: "k"}, {label: "n", num: 1, f: r => nf(r.n)}, {label: "기울기", num: 1, f: r => nf(r.slope, 3), cls: r => signCls(r.slope)},
        {label: "95% CI", num: 1, f: r => ci(r.ci95)}], r0p)}
      <div class="faint">완전 관측 = 공식 NAV·종가 + 해당 펀드의 공시 선물노출(FE) + 해당 기초자산 장후 수익률. 논문 예측 기울기 ≈ −1.</div></div>
    <div class="card"><h3>H3-v2 · 리셋 강도(AUM) 상호작용</h3>
      ${table([{label: "검정", key: "k"}, {label: "β 상호작용", num: 1, f: r => nf(r.beta_interaction, 4), cls: r => signCls(r.beta_interaction)},
        {label: "95% CI", num: 1, f: r => ci(r.ci95, 4)}, {label: "p (단측)", num: 1, f: r => nf(r.p1, 3)}, {label: "Holm", num: 1, f: r => nf(r.holm, 3)}], h3t)}
      <div class="faint">기존 H3 판정(NOT SUPPORTED)은 유지. 강도 I = Σ L(L−1)·순자산<sub>t−1</sub> / (F·10·ADV20).</div></div></div>`;
  const byKey = {};
  (d.aum || []).forEach(r => { const k = `${r.underlying === "005930" ? "삼성" : "하이닉스"} ${r.side === "long" ? "레버" : "인버스"}`;
    (byKey[k] = byKey[k] || {aum: [], cr: []}); byKey[k].aum.push({time: ymdToTime(r.date), value: r.aum / 1e9});
    byKey[k].cr.push({time: ymdToTime(r.date), value: r.creation === null ? null : r.creation / 1e9}); });
  const colors = ["#6ea8fe", "#e3a03a", "#59c98b", "#e36a6a"];
  lineChart($("#aumc"), Object.entries(byKey).map(([k, v], i) => ({title: k, color: colors[i % 4], data: v.aum})));
  lineChart($("#crc"), Object.entries(byKey).map(([k, v], i) => ({title: k, color: colors[i % 4], data: v.cr})));
  const pts = (d.h2v2_events || []).filter(r => r.oi_share_near_D2 !== null && r.d_spread_bp !== null).map(r => ({x: r.oi_share_near_D2, y: r.d_spread_bp,
    c: r.treat ? (r.post ? "#e3a03a" : "#8b96a8") : "#6ea8fe", t: `${r.stock} ${r.near_ym}`}));
  scatter($("#h2sc"), pts, {xl: "근월 OI 비중 (D-2)", yl: "Δ스프레드 bp (D-4→D-1)"});
};

route();
