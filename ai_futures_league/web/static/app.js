/* AI Futures League front end. Shows only data served by the API (collected/calculated); no invented values. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined || Number.isNaN(+v)) ? "-" : (+v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const sgn = (v, d = 2) => (v === null || v === undefined) ? "-" : `<span class="${+v > 0 ? "pos" : +v < 0 ? "neg" : "muted"}">${+v > 0 ? "+" : ""}${num(v, d)}</span>`;
const lgBadge = (lg) => `<span class="badge ${lg === "M" ? "m" : "n"}">${lg === "M" ? "Memory" : "No-Memory"}</span>`;
const api = async (p, opt) => { const r = await fetch(p, opt); if (!r.ok) throw new Error(`${p} → HTTP ${r.status}`); return r.json(); };
const S = { meta: null, runs: null, run: null, es: null, page: "overview", charts: [] };
const TITLES = {
  overview: ["Overview", "프로젝트 전체 상태"], arena: ["League Arena", "Memory 리그 vs No-Memory 리그 실시간 경쟁"],
  market: ["Market & Resources", "거래 후보 상품 · 월물 · 호가 · 선점 상태"], conversations: ["Agent Conversations", "리그 내부 공개 대화 (리그 간 격리)"],
  memory: ["Memory Evolution Explorer", "세대별 메모리 계승과 변경 (Memory) / 초기화 (No-Memory)"],
  trades: ["Trade History & Decisions", "모든 판단 (NO_TRADE · 거절 포함) 과 거래"], experiments: ["Experiments", "연구 평가 지표 (기술 통계, 유의성 주장 없음)"],
  system: ["System & Research", "실행 모드 · 위험 상태 · 비용 · 오류 · 연구 프로토콜"],
};

function clearCharts() { S.charts.forEach((c) => { try { c.remove(); } catch (e) {} }); S.charts = []; }
function card(title, body, extra = "") { return `<div class="card ${extra}"><h3>${title}</h3>${body}</div>`; }
function kpi(label, value, sub = "") { return `<div class="card kpi"><div class="l">${label}</div><div class="v">${value}</div><div class="d">${sub}</div></div>`; }
function table(cols, rows, cls = "") {
  return `<div class="tablewrap"><table class="${cls}"><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.join("") || `<tr><td colspan="${cols.length}" class="muted">기록 없음</td></tr>`}</tbody></table></div>`;
}
function runSelect(id = "runsel") {
  const runs = (S.runs?.runs || []).slice().reverse();
  return `<select id="${id}">${runs.map((r) => `<option value="${esc(r.run_id)}" ${r.run_id === S.run ? "selected" : ""}>G${r.generation ?? "?"} · ${esc(r.mode)} · ${esc(r.day)} ${r.complete ? "" : "(진행 중)"}</option>`).join("")}</select>`;
}
function bindRunSelect(cb, id = "runsel") { const el = $("#" + id); if (el) el.onchange = () => { S.run = el.value; cb(); }; }

async function refreshRuns() {
  S.runs = await api("/api/runs");
  if (!S.run || !S.runs.runs.find((r) => r.run_id === S.run)) S.run = S.runs.active || (S.runs.runs.at(-1) || {}).run_id || null;
}

function lineChart(el, seriesMap, opts = {}) {
  if (!window.LightweightCharts || !el) return null;
  const ch = LightweightCharts.createChart(el, { height: el.clientHeight || 260, layout: { background: { color: "#151b27" }, textColor: "#8b96a8" },
    grid: { vertLines: { color: "#1e2533" }, horzLines: { color: "#1e2533" } }, timeScale: { timeVisible: true, secondsVisible: false }, rightPriceScale: { borderColor: "#263042" } });
  const colors = ["#6ea8fe", "#9ec5ff", "#4f7fd9", "#e3b55a", "#d9a441", "#b8892e", "#4fbf8b", "#e5697b"];
  let i = 0;
  for (const [name, pts] of Object.entries(seriesMap)) {
    const s = ch.addLineSeries({ color: opts.colors?.[name] || colors[i++ % colors.length], lineWidth: 2, title: name, priceLineVisible: false });
    s.setData(pts);
  }
  ch.timeScale().fitContent();
  S.charts.push(ch);
  return ch;
}

function barsH(rows, fmt = (v) => num(v)) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.v)));
  return `<div class="bars-h">${rows.map((r) => {
    const w = Math.abs(r.v) / max * 50; const left = r.v >= 0 ? 50 : 50 - w;
    return `<div class="row"><span>${r.label}</span><div class="track"><div class="mid"></div><div class="fill" style="left:${left}%;width:${w}%;background:${r.v >= 0 ? "var(--pos)" : "var(--neg)"}"></div></div><span class="mono" style="text-align:right">${fmt(r.v)}</span></div>`;
  }).join("")}</div>`;
}

/* ---------------------------------------------------------------- Overview */
async function pageOverview() {
  const [sys, exp] = await Promise.all([api("/api/system"), api("/api/experiments")]);
  const st = sys.active_state || {};
  const gens = [...new Set(exp.per_generation.map((g) => g.generation))];
  const trades = exp.per_generation.reduce((a, g) => a + g.trades, 0);
  const memVers = Object.values(exp.memory).flatMap((m) => m.versions.filter((v) => v.generation > 0));
  const memValid = memVers.filter((v) => (v.status || "").startsWith("VALID")).length;
  const nh = sys.nh_check;
  const nhTxt = nh ? `${nh.auth === "OK" ? "인증 OK" : "인증 실패"} · ${nh.account?.flat ? "계좌 FLAT" : "계좌 확인 필요"}` : "점검 기록 없음";
  const rows = Object.entries(st.accounts || {}).sort((a, b) => b[1].equity - a[1].equity).map(([a, v], i) =>
    `<tr><td>${i + 1}</td><td class="mono">${a}</td><td>${lgBadge(v.league)}</td><td class="mono">${num(v.equity)}</td><td>${sgn(v.realized_net)}</td><td>${sgn(v.unrealized)}</td><td>${v.trades_closed}</td><td>${v.position ? `${esc(v.position.side)} ${esc(v.position.contract)}` : "-"}</td></tr>`);
  const mn = exp.m_minus_n.map((d) => ({ label: `G${d.generation} ${d.mode === "LIVE" ? "LIVE" : d.day.slice(5)}`, v: d.m_minus_n_net }));
  const perLg = exp.per_generation.map((g) => ({ label: `G${g.generation} ${g.league}`, v: g.net_pnl }));
  const gates = [["A Platform", gens.length > 0], ["B Memory", memValid > 0], ["C Replay ≥2 gen", exp.per_generation.filter((g) => g.mode === "REPLAY").length >= 4],
    ["D NH DEMO", !!sys.approval_today?.exists && nh?.auth === "OK"]];
  $("#page").innerHTML = `
    <div class="grid g4">
      ${kpi("현재 Generation", st.generation ?? (gens.at(-1) ?? "-"), esc(st.run_id || "실행 기록 없음"))}
      ${kpi("세션 상태", esc(st.phase || "-"), esc(st.mode || ""))}
      ${kpi("활성 에이전트", (S.meta.agents || []).length, "Memory 3 · No-Memory 3")}
      ${kpi("NH DEMO 연결", nh ? (nh.auth === "OK" ? "OK" : "FAIL") : "-", esc(nhTxt))}
      ${kpi("전체 거래 (가상)", trades, `${gens.length}개 세대`)}
      ${kpi("메모리 갱신", `${memValid}/${memVers.length}`, "검증 통과 / 생성 파일")}
      ${kpi("LLM 비용 (USD)", num(sys.llm_ledger.total_cost_usd, 4), `${sys.llm_ledger.calls} calls · 로컬 ${esc(S.meta.model.name)}`)}
      ${kpi("주문 차단", sys.approval_today?.exists ? "승인 파일 있음" : "NH 주문 비활성", sys.stop_flag ? "STOP 플래그 ON" : "기본 차단 상태")}
    </div>
    <div class="grid g2" style="margin-top:12px">
      ${card("Memory − No-Memory 순손익 (세대별, USD)", mn.length ? barsH(mn) + `<div class="note">G1은 두 리그 모두 빈 메모리에서 시작하므로 처치 차이가 없는 기준선입니다. 표본이 매우 적어 통계적 유의성을 주장하지 않습니다.</div>` : `<div class="empty">완료된 세대 없음</div>`)}
      ${card("세대 × 리그 순손익 (비용 차감, USD)", perLg.length ? barsH(perLg) : `<div class="empty">완료된 세대 없음</div>`)}
    </div>
    <div class="grid g21" style="margin-top:12px">
      ${card(`현재 경쟁 순위 <span class="badge virt">가상계좌</span>`, table(["#", "Agent", "League", "자산", "실현손익", "미실현", "거래", "포지션"], rows))}
      ${card("연구 진행 Gate", gates.map(([g, ok]) => `<div style="margin:6px 0"><span class="badge ${ok ? "ok" : "warnb"}">${ok ? "PASS" : "OPEN"}</span> ${g}</div>`).join("") +
        `<div class="note">Gate D 통과는 주문 실행 준비를 뜻하며 수익성 검증이나 실제 체결 완료를 뜻하지 않습니다.</div>`)}
    </div>`;
}

/* ---------------------------------------------------------------- Arena */
async function pageArena() {
  if (!S.run) { $("#page").innerHTML = `<div class="empty">실행 기록이 없습니다.</div>`; return; }
  const [{ state, summary }, ev] = await Promise.all([api(`/api/run/${S.run}/state`), api(`/api/run/${S.run}/events?limit=200`)]);
  const st = state || {};
  const rank = (lg) => Object.entries(st.accounts || {}).filter(([, v]) => v.league === lg).sort((a, b) => b[1].equity - a[1].equity);
  const demoAgent = S.meta.nh_demo.designated_agent;
  const rounds = st.rounds || [];
  const nextRound = rounds[st.round_index] || "-";
  const col = (lg) => `<div class="league-col"><h2>${lgBadge(lg)} ${lg === "M" ? "League M — 최신 메모리 계승" : "League N — 매 세대 빈 메모리"}</h2>${rank(lg).map(([a, v], i) => `
    <div class="agent-card" id="card-${a}">
      <div class="hd"><span class="id">${a}</span><span>#${i + 1} <span class="badge virt">가상계좌</span> ${a === demoAgent ? `<span class="badge demo">NH DEMO 지정</span>` : ""}</span></div>
      <div class="hd" style="margin-top:4px"><span class="eq">${num(v.equity)}</span><span class="muted small">G${st.generation} · ${esc(S.meta.model.name)}</span></div>
      <div class="kv"><span class="k">실현 / 미실현</span><span>${sgn(v.realized_net)} / ${sgn(v.unrealized)}</span>
        <span class="k">포지션</span><span>${v.position ? `${esc(v.position.side)} ${esc(v.position.contract)} @ ${num(v.position.entry, 4)} (SL ${num(v.position.stop, 4)}${v.position.tp ? `, TP ${num(v.position.tp, 4)}` : ""}) ${esc(v.position.status)}` : "없음"}</span>
        <span class="k">선점 상품</span><span>${esc(Object.entries((st.reservations?.[lg]?.holders) || {}).filter(([, x]) => x === a).map(([p]) => p).concat(Object.entries((st.reservations?.[lg]?.reserved) || {}).filter(([, x]) => x.agent === a).map(([p]) => p + "(예약)")).join(", ") || "-")}</span>
        <span class="k">거래 / 진입</span><span>${v.trades_closed} / ${v.entries}</span>
        <span class="k">다음 판단</span><span>${esc(st.phase === "TRADING" ? nextRound : st.phase)}</span></div>
      <div class="act">${v.last_action ? `R${v.last_action.round} <b>${esc(v.last_action.action)}</b> ${esc(v.last_action.product || "")} · <span class="${v.last_action.status === "APPROVED" ? "pos" : "neg"}">${esc(v.last_action.status)}</span> ${esc((v.last_action.reject_reasons || []).join(", "))}` : "아직 판단 없음"}</div>
    </div>`).join("")}</div>`;
  const demo = st.demo || {};
  $("#page").innerHTML = `
    <div class="toolbar">${runSelect()} <span class="badge">${esc(st.mode || "")}</span> <span class="badge">${esc(st.phase || "")}</span>
      <span class="muted small">Round ${st.round_index || 0}/${rounds.length} · 판단 시각 ${esc(rounds.join(" · "))}</span></div>
    <div class="grid g21"><div class="leagues">${col("M")}${col("N")}</div>
      <div>${card("NH DEMO 실행 계좌 (가상계좌와 분리)", demo.enabled ? `<div class="kv"><span class="k">지정 에이전트</span><span>${esc(demo.agent)}</span><span class="k">승인 게이트</span><span>${demo.gate?.armed ? `<span class="badge ok">ARMED</span>` : `<span class="badge bad">BLOCKED</span> ${esc(demo.gate?.reason || "")}`}</span><span class="k">DEMO 포지션</span><span>${demo.position ? esc(JSON.stringify(demo.position)) : "없음"}</span><span class="k">차단 사유</span><span>${esc(demo.blocked_reason || "-")}</span></div>` : `<div class="muted">이 실행에서는 NH DEMO 주문이 비활성입니다 (가상 실행만).</div>`)}
      ${card(`활동 Feed <span class="badge">${summary ? "완료된 실행" : "실시간"}</span>`, `<div class="feed" id="feed">${ev.events.slice().reverse().map(feedRow).join("")}</div>`)}</div></div>`;
  bindRunSelect(pageArena);
}
function feedRow(e) {
  const t = (e.logged_at || "").slice(11, 19);
  let txt = "";
  if (e.category === "DECISION") txt = `<b>${esc(e.agent)}</b> R${e.round} ${esc(e.action)} ${esc(e.product || "")} → <span class="${e.status === "APPROVED" ? "pos" : "neg"}">${esc(e.status)}</span> ${esc((e.reasons || []).join(","))}<div class="muted wrap">${esc((e.reason_summary || "").slice(0, 160))}</div>`;
  else if (e.category === "EXECUTION") txt = `<b>${esc(e.agent)}</b> ${esc(e.type)} ${esc(e.product || "")} ${esc(e.side || "")} ${e.price ? "@ " + num(e.price, 4) : ""} ${e.net_usd !== undefined ? "net " + sgn(e.net_usd) : ""} ${esc(e.exit_reason || e.reason || "")} <span class="badge ${e.venue === "NH_DEMO" ? "demo" : "virt"}">${esc(e.venue || "")}</span>`;
  else if (e.category === "CONVERSATION") txt = `<b>${esc(e.from)}</b> → ${esc(e.to)}: <span class="wrap">${esc((e.text || "").slice(0, 180))}</span>`;
  else if (e.category === "MARKET") txt = `스냅샷 ${esc(e.snapshot_id)} (R${e.round})`;
  else if (e.category === "ERROR") txt = `<span class="warn">${esc(e.kind)}</span> ${esc(e.agent || "")} ${esc((e.detail || "").slice(0, 140))} → ${esc(e.recovery || "")}`;
  else if (e.category === "MEMORY") txt = `<b>${esc(e.agent)}</b> memory G${e.generation} ${esc(e.status)} ${e.inherited_next ? "(다음 세대 계승)" : "(관리자 보존, 계승 안 함)"}`;
  else txt = esc(e.type || e.category);
  return `<div class="ev"><span class="t">${t}</span><span class="badge">${esc((e.category || "").slice(0, 8))}</span><span>${txt}</span></div>`;
}

/* ---------------------------------------------------------------- Market */
async function pageMarket() {
  if (!S.run) { $("#page").innerHTML = `<div class="empty">실행 기록이 없습니다.</div>`; return; }
  const [mk, { state }] = await Promise.all([api(`/api/run/${S.run}/market`), api(`/api/run/${S.run}/state`)]);
  const snap = mk.snapshots.at(-1);
  const res = state?.reservations || {};
  const posBy = {};
  Object.entries(state?.accounts || {}).forEach(([a, v]) => { if (v.position) (posBy[v.position.product] ||= []).push(`${a} ${v.position.side}`); });
  const rows = snap ? Object.entries(snap.products).map(([r, p]) => `<tr class="click" data-root="${r}"><td class="mono"><b>${r}</b></td><td class="mono">${esc(p.contract)}</td><td>${esc(p.name)}</td><td class="mono">${num(p.last, 4)}</td>
    <td class="mono">${p.bid != null ? `${num(p.bid, 4)} / ${num(p.ask, 4)}` : `<span class="muted">관측 없음</span>`}</td><td class="mono">${p.spread_ticks ?? "-"}</td><td class="mono">${p.recent_volume_6bars ?? "-"}</td>
    <td class="mono">${p.spec?.multiplier}</td><td class="mono">${p.spec?.tick_size} = $${p.spec?.tick_value_usd}</td><td class="mono">${num(p.indicators?.vol_3h_pct, 3)}%</td><td class="mono">$${num(p.est_round_trip_cost_usd)}</td>
    <td>${p.tradable ? `<span class="badge ok">거래 가능</span>` : `<span class="badge bad">${esc(p.tradable_reason)}</span>`}</td>
    <td>M: ${esc(res.M?.holders?.[r] || res.M?.reserved?.[r]?.agent || "-")} · N: ${esc(res.N?.holders?.[r] || res.N?.reserved?.[r]?.agent || "-")}</td><td>${esc((posBy[r] || []).join(", ") || "-")}</td></tr>`) : [];
  $("#page").innerHTML = `<div class="toolbar">${runSelect()} ${snap ? `<span class="muted small">스냅샷 ${esc(snap.snapshot_id)} · ${esc(snap.as_of_kst)} · ${esc(snap.data_source)}</span>` : ""}</div>
    ${card("거래 후보 상품 (최신 판단 시점 스냅샷)", table(["상품", "월물", "이름", "현재가", "Bid / Ask", "Spread(tick)", "거래량(30m)", "승수", "Tick Value", "변동성(3h)", "왕복비용", "거래 가능", "선점 (M · N)", "포지션"], rows))}
    <div class="grid g21" style="margin-top:12px">${card(`<span id="chtitle">상품을 선택하면 5분봉과 체결 이벤트를 표시합니다</span>`, `<div class="chart tall" id="pchart"></div>`)}${card("체결 이벤트", `<div class="feed" id="pfills"><div class="muted">상품 선택</div></div>`)}</div>
    <div class="note">상품 선정 규칙: ${esc(S.meta.universe.selection_rule)}</div>`;
  bindRunSelect(pageMarket);
  document.querySelectorAll("tr[data-root]").forEach((tr) => tr.onclick = () => showProduct(tr.dataset.root));
  if (snap) showProduct(Object.keys(snap.products)[0]);
}
async function showProduct(root) {
  clearCharts();
  const d = await api(`/api/run/${S.run}/bars/${root}`);
  $("#chtitle").textContent = `${root} 5분봉 (${d.note})`;
  const el = $("#pchart");
  if (window.LightweightCharts && d.bars.length) {
    const ch = LightweightCharts.createChart(el, { height: el.clientHeight || 340, layout: { background: { color: "#151b27" }, textColor: "#8b96a8" },
      grid: { vertLines: { color: "#1e2533" }, horzLines: { color: "#1e2533" } }, timeScale: { timeVisible: true, secondsVisible: false } });
    const s = ch.addCandlestickSeries({ upColor: "#4fbf8b", downColor: "#e5697b", borderVisible: false, wickUpColor: "#4fbf8b", wickDownColor: "#e5697b" });
    s.setData(d.bars);
    const toT = (iso) => Math.floor(new Date(iso).getTime() / 1000 / 300) * 300 + 9 * 3600;
    const marks = [];
    d.trades.forEach((t) => {
      if (t.type === "FILL") marks.push({ time: toT(t.time), position: t.side === "LONG" ? "belowBar" : "aboveBar", color: t.side === "LONG" ? "#4fbf8b" : "#e5697b", shape: t.side === "LONG" ? "arrowUp" : "arrowDown", text: `${t.agent} ${t.side}` });
      if (t.type === "TRADE_CLOSED") marks.push({ time: toT(t.exit_time), position: "inBar", color: "#e3b55a", shape: "circle", text: `${t.agent} ${t.exit_reason}` });
    });
    marks.sort((a, b) => a.time - b.time);
    try { s.setMarkers(marks); } catch (e) {}
    ch.timeScale().fitContent();
    S.charts.push(ch);
  } else el.innerHTML = `<div class="empty">봉 데이터 없음</div>`;
  $("#pfills").innerHTML = d.trades.length ? d.trades.map((t) => `<div class="ev" style="grid-template-columns:60px 1fr"><span class="t">${esc((t.time || t.exit_time || "").slice(11, 16))}</span><span><b>${esc(t.agent)}</b> ${esc(t.type)} ${esc(t.side)} ${t.price ? num(t.price, 4) : `${num(t.entry_price, 4)}→${num(t.exit_price, 4)} ${esc(t.exit_reason)} net ${sgn(t.net_usd)}`} <span class="badge virt">${esc(t.venue || "VIRTUAL")}</span></span></div>`).join("") : `<div class="muted">이 실행에서 ${esc(root)} 체결 없음</div>`;
}

/* ---------------------------------------------------------------- Conversations */
async function pageConversations() {
  const lg = $("#lgsel")?.value || "";
  const d = await api(`/api/conversations?${S.run ? "run=" + S.run : ""}${lg ? "&league=" + lg : ""}`);
  const dec = await api(`/api/decisions?${S.run ? "run=" + S.run : ""}`);
  const byAgent = {};
  dec.decisions.forEach((x) => {
    const a = x.decision.agent_id; byAgent[a] ||= { d: 0, self: 0, cite: 0, cross: 0 }; byAgent[a].d++;
    const ids = x.cited_message_ids || []; const other = ids.filter((m) => !m.endsWith("-" + a));
    if (ids.length > other.length) byAgent[a].self++;
    if (other.length) { byAgent[a].cite++; if ((x.decision.evidence_ids || []).includes(x.market_snapshot_id)) byAgent[a].cross++; }
  });
  const flagged = d.messages.filter((m) => (m.flags || []).length).length;
  $("#page").innerHTML = `<div class="toolbar">${runSelect()} <select id="lgsel"><option value="">두 리그</option><option value="M" ${lg === "M" ? "selected" : ""}>League M</option><option value="N" ${lg === "N" ? "selected" : ""}>League N</option></select>
    <span class="muted small">${esc(d.isolation)}</span></div>
    <div class="grid g21">${card(`메시지 ${d.messages.length}건 ${flagged ? `<span class="badge warnb">정책 필터 ${flagged}</span>` : ""}`, table(["ID", "발신", "수신", "R", "공개 시각", "메시지", "참고한 결정"], d.messages.map((m) => `<tr><td class="mono small">${esc(m.message_id)}</td><td class="mono">${esc(m.from)}</td><td>${esc(m.to)}</td><td>${m.round}</td><td class="mono small">${esc((m.published_at || "").slice(11, 16))}</td><td class="wrap">${esc(m.text)} ${(m.flags || []).map((f) => `<span class="badge bad">${esc(f)}</span>`).join("")}</td><td class="small">${(m.referenced_by || []).map((r) => `${esc(r.agent)}:${esc(r.action)}`).join(", ") || "-"}</td></tr>`)))}
      ${card("경쟁자 정보 활용", table(["Agent", "판단", "자기 메시지 인용", "경쟁자 메시지 인용", "시장 근거와 교차 확인"], Object.entries(byAgent).map(([a, v]) => `<tr><td class="mono">${a}</td><td>${v.d}</td><td>${v.self}</td><td>${v.cite}</td><td>${v.cross}</td></tr>`)) + `<div class="note">"교차 확인" = 메시지 ID와 시장 스냅샷 ID를 함께 근거로 제출한 판단 (프로그램 계산). 메시지는 해당 라운드의 모든 판단이 끝난 후 공개되어 다음 라운드부터 보입니다.</div>`)}</div>`;
  bindRunSelect(pageConversations);
  $("#lgsel").onchange = pageConversations;
}

/* ---------------------------------------------------------------- Memory */
async function pageMemory() {
  const agent = $("#agsel")?.value || S.memAgent || "M-A";
  S.memAgent = agent;
  const vers = await api(`/api/memory/${agent}`);
  const gens = vers.versions.map((v) => v.generation);
  let gen = S.memGen != null && gens.includes(S.memGen) ? S.memGen : gens.at(-1);
  S.memGen = gen;
  const d = await api(`/api/memory/${agent}/${gen}`);
  const chain = vers.versions.map((v) => {
    const reset = !vers.inherits && v.generation > 0;
    return `${v.generation > 0 ? `<span class="arrow">${vers.inherits ? "→" : "⟲"}</span>` : ""}<span class="node ${v.generation === gen ? "sel" : ""} ${reset ? "reset" : ""}" data-g="${v.generation}">gen_${String(v.generation).padStart(3, "0")} · ${esc((v.meta.validation_status || "").replace("VALID_WITH_FLAGS", "VALID*"))}</span>`;
  }).join("");
  const D = d.diff;
  const item = (cls, id, txt) => `<div class="mem-item ${cls}"><span class="mid">${id}</span>${linkRefs(esc(txt))}</div>`;
  const newItems = [...D.added.map((k) => item("added", k, D.new_items[k])), ...D.modified.map((k) => item("modified", k, D.new_items[k])), ...D.kept.map((k) => item("kept", k, D.new_items[k]))];
  const oldItems = [...D.deleted.map((k) => item("deleted", k, D.old_items[k])), ...D.modified.map((k) => item("kept", k, D.old_items[k]))];
  const m = d.meta;
  $("#page").innerHTML = `<div class="toolbar"><select id="agsel">${S.meta.agents.map((a) => `<option ${a.id === agent ? "selected" : ""}>${a.id}</option>`).join("")}</select> ${lgBadge(vers.league)}
    <span class="muted small">${vers.inherits ? "다음 세대는 최신 검증 메모리만 계승합니다." : "No-Memory: 작성된 메모리는 관리자 평가용으로만 보존되고, 다음 세대는 빈 memory_gen_000에서 시작합니다."}</span></div>
    ${card("세대 체인", `<div class="chain">${chain}</div>`)}
    <div class="grid g4" style="margin-top:12px">${kpi("추가", D.added.length, "새 MEM 항목")}${kpi("수정", D.modified.length, "같은 ID, 내용 변경")}${kpi("삭제", D.deleted.length, "이전 세대에만 존재")}${kpi("유지", D.kept.length, `가설 표현 ${D.hypotheses.length}개`)}</div>
    <div class="grid g2" style="margin-top:12px">
      ${card(`memory_gen_${String(gen).padStart(3, "0")}.md <span class="badge">${m.token_count ?? "-"} tokens</span>`, `<div class="small muted" style="margin-bottom:6px">비교 기준: gen_${String(d.diff_base_generation).padStart(3, "0")} · 상태 ${esc(m.validation_status)} · ${esc(m.model || "")} · ${esc(m.prompt_version || "")} · parent ${esc((m.parent_memory_sha256 || "").slice(0, 10))} → ${esc((m.memory_sha256 || "").slice(0, 10))}</div>${newItems.join("") || `<pre class="memtext">${esc(d.text)}</pre>`}`)}
      ${card("이전 세대 대비 삭제 / 수정 전 항목", oldItems.join("") || `<div class="muted">없음</div>`)}</div>
    <div class="grid g21" style="margin-top:12px">
      ${card("Git Diff 형식", `<div class="udiff">${D.unified.map((l) => `<span class="${l.startsWith("+") ? "a" : l.startsWith("-") ? "d" : l.startsWith("@@") ? "h" : ""}">${esc(l)}</span>`).join("\n") || "(변경 없음)"}</div>`)}
      ${card("참조 기록 검증", `<div class="small">참조 ${d.references.length} · 실제 기록과 연결 ${Object.keys(d.resolved).length} · <span class="${d.unresolved.length ? "warn" : ""}">존재하지 않는 참조 ${d.unresolved.length}</span></div>
        <div id="refdetail" class="code" style="margin-top:8px">참조 ID를 클릭하면 실제 거래/판단/대화 기록을 표시합니다.</div>
        <div class="small" style="margin-top:8px">${d.unresolved.map((r) => `<span class="badge bad">${esc(r)}</span>`).join(" ")}</div>
        <div class="note">플래그: ${esc((m.validation?.flags || []).join("; ") || "없음")}. 잘못된 투자 해석은 자동으로 수정하지 않습니다 (연구 대상).</div>`)}</div>
    ${card("원문", `<pre class="memtext">${esc(d.text)}</pre>`, "")}`;
  $("#agsel").onchange = () => { S.memGen = null; pageMemory(); };
  document.querySelectorAll(".chain .node").forEach((n) => n.onclick = () => { S.memGen = +n.dataset.g; pageMemory(); });
  document.querySelectorAll(".ref").forEach((r) => r.onclick = () => { const x = d.resolved[r.dataset.ref]; $("#refdetail").textContent = x ? `${r.dataset.ref}\n${JSON.stringify(x, null, 2)}` : `${r.dataset.ref}\n기록에서 찾을 수 없음 (존재하지 않는 참조)`; });
}
function linkRefs(html) { return html.replace(/\b((?:DEC|TRD|MSG|ORD)-[A-Za-z0-9-]{3,60}|MKT-[A-Za-z0-9]+-[0-9a-f]{8})\b/g, (m) => `<span class="ref" data-ref="${m}">${m}</span>`); }

/* ---------------------------------------------------------------- Trades & decisions */
async function pageTrades() {
  const ag = $("#tagsel")?.value || "";
  const [dec, tr] = await Promise.all([api(`/api/decisions?${S.run ? "run=" + S.run : ""}${ag ? "&agent=" + ag : ""}`), api(`/api/trades?${S.run ? "run=" + S.run : ""}${ag ? "&agent=" + ag : ""}`)]);
  const trows = tr.trades.map((t) => `<tr><td class="mono">${esc(t.agent)}</td><td>G${t.generation}</td><td class="mono small">${esc(t.trade_id)}</td><td>${esc(t.product)}</td><td class="mono">${esc(t.contract)}</td><td>${esc(t.side)}</td><td>${t.qty}</td>
    <td class="mono small">${esc((t.entry_time || "").slice(11, 16))} ${num(t.entry_price, 4)}</td><td class="mono small">${esc((t.exit_time || "").slice(11, 16))} ${num(t.exit_price, 4)}</td><td>${sgn(t.gross_usd)}</td><td class="mono">${num(t.fees_usd)}</td><td>${sgn(t.net_usd)}</td><td>${esc(t.exit_reason)}</td><td class="mono small">${esc(t.decision_id)}</td><td><span class="badge virt">VIRTUAL</span></td></tr>`);
  const drows = dec.decisions.slice().reverse().map((x) => { const d = x.decision; return `<tr><td class="mono">${esc(d.agent_id)}</td><td>G${x.generation}</td><td class="mono small">${esc(x.round_time)}</td><td><b>${esc(d.action)}</b></td><td>${esc(x.intent?.product || d.product || "")}</td><td class="mono small">${esc(x.intent?.contract || "")}</td><td>${d.quantity ?? 0}</td>
    <td class="mono small">${d.stop_loss != null ? num(d.stop_loss, 4) : "-"} / ${d.take_profit != null ? num(d.take_profit, 4) : "-"}</td><td><span class="badge ${x.status === "APPROVED" ? "ok" : "bad"}">${esc(x.status)}</span> <span class="small">${esc((x.reject_reasons || []).join(", "))}</span></td>
    <td class="wrap small">${esc(d.reason_summary)}</td><td class="small mono">${esc((x.used_memory_ids || []).join(", ") || "-")}</td><td class="small mono">${esc(x.order_id || "-")}</td><td>${x.llm?.fallback ? `<span class="badge warnb">FALLBACK</span>` : ""}</td></tr>`; });
  $("#page").innerHTML = `<div class="toolbar">${runSelect()} <select id="tagsel"><option value="">모든 에이전트</option>${S.meta.agents.map((a) => `<option ${a.id === ag ? "selected" : ""}>${a.id}</option>`).join("")}</select>
    <span class="muted small">실패한 거래와 거절된 판단도 삭제하지 않고 표시합니다.</span></div>
    ${card(`거래 ${tr.trades.length}건 (가상 실행)`, table(["Agent", "Gen", "Trade", "상품", "월물", "방향", "수량", "진입", "청산", "Gross", "비용", "Net", "청산 사유", "결정", "구분"], trows))}
    ${tr.nh_demo_orders?.length ? card(`NH DEMO 주문 원장 (${tr.nh_demo_orders.length})`, table(["시각", "내부 ID", "상태", "상세"], tr.nh_demo_orders.map((o) => `<tr><td class="mono small">${esc((o.logged_at || "").slice(11, 19))}</td><td class="mono small">${esc(o.internal_id)}</td><td>${esc(o.state)}</td><td class="small wrap">${esc(JSON.stringify(Object.fromEntries(Object.entries(o).filter(([k]) => !["seq", "sha256", "prev_sha256", "logged_at", "internal_id", "state"].includes(k)))))}</td></tr>`))) : ""}
    <div style="margin-top:12px">${card(`판단 ${dec.decisions.length}건 (NO_TRADE · HOLD · 거절 포함)`, table(["Agent", "Gen", "시각", "행동", "상품", "월물", "수량", "SL / TP", "검증", "판단 근거 (모델 작성)", "사용 메모리", "주문", ""], drows))}</div>`;
  bindRunSelect(pageTrades);
  $("#tagsel").onchange = pageTrades;
}

/* ---------------------------------------------------------------- Experiments */
async function pageExperiments() {
  const m = await api("/api/experiments");
  const g = m.per_generation;
  const rows = g.map((x) => `<tr><td>G${x.generation}</td><td>${esc(x.day)}</td><td>${esc(x.mode)}</td><td>${lgBadge(x.league)}</td><td>${sgn(x.net_pnl)}</td><td>${sgn(x.gross_pnl)}</td><td class="mono">${num(x.fees)}</td><td>${x.trades}</td><td class="mono">${num(x.win_rate, 3)}</td><td class="mono">${num(x.max_drawdown)}</td>
    <td class="mono">${num(x.no_trade_share, 3)}</td><td class="mono">${num(x.rejection_rate, 3)}</td><td class="mono">${x.reservation_success_rate == null ? "-" : num(x.reservation_success_rate, 3)}</td><td class="mono">${num(x.competitor_info_use_rate, 3)}</td><td class="mono">${x.competitor_info_cross_check_rate == null ? "-" : num(x.competitor_info_cross_check_rate, 3)}</td><td class="mono">${num(x.memory_use_rate, 3)}</td><td class="mono">${num(x.strategy_entropy_bits, 3)}</td><td>${x.fallbacks}</td></tr>`);
  const rep = Object.entries(m.repeats).map(([a, r]) => `<tr><td class="mono">${a}</td><td>${lgBadge(r.league)}</td><td>${r.repeat_losing_setup}/${r.entries}</td><td class="mono">${num(r.repeat_loss_rate, 3)}</td><td>${r.repeat_rejection}/${r.rejections}</td><td class="mono">${num(r.repeat_rejection_rate, 3)}</td></tr>`);
  const mem = Object.entries(m.memory).flatMap(([a, v]) => v.versions.filter((x) => x.generation > 0).map((x) => `<tr><td class="mono">${a}</td><td>${lgBadge(v.league)}</td><td>G${x.generation}</td><td>${esc(x.status)}</td><td>${x.tokens ?? "-"}</td><td>${x.items}</td><td>${x.added ?? "-"} / ${x.modified ?? "-"} / ${x.deleted ?? "-"} / ${x.kept ?? "-"}</td><td>${x.fact_check.valid_references}/${x.fact_check.references}</td><td>${x.fact_check.outcome_claims_consistent}/${x.fact_check.outcome_claims_checked}</td><td>${x.contradicted_items_corrected_next ?? "-"}</td><td>${x.absolute_rule_phrasing}</td></tr>`));
  const tot = m.league_totals.map((t) => `<tr><td>${esc(t.mode)}</td><td>${lgBadge(t.league)}</td><td>${t.generations}</td><td>${sgn(t.net_pnl)}</td><td>${sgn(t.gross_pnl)}</td><td class="mono">${num(t.fees)}</td><td>${t.trades}</td></tr>`);
  const R = m.replicates;
  const repRows = R ? R.m_minus_n.map((d) => `<tr><td>${esc(d.replicate)}</td><td>G${d.generation}</td><td>${sgn(d.m_minus_n)}</td><td>${d.m_trades}</td><td>${d.n_trades}</td><td class="mono">${num(d.m_entry_rej, 3)}</td><td class="mono">${num(d.n_entry_rej, 3)}</td><td>${d.generation === 1 ? `<span class="badge">기준선</span>` : ""}</td></tr>`) : [];
  $("#page").innerHTML = `<div class="note">${esc(m.statistics_note)} Replay(과거 데이터)와 Live(실시간) 결과는 분리해 표시합니다.</div>
    ${card("리그 합계 (r1)", table(["모드", "리그", "세대 수", "순손익", "Gross", "비용", "거래"], tot))}
    ${R ? `<div style="margin-top:12px">${card(`Replay 반복 실행 (r1 + 독립 시드 r2, r3): M − N 순손익`, table(["반복", "세대", "M − N", "M 거래", "N 거래", "M 진입 거절률", "N 진입 거절률", ""], repRows) + `<div class="note">비교 가능 셀(G≥2) ${R.comparable_cells}개 중 M 우위 ${R.m_better_cells}, N 우위 ${R.n_better_cells}, 동률 ${R.tied_cells}. ${esc(R.note)}</div>`)}</div>` : ""}
    <div style="margin-top:12px">${card("세대 × 리그 지표", table(["Gen", "날짜", "모드", "리그", "순손익", "Gross", "비용", "거래", "승률", "최대낙폭", "관망 비율", "거절률", "선점 성공률", "경쟁자 정보 인용률", "교차 확인률", "메모리 인용률", "전략 엔트로피", "Fallback"], rows))}</div>
    <div class="grid g2" style="margin-top:12px">${card("동일 실수 반복 (이전 세대 대비)", table(["Agent", "리그", "손실 셋업 반복/진입", "비율", "거절 사유 반복/거절", "비율"], rep) + `<div class="note">손실 셋업 = 이전 세대에서 손실로 끝난 (상품, 방향) 조합을 다시 진입한 경우.</div>`)}
      ${card("메모리 품질 (프로그램 계산, Human Gold 아님)", table(["Agent", "리그", "Gen", "상태", "토큰", "항목", "추가/수정/삭제/유지", "유효 참조", "결과 서술 일치", "모순 항목 다음 세대 수정", "단정 표현"], mem))}</div>`;
}

/* ---------------------------------------------------------------- System */
async function pageSystem() {
  const s = await api("/api/system");
  const r = s.risk;
  const nh = s.nh_check;
  const ap = s.approval_today;
  const errs = s.errors.slice().reverse().slice(0, 120).map((e) => `<tr><td class="mono small">${esc((e.logged_at || "").slice(5, 19))}</td><td class="small">${esc(e.run_id)}</td><td>${esc(e.kind)}</td><td class="mono">${esc(e.agent || "")}</td><td class="small wrap">${esc((e.detail || "").slice(0, 200))}</td><td class="small">${esc(e.recovery)}</td></tr>`);
  const ledger = s.llm_ledger.groups.map((g) => `<tr><td>${esc(g.provider)}</td><td class="mono small">${esc(g.model)}</td><td>${esc(g.purpose)}</td><td>${g.calls}</td><td>${g.ok}</td><td class="mono">${g.prompt_tokens.toLocaleString()}</td><td class="mono">${g.output_tokens.toLocaleString()}</td><td class="mono">${num(g.cost_usd, 4)}</td><td class="mono">${num(g.latency_s / Math.max(1, g.calls), 2)}s</td></tr>`);
  const lit = [
    ["Park et al., 2023", "Generative Agents: Interactive Simulacra of Human Behavior (UIST 2023)", "기억 스트림·반성(reflection)"],
    ["Shinn et al., 2023", "Reflexion: Language Agents with Verbal Reinforcement Learning (NeurIPS 2023)", "언어적 자기 피드백 메모리"],
    ["Zhao et al., 2024", "ExpeL: LLM Agents Are Experiential Learners (AAAI 2024)", "경험에서 통찰 추출"],
    ["Packer et al., 2023", "MemGPT: Towards LLMs as Operating Systems", "에이전트가 관리하는 계층 메모리"],
    ["Yu et al., 2023", "FinMem: A Performance-Enhanced LLM Trading Agent with Layered Memory and Character Design", "금융 거래 에이전트 메모리"],
    ["Li et al., 2023", "TradingGPT: Multi-Agent System with Layered Memory and Distinct Characters", "다중 에이전트 거래 · 메모리"],
    ["Xiao et al., 2024", "TradingAgents: Multi-Agents LLM Financial Trading Framework", "역할 분담형 다중 에이전트 거래"],
  ];
  $("#page").innerHTML = `
    <div class="grid g4">${kpi("실행 모드", esc(s.active_state?.mode || "-"), esc(s.mode_default))}${kpi("NH API", nh ? esc(nh.auth) : "-", nh ? `점검 ${esc(nh.checked_at)} · 주문 ${nh.orders_sent}건` : "점검 기록 없음")}
      ${kpi("주문 차단", ap.exists ? "승인 파일 존재" : "BLOCKED", ap.exists ? esc(JSON.stringify({ agent: ap.content.agent, window: ap.content.window })) : "오늘 날짜 DEMO 승인 없음 → NH 주문 불가")}
      ${kpi("STOP / KILL", `${s.stop_flag ? "STOP" : "-"} / ${s.kill_flag ? "KILL" : "-"}`, "runtime 플래그")}</div>
    <div class="grid g2" style="margin-top:12px">
      ${card("위험 제한 (서버 측, LLM·메모리로 변경 불가)", `<div class="kv"><span class="k">최대 포지션</span><span>${r.max_position_contracts} 계약</span><span class="k">일일 신규 진입</span><span>${r.max_new_entries_per_day} 회</span><span class="k">거래당 최대 손실</span><span>$${r.max_trade_loss_usd} (손절 필수)</span><span class="k">일일 손실 한도</span><span>${esc(r.daily_loss_rule)}</span><span class="k">신규 진입 종료</span><span>${esc(s.session.no_new_entry)} KST</span><span class="k">청산 절차</span><span>${esc(s.session.flatten)} KST</span><span class="k">최대 스프레드</span><span>${r.max_spread_ticks} ticks</span><span class="k">시세 최대 지연</span><span>${r.max_quote_age_seconds}s</span><span class="k">물타기·마틴게일</span><span>금지</span></div>`)}
      ${card("긴급 정지 (안전 방향만 가능)", `<div class="ctrl"><p class="small muted">웹사이트에서는 주문을 활성화할 수 없습니다. DEMO 승인은 CLI(approve-demo)에서 확인 문구를 직접 입력해야 합니다.</p>
        <button id="b-stop">신규 진입 중단 (STOP)</button> <button class="danger" id="b-kill">모든 에이전트 중단 (KILL)</button> <button class="danger" id="b-flat">NH DEMO 포지션 청산 요청</button>
        <div id="ctrlmsg" class="note"></div></div>
        <div class="kv" style="margin-top:8px"><span class="k">미체결 / 포지션</span><span>${esc(JSON.stringify(nh?.account ? { open_positions: nh.account.open_positions, pending_orders: nh.account.pending_orders, flat: nh.account.flat } : {}))}</span><span class="k">DEMO 원장</span><span>${s.nh_demo_orders.length}건</span></div>`)}</div>
    <div class="grid g2" style="margin-top:12px">
      ${card("모델 · 비용 원장", `<div class="kv"><span class="k">모델</span><span>${esc(s.model.name)} (${esc(s.model.family)})</span><span class="k">설정</span><span>temperature ${s.model.temperature} · top_p ${s.model.top_p} · ${esc(s.model.reasoning)} · ctx ${s.model.num_ctx} · 결정 출력 ≤${s.model.decision_max_output_tokens}</span><span class="k">유료 API</span><span>${s.llm_policy.paid_calls_allowed ? "허용" : "비활성 (로컬 모델만)"} · 총 비용 $${num(s.llm_ledger.total_cost_usd, 4)}</span></div>` + table(["provider", "model", "용도", "호출", "성공", "입력 토큰", "출력 토큰", "비용", "평균 지연"], ledger))}
      ${card("계좌 점검 (최근 NH 읽기 전용)", nh ? `<div class="kv"><span class="k">시각</span><span>${esc(nh.checked_at)}</span><span class="k">환경</span><span>${esc(nh.environment)}</span><span class="k">예수금 (USD)</span><span>${num(nh.account?.deposit?.dps_aset_amt)}</span><span class="k">주문가능</span><span>${num(nh.account?.deposit?.ord_psb_amt)}</span><span class="k">포지션 / 미체결</span><span>${nh.account?.open_positions} / ${nh.account?.pending_orders}</span><span class="k">상품</span><span>${esc(Object.entries(nh.roots || {}).map(([k, v]) => `${k}:${v.contract || v.status}`).join(" · "))}</span></div>` : `<div class="muted">없음</div>`)}</div>
    <div style="margin-top:12px">${card(`오류 로그 (${s.errors.length})`, `<div class="scroll">${table(["시각", "실행", "종류", "Agent", "상세", "복구"], errs)}</div>`)}</div>
    <div class="grid g2" style="margin-top:12px">
      ${card("연구 프로토콜", `<div class="kv"><span class="k">실험 ID</span><span>${esc(S.meta.experiment)} · config ${esc(s.config_hash)}</span><span class="k">리그</span><span>M (최신 메모리만 계승) / N (매 세대 빈 메모리) — 동일 모델·자본·데이터·규칙·판단 기회</span><span class="k">초기 자본</span><span>$${num(S.meta.capital.initial_usd, 0)} (연구용 가정)</span><span class="k">판단 라운드</span><span>${esc(S.meta.session.rounds.join(", "))} KST</span><span class="k">NH DEMO 지정</span><span>${esc(S.meta.nh_demo.designated_agent)} — ${esc(S.meta.nh_demo.designation_rule)}</span><span class="k">Git</span><span class="mono">${esc(s.git || "-")}</span><span class="k">테스트</span><span>${s.tests ? esc(`${s.tests.passed} passed / ${s.tests.failed} failed · ${s.tests.at}`) : "기록 없음"}</span></div>`)}
      ${card("선행연구 (제목·연도만, 상세 주장 없음)", table(["저자·연도", "제목", "관련성"], lit.map((x) => `<tr><td class="small">${esc(x[0])}</td><td class="small">${esc(x[1])}</td><td class="small">${esc(x[2])}</td></tr>`)))}</div>`;
  const post = async (a, body) => { try { const r = await fetch(`/api/control/${a}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }); const j = await r.json(); $("#ctrlmsg").textContent = JSON.stringify(j); } catch (e) { $("#ctrlmsg").textContent = String(e); } };
  $("#b-stop").onclick = () => post("stop");
  $("#b-kill").onclick = () => { const c = prompt("모든 에이전트를 중단하려면 정확히 입력: STOP ALL AGENTS"); if (c) post("kill", { confirm: c }); };
  $("#b-flat").onclick = () => { const c = prompt("NH DEMO 포지션 청산을 요청하려면 정확히 입력: FLATTEN DEMO POSITION"); if (c) post("flatten", { confirm: c }); };
}

/* ---------------------------------------------------------------- router + SSE */
const PAGES = { overview: pageOverview, arena: pageArena, market: pageMarket, conversations: pageConversations, memory: pageMemory, trades: pageTrades, experiments: pageExperiments, system: pageSystem };
async function route() {
  const p = (location.hash || "#overview").slice(1).split("?")[0];
  S.page = PAGES[p] ? p : "overview";
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.p === S.page));
  $("#ptitle").textContent = TITLES[S.page][0];
  $("#psub").textContent = TITLES[S.page][1];
  clearCharts();
  try { await refreshRuns(); await PAGES[S.page](); }
  catch (e) { $("#page").innerHTML = `<div class="empty">데이터를 불러오지 못했습니다: ${esc(e.message)}</div>`; console.warn(e); }
}
function connectSSE() {
  if (S.es) S.es.close();
  S.es = new EventSource("/api/stream");
  S.es.onopen = () => $("#livedot").classList.add("on");
  S.es.onerror = () => $("#livedot").classList.remove("on");
  let pending = null;
  S.es.addEventListener("league", (m) => {
    const e = JSON.parse(m.data);
    const feed = $("#feed");
    if (feed && S.page === "arena" && e.run_id === S.run) feed.insertAdjacentHTML("afterbegin", feedRow(e));
    if (["arena", "overview"].includes(S.page) && e.run_id === S.run && ["EXECUTION", "DECISION", "LIFECYCLE"].includes(e.category)) {
      clearTimeout(pending); pending = setTimeout(() => { if (S.page === "arena") pageArena(); else if (S.page === "overview") pageOverview(); }, 1500);
    }
  });
}
async function boot() {
  S.meta = await api("/api/meta");
  const sys = await api("/api/system");
  $("#envtag").innerHTML = `NH 환경: <b>DEMO 전용</b> · REAL 주문 경로 없음<br>${sys.approval_today.exists ? "오늘 DEMO 승인 파일 있음" : "NH DEMO 주문 비활성 (승인 없음)"}${sys.stop_flag ? "<br>STOP 플래그 ON" : ""}`;
  setInterval(() => { $("#clock").textContent = new Date().toLocaleTimeString("ko-KR", { timeZone: "Asia/Seoul", hour12: false }) + " KST"; }, 1000);
  window.addEventListener("hashchange", route);
  connectSSE();
  route();
}
boot();
