'use strict';
/* PECO Risk Explorer — Week 06. 읽기 전용: 이 화면은 GET 요청만 보내며 주문 기능이 없다. */
const S = {
  meta: null, status: null, page: 'live', dataset: null, date: null, asOf: null, eventId: null, tradeId: null,
  capture: false, day: null, backtest: null, calibration: null, gallery: null, playing: null, speed: 1,
  filters: { noisy: false, cats: new Set(['info', 'pass', 'blocked', 'risk', 'error', 'fill']), session: '', trade: '', type: '' },
  risk: { sample: 'full', mode: 'independent' }, galleryFilter: 'ALL', loadSeq: 0,
};
const $ = (sel, el = document) => el.querySelector(sel);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const KST_OFF = 9 * 3600e3;
const tms = iso => iso ? Date.parse(iso) : null;
function kst(iso, mode = 'full') {
  if (!iso) return '—';
  const d = new Date(tms(iso) + KST_OFF); const p = n => String(n).padStart(2, '0');
  const date = `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}`;
  const time = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}`;
  if (mode === 'time') return time;
  if (mode === 'hm') return time.slice(0, 5);
  return `${date} ${time} KST`;
}
const num = (v, d = 1) => (v === null || v === undefined || v === '' || isNaN(+v)) ? '—' : (+v).toFixed(d);
const price = v => num(v, 1);
function usd(v, d = 0) {
  if (v === null || v === undefined || v === '' || isNaN(+v)) return '—';
  const x = +v; const s = Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  return (x > 0 ? '+$' : x < 0 ? '−$' : '$') + s;
}
const sgn = v => (v === null || v === undefined || isNaN(+v)) ? '' : (+v > 0 ? 'pos' : +v < 0 ? 'neg' : '');
const tk = v => (v === null || v === undefined) ? '—' : `${v}틱`;
const secs = v => { if (v === null || v === undefined) return '—'; const a = Math.abs(v); if (a < 60) return `${v.toFixed(a < 10 ? 2 : 1)}초`; const m = Math.floor(a / 60), s = Math.round(a % 60); return `${v < 0 ? '-' : ''}${m}분 ${s}초`; };
const badge = (text, cls = '') => `<span class="badge ${cls}">${esc(text)}</span>`;
const evb = e => badge({ RAW_LOG: '원본 로그', LEDGER: '체결 원장', REPORT_DERIVED: 'REPORT_DERIVED', DERIVED: '계산값', OBSERVATION: '관측 계측', TEST_FIXTURE: 'TEST FIXTURE' }[e] || e || '미확인', 'ev-' + (e || 'UNK'));
const reasonKo = r => ({ STOP_LOSS: 'ATR 손절', TAKE_PROFIT: 'ATR 익절', TIME_EXIT: '시간 청산', PROCESS_SHUTDOWN_EXIT: '종료 청산', MANUAL_CLOSE: '수동 청산' }[r] || r || '—');
const reasonB = r => r ? badge(reasonKo(r), 'rs-' + r) : '—';
const sideKo = s => s === 'LONG' ? '<span class="long">LONG 매수</span>' : s === 'SHORT' ? '<span class="short">SHORT 매도</span>' : '—';

async function api(path) {
  const r = await fetch(path, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${path} → ${r.status}`);
  return r.json();
}

/* ---------- 라우팅 ---------- */
function readHash() {
  const [p, q] = (location.hash.replace(/^#\/?/, '') || 'live').split('?');
  const u = new URLSearchParams(q || '');
  S.page = ['live', 'decisions', 'risk', 'audit', 'gallery'].includes(p) ? p : 'live';
  S.dataset = u.get('dataset') || S.dataset || (S.meta && S.meta.datasets[0].key);
  S.date = u.get('date') || S.date || (S.meta && S.meta.default_date);
  S.eventId = u.get('event') || null;
  S.tradeId = u.get('trade') || null;
  S.asOf = u.get('as_of') || null;
  S.capture = u.get('capture') === '1';
}
function hashFor(over = {}) {
  const o = { page: S.page, dataset: S.dataset, date: S.date, event: S.eventId, trade: S.tradeId, as_of: S.asOf, ...over };
  const u = new URLSearchParams();
  for (const k of ['dataset', 'date', 'event', 'trade', 'as_of']) if (o[k]) u.set(k, o[k]);
  if (S.capture && over.capture !== false) u.set('capture', '1');
  return `#/${o.page}?${u.toString()}`;
}
function go(over) { const h = hashFor(over); if (location.hash !== h) location.hash = h; else route(); }

/* ---------- 데이터 ---------- */
async function loadDay() {
  const seq = ++S.loadSeq;
  const q = new URLSearchParams({ dataset: S.dataset, date: S.date, noisy: '1' });
  if (S.asOf) q.set('as_of', S.asOf);
  const day = await api('/api/day?' + q);
  if (seq === S.loadSeq) S.day = day;
  return day;
}
async function loadStatus() {
  try { S.status = await api(`/api/status?dataset=${encodeURIComponent(S.dataset || '')}&date=${encodeURIComponent(S.date || '')}`); renderStatus(); }
  catch (e) { S.status = null; $('#modeChip').textContent = 'SERVER ERROR'; }
}
let fullDayCache = { key: null, day: null };
async function fullDay() { // 재생 탐색용(미래 포함) — 이벤트 목록만 사용하고 화면 수치에는 쓰지 않는다
  const key = `${S.dataset}|${S.date}`;
  if (fullDayCache.key === key && fullDayCache.at > Date.now() - 4000) return fullDayCache.day;
  const day = await api(`/api/day?dataset=${encodeURIComponent(S.dataset)}&date=${encodeURIComponent(S.date)}&noisy=1`);
  fullDayCache = { key, day, at: Date.now() };
  return day;
}

function renderStatus() {
  const st = S.status; if (!st) return;
  const chip = $('#modeChip'); chip.textContent = st.label; chip.className = 'chip mode ' + st.tone;
  const eng = st.engine || {};
  const engTxt = st.mode !== 'live' ? '관측 대상 아님' : eng.running === null ? 'UNKNOWN' : eng.running ? `실행 중 PID ${eng.processes.map(p => p.pid).join(',')} (${eng.processes.map(p => p.mode).join(',')})` : '실행 중 아님';
  const engCls = st.mode !== 'live' ? '' : eng.running ? 'okc' : 'badc';
  const age = st.data_age_s;
  const fresh = st.mode !== 'live' ? '재생 데이터' : age === null ? '수신 기록 없음' : `${secs(age)} 전 (한계 ${st.freshness_threshold_s}s)`;
  const freshCls = st.mode !== 'live' ? '' : age !== null && age <= st.freshness_threshold_s ? 'okc' : 'warnc';
  const ref = S.asOf ? '재생 기준 ' + kst(S.asOf) : '현재 ' + kst(st.now_utc);
  $('#statusGrid').innerHTML = [
    ['운영 모드', `${st.label} · ${st.source_mode}`, ''],
    [S.asOf ? '재생 기준 시각' : '현재 시각(KST)', ref.replace(/^(재생 기준|현재) /, ''), ''],
    ['모델', `XGBoost ${(st.model.model_sha256 || '').slice(0, 10)}… θ=${st.model.threshold}`, ''],
    ['마지막 데이터 수신', kst(st.last_data_utc), ''],
    ['데이터 신선도', fresh, freshCls],
    ['거래 엔진 관측', engTxt, engCls],
  ].map(([k, v, c]) => `<div><span class="k">${esc(k)}</span><span class="v ${c}">${esc(v)}</span></div>`).join('');
}

/* ---------- 재생 막대 ---------- */
function renderReplayBar() {
  const bar = $('#replayBar');
  if (S.page === 'risk' || S.page === 'gallery') { bar.innerHTML = `<span class="muted small">${S.page === 'risk' ? '백테스트·배수 산정 결과(실제 모의매매와 별도 통계)' : '자동 캡처 증빙'}</span>`; return; }
  const ds = S.meta.datasets;
  const dsSel = `<select id="dsSel">${ds.map(d => `<option value="${d.key}" ${d.key === S.dataset ? 'selected' : ''}>${esc(d.label)}</option>`).join('')}</select>`;
  const dates = (ds.find(d => d.key === S.dataset) || ds[0]).dates.slice();
  if (S.date && !dates.includes(S.date)) dates.push(S.date);
  dates.sort();
  const dateSel = `<select id="dateSel">${dates.map(d => `<option ${d === S.date ? 'selected' : ''}>${d}</option>`).join('')}</select>`;
  const latest = !S.asOf;
  bar.innerHTML = `<label>데이터셋</label>${dsSel}<label>날짜</label>${dateSel}<span class="sep"></span>
    <button class="btn" id="tPrev">◀ 이전 거래</button><button class="btn" id="tNext">다음 거래 ▶</button>
    <button class="btn" id="ePrev">◁ 이전 이벤트</button><button class="btn" id="eNext">다음 이벤트 ▷</button>
    <button class="btn ${S.playing ? 'on' : ''}" id="play">${S.playing ? '❚❚ 일시정지' : '▶ 재생'}</button>
    <select id="speed">${[0.5, 1, 2, 4, 8].map(s => `<option value="${s}" ${s === S.speed ? 'selected' : ''}>${s}× (이벤트/초)</option>`).join('')}</select>
    <span class="sep"></span><span class="asof ${latest ? 'latest' : ''}">${latest ? (S.meta.mode === 'live' ? '실시간 최신' : '전체 기간(최종)') : '재생 기준 ' + kst(S.asOf)}</span>
    <button class="btn" id="latest" ${latest ? 'disabled' : ''}>최신으로</button>
    <button class="btn" id="share">URL 복사</button>
    <button class="btn" id="capcmd" ${S.eventId ? '' : 'disabled'}>선택 이벤트 캡처 명령 복사</button>
    <span class="grow"></span><span class="muted small" id="barMsg"></span>`;
  $('#dsSel').onchange = e => go({ dataset: e.target.value, date: null, event: null, trade: null, as_of: null });
  $('#dateSel').onchange = e => go({ date: e.target.value, event: null, trade: null, as_of: null });
  $('#latest').onclick = () => go({ as_of: null, event: null });
  $('#share').onclick = () => copy(location.href, 'URL을 복사했습니다');
  $('#capcmd').onclick = () => copy(`python -X utf8 -m week06.explorer.capture --url ${location.origin} --mode replay --dataset ${S.dataset} --date ${S.date} --event ${S.eventId}`, '캡처 명령을 복사했습니다');
  $('#speed').onchange = e => { S.speed = +e.target.value; if (S.playing) { stopPlay(); startPlay(); } };
  $('#play').onclick = () => S.playing ? (stopPlay(), renderReplayBar()) : startPlay();
  $('#ePrev').onclick = () => stepEvent(-1); $('#eNext').onclick = () => stepEvent(1);
  $('#tPrev').onclick = () => stepTrade(-1); $('#tNext').onclick = () => stepTrade(1);
}
function copy(text, msg) { navigator.clipboard?.writeText(text).then(() => { const m = $('#barMsg'); if (m) m.textContent = msg; }).catch(() => prompt('복사', text)); }
async function stepEvent(dir) {
  const day = await fullDay();
  const evs = day.events.filter(e => !e.noisy && e.event_time_utc);
  if (!evs.length) return;
  let i = evs.findIndex(e => e.event_id === S.eventId);
  if (i < 0) { const cut = S.asOf ? tms(S.asOf) : Infinity; i = dir > 0 ? evs.findIndex(e => tms(e.event_time_utc) > cut) - 1 : evs.filter(e => tms(e.event_time_utc) <= cut).length; if (dir > 0 && i < -1) i = evs.length; }
  const j = Math.max(0, Math.min(evs.length - 1, i + dir));
  const e = evs[j]; go({ event: e.event_id, as_of: e.event_time_utc, trade: e.trade_id && !String(e.trade_id).startsWith('UNRESOLVED') ? e.trade_id : S.tradeId });
  return j < evs.length - 1;
}
async function stepTrade(dir) {
  const day = await fullDay();
  const trades = day.trades.filter(t => t.entry_filled_at || t.decision_at).sort((a, b) => tms(a.entry_filled_at || a.decision_at) - tms(b.entry_filled_at || b.decision_at));
  if (!trades.length) return;
  let i = trades.findIndex(t => t.trade_id === S.tradeId);
  i = i < 0 ? (dir > 0 ? 0 : trades.length - 1) : Math.max(0, Math.min(trades.length - 1, i + dir));
  const t = trades[i];
  const ev = day.events.find(e => e.trade_id === t.trade_id && /ENTRY_FILL/.test(e.event_type)) || day.events.find(e => e.trade_id === t.trade_id);
  go({ trade: t.trade_id, event: ev ? ev.event_id : null, as_of: S.page === 'audit' ? null : (ev ? ev.event_time_utc : S.asOf) });
}
function startPlay() { S.playing = setInterval(async () => { const more = await stepEvent(1); if (!more) { stopPlay(); renderReplayBar(); } }, 1000 / S.speed); renderReplayBar(); }
function stopPlay() { if (S.playing) clearInterval(S.playing); S.playing = null; }

/* ---------- 공통 ---------- */
function tradeNo(day, tid) { const t = day.trades.find(x => x.trade_id === tid); return t && t.trade_no ? `#${t.trade_no}` : (tid && String(tid).startsWith('UNRESOLVED') ? 'UNRESOLVED' : ''); }
function eventSummary(e) {
  const p = e.event_payload || {};
  switch (e.event_type) {
    case 'SIGNAL': return `${p.side} · P(up)=${num(p.probability_up, 4)} · 기준가 ${price(p.reference_price)}${p.risk_plan ? ` · 손절 ${p.risk_plan.stop_ticks}틱/익절 ${p.risk_plan.target_ticks}틱` : ' · risk_plan 없음'}`;
    case 'ENTRY_REQUEST_DURABLE': return `진입 요청 영속 기록 · 신호 ${kst(p.decision_at, 'hm')}${p.risk_plan ? ` · ATR ${num(p.risk_plan.atr_ticks, 2)}틱` : ''}`;
    case 'ENTRY_ACKNOWLEDGED_NOT_FILLED': case 'EXIT_ACKNOWLEDGED_NOT_FILLED': return `접수(미체결) · 주문번호 ${p.order_id || '—'}`;
    case 'ENTRY_FILL_RECONCILED': return `진입 체결가 ${price(p.average_price)} · 손절 ${price(p.stop_price)} / 익절 ${price(p.target_price)}`;
    case 'EXIT_FILL_RECONCILED': return `청산 체결가 ${price(p.average_price)} · ${reasonKo(p.reason)} · ${usd((p.trade || {}).gross_pnl_usd)}`;
    case 'RISK_EXIT_TRIGGERED': return `${reasonKo(p.reason)} 발동 · ${p.side === 'LONG' ? '매수호가' : '매도호가'} ${price(p.trigger_price)} (손절 ${price(p.stop_price)} / 익절 ${price(p.target_price)})`;
    case 'EXIT_REQUEST_DURABLE': return `청산 요청 · 사유 ${reasonKo(p.reason)}`;
    case 'LEDGER_DECISION': return `${p.side} 판단(원장) · ${p.note}`;
    case 'LEDGER_ENTRY_FILL': return `진입 체결(원장) ${price(p.average_price)}`;
    case 'LEDGER_EXIT_FILL': return `청산 체결(원장) ${price(p.average_price)} · ${reasonKo(p.reason)} · ${usd(p.gross_pnl_usd)}`;
    case 'SIGNAL_SKIPPED_BUSY': return `보유·주문 중 신호 건너뜀${p.decision_at ? ' · 신호 ' + kst(p.decision_at, 'hm') : ''}${p.phase ? ' · ' + p.phase : ''}`;
    case 'STALE_QUOTE': case 'QUOTE_UNAVAILABLE': case 'RISK_ENTRY_BOOK_UNAVAILABLE': return `신규 진입 차단 · 시세 경과 ${num(p.quote_received_age_seconds, 1)}s / 호가 수신 ${kst(p.book_received_at, 'time')}`;
    case 'RISK_EXIT_BOOK_UNAVAILABLE': return `호가 감시 중단 · 시간 청산은 유지(청산 예정 ${kst(p.exit_due, 'hm')})`;
    case 'RISK_EXIT_MONITOR_READY': return '호가 감시 복구';
    case 'SCHEDULED': return `${p.mode} · ${kst(p.start_kst, 'hm')}~${kst(p.end_kst, 'hm')} · 마지막 진입 ${kst(p.last_entry_kst, 'hm')}`;
    case 'PROBE_COMPLETE': return `사전점검 완료 · model_ready=${p.model_ready} · stream_ready=${p.stream_ready} · 주문 ${p.orders_enabled ? '허용' : '없음'}`;
    case 'NH_API': return `${p.endpoint} · ${p.api_status} ${p.code || ''}`;
    case 'REPORT_SESSION_FLAT_CONFIRMED': return `세션 종료 확인(보고서) · 포지션 ${p.final_position} · 미체결 ${p.final_open_orders}`;
    case 'SIGNAL_DATA_WAIT': return `데이터 대기 · ${p.detail || ''}`;
    case 'SIGNAL_EXPIRED': return `신호 만료 · ${kst(p.decision_at, 'hm')}`;
    default: { const keys = Object.keys(p).filter(k => !['phase', 'position'].includes(k)).slice(0, 3); return keys.map(k => `${k}=${typeof p[k] === 'object' ? JSON.stringify(p[k]).slice(0, 40) : p[k]}`).join(' · ') || (p.phase ? `phase=${p.phase} position=${p.position}` : ''); }
  }
}
function catBadge(e) { return badge(e.event_type, 'cat-' + e.category); }
function datasetNote(day) {
  let html = '';
  if (day.dataset_note) html += `<div class="note warn">${esc(day.dataset_note)}</div>`;
  if (day.source_mode === 'TEST_FIXTURE') html += `<div class="note" style="border-left-color:var(--test);background:var(--testbg);color:#3b2370"><b>TEST FIXTURE</b> — 실제 거래 엔진 코드(TradingEngine)를 가짜 브로커로 구동한 테스트 데이터입니다. 실제 NH DEMO 주문·체결이 아닙니다.</div>`;
  const inv = day.inventory || {};
  if (!inv['runtime.jsonl'] && !inv['events.jsonl(root)'] && inv['trades.csv']) html += `<div class="note warn">이 날짜는 <b>체결 원장(trades.csv)만</b> 있습니다. runtime.jsonl · events.jsonl · state.json · NH 5분봉 원본이 없어 XGBoost 확률·특징·호가·주문 시각을 복원하지 않습니다. 보고서 값은 REPORT_DERIVED로 표시합니다.</div>`;
  return html;
}

/* ---------- 가격 차트 ---------- */
function chartWidth() {
  const main = document.querySelector('main');
  const inner = (main ? main.clientWidth : window.innerWidth) - 36;
  return Math.max(700, Math.round(inner - 420 - 12 - 2));
}
function priceChart(day, opts = {}) {
  const W = opts.w || chartWidth(), H = opts.h || 500, L = 58, R = 64, T = 14, B = 28;
  const bars = day.bars || [];
  const trades = day.trades.filter(t => t.entry_filled_at && t.entry_price);
  const lo = tms(day.date + 'T00:00:00+09:00');
  let xs = [], ys = [];
  for (const b of bars) { xs.push(tms(b.start_utc), tms(b.start_utc) + 300e3); ys.push(b.high, b.low); }
  for (const t of trades) { xs.push(tms(t.entry_filled_at)); if (t.exit_filled_at) xs.push(tms(t.exit_filled_at)); ys.push(+t.entry_price); if (t.exit_price) ys.push(+t.exit_price); if (t.stop_price) ys.push(+t.stop_price); if (t.target_price) ys.push(+t.target_price); if (t.trigger_price) ys.push(+t.trigger_price); }
  const obs = day.observations || [];
  for (const o of obs) { if (o.quote && o.quote.last) { xs.push(tms(o.time_utc)); ys.push(+o.quote.last); } }
  if (day.as_of) xs.push(tms(day.as_of));
  if (!xs.length) return `<div class="empty">표시할 시세·체결 원본이 없습니다.</div>`;
  let x0 = Math.min(...xs), x1 = Math.max(...xs);
  if (opts.focus) { x0 = Math.min(x0, opts.focus[0]); x1 = Math.max(x1, opts.focus[1]); }
  const pad = Math.max(5 * 60e3, (x1 - x0) * 0.03); x0 -= pad; x1 += pad;
  let y0 = Math.min(...ys), y1 = Math.max(...ys); const yp = Math.max(1, (y1 - y0) * 0.08); y0 -= yp; y1 += yp;
  const X = t => L + (t - x0) / (x1 - x0) * (W - L - R), Y = v => T + (y1 - v) / (y1 - y0) * (H - T - B);
  let g = '';
  const stepY = niceStep((y1 - y0) / 7);
  for (let v = Math.ceil(y0 / stepY) * stepY; v <= y1; v += stepY) g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#eef1f4"/><text x="${W - R + 6}" y="${Y(v) + 4}" font-size="11" fill="#7a8592" font-family="Consolas">${v.toFixed(1)}</text>`;
  const span = x1 - x0, stepX = [5, 10, 15, 30, 60, 120, 180][[5, 10, 15, 30, 60, 120, 180].findIndex(m => span / (m * 60e3) <= 14)] || 240;
  for (let t = Math.ceil(x0 / (stepX * 60e3)) * stepX * 60e3; t <= x1; t += stepX * 60e3) g += `<line x1="${X(t)}" x2="${X(t)}" y1="${T}" y2="${H - B}" stroke="#f2f4f7"/><text x="${X(t)}" y="${H - 9}" font-size="11" fill="#7a8592" text-anchor="middle" font-family="Consolas">${kst(new Date(t).toISOString(), 'hm')}</text>`;
  // 보유 구간과 손익절선(가격 글자는 선택 거래 또는 가장 최근 거래만 표시해 겹침 방지)
  const labelled = new Set([S.tradeId, trades.length ? trades[trades.length - 1].trade_id : null]);
  for (const t of trades) {
    const lab = labelled.has(t.trade_id);
    const a = tms(t.entry_filled_at), b = t.exit_filled_at ? tms(t.exit_filled_at) : (day.as_of ? tms(day.as_of) : Date.now());
    const sel = t.trade_id === S.tradeId;
    g += `<rect x="${X(a)}" y="${T}" width="${Math.max(1, X(b) - X(a))}" height="${H - T - B}" fill="${t.side === 'LONG' ? '#17824c' : '#c4332b'}" opacity="${sel ? .10 : .05}"/>`;
    if (t.stop_price) g += `<line x1="${X(a)}" x2="${X(b)}" y1="${Y(+t.stop_price)}" y2="${Y(+t.stop_price)}" stroke="#c4332b" stroke-width="1.6" stroke-dasharray="5 3"/>` + (lab ? `<text x="${X(a) + 3}" y="${Y(+t.stop_price) + 12}" font-size="11" fill="#c4332b" font-family="Consolas">SL ${price(t.stop_price)}</text>` : '');
    if (t.target_price) g += `<line x1="${X(a)}" x2="${X(b)}" y1="${Y(+t.target_price)}" y2="${Y(+t.target_price)}" stroke="#17824c" stroke-width="1.6" stroke-dasharray="5 3"/>` + (lab ? `<text x="${X(a) + 3}" y="${Y(+t.target_price) - 4}" font-size="11" fill="#17824c" font-family="Consolas">TP ${price(t.target_price)}</text>` : '');
    if (t.exit_due && (!t.exit_filled_at || t.reason === 'TIME_EXIT')) { const d = tms(t.exit_due); if (d >= x0 && d <= x1) g += `<line x1="${X(d)}" x2="${X(d)}" y1="${T}" y2="${H - B}" stroke="#34475e" stroke-dasharray="2 3"/><text x="${X(d) + 2}" y="${T + 10}" font-size="10" fill="#34475e">시간청산 ${kst(t.exit_due, 'hm')}</text>`; }
  }
  // 캔들
  const cw = Math.max(2, Math.min(9, (X(300e3 + x0) - X(x0)) * 0.7));
  for (const b of bars) {
    // 국내 표기: 양봉(종가 ≥ 시가) 빨강, 음봉 파랑
    const t = tms(b.start_utc) + 150e3, up = b.close >= b.open, c = up ? CANDLE_UP : CANDLE_DOWN;
    g += `<line x1="${X(t)}" x2="${X(t)}" y1="${Y(b.high)}" y2="${Y(b.low)}" stroke="${c}"/><rect x="${X(t) - cw / 2}" y="${Y(Math.max(b.open, b.close))}" width="${cw}" height="${Math.max(1, Math.abs(Y(b.open) - Y(b.close)))}" fill="${c}" stroke="${c}"/>`;
  }
  // 관측 최종가(실제 수신값만, 점으로)
  if (obs.length && !bars.length) for (const o of obs) if (o.quote && o.quote.last) g += `<circle cx="${X(tms(o.time_utc))}" cy="${Y(+o.quote.last)}" r="1.4" fill="#7a8592"/>`;
  // 체결 표식
  for (const t of trades) {
    const lab = labelled.has(t.trade_id);
    const a = tms(t.entry_filled_at), ey = Y(+t.entry_price), up = t.side === 'LONG';
    const sel = t.trade_id === S.tradeId;
    g += `<path d="${up ? `M${X(a)},${ey - 1} l-7,12 l14,0 z` : `M${X(a)},${ey + 1} l-7,-12 l14,0 z`}" fill="${up ? '#17824c' : '#c4332b'}" stroke="#fff" stroke-width="1"/>`;
    g += `<text x="${X(a)}" y="${up ? ey + 24 : ey - 16}" font-size="11" font-weight="700" text-anchor="middle" fill="${sel ? '#1f5fbf' : '#13294b'}" font-family="Consolas">${t.trade_no ? '#' + t.trade_no : ''}</text>`;
    if (t.trigger_price && t.trigger_at) { const tt = tms(t.trigger_at); g += `<circle cx="${X(tt)}" cy="${Y(+t.trigger_price)}" r="5" fill="#fff" stroke="#d9480f" stroke-width="2"/>` + (lab ? `<text x="${X(tt) + 7}" y="${Y(+t.trigger_price) + 16}" font-size="11" fill="#d9480f" font-family="Consolas">발동 ${price(t.trigger_price)}</text>` : ''); }
    else if (t.trigger_price && t.exit_filled_at) { const tt = tms(t.exit_filled_at); g += `<line x1="${X(tt) - 14}" x2="${X(tt)}" y1="${Y(+t.trigger_price)}" y2="${Y(+t.trigger_price)}" stroke="#d9480f" stroke-width="2"/><text x="${X(tt) - 16}" y="${Y(+t.trigger_price) + 4}" font-size="10.5" fill="#d9480f" text-anchor="end" font-family="Consolas">발동호가 ${price(t.trigger_price)} (보고서·시각 미상)</text>`; }
    if (t.exit_filled_at && t.exit_price) { const b = tms(t.exit_filled_at), y = Y(+t.exit_price); g += `<path d="M${X(b) - 5},${y - 5} l10,10 M${X(b) + 5},${y - 5} l-10,10" stroke="#13294b" stroke-width="2.4"/>` + (lab ? `<text x="${X(b) + 7}" y="${y + 4}" font-size="11" fill="#13294b" font-family="Consolas">${price(t.exit_price)} ${({ STOP_LOSS: 'SL', TAKE_PROFIT: 'TP', TIME_EXIT: 'T' })[t.reason] || ''}</text>` : ''); }
  }
  if (day.as_of) { const a = tms(day.as_of); g += `<line x1="${X(a)}" x2="${X(a)}" y1="${T}" y2="${H - B}" stroke="#1f5fbf" stroke-width="1.5"/><text x="${X(a) - 3}" y="${H - B - 4}" font-size="10.5" fill="#1f5fbf" text-anchor="end">재생 기준 ${kst(day.as_of, 'time')}</text>`; }
  if (opts.focusEvent) { const a = tms(opts.focusEvent); if (a >= x0 && a <= x1) g += `<line x1="${X(a)}" x2="${X(a)}" y1="${T}" y2="${H - B}" stroke="#d9480f" stroke-width="1" stroke-dasharray="3 2"/>`; }
  g += `<rect x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="none" stroke="#dfe4ea"/>`;
  return `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" style="width:100%;height:auto">${g}</svg>`;
}
const CANDLE_UP = '#d6303a', CANDLE_DOWN = '#1f5fbf';
function niceStep(raw) { const p = Math.pow(10, Math.floor(Math.log10(raw || 1))); const n = raw / p; return (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * p; }

/* ---------- Live Trading ---------- */
function kpiTiles(day) {
  const k = day.kpis, rm = day.risk_monitor || {}, q = rm.quote || {};
  const open = day.trades.filter(t => t.status === 'OPEN');
  const pos = rm.position !== null && rm.position !== undefined ? rm.position : (open.length ? (open[0].side === 'LONG' ? 1 : -1) : (day.observations.length ? 0 : null));
  const posTxt = pos === null ? '미확인' : pos === 0 ? 'FLAT 0' : (pos > 0 ? 'LONG ' : 'SHORT ') + Math.abs(pos);
  const unreal = rm.trade && rm.trade.unrealized_usd_at_book;
  const tiles = [
    ['현재 가격(최종 체결)', q.last ? price(q.last) : '—', q.last ? `수신 ${kst(q.received_at, 'time')}` : '실시간 시세 원본 없음'],
    ['Best Bid / Ask', q.bid ? `${price(q.bid)} / ${price(q.ask)}` : '—', q.bid ? `호가 ${secs(rm.book_age_s)} 전` : '호가 원본 없음'],
    ['보유 포지션', posTxt, rm.observation_at ? '관측 ' + kst(rm.observation_at, 'time') : (open.length ? '원장·로그 기준' : '')],
    ['누적 실현손익(수수료 전)', `<span class="${sgn(k.gross_pnl_usd)}">${usd(k.gross_pnl_usd)}</span>`, `추정 비용 차감 ${usd(k.estimated_net_pnl_usd)} (거래당 $${k.fee.per_trade_round_trip_usd} 추정)`],
    ['미실현손익(호가 기준 추정)', unreal === undefined || unreal === null ? '—' : `<span class="${sgn(unreal)}">${usd(unreal)}</span>`, rm.trade ? `${rm.trade.executable_basis} 기준` : '보유 없음/호가 없음'],
    ['거래 수', k.trade_count, `이익 ${k.wins} · 손실 ${k.losses}`],
    ['ATR 손절', k.stop_loss_count, usd(k.exit_reasons.STOP_LOSS?.gross_pnl_usd ?? 0)],
    ['ATR 익절', k.take_profit_count, usd(k.exit_reasons.TAKE_PROFIT?.gross_pnl_usd ?? 0)],
    ['시간 청산', k.time_exit_count, usd(Object.entries(k.exit_reasons).filter(([r]) => !['STOP_LOSS', 'TAKE_PROFIT'].includes(r)).reduce((a, [, v]) => a + v.gross_pnl_usd, 0))],
    ['최대낙폭(실현 누적)', usd(-k.max_drawdown_usd).replace('−', '').replace('+', ''), '청산 후 누적 손익 기준'],
  ];
  return `<div class="kpis">${tiles.map(([a, b, c]) => `<div class="kpi"><div class="k">${esc(a)}</div><div class="v">${b}</div><div class="s">${esc(c)}</div></div>`).join('')}</div>`;
}
function riskMonitor(day) {
  const rm = day.risk_monitor || {}, t = rm.trade;
  const sel = day.trades.find(x => x.trade_id === S.tradeId);
  const tr = t ? day.trades.find(x => x.trade_id === t.trade_id) : sel;
  const q = rm.quote || {};
  const pos = rm.position;
  let head = `<div class="rmhead"><span class="pos-big">${t ? (t.side === 'LONG' ? '<span class="long">LONG 1</span>' : '<span class="short">SHORT 1</span>') : (pos === 0 ? 'FLAT' : tr ? '선택 거래' : '—')}</span><span class="grow"></span>${t ? badge('보유 중', 'st-PASS') : tr ? reasonB(tr.reason) : ''}</div>`;
  if (!tr) return `<div class="panel"><h3>Risk Monitor</h3>${head}<div class="pb"><div class="note">현재 보유 포지션이 없습니다. 거래를 선택하면 해당 거래의 위험관리 수치를 표시합니다.</div>${quoteBlock(rm)}${policyBlock(null)}</div></div>`;
  const ev = tr.evidence || {};
  const plan = tr.risk_plan || {};
  const w = tr.window;
  const exitPx = t ? t.executable_exit_price : null;
  const rows = [
    ['진입 체결가', price(tr.entry_price), ev.entry_price],
    ['ATR(12봉 TR 평균)', plan.atr_ticks ? `${num(plan.atr_ticks, 2)}틱 = $${num(plan.atr_ticks, 2)}` : '—', plan.atr_ticks ? 'RAW_LOG' : null],
    ['적용 시간대', w ? `${w.window === 'morning' ? '오전 배수' : '야간 배수'} (${w.from}~${w.to})` : '—', w ? 'DERIVED' : null],
    ['손절 / 익절 배수', w ? `ATR×${w.stop} / ATR×${w.target}` : '—', w ? 'DERIVED' : null],
    ['손절 / 익절 거리', plan.stop_ticks ? `${plan.stop_ticks}틱 / ${plan.target_ticks}틱` : (tr.stop_ticks_effective ? `${tr.stop_ticks_effective}틱 / —` : '—'), plan.stop_ticks ? 'RAW_LOG' : ev.planned_loss_usd],
    ['고정 손절가', price(tr.stop_price), ev.stop_price], ['고정 익절가', price(tr.target_price), ev.target_price],
    ['계획 손실', tr.planned_loss_usd ? `$${tr.planned_loss_usd}` : '—', ev.planned_loss_usd],
    ['청산 가능 호가', exitPx ? `${price(exitPx)} (${t.executable_basis})` : '—', exitPx ? 'OBSERVATION' : null],
    ['손절선까지', t && t.ticks_to_stop !== undefined ? tk(t.ticks_to_stop) : '—', t && t.ticks_to_stop !== undefined ? 'DERIVED' : null],
    ['익절선까지', t && t.ticks_to_target !== undefined ? tk(t.ticks_to_target) : '—', t && t.ticks_to_target !== undefined ? 'DERIVED' : null],
    ['시간 청산 예정', (t && t.exit_due) || tr.exit_due ? kst((t && t.exit_due) || tr.exit_due, 'time') + (t && t.remaining_hold_s !== null && t.remaining_hold_s !== undefined ? ` (남은 ${secs(t.remaining_hold_s)})` : '') : '—', t && t.exit_due ? t.exit_due_basis : (tr.exit_due ? 'LEDGER' : null)],
    ['현재 손익', t && t.unrealized_usd_at_book !== undefined ? `<span class="${sgn(t.unrealized_usd_at_book)}">${usd(t.unrealized_usd_at_book)}</span> (호가 기준 추정)` : (tr.gross_pnl_usd ? `<span class="${sgn(tr.gross_pnl_usd)}">${usd(tr.gross_pnl_usd)}</span> 실현` : '—'), t ? 'DERIVED' : ev.gross_pnl_usd],
  ];
  let meter = '';
  if (t && t.ticks_to_stop !== undefined && t.ticks_to_target !== undefined && plan.stop_ticks) {
    const total = plan.stop_ticks + plan.target_ticks, at = Math.max(0, Math.min(total, plan.stop_ticks + (t.unrealized_usd_at_book || 0)));
    meter = `<div class="small muted">손절 ◀ 현재 위치 ▶ 익절</div><div class="meter"><span style="left:0;width:${plan.stop_ticks / total * 100}%;background:#f6d3d0"></span><span style="left:${plan.stop_ticks / total * 100}%;right:0;background:#d4ecdd"></span><span style="left:calc(${at / total * 100}% - 2px);width:4px;background:#13294b"></span></div>`;
  }
  const pending = rm.state && rm.state.pending;
  return `<div class="panel"><h3>Risk Monitor <span class="grow"></span><span class="small muted">${tr.trade_no ? '거래 #' + tr.trade_no : ''}</span></h3>${head}<div class="pb">
    ${!tr.entry_price ? '<div class="note warn">미체결 상태: 실제 체결가 기준 손익절선은 아직 확정되지 않았습니다.</div>' : ''}
    <div class="kv">${rows.map(([k, v, e]) => `<div class="k">${esc(k)}</div><div class="v">${v} ${e ? evb(e) : ''}</div>`).join('')}</div>${meter}
    ${quoteBlock(rm)}
    <div class="section-t">주문·계좌 상태</div><div class="kv">
      <div class="k">계좌 확인</div><div class="v">${rm.state ? (rm.state.account_verified ? badge('확인', 'st-PASS') : badge('미확인', 'st-UNKNOWN')) : badge('관측 없음', 'st-NOT_EVALUATED')}</div>
      <div class="k">미체결·주문 상태</div><div class="v">${rm.state ? (pending ? badge(`${pending.closing ? '청산' : '진입'} 주문 대기 ${pending.reason || ''}`, 'st-UNKNOWN') : badge('미체결 없음', 'st-PASS')) : '—'}</div>
      <div class="k">엔진 phase</div><div class="v">${rm.state ? esc(rm.state.phase) + (rm.state.halted ? ' · HALTED ' + esc(rm.state.halt_reason) : '') : '—'}</div></div>
    ${policyBlock(tr)}</div></div>`;
}
function quoteBlock(rm) {
  const q = rm.quote;
  if (!q) return `<div class="section-t">호가 신선도</div><div class="note">${S.meta.mode === 'live' ? '관측 계측(observation.jsonl)이 없어 실시간 호가를 표시할 수 없습니다. 엔진을 --observe로 시작하면 표시됩니다.' : '이 날짜의 실시간 호가 원본이 없습니다.'}</div>`;
  return `<div class="section-t">호가 신선도</div><div class="kv"><div class="k">Bid / Ask</div><div class="v">${price(q.bid)} / ${price(q.ask)} ${evb('OBSERVATION')}</div>
    <div class="k">호가 수신</div><div class="v">${kst(q.book_received_at, 'time')} · ${secs(rm.book_age_s)} 전 ${rm.book_fresh ? badge('FRESH ≤15s', 'st-PASS') : badge('STALE', 'st-BLOCKED')}</div>
    <div class="k">관측 지연</div><div class="v">${secs(rm.observation_age_s)} ${(rm.state && rm.state.dropped) ? '· 누락 ' + rm.state.dropped : ''}</div></div>`;
}
function policyBlock(tr) {
  const p = S.meta.policy;
  const prov = tr && tr.window ? (tr.window.window === 'morning' ? (kst(tr.decision_at, 'hm') >= '09:00' && kst(tr.decision_at, 'hm') < '12:00') : (kst(tr.decision_at, 'hm') >= '21:00')) : null;
  return `<div class="section-t">운영 정책(변경 없음)</div><div class="small muted">ATR=완성 5분봉 ${p.atr_bars}개 TR 평균 · 틱 ${p.tick} = $${p.tick_value_usd} · 손익절 거리 ${p.rounding} · LONG=Best Bid / SHORT=Best Ask 감시 · 신호 후 ${p.hold_minutes}분 또는 세션 종료 중 먼저 시간 청산 · 신규 진입 ~${p.last_entry_kst}, 종료 ${p.session_end_kst} · 금액 손실 한도: ${p.loss_limits_live}</div>
  ${tr && tr.window ? `<div class="note ${prov ? 'info' : 'warn'}">배수 산정 구간은 ${tr.window.calibrated}입니다. ${prov ? '이 신호는 산정 구간 안입니다.' : '이 신호는 산정 구간 밖이라 배수를 <b>잠정 적용</b>했습니다.'}</div>` : ''}`;
}
function tradeStrip(day) {
  if (!day.trades.length) return `<div class="empty">이 날짜의 거래가 없습니다.</div>`;
  return `<div class="scroll" style="max-height:260px"><table><thead><tr><th>#</th><th>방향</th><th>신호</th><th>진입 체결</th><th class="num">진입가</th><th class="num">손절가</th><th class="num">익절가</th><th>청산 체결</th><th class="num">청산가</th><th>사유</th><th class="num">손익(수수료 전)</th><th>근거</th></tr></thead><tbody>
  ${day.trades.map(t => `<tr class="click ${t.trade_id === S.tradeId ? 'sel' : ''}" data-trade="${t.trade_id}"><td>${t.trade_no || (t.status === 'OPEN' ? '보유' : esc(t.status))}</td><td>${sideKo(t.side)}</td><td class="mono">${kst(t.decision_at, 'time')}</td><td class="mono">${kst(t.entry_filled_at, 'time')}</td><td class="num">${price(t.entry_price)}</td><td class="num">${price(t.stop_price)}</td><td class="num">${price(t.target_price)}</td><td class="mono">${kst(t.exit_filled_at, 'time')}</td><td class="num">${price(t.exit_price)}</td><td>${reasonB(t.reason)}</td><td class="num ${sgn(t.gross_pnl_usd)}">${usd(t.gross_pnl_usd)}</td><td>${evb(t.evidence.entry_price)} ${t.evidence.stop_price ? evb(t.evidence.stop_price) : ''}</td></tr>`).join('')}</tbody></table></div>`;
}
function recentEvents(day) {
  const evs = day.events.filter(e => !e.noisy).slice(-14).reverse();
  return `<ul class="tl">${evs.map(e => `<li class="${e.event_id === S.eventId ? 'sel' : ''}" data-ev="${e.event_id}"><span class="t">${kst(e.event_time_utc, 'time')}</span><span>${catBadge(e)}</span><span class="d">${esc(eventSummary(e))}</span><span class="tr">${tradeNo(day, e.trade_id)}</span></li>`).join('') || '<li class="muted">이벤트 없음</li>'}</ul>`;
}
function renderLive(day) {
  const focusEv = S.eventId && day.events.find(e => e.event_id === S.eventId);
  const barNote = day.bars.length ? `5분봉 ${day.bars.length}개 · 출처 ${esc(day.bar_source)}` : `5분봉 원본 없음(${esc(day.bar_source)}) — 임의 캔들·연결선을 그리지 않고 체결 원장 가격만 표시`;
  $('#main').innerHTML = `${datasetNote(day)}${kpiTiles(day)}
  <div class="livegrid"><div class="grid">
    <div class="panel chartbox"><h3>MGCZ26 5분봉 · 진입/청산·ATR 손익절선 <span class="grow"></span><span class="small muted">${barNote}</span></h3>${priceChart(day, { focusEvent: focusEv && focusEv.event_time_utc })}
      <div class="legend"><span><b style="display:inline-block;width:9px;height:11px;background:#d6303a;vertical-align:middle;margin-right:4px"></b>양봉</span><span><b style="display:inline-block;width:9px;height:11px;background:#1f5fbf;vertical-align:middle;margin-right:4px"></b>음봉</span><span><i style="border-color:#17824c"></i>LONG 진입 ▲</span><span><i style="border-color:#c4332b"></i>SHORT 진입 ▼</span><span><i style="border-color:#c4332b;border-top-style:dashed"></i>ATR 손절가(SL)</span><span><i style="border-color:#17824c;border-top-style:dashed"></i>ATR 익절가(TP)</span><span>○ 청산 발동 호가</span><span>✕ 실제 청산 체결가</span><span><i style="border-color:#34475e;border-top-style:dotted"></i>시간 청산 예정</span><span>음영 = 포지션 보유 구간</span></div></div>
    <div class="panel"><h3>거래 원장 <span class="grow"></span><span class="small muted">행 클릭 → 거래 선택</span></h3>${tradeStrip(day)}</div>
  </div><div class="grid">${riskMonitor(day)}<div class="panel"><h3>최근 판단 이벤트</h3>${recentEvents(day)}</div></div></div>`;
  bindRows();
}
function bindRows() {
  document.querySelectorAll('tr[data-trade]').forEach(r => r.onclick = () => go({ trade: r.dataset.trade }));
  document.querySelectorAll('li[data-ev]').forEach(li => li.onclick = () => { const e = S.day.events.find(x => x.event_id === li.dataset.ev); go({ page: 'decisions', event: li.dataset.ev, trade: e && e.trade_id && !String(e.trade_id).startsWith('UNRESOLVED') ? e.trade_id : S.tradeId }); });
}

/* ---------- Decision Explorer ---------- */
function stageStatuses(day, tradeId, event) {
  const tr = day.trades.find(t => t.trade_id === tradeId);
  const evs = day.events.filter(e => (tradeId && e.trade_id === tradeId) || (event && event.decision_id && e.decision_id === event.decision_id));
  const has = s => evs.find(e => e.event_type === s);
  const out = {};
  const set = (k, st, x, ev) => out[k] = { st, x, ev };
  const sig = has('SIGNAL') || (event && event.event_type === 'SIGNAL' ? event : null);
  const ledgerOnly = tr && !evs.some(e => e.evidence_status === 'RAW_LOG');
  if (!tr && !sig) { for (const [k] of S.meta.stages) set(k, 'NOT_EVALUATED', '거래·신호와 연결되지 않은 이벤트'); return out; }
  set('MARKET_DATA', sig ? 'PASS' : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', sig ? `완성봉 ${kst(sig.event_payload.bar_start, 'hm')} · history ${sig.event_payload.history_count}` : '시세 원본 없음', sig ? 'RAW_LOG' : null);
  set('XGBOOST_SIGNAL', sig ? 'PASS' : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', sig ? `${sig.event_payload.side} P=${num(sig.event_payload.probability_up, 4)}` : (tr ? `${tr.side} (원장 방향만)` : ''), sig ? 'RAW_LOG' : (tr ? 'LEDGER' : null));
  const plan = (tr && tr.risk_plan) || (sig && sig.event_payload.risk_plan);
  const noPlan = evs.find(e => e.event_type === 'RISK_PLAN_UNAVAILABLE');
  set('ATR_RISK_PLAN', plan ? 'PASS' : noPlan ? 'BLOCKED' : 'UNKNOWN', plan ? `ATR ${num(plan.atr_ticks, 1)}틱 · SL ${plan.stop_ticks} / TP ${plan.target_ticks}틱` : noPlan ? 'RISK_PLAN_UNAVAILABLE' : (tr && tr.stop_ticks_effective ? `손절 ${tr.stop_ticks_effective}틱(보고서)` : '원본 없음'), plan ? 'RAW_LOG' : (tr && tr.evidence.planned_loss_usd));
  const req = has('ENTRY_REQUEST_DURABLE');
  const block = evs.find(e => ['STALE_QUOTE', 'QUOTE_UNAVAILABLE', 'RISK_ENTRY_BOOK_UNAVAILABLE', 'STALE_SIGNAL', 'OUTSIDE_ENTRY_WINDOW', 'OWNERSHIP_NOT_VERIFIED', 'ORDERS_DISABLED', 'HALTED', 'DUPLICATE_SIGNAL', 'SIGNAL_SKIPPED_BUSY', 'INVALID_SIGNAL'].includes(e.event_type));
  set('ENTRY_VALIDATION', req ? 'PASS' : block ? 'BLOCKED' : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', req ? '시세·호가·시간·계좌 검증 통과' : block ? block.event_type : '', req ? 'RAW_LOG' : block ? 'RAW_LOG' : null);
  set('ORDER_REQUEST', req ? 'PASS' : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', req ? kst(req.event_time_utc, 'time') : '', req ? 'RAW_LOG' : null);
  const ack = has('ENTRY_ACKNOWLEDGED_NOT_FILLED'), rej = has('ENTRY_REJECTED'), unk = has('ORDER_STATE_UNKNOWN');
  set('ORDER_ACKNOWLEDGED', ack ? 'PASS' : rej ? 'BLOCKED' : unk ? 'UNKNOWN' : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', ack ? `접수 ${kst(ack.event_time_utc, 'time')}` : rej ? 'ENTRY_REJECTED' : unk ? 'ORDER_STATE_UNKNOWN' : '', ack ? 'RAW_LOG' : null);
  const fill = has('ENTRY_FILLED') || has('LEDGER_ENTRY_FILL');
  set('ENTRY_FILL', fill ? 'PASS' : has('ENTRY_NOT_FILLED') ? 'BLOCKED' : 'NOT_EVALUATED', fill ? `${price(tr && tr.entry_price)} @ ${kst(fill.event_time_utc, 'time')}` : '', fill ? fill.evidence_status : null);
  const un = evs.filter(e => e.event_type === 'RISK_EXIT_BOOK_UNAVAILABLE').length, rd = evs.filter(e => e.event_type === 'RISK_EXIT_MONITOR_READY').length;
  const lv = has('RISK_EXIT_LEVELS_UNAVAILABLE');
  set('POSITION_MONITORING', lv ? 'BLOCKED' : (fill && !ledgerOnly) ? (un > rd ? 'BLOCKED' : 'PASS') : ledgerOnly ? 'UNKNOWN' : 'NOT_EVALUATED', `호가 중단 ${un} · 복구 ${rd}`, ledgerOnly ? null : 'RAW_LOG');
  const trig = has('RISK_EXIT_TRIGGERED');
  const reason = tr && tr.reason;
  set('EXIT_TRIGGER', trig ? 'PASS' : reason === 'TIME_EXIT' ? 'NOT_EVALUATED' : (tr && tr.trigger_price) ? 'PASS' : reason ? 'UNKNOWN' : 'NOT_EVALUATED', trig ? `${reasonKo(trig.event_payload.reason)} 호가 ${price(trig.event_payload.trigger_price)}` : reason === 'TIME_EXIT' ? 'ATR 미발동 → 시간 청산' : tr && tr.trigger_price ? `${reasonKo(reason)} 호가 ${price(tr.trigger_price)}` : reason ? `${reasonKo(reason)} (발동 원본 없음)` : '', trig ? 'RAW_LOG' : tr && tr.evidence.trigger_price);
  const xreq = has('EXIT_REQUEST_DURABLE'), xack = has('EXIT_ACKNOWLEDGED_NOT_FILLED'), xunk = has('EXIT_STATE_UNKNOWN');
  set('EXIT_ORDER', xack ? 'PASS' : xunk ? 'UNKNOWN' : xreq ? 'UNKNOWN' : ledgerOnly && reason ? 'UNKNOWN' : 'NOT_EVALUATED', xreq ? `요청 ${kst(xreq.event_time_utc, 'time')} · ${reasonKo(xreq.event_payload.reason)}` : ledgerOnly ? '주문 원본 없음' : '', xreq ? 'RAW_LOG' : null);
  const xfill = has('EXIT_FILLED') || has('LEDGER_EXIT_FILL');
  set('EXIT_FILL', xfill ? 'PASS' : 'NOT_EVALUATED', xfill ? `${price(tr && tr.exit_price)} @ ${kst(xfill.event_time_utc, 'time')}` : '', xfill ? xfill.evidence_status : null);
  const xrec = has('EXIT_FILL_RECONCILED');
  set('TRADE_RECONCILIATION', tr && tr.ledger_line ? (tr.link_conflict ? 'BLOCKED' : 'PASS') : 'NOT_EVALUATED', tr && tr.ledger_line ? `trades.csv:${tr.ledger_line}${xrec ? ' · EXIT_FILL_RECONCILED 확인' : ''} · ${usd(tr.gross_pnl_usd)}` : '', tr && tr.ledger_line ? 'LEDGER' : null);
  return out;
}
function pipelineHtml(day, tradeId, event) {
  const st = stageStatuses(day, tradeId, event);
  return `<div class="pipeline">${S.meta.stages.map(([k, ko], i) => { const s = st[k] || { st: 'NOT_EVALUATED', x: '' }; return `<div class="stage ${event && event.stage === k ? 'cur' : ''}"><div class="n">${i + 1}. ${k}</div><div class="t">${esc(ko)}</div><div class="s">${badge(s.st, 'st-' + s.st)} ${s.ev ? evb(s.ev) : ''}</div><div class="x" title="${esc(s.x)}">${esc(s.x)}</div></div>`; }).join('')}</div>`;
}
function signalCard(sig) {
  const p = sig.event_payload, f = p.features || {};
  const prob = +p.probability_up;
  return `<div class="pb"><div class="section-t">XGBoost 방향 판단 ${evb(sig.evidence_status)}</div>
  <div class="kv"><div class="k">decision_id</div><div class="v" title="${esc(p.decision_id)}">${esc((p.decision_id || '').slice(0, 24))}…</div>
  <div class="k">완성봉 시작</div><div class="v">${kst(p.bar_start)}</div><div class="k">신호(판단) 시각</div><div class="v">${kst(p.decision_at)}</div>
  <div class="k">예측 생성 시각</div><div class="v">${kst(p.generated_at)}</div><div class="k">probability_up</div><div class="v">${num(prob, 6)}</div>
  <div class="k">판단</div><div class="v">${sideKo(p.side)}</div><div class="k">기준 가격(종가)</div><div class="v">${price(p.reference_price)}</div>
  <div class="k">모델 해시</div><div class="v">${esc((p.model_hash || '').slice(0, 16))}…</div></div>
  <div class="probbar"><span class="mid"></span><span class="dot" style="left:${Math.max(0, Math.min(100, prob * 100))}%"></span></div>
  <div class="small muted">결정론적 규칙: probability_up ≥ 0.5 → LONG, &lt; 0.5 → SHORT. 이 값 ${num(prob, 4)} ${prob >= 0.5 ? '≥' : '<'} 0.5 → ${p.side}. (모델은 자연어 설명·특징 중요도를 출력하지 않습니다)</div>
  <div class="section-t">실제 입력 특징 12개</div><div class="features">${Object.entries(f).map(([k, v]) => `<div><span>${esc(k)}</span><span>${num(v, 6)}</span></div>`).join('') || '<span class="muted">특징 기록 없음</span>'}</div>
  ${p.risk_plan ? `<div class="section-t">ATR Risk Plan (신호 시점)</div><div class="kv"><div class="k">window</div><div class="v">${esc(p.risk_plan.window)}</div><div class="k">ATR</div><div class="v">${num(p.risk_plan.atr_ticks, 3)}틱</div><div class="k">손절 / 익절</div><div class="v">${p.risk_plan.stop_ticks}틱 / ${p.risk_plan.target_ticks}틱</div></div>` : '<div class="note warn">이 신호에는 risk_plan이 없습니다(ATR 계산에 필요한 연속 완성봉 부족 등). 엔진은 RISK_PLAN_UNAVAILABLE로 진입을 막습니다.</div>'}</div>`;
}
function renderDecisions(day) {
  const f = S.filters;
  const sessions = day.sessions;
  const counts = {}; for (const e of day.events) counts[e.category] = (counts[e.category] || 0) + 1;
  const catsKo = { info: '정보', pass: '통과', blocked: '차단·대기', risk: '위험 발동', error: '오류·불명확', fill: '체결' };
  let evs = day.events.filter(e => (f.noisy || !e.noisy) && f.cats.has(e.category) && (!f.session || e.session_id === f.session) && (!f.trade || e.trade_id === f.trade) && (!f.type || e.event_type === f.type));
  const types = [...new Set(day.events.map(e => e.event_type))].sort();
  const sel = day.events.find(e => e.event_id === S.eventId) || null;
  const tradeId = (sel && sel.trade_id && !String(sel.trade_id).startsWith('UNRESOLVED')) ? sel.trade_id : S.tradeId;
  const left = `<div class="panel filters"><h3>필터</h3><div class="body">
    <div class="grp"><h4>세션</h4><select id="fSession" style="width:100%"><option value="">전체 (${sessions.length})</option>${sessions.map(s => `<option value="${s.session_id}" ${f.session === s.session_id ? 'selected' : ''}>${s.session_id} · ${s.kind}${s.terminal ? ' · ' + s.terminal : ''}</option>`).join('')}</select></div>
    <div class="grp"><h4>거래</h4><select id="fTrade" style="width:100%"><option value="">전체</option>${day.trades.map(t => `<option value="${t.trade_id}" ${f.trade === t.trade_id ? 'selected' : ''}>${t.trade_no ? '#' + t.trade_no : t.status} · ${t.side || ''} ${kst(t.entry_filled_at || t.decision_at, 'time')}</option>`).join('')}</select></div>
    <div class="grp"><h4>이벤트 유형</h4><select id="fType" style="width:100%"><option value="">전체 (${types.length}종)</option>${types.map(t => `<option ${f.type === t ? 'selected' : ''}>${t}</option>`).join('')}</select></div>
    <div class="grp"><h4>분류</h4>${Object.keys(catsKo).map(c => `<label><input type="checkbox" data-cat="${c}" ${f.cats.has(c) ? 'checked' : ''}>${badge(catsKo[c], 'cat-' + c)}<span class="cnt">${counts[c] || 0}</span></label>`).join('')}
      <label style="margin-top:6px"><input type="checkbox" id="fNoisy" ${f.noisy ? 'checked' : ''}>반복 이벤트 표시 <span class="cnt">${day.events.filter(e => e.noisy).length}</span></label></div>
    <div class="grp"><h4>요약</h4><div class="small">신호 ${day.kpis.signal_count} · 진입요청 ${day.kpis.entry_requests} · 체결 ${day.kpis.entry_fills}<br>차단 ${day.kpis.blocked_total} · 주문불명확 ${day.kpis.order_unknown}<br>호가중단 ${day.kpis.book_unavailable} · 복구 ${day.kpis.monitor_recovered}</div>
      ${Object.entries(day.kpis.blocked).map(([k, v]) => `<div class="small mono">${esc(k)} <b>${v}</b></div>`).join('')}</div>
    <div class="grp"><h4>원본 파일</h4>${Object.entries(day.inventory).map(([k, v]) => `<div class="small">${v ? '✔' : '✘'} ${esc(k)}</div>`).join('')}${day.corrupt_records.length ? `<div class="note warn">손상 레코드 ${day.corrupt_records.length}건 무시</div>` : ''}${Object.keys(day.tail_pending_bytes || {}).length ? `<div class="note">기록 중인 마지막 줄 보류: ${esc(JSON.stringify(day.tail_pending_bytes))}</div>` : ''}${day.ledger_issues.length ? `<div class="note warn">${esc(day.ledger_issues.join(', '))}</div>` : ''}</div>
  </div></div>`;
  const mid = `<div class="panel"><h3>Decision Timeline <span class="grow"></span><span class="small muted">${evs.length} / ${day.events.length}건</span></h3><div class="body" id="tlBody"><ul class="tl">${evs.map(e => `<li data-ev="${e.event_id}" class="${e.event_id === S.eventId ? 'sel' : ''}"><span class="t">${kst(e.event_time_utc, 'time')}</span><span>${catBadge(e)}</span><span class="d" title="${esc(eventSummary(e))}">${esc(eventSummary(e))}</span><span class="tr">${tradeNo(day, e.trade_id)} ${e.evidence_status !== 'RAW_LOG' ? evb(e.evidence_status) : ''}</span></li>`).join('') || '<li class="muted">조건에 맞는 이벤트가 없습니다.</li>'}</ul></div></div>`;
  let detail = '<div class="pb muted">이벤트를 선택하세요.</div>';
  if (sel || tradeId) {
    const sig = day.events.find(e => e.event_type === 'SIGNAL' && ((sel && sel.decision_id && e.event_payload.decision_id === sel.decision_id) || (tradeId && e.event_payload.decision_id === tradeId))) || (sel && sel.event_type === 'SIGNAL' ? sel : null);
    const tr = day.trades.find(t => t.trade_id === tradeId);
    detail = `${sel ? `<div class="pb" style="border-bottom:1px solid var(--line2)"><div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${catBadge(sel)} ${evb(sel.evidence_status)} <span class="mono small">${kst(sel.event_time_utc)}</span> <span class="small muted">${esc(sel.time_precision)}</span></div><div style="margin-top:4px">${esc(eventSummary(sel))}</div>
      <div class="small muted" style="margin-top:3px">event_id ${esc(sel.event_id)} · session ${esc(sel.session_id || '—')} · 거래 ${tradeNo(day, sel.trade_id) || '—'}${sel.link_basis ? ' · 연결 근거: ' + esc(sel.link_basis) : ''}${sel.verdict_basis ? ' · ' + esc(sel.verdict_basis) : ''}</div></div>` : ''}
      <div class="ph">판단 단계 추적 ${tr ? `<span class="small muted">거래 ${tr.trade_no ? '#' + tr.trade_no : tr.status}</span>` : ''}</div>${pipelineHtml(day, tradeId, sel)}
      ${sig ? signalCard(sig) : (tr && !tr.probability_up ? '<div class="pb"><div class="note warn">이 거래의 SIGNAL 원본(probability_up·12개 특징)이 없습니다. 원장의 방향(side)만 확인됩니다. 확률을 복원하지 않습니다.</div></div>' : '')}
      ${sel ? `<div class="pb"><div class="section-t">원본 Trace (${(sel.sources || []).map(s => esc(s.file) + (s.line ? ':' + s.line : '')).join(' · ')})</div><pre class="raw">${esc(JSON.stringify({ status: sel.event_type, time_utc: sel.event_time_utc, ...sel.event_payload }, null, 2))}</pre></div>` : ''}`;
  }
  const right = `<div class="panel"><h3>판단 상세</h3><div class="body">${detail}</div></div>`;
  $('#main').innerHTML = `${datasetNote(day)}<div class="dgrid">${left}${mid}${right}</div>`;
  $('#fSession').onchange = e => { f.session = e.target.value; renderDecisions(S.day); };
  $('#fTrade').onchange = e => { f.trade = e.target.value; renderDecisions(S.day); };
  $('#fType').onchange = e => { f.type = e.target.value; renderDecisions(S.day); };
  $('#fNoisy').onchange = e => { f.noisy = e.target.checked; renderDecisions(S.day); };
  document.querySelectorAll('[data-cat]').forEach(c => c.onchange = () => { c.checked ? f.cats.add(c.dataset.cat) : f.cats.delete(c.dataset.cat); renderDecisions(S.day); });
  document.querySelectorAll('#tlBody li[data-ev]').forEach(li => li.onclick = () => { const e = S.day.events.find(x => x.event_id === li.dataset.ev); go({ event: li.dataset.ev, trade: e && e.trade_id && !String(e.trade_id).startsWith('UNRESOLVED') ? e.trade_id : S.tradeId }); });
  const s = $('#tlBody li.sel'); if (s) s.scrollIntoView({ block: 'center' });
}

/* ---------- Risk Analysis ---------- */
function lineChart(series, opts) {
  const W = opts.w || 900, H = opts.h || 260, L = 62, R = 16, T = 12, B = 26;
  const all = series.flatMap(s => s.points);
  if (!all.length) return '<div class="empty">데이터 없음</div>';
  const xs = all.map(p => tms(p[0])), ys = all.map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs); let y0 = Math.min(0, ...ys), y1 = Math.max(0, ...ys); const yp = (y1 - y0) * 0.06 || 1; y0 -= yp; y1 += yp;
  const X = t => L + (t - x0) / ((x1 - x0) || 1) * (W - L - R), Y = v => T + (y1 - v) / (y1 - y0) * (H - T - B);
  let g = ''; const st = niceStep((y1 - y0) / 6);
  for (let v = Math.ceil(y0 / st) * st; v <= y1; v += st) g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="${Math.abs(v) < 1e-9 ? '#9aa5b3' : '#eef1f4'}"/><text x="${L - 6}" y="${Y(v) + 4}" font-size="11" fill="#7a8592" text-anchor="end" font-family="Consolas">${opts.fmt ? opts.fmt(v) : v}</text>`;
  const months = new Set();
  for (const t of xs) { const d = new Date(t + KST_OFF); months.add(`${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}-${opts.daily ? String(d.getUTCDate()).padStart(2, '0') : '01'}`); }
  [...months].sort().forEach(m => { const t = tms(m + 'T00:00:00+09:00'); if (t >= x0 && t <= x1) g += `<line x1="${X(t)}" x2="${X(t)}" y1="${T}" y2="${H - B}" stroke="#f4f6f8"/><text x="${X(t)}" y="${H - 8}" font-size="10.5" fill="#7a8592" text-anchor="middle">${opts.daily ? m.slice(5) : m.slice(2, 7)}</text>`; });
  for (const s of series) g += `<polyline fill="none" stroke="${s.color}" stroke-width="${s.width || 1.6}" points="${s.points.map(p => `${X(tms(p[0])).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(' ')}"/>`;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px">${g}</svg><div class="legend">${series.map(s => `<span><i style="border-color:${s.color}"></i>${esc(s.label)}</span>`).join('')}</div>`;
}
const COLORS = { baseline: '#6b7480', atr: '#1f5fbf', limited: '#d9480f' };
function renderRisk() {
  const bt = S.backtest, cal = S.calibration, rs = S.risk;
  const sm = bt.samples[rs.sample];
  const isSame = rs.mode === 'same';
  const rows = isSame ? sm.same_entry : sm.table;
  const w = cal.windows || {};
  const calRows = Object.entries(w).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.trades.toLocaleString()}</td><td class="num">${v.trading_days}</td><td class="mono">${v.first_day} ~ ${v.last_day}</td><td class="num">${num(v.median_atr_ticks, 2)}</td><td class="num"><b>${v.stop_atr_multiplier}</b></td><td class="num"><b>${v.target_atr_multiplier}</b></td><td class="num">${v.stop_ticks_at_median_atr}틱</td><td class="num">${v.target_ticks_at_median_atr}틱</td></tr>`).join('');
  const orig = cal.original_only || {};
  const tbl = `<table><thead><tr><th>전략</th><th class="num">거래 수</th><th class="num">순손익</th><th class="num">최대낙폭</th><th class="num">최악의 하루</th><th class="num">승률</th><th class="num">손절/익절/시간</th>${isSame ? '' : '<th class="num">거래비용</th>'}</tr></thead><tbody>${rows.map(r => `<tr><td><span style="color:${COLORS[r.strategy]}">■</span> ${esc(r.label)}</td><td class="num">${(r.trade_count || 0).toLocaleString()}</td><td class="num ${sgn(r.net_pnl_usd)}">${usd(r.net_pnl_usd)}</td><td class="num">$${(r.max_drawdown_usd || 0).toLocaleString()}</td><td class="num neg">${usd(r.worst_day_usd)}</td><td class="num">${num(r.win_rate_pct, 2)}%</td><td class="num">${r.exit_reasons ? `${r.exit_reasons.STOP_LOSS}/${r.exit_reasons.TAKE_PROFIT}/${r.exit_reasons.TIME_EXIT}` : '—'}</td>${isSame ? '' : `<td class="num">$${(r.total_cost_usd || 0).toLocaleString()}</td>`}</tr>`).join('')}</tbody></table>`;
  const curves = sm.curves;
  const cum = lineChart(Object.entries(curves).map(([k, pts]) => ({ label: bt.samples.full.table.find(r => r.strategy === k).label, color: COLORS[k], points: pts.map(p => [p[0], p[1]]) })), { h: 250, fmt: v => '$' + Math.round(v).toLocaleString(), daily: rs.sample === 'holdout' });
  const dd = lineChart(Object.entries(curves).map(([k, pts]) => ({ label: bt.samples.full.table.find(r => r.strategy === k).label, color: COLORS[k], points: pts.map(p => [p[0], -p[2]]) })), { h: 200, fmt: v => '$' + Math.round(v).toLocaleString(), daily: rs.sample === 'holdout' });
  const rp = sm.reason_perf;
  const reasonTbl = `<table><thead><tr><th>전략</th><th>청산 사유</th><th class="num">건수</th><th class="num">수수료 전</th><th class="num">비용 차감 후</th><th class="num">건당 순손익</th></tr></thead><tbody>${Object.entries(rp).flatMap(([s, rr]) => Object.entries(rr).map(([r, v]) => `<tr><td>${esc(bt.samples.full.table.find(x => x.strategy === s).label)}</td><td>${reasonB(r)}</td><td class="num">${v.count.toLocaleString()}</td><td class="num ${sgn(v.gross_pnl_usd)}">${usd(v.gross_pnl_usd)}</td><td class="num ${sgn(v.net_pnl_usd)}">${usd(v.net_pnl_usd)}</td><td class="num ${sgn(v.net_pnl_usd)}">${usd(v.net_pnl_usd / v.count, 1)}</td></tr>`)).join('')}</tbody></table>`;
  const sessTbl = `<table><thead><tr><th>전략</th><th>시간대(KST)</th><th class="num">거래</th><th class="num">순손익</th><th class="num">최대낙폭</th><th class="num">승률</th></tr></thead><tbody>${sm.table.flatMap(r => Object.entries(r.sessions || {}).map(([k, v]) => `<tr><td>${esc(r.label)}</td><td>${esc(k)}</td><td class="num">${(v.trade_count || 0).toLocaleString()}</td><td class="num ${sgn(v.net_pnl_usd)}">${usd(v.net_pnl_usd)}</td><td class="num">$${(v.max_drawdown_usd || 0).toLocaleString()}</td><td class="num">${num(v.win_rate_pct, 2)}%</td></tr>`)).join('')}</tbody></table>`;
  const sameFull = bt.samples.full.same_entry, ddBase = sameFull[0].max_drawdown_usd, ddAtrSame = (sameFull.find(r => r.strategy === 'atr') || {}).max_drawdown_usd;
  const a = bt.assumptions, pf = bt.policy_full;
  $('#main').innerHTML = `<div class="rgrid">
   <div class="panel"><h3>A. 위험관리 배수 산정 ${evb('RAW_LOG').replace('원본 로그', 'calibration JSON')}</h3><div class="pb">
     <div class="small">ATR = 진입 전 <b>완성 5분봉 12개</b> True Range 평균 · 진입 후 30분 최대 역행 폭(MAE)·최대 순행 폭(MFE)을 ATR로 정규화 · 손절 = MAE <b>${cal.method.stop_excursion_percentile}분위</b>, 익절 = MFE <b>${cal.method.target_excursion_percentile}분위</b> · 진입 ${esc(cal.method.entry)} · ${esc(cal.method.model)}</div>
     <table style="margin-top:8px"><thead><tr><th>산정 구간(KST)</th><th class="num">유효 거래</th><th class="num">거래일</th><th>기간</th><th class="num">중앙 ATR(틱)</th><th class="num">손절 배수</th><th class="num">익절 배수</th><th class="num">중앙 ATR 손절</th><th class="num">중앙 ATR 익절</th></tr></thead><tbody>${calRows}</tbody></table>
     <div class="small muted" style="margin-top:6px">11/17까지 원자료만 사용 시: ${Object.entries(orig).map(([k, v]) => `${k} 손절 ${v.stop_atr_multiplier}/익절 ${v.target_atr_multiplier} (${v.trades}건)`).join(' · ')} — 11/24까지 확장한 값을 운영에 사용</div>
     <div class="note warn">${esc(cal.distribution_note)}</div>
     <div class="note info">운영 적용: 07:00~19:59 신호 = 오전 배수(1.2258/1.8672), 20:00~23:30 = 야간 배수(1.2956/1.9547). 산정 구간(09:00~12:00, 21:00~24:00) 밖 운영 시간에는 <b>잠정 적용</b>.</div>
   </div></div>
   <div class="panel"><h3>${rs.sample === 'full' ? 'B. 전체 217일' : 'C. 별도 검증 5일(11/18~11/24)'} 전략 비교 <span class="grow"></span>
     <span class="toggle"><button data-s="full" class="${rs.sample === 'full' ? 'on' : ''}">전체 217일</button><button data-s="holdout" class="${rs.sample === 'holdout' ? 'on' : ''}">별도 검증 5일</button></span>
     <span class="toggle"><button data-m="independent" class="${!isSame ? 'on' : ''}">각 전략 독립 진입</button><button data-m="same" class="${isSame ? 'on' : ''}">동일 진입</button></span></h3><div class="pb">${tbl}
     <div class="note ${rs.sample === 'full' ? 'warn' : 'info'}">${rs.sample === 'full' ? '전체 217일에는 <b>모델 학습·선정 기간이 포함</b>됩니다. 독립 성능 검증이 아닙니다.' : '별도 검증 5일은 11/17까지 자료로 배수·한도를 다시 산정해 고정한 결과입니다. 5일 결과를 장기 수익성의 확정 증거로 해석하지 않습니다.'}</div>
     ${isSame ? `<div class="note bad">동일 진입 비교(기본 전략이 고른 진입 고정): 전체 기간 ATR 최대낙폭 <b>$${(ddAtrSame || 0).toLocaleString()}</b> &gt; 기본 $${ddBase.toLocaleString()} — ATR 적용으로 최대낙폭이 <b>커진</b> 결과도 함께 표시합니다. 누적 곡선은 trades.csv에 동일 진입 행이 없어 요약 수치만 제공합니다.</div>` : ''}
     <div class="small muted">손실 한도(ATR + 손실 한도 전략에만 적용): 거래당 오전 $${pf.sessions.morning.trade_limit_usd} · 야간 $${pf.sessions.evening.trade_limit_usd} · 일일 $${pf.daily_limit_usd}. <b>실제 운영(ATR_ONLY)에서는 꺼져 있습니다.</b></div>
   </div></div>
   <div class="panel"><h3>D-1. 누적 순손익 (${rs.sample === 'full' ? '전체 217일' : '별도 검증 5일'}, 각 전략 독립 진입, 비용 $${a.round_trip_cost_usd} 차감)</h3><div class="pb">${cum}</div></div>
   <div class="panel"><h3>D-2. Drawdown (청산 후 누적 순손익 기준)</h3><div class="pb">${dd}</div></div>
   <div class="panel"><h3>D-3. 청산 사유별 성과</h3><div class="pb scroll" style="max-height:330px">${reasonTbl}</div></div>
   <div class="panel"><h3>D-4. 오전·야간 구분</h3><div class="pb scroll" style="max-height:330px">${sessTbl}</div></div>
   <div class="panel" style="grid-column:1 / -1"><h3>백테스트 체결 가정 · 해석 주의</h3><div class="pb"><ul class="caveats">
     <li>1계약, 왕복 비용 <b>$${a.round_trip_cost_usd}</b>(백테스트). 실제 모의매매 보고서의 추정 수수료 <b>$4</b>와 섞지 않습니다.</li>
     <li>시간대 ${esc(a.sessions_kst.join(', '))} · 시장가 체결을 5분봉으로 근사 · 한 봉에서 손절·익절이 모두 닿으면 <b>${esc(a.ohlc_ambiguous_bar)}</b>(손절 우선).</li>
     <li>원 자료 ${bt.data.original_weekdays}거래일(~${bt.data.original_through_kst}) + ${bt.data.through_kst}까지 Massive 확장. 원본: ${esc(bt.source.summary)}, ${esc(bt.source.trades)} (${bt.source.trade_rows.toLocaleString()}행).</li>
     <li>ATR 손익절은 기본 대비 전체 기간 순손익이 줄고(유리한 결과만 고르지 않음) 독립 진입 기준 최대낙폭이 감소했습니다. 동일 진입 기준으로는 최대낙폭이 증가했습니다.</li>
     <li>이 페이지의 수치는 백테스트이며, 11/25·11/26 실제 NH DEMO 결과와 같은 통계에 합치지 않습니다.</li></ul></div></div>
  </div>`;
  document.querySelectorAll('[data-s]').forEach(b => b.onclick = () => { S.risk.sample = b.dataset.s; renderRisk(); });
  document.querySelectorAll('[data-m]').forEach(b => b.onclick = () => { S.risk.mode = b.dataset.m; renderRisk(); });
}

/* ---------- Execution Audit ---------- */
function renderAudit(day) {
  const trades = day.trades;
  const tr = trades.find(t => t.trade_id === S.tradeId) || trades.find(t => t.evidence && t.evidence.trigger_price) || trades[0];
  const rec = day.reconciliation;
  const recCls = rec.status.startsWith('PASS') ? 'st-PASS' : rec.status === 'SESSION_UNRESOLVED' ? 'st-BLOCKED' : 'st-UNKNOWN';
  const k = day.kpis;
  const table = `<div class="scroll" style="max-height:440px"><table><thead><tr><th>#</th><th>방향</th><th>신호</th><th>주문 제출</th><th>접수</th><th>진입 체결</th><th class="num">진입가</th><th class="num">손절/익절</th><th>발동</th><th class="num">발동 호가</th><th>청산 주문</th><th>청산 체결</th><th class="num">청산가</th><th>사유</th><th class="num">수수료 전</th></tr></thead><tbody>
    ${trades.map(t => `<tr class="click ${t === tr ? 'sel' : ''}" data-trade="${t.trade_id}"><td>${t.trade_no || esc(t.status)}</td><td>${sideKo(t.side)}</td><td class="mono">${kst(t.decision_at, 'time')}</td><td class="mono">${kst(t.entry_request_at, 'time')}</td><td class="mono">${t.entry_ack_at ? kst(t.entry_ack_at, 'time') : '—'}</td><td class="mono">${kst(t.entry_filled_at, 'time')}</td><td class="num">${price(t.entry_price)}</td><td class="num">${price(t.stop_price)} / ${price(t.target_price)}</td><td class="mono">${t.trigger_at ? kst(t.trigger_at, 'time') : (t.trigger_price ? '시각 미상' : '—')}</td><td class="num">${price(t.trigger_price)}</td><td class="mono">${kst(t.exit_request_at, 'time')}</td><td class="mono">${kst(t.exit_filled_at, 'time')}</td><td class="num">${price(t.exit_price)}</td><td>${reasonB(t.reason)}</td><td class="num ${sgn(t.gross_pnl_usd)}">${usd(t.gross_pnl_usd)}</td></tr>`).join('')}</tbody></table></div>`;
  const recHtml = `<div class="panel"><h3>세션 종료 대사 ${badge(rec.status, recCls)}</h3><div class="pb"><div class="kv">
    <div class="k">판정 근거</div><div class="v txt">${esc(rec.basis)}</div>
    <div class="k">기준 이벤트</div><div class="v">${rec.event ? `${esc(rec.event.event_type)} ${kst(rec.event.event_time_utc, 'time')} ${evb(rec.event.evidence_status)}` : '—'}</div>
    <div class="k">종료 포지션</div><div class="v">${rec.event && rec.event.event_payload.final_position !== undefined ? rec.event.event_payload.final_position + '계약 ' + evb('REPORT_DERIVED') : rec.status === 'PASS' ? '0계약 ' + evb('RAW_LOG') : (rec.last_engine_position ?? '—')}</div>
    <div class="k">종료 미체결</div><div class="v">${rec.event && rec.event.event_payload.final_open_orders !== undefined ? rec.event.event_payload.final_open_orders + '건 ' + evb('REPORT_DERIVED') : rec.status === 'PASS' ? '0건 ' + evb('RAW_LOG') : '—'}</div>
    <div class="k">주문 상태 불명확</div><div class="v">${rec.order_unknown_count}건</div>
    <div class="k">state.json</div><div class="v txt small">${rec.state_snapshot ? `position ${rec.state_snapshot.position} · pending ${rec.state_snapshot.pending ? '있음' : '없음'} · halted ${rec.state_snapshot.halted} (읽은 시각 ${kst(rec.state_read_at, 'time')})` : esc(rec.state_skipped_reason || day.state_hidden_reason || '파일 없음')}</div></div>
    ${day.report && day.report.risk_monitor ? `<div class="note warn">보고서: 호가 감시 중단 ${day.report.risk_monitor.book_unavailable_count}회 · 모두 복구(${day.report.risk_monitor.recovered_count}회) · 최장 ${day.report.risk_monitor.longest_gap_seconds}초 — ${esc(day.report.risk_monitor.citation)} (REPORT_DERIVED)</div>` : ''}
    <div class="kv" style="margin-top:6px"><div class="k">거래 수</div><div class="v">${k.trade_count}건 · 이익 ${k.wins} / 손실 ${k.losses}</div><div class="k">총이익 / 총손실</div><div class="v"><span class="pos">${usd(k.gross_profit_usd)}</span> / <span class="neg">${usd(k.gross_loss_usd)}</span></div>
    <div class="k">수수료 전 실현손익</div><div class="v ${sgn(k.gross_pnl_usd)}"><b>${usd(k.gross_pnl_usd)}</b> ${evb('LEDGER')}</div>
    <div class="k">추정 비용 / 차감 후</div><div class="v">−$${k.fee.estimated_total_usd} / <b class="${sgn(k.estimated_net_pnl_usd)}">${usd(k.estimated_net_pnl_usd)}</b> ${badge('추정', 'st-UNKNOWN')}</div>
    <div class="k">실제 부과 수수료</div><div class="v txt">${k.actual_fee_recorded ? '원장 기록 있음' : '원장 미기록(확정 손익 아님)'}</div>
    <div class="k">최대낙폭(실현 누적)</div><div class="v">$${k.max_drawdown_usd}</div></div></div></div>`;
  let det = '<div class="pb muted">거래 없음</div>';
  if (tr) {
    const sl = tr.slippage || {}, ev = tr.evidence || {};
    const steps = [['신호(판단)', tr.decision_at, 'LEDGER'], ['진입 주문 요청', tr.entry_request_at, 'RAW_LOG'], ['접수', tr.entry_ack_at, 'RAW_LOG'], ['진입 체결', tr.entry_filled_at, ev.entry_filled_at], ['위험관리 발동', tr.trigger_at, 'RAW_LOG'], ['청산 주문 요청', tr.exit_request_at, 'RAW_LOG'], ['청산 접수', tr.exit_ack_at, 'RAW_LOG'], ['청산 체결', tr.exit_filled_at, ev.exit_filled_at]];
    const maxT = Math.max(1, Math.abs(sl.level_to_trigger_ticks || 0) + Math.abs(sl.trigger_to_fill_ticks || 0));
    const lat = tr.latency || {};
    det = `<div class="pb"><div style="display:flex;gap:8px;align-items:center">${sideKo(tr.side)} ${reasonB(tr.reason)} <span class="mono small">${esc(tr.trade_id.slice(0, 16))}…</span><span class="grow"></span>${tr.report_citation ? `<span class="small">${evb('REPORT_DERIVED')} ${esc(tr.report_citation)}</span>` : ''}</div>
      <div class="section-t">실행 경로</div><ul class="steps">${steps.map(([n, t, e]) => `<li><span class="dot ${t ? 'on' : ''}"></span><span>${esc(n)}</span><span class="mono">${t ? kst(t) : (n === '위험관리 발동' && tr.trigger_price ? '시각 원본 없음' : '원본 없음')}</span><span>${t ? evb(e) : ''}</span></li>`).join('')}</ul>
      <div class="section-t">계획 손절가 → 실제 체결가 분해</div>
      <div class="kv"><div class="k">진입가</div><div class="v">${price(tr.entry_price)} ${evb(ev.entry_price)}</div><div class="k">손절 기준가</div><div class="v">${price(tr.stop_price)} ${ev.stop_price ? evb(ev.stop_price) : ''}</div><div class="k">계획 손실</div><div class="v">${tr.planned_loss_usd ? '$' + tr.planned_loss_usd : '—'}</div><div class="k">발동 호가</div><div class="v">${price(tr.trigger_price)} ${ev.trigger_price ? evb(ev.trigger_price) : ''}</div><div class="k">실제 청산가</div><div class="v">${price(tr.exit_price)} ${evb(ev.exit_price)}</div><div class="k">실제 손익</div><div class="v ${sgn(tr.gross_pnl_usd)}">${usd(tr.gross_pnl_usd)}</div></div>
      ${tr.reason === 'STOP_LOSS' ? `<div class="slip" style="margin-top:8px">
        <span>① 손절선 → 발동 호가</span><div class="bar" style="background:#f2b8b3;width:${Math.abs(sl.level_to_trigger_ticks || 0) / maxT * 100}%"></div><span class="num">${sl.level_to_trigger_ticks === null ? '원본 없음' : `+${sl.level_to_trigger_ticks}틱 / $${sl.level_to_trigger_usd}`}</span>
        <span>② 발동 호가 → 체결가</span><div class="bar" style="background:#c4332b;width:${Math.abs(sl.trigger_to_fill_ticks || 0) / maxT * 100}%"></div><span class="num">${sl.trigger_to_fill_ticks === null ? '원본 없음' : `+${sl.trigger_to_fill_ticks}틱 / $${sl.trigger_to_fill_usd}`}</span></div>
        <div class="small muted">양수 = 포지션에 불리한 방향. ${tr.planned_loss_usd && tr.gross_pnl_usd ? `계획 손실 $${tr.planned_loss_usd} 대비 실제 ${usd(tr.gross_pnl_usd)} → 차이 $${Math.abs(+tr.gross_pnl_usd) - tr.planned_loss_usd}` : ''}</div>` : tr.reason === 'TAKE_PROFIT' && tr.trigger_price ? `<div class="small" style="margin-top:6px">발동 호가 → 체결가: ${sl.trigger_to_fill_ticks === null ? '—' : sl.trigger_to_fill_ticks + '틱 불리'}</div>` : `<div class="note">${tr.reason === 'TIME_EXIT' ? '시간 청산: ATR 발동 이벤트가 없으며 원장 reason=TIME_EXIT로 구분합니다.' : '청산 정보 없음'}</div>`}
      <div class="section-t">지연(원본 시각이 있을 때만)</div><div class="kv">${Object.entries({ signal_to_request_s: '신호→주문 요청', request_to_ack_s: '요청→접수', request_to_fill_s: '요청→진입 체결 확인', decision_to_fill_s: '신호→진입 체결', trigger_to_exit_request_s: '발동→청산 요청', exit_request_to_fill_s: '청산 요청→체결 확인', holding_s: '보유 시간' }).map(([key, ko]) => `<div class="k">${ko}</div><div class="v">${lat[key] === null || lat[key] === undefined ? '—' : secs(lat[key])}</div>`).join('')}</div>
      <div class="kv" style="margin-top:6px"><div class="k">진입 주문번호</div><div class="v">${esc(tr.entry_order_id || '—')}</div><div class="k">청산 주문번호</div><div class="v">${esc(tr.exit_order_id || '—')}</div><div class="k">연결 근거</div><div class="v txt small">${esc(tr.link_basis || '—')}</div></div>
      <div style="margin-top:8px"><a onclick="go({page:'decisions',trade:'${tr.trade_id}',event:${JSON.stringify((day.events.find(e => e.trade_id === tr.trade_id) || {}).event_id || null).replace(/"/g, "'")}})">Decision Explorer에서 이 거래 추적 →</a></div></div>`;
  }
  $('#main').innerHTML = `${datasetNote(day)}<div class="agrid"><div class="grid"><div class="panel"><h3>거래별 주문·위험관리 실행 감사 <span class="grow"></span><span class="small muted">수수료 전 손익 · 실제 수수료 미기록</span></h3>${table}</div>${recHtml}</div><div class="panel"><h3>선택 거래 감사 ${tr && tr.trade_no ? '#' + tr.trade_no : ''}</h3>${det}</div></div>`;
  bindRows();
}

/* ---------- Evidence Gallery ---------- */
function renderGallery() {
  const g = S.gallery || { captures: [], recommended: [] };
  const classes = ['ALL', 'LIVE_DEMO_CAPTURE', 'HISTORICAL_REPLAY_CAPTURE', 'REPORT_DERIVED_CAPTURE', 'TEST_FIXTURE_CAPTURE'];
  const counts = {}; for (const c of g.captures) counts[c.capture_class] = (counts[c.capture_class] || 0) + 1;
  const items = g.captures.filter(c => S.galleryFilter === 'ALL' ? c.capture_class !== 'TEST_FIXTURE_CAPTURE' : c.capture_class === S.galleryFilter).sort((a, b) => (a.event_time || '').localeCompare(b.event_time || ''));
  const recIds = new Set(g.recommended.map(r => r.screenshot_path));
  const card = c => `<div class="card"><a href="/shots/${esc(c.screenshot_path.replace(/^screenshots\//, ''))}" target="_blank"><img loading="lazy" src="/shots/${esc(c.screenshot_path.replace(/^screenshots\//, ''))}" alt="${esc(c.capture)}"></a><div class="cb">
    <div class="t">${esc(c.capture)} ${recIds.has(c.screenshot_path) ? badge('발표 추천', 'st-PASS') : ''}</div>
    <div>${badge(c.capture_class, 'cap-' + c.capture_class)} ${badge(c.capture_mode)} ${c.capture_status === 'OK' ? '' : badge(c.capture_status, 'st-BLOCKED')} ${c.exists ? '' : badge('파일 없음', 'st-BLOCKED')}</div>
    <div class="muted">거래일 ${esc(c.trade_date)} · 거래 ${esc(c.trade_no || '—')} · ${esc(c.event_type)}</div>
    <div class="mono small">이벤트 ${kst(c.event_time, 'full')}</div><div class="mono small">캡처 ${kst(c.captured_at, 'full')} (${c.capture_delay_ms !== null && c.capture_delay_ms !== undefined ? (c.capture_delay_ms / 1000).toFixed(1) + 's 후' : '—'})</div>
    <div class="small">실제 거래 ${c.real_trade ? 'O' : 'X'} · 원본 증빙 ${esc(c.evidence_status)} · sha256 ${esc((c.screenshot_sha256 || '').slice(0, 10))}…</div>
    <div class="small"><a href="${esc(c.explorer_url || '#')}">Decision Explorer에서 보기</a> · <a href="/shots/${esc(c.screenshot_path.replace(/^screenshots\//, ''))}" download>PNG 저장</a></div></div></div>`;
  $('#main').innerHTML = `<div class="panel" style="margin-bottom:12px"><h3>Evidence Gallery <span class="grow"></span>${classes.map(c => `<button class="btn ${S.galleryFilter === c ? 'on' : ''}" data-gf="${c}">${c === 'ALL' ? '전체(테스트 제외)' : c} ${c === 'ALL' ? '' : counts[c] || 0}</button>`).join(' ')}</h3>
    <div class="pb small muted">LIVE_DEMO_CAPTURE = 실제 NH DEMO 세션 중 실시간 촬영 · HISTORICAL_REPLAY_CAPTURE = 원본 로그·원장으로 사후 재생 촬영 · REPORT_DERIVED_CAPTURE = 보고서 값으로 보완한 화면 · TEST_FIXTURE_CAPTURE = 테스트 데이터(발표 증빙·통계에서 분리, 별도 폴더)</div></div>
   ${g.recommended.length && S.galleryFilter === 'ALL' ? `<div class="panel" style="margin-bottom:12px"><h3>발표용 추천 증빙</h3><div class="pb"><ol class="caveats">${g.recommended.map(r => `<li><b>${esc(r.title)}</b> — ${esc(r.proves)} <span class="mono small">${esc(r.screenshot_path)}</span></li>`).join('')}</ol></div></div>` : ''}
   ${items.length ? `<div class="ggrid">${items.map(card).join('')}</div>` : '<div class="empty">아직 캡처가 없습니다. Screenshot Worker를 실행하세요.</div>'}`;
  document.querySelectorAll('[data-gf]').forEach(b => b.onclick = () => { S.galleryFilter = b.dataset.gf; renderGallery(); });
}

/* ---------- 메인 ---------- */
async function route() {
  readHash();
  document.querySelectorAll('#tabs a').forEach(a => { a.classList.toggle('on', a.dataset.page === S.page); a.href = hashFor({ page: a.dataset.page, capture: false }); });
  renderReplayBar();
  window.__PECO_READY__ = false; document.body.dataset.renderedEvent = '';
  try {
    if (S.page === 'risk') {
      if (!S.backtest) [S.backtest, S.calibration] = await Promise.all([api('/api/backtest'), api('/api/calibration')]);
      renderRisk();
    } else if (S.page === 'gallery') {
      S.gallery = await api('/api/gallery'); renderGallery();
    } else {
      const day = await loadDay();
      if (S.page === 'live') renderLive(day); else if (S.page === 'decisions') renderDecisions(day); else renderAudit(day);
    }
    capBanner();
    $('#tabNote').textContent = S.day && S.page !== 'risk' && S.page !== 'gallery' ? `${S.day.dataset_label} · ${S.date}` : '';
    $('#foot').textContent = `PECO Risk Explorer · 읽기 전용(GET) · 주문/취소/청산 기능 없음 · 계좌·토큰 마스킹 · 서버 ${S.meta.mode} 모드`;
  } catch (err) {
    $('#main').innerHTML = `<div class="note bad">데이터 로딩 오류: ${esc(err.message)}</div>`;
    console.error(err);
  }
  await loadStatus();
  requestAnimationFrame(() => requestAnimationFrame(() => { window.__PECO_READY__ = true; document.body.dataset.renderedEvent = S.eventId || S.page; }));
}
function capBanner() {
  const b = $('#capBanner');
  const e = S.day && S.eventId && S.day.events.find(x => x.event_id === S.eventId);
  if (!S.capture || !e) { b.classList.add('hidden'); return; }
  b.classList.remove('hidden');
  b.innerHTML = `<b>캡처 기준 이벤트</b> ${esc(e.event_type)} · ${kst(e.event_time_utc)} · event_id <span class="mono">${esc(e.event_id)}</span> · 출처 ${esc((e.sources || []).map(s => s.file + (s.line ? ':' + s.line : '')).join(', '))} · ${esc(e.evidence_status)} · 화면은 이 시각까지의 정보만 표시(이후 정보 숨김)`;
}
async function boot() {
  S.meta = await api('/api/meta');
  readHash();
  if (!location.hash) { S.dataset = S.meta.datasets[0].key; S.date = S.meta.default_date; }
  window.addEventListener('hashchange', route);
  await route();
  setInterval(async () => {
    await loadStatus();
    if (S.meta.mode === 'live' && !S.asOf && !S.capture && (S.page === 'live' || S.page === 'audit')) {
      const day = await loadDay(); if (S.page === 'live') renderLive(day); else renderAudit(day);
    }
  }, 3000);
}
let resizeTimer = null;
window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { if (S.day && S.page === 'live') renderLive(S.day); }, 200); });
boot().catch(e => { document.getElementById('main').innerHTML = `<div class="note bad">초기화 실패: ${esc(e.message)}</div>`; });
