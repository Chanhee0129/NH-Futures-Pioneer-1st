"""Build the Korean snapshot template from the English one.

    python week05/terminal/scripts/make_ko_template.py

UI strings are replaced one by one (each must match exactly, otherwise the script stops),
and the Korean display layer (snapshot_ko.js) is injected before the view code.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / 'snapshot_template.html'
KO_JS = HERE / 'snapshot_ko.js'
OUT = HERE / 'snapshot_template_ko.html'

R = [
    # skeleton
    ('<title>THESIS TERMINAL</title>', '<title>THESIS TERMINAL · 스냅샷</title>'),
    ('<b>SNAPSHOT</b> — <span id="capt"></span> 시점에 실행 중인 터미널에서 저장한 기록입니다. 실시간이 아니며, 이 파일에는 주문·쓰기 기능이 없습니다.',
     '<b>저장본</b> — <span id="capt"></span>에 실행 중인 터미널에서 저장한 기록입니다. 실시간으로 바뀌지 않으며, 이 파일에는 주문·쓰기 기능이 없습니다.'),
    ('const D = "__SNAPSHOT_DATA__";', 'const D = localize("__SNAPSHOT_DATA__");'),
    ("const pill = (s, t) => `<span class=\"pill ${t ?? tone(s)}\">${esc(s ?? '—')}</span>`;",
     "const pill = (s, t) => `<span class=\"pill ${t ?? tone(s)}\" title=\"${esc(s ?? '')}\">${esc(koCode(s) ?? '—')}</span>`;"),
    ("const actPill = (a, st) => a ? pill(a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : a, /LONG/.test(a) ? 'pos' : /SHORT/.test(a) ? 'neg' : 'ai') : pill(st || 'NO_DECISION');",
     "const actPill = (a, st) => a ? pill(a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : a, /LONG/.test(a) ? 'pos' : /SHORT/.test(a) ? 'neg' : 'ai') : pill(st || 'NO_DECISION');\nconst actText = (a, st) => koCode(a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : a ?? st);"),
    ("${opts.src ? `<div class=\"src\">source: ${esc(opts.src)}</div>` : ''}", "${opts.src ? `<div class=\"src\">출처: ${esc(opts.src)}</div>` : ''}"),
    ("const msf = (v) => v == null ? 'not measured'", "const msf = (v) => v == null ? '측정 안 함'"),
    # header
    ('<span>Agentic Trading Decision &amp; Execution Workstation</span>', '<span>AI 매매 의사결정·실행 워크스테이션</span>'),
    ('<span class="k">Strategy</span>', '<span class="k">전략</span>'),
    ('<span class="k">Instrument</span>', '<span class="k">상품</span>'),
    ('<span class="k">Account</span><span class="v">${pill(\'DEMO\', \'warn\')} <span class="mute">read-only</span></span>',
     '<span class="k">계좌</span><span class="v">${pill(\'DEMO\', \'warn\')} <span class="mute">읽기 전용</span></span>'),
    ('<span class="k">NH Feed @ capture</span><span class="v ${tone(S.feed.status)}">${esc(S.feed.status)}</span>',
     '<span class="k">NH 시세 (저장 시점)</span><span class="v ${tone(S.feed.status)}">${esc(koCode(S.feed.status))}</span>'),
    ('<span class="k">Data age p50</span>', '<span class="k">데이터 지연 중앙값</span>'),
    ("<span class=\"k\">LLM</span><span class=\"v ${S.llm.status === 'CONNECTED' ? 'ai' : tone(S.llm.status)}\">${esc(S.llm.status)}</span>",
     "<span class=\"k\">LLM</span><span class=\"v ${S.llm.status === 'CONNECTED' ? 'ai' : tone(S.llm.status)}\">${esc(koCode(S.llm.status))}</span>"),
    ('<span class="k">Risk</span><span class="v ${tone(S.risk.status)}">${esc(S.risk.status)}</span>',
     '<span class="k">위험관리</span><span class="v ${tone(S.risk.status)}">${esc(koCode(S.risk.status))}</span>'),
    ('<span class="k">NH orders</span><span class="v">${esc(S.account.nh_demo_orders ?? 0)} DEMO · ${esc(S.account.nh_live_orders ?? 0)} REAL</span>',
     '<span class="k">NH 주문</span><span class="v">모의 ${esc(S.account.nh_demo_orders ?? 0)} · 실계좌 ${esc(S.account.nh_live_orders ?? 0)}</span>'),
    ('<span class="k">Captured (KST)</span>', '<span class="k">저장 시각 (KST)</span>'),
    ("const VIEWS = [['cockpit', 'Trading Cockpit'], ['thesis', 'Thesis Board'], ['replay', 'Decision Replay'], ['research', 'Strategy Research'], ['evidence', 'Evidence Library'], ['health', 'System Health']];",
     "const VIEWS = [['cockpit', '트레이딩 콕핏'], ['thesis', 'Thesis 보드'], ['replay', '결정 재현'], ['research', '전략 연구'], ['evidence', '근거 라이브러리'], ['health', '시스템 상태']];"),
    # chart
    ("No trade or quote for ${esc(sym)} in this window. Nothing is interpolated.", "이 구간에는 ${esc(sym)}의 체결·호가가 없습니다. 빈 구간을 임의로 채우지 않습니다."),
    ("text: 'Q ' + s.side, size: 0.6", "text: 'Q ' + koCode(s.side), size: 0.6"),
    ("text: a === 'LONG' ? 'ENTER_LONG' : a === 'SHORT' ? 'ENTER_SHORT' : a});", "text: actText(a)});"),
    ("text: 'ORD ' + (o.side === 'LONG' ? 'BUY' : 'SELL')", "text: '주문 ' + (o.side === 'LONG' ? '매수' : '매도')"),
    ("text: 'FILL ' + f.price", "text: '체결 ' + f.price"),
    ("const LEGEND = `<div class=\"legend\"><span><span class=\"event\">┆</span> event</span><span><span class=\"pos\">●</span> quant signal</span><span><span class=\"ai\">■</span> LLM decision</span><span><span class=\"mute\">●</span> order submitted</span><span>▲/▼ fill</span><span>— quote mid</span><span>time axis: KST</span><span style=\"margin-left:auto\">NH WS FA trades → 1m candles (no interpolation) · FB quote mid</span></div>`;",
     "const LEGEND = `<div class=\"legend\"><span><span class=\"event\">┆</span> 이벤트</span><span><span class=\"pos\">●</span> Quant 신호</span><span><span class=\"ai\">■</span> LLM 결정</span><span><span class=\"mute\">●</span> 주문 제출</span><span>▲/▼ 체결</span><span>— 호가 중간값</span><span>시간축: KST</span><span style=\"margin-left:auto\">NH 실시간 체결(FA) → 1분봉 (보간 없음) · 호가(FB) 중간값</span></div>`;"),
    ("out.push({time: ev.scheduled_utc, label: 'UK CPI release'}); if (ev?.actual_received_at) out.push({time: ev.actual_received_at, label: 'UK CPI actual received'});",
     "out.push({time: ev.scheduled_utc, label: '영국 CPI 발표'}); if (ev?.actual_received_at) out.push({time: ev.actual_received_at, label: '영국 CPI 실제치 수신'});"),
    # trace
    ("<h4>1. Event</h4>", "<h4>1. 이벤트</h4>"),
    ("['Release time', kdt(ev.release_time) + ' KST'], ['Actual (as given to model)', ev.actual ?? 'null — not yet available', ev.actual == null ? 'warn' : ''], ['Consensus / Previous', `${ev.consensus ?? '—'} / ${ev.previous ?? '—'}`], ['Core actual / cons / prev', `${ev.core_actual ?? 'null'} / ${ev.core_consensus ?? '—'} / ${ev.core_previous ?? '—'}`], ['Surprise (pp)', ev.surprise_pp ?? 'null'], ['Bank Rate %', ev.bank_rate_percent ?? 'null']",
     "['발표 시각', kdt(ev.release_time) + ' KST'], ['실제치 (모델에 전달된 값)', ev.actual ?? '없음 — 아직 발표 전', ev.actual == null ? 'warn' : ''], ['예상치 / 이전치', `${ev.consensus ?? '—'} / ${ev.previous ?? '—'}`], ['근원 실제 / 예상 / 이전', `${ev.core_actual ?? '없음'} / ${ev.core_consensus ?? '—'} / ${ev.core_previous ?? '—'}`], ['서프라이즈 (%p)', ev.surprise_pp ?? '없음'], ['영란은행 기준금리 %', ev.bank_rate_percent ?? '없음']"),
    ("<h4>2. Market snapshot <span", "<h4>2. 시장 스냅숏 <span"),
    ("<tr><th>Symbol</th><th class=\"r\">Bid</th><th class=\"r\">Ask</th><th class=\"r\">Spread tk</th><th>Fresh</th><th>Features</th></tr>",
     "<tr><th>종목</th><th class=\"r\">매수호가</th><th class=\"r\">매도호가</th><th class=\"r\">스프레드(틱)</th><th>최신 여부</th><th>반응 지표</th></tr>"),
    ("? 'z=' + Number(m.features.z).toFixed(2) : 'null'}", "? 'z=' + Number(m.features.z).toFixed(2) : '없음'}"),
    ("<h4>3. Quant signals</h4>", "<h4>3. Quant 신호</h4>"),
    ("`<div class=\"num\">${esc(s.strategy)} ${pill(s.side)} stop ${s.stop_ticks} · target ${s.target_ticks} · ${s.holding_minutes}m</div>`",
     "`<div class=\"num\">${esc(s.strategy)} ${pill(s.side)} 손절 ${s.stop_ticks}틱 · 목표 ${s.target_ticks}틱 · ${s.holding_minutes}분</div>`"),
    ("pill('NO_SIGNAL') + ' <span class=\"mute\">The engine packet contained no quant candidate.</span>'",
     "pill('NO_SIGNAL') + ' <span class=\"mute\">엔진 입력 패킷에 Quant 후보가 없었습니다.</span>'"),
    ("<h4>4. Thesis version</h4>", "<h4>4. Thesis 버전</h4>"),
    ("|| '<span class=\"mute\">none</span>'}<div class=\"mute\" style=\"font-size:10.5px\">The engine does not record a thesis id; links are inferred from the event id.</div></li>",
     "|| '<span class=\"mute\">없음</span>'}<div class=\"mute\" style=\"font-size:10.5px\">엔진은 thesis ID를 기록하지 않습니다. 연결은 이벤트 ID로 추론한 것입니다.</div></li>"),
    ("<h4>5. LLM output <span", "<h4>5. LLM 출력 <span"),
    ("pill('engine: ' + t.engine_decision.action, 'ai')", "pill('엔진: ' + koCode(t.engine_decision.action), 'ai')"),
    ("['Model (requested)', `${esc(L.model_name ?? '—')} · ${esc(L.provider ?? '—')}`], ['Model version', L.model_version ?? 'not confirmed (' + (L.model_identity_basis ?? 'n/a') + ')', 'mute'], ['Prompt version', L.prompt_version ?? 'not recorded by engine', 'mute'], ['Confidence', L.confidence ?? '—'], ['Reason code', esc(L.reason_code ?? L.error_type ?? '—')], ['Economic channel', esc(L.economic_channel ?? '—')], ['Decision latency', msf(L.latency_ms)], ['Tokens in / out', L.usage ? `${L.usage.input_tokens} / ${L.usage.output_tokens}` : '—']",
     "['모델 (요청값)', `${esc(L.model_name ?? '—')} · ${esc(L.provider ?? '—')}`], ['모델 버전', L.model_version ?? '확인 안 됨 (' + (L.model_identity_basis ?? '—') + ')', 'mute'], ['프롬프트 버전', L.prompt_version ?? '엔진 미기록', 'mute'], ['확신도', L.confidence ?? '—'], ['사유 코드', esc(L.reason_code ?? L.error_type ?? '—')], ['경제적 경로', esc(L.economic_channel ?? '—')], ['결정 소요 시간', msf(L.latency_ms)], ['토큰 입력 / 출력', L.usage ? `${L.usage.input_tokens} / ${L.usage.output_tokens}` : '—']"),
    ("<div class=\"mute\" style=\"font-size:11px;margin-top:4px\">Supporting evidence</div>${chips(L.supporting_evidence, 'pos')}<div class=\"mute\" style=\"font-size:11px;margin-top:4px\">Counter evidence</div>",
     "<div class=\"mute\" style=\"font-size:11px;margin-top:4px\">근거</div>${chips(L.supporting_evidence, 'pos')}<div class=\"mute\" style=\"font-size:11px;margin-top:4px\">반대 근거</div>"),
    ("'<span class=\"mute\">none recorded</span>'", "'<span class=\"mute\">기록 없음</span>'"),
    ("<h4>6. Risk decision</h4>", "<h4>6. 위험 판정</h4>"),
    ("esc(R.engine_outcome ?? 'no engine outcome recorded')", "esc(R.engine_outcome ?? '엔진 결과 기록 없음')"),
    ("<h4>7. Order</h4>", "<h4>7. 주문</h4>"),
    ("`<div class=\"num\">${o.side === 'LONG' ? 'BUY' : 'SELL'} ${o.quantity} ${esc(o.symbol)} @ ${px(o.limit)} ${pill(o.status)} ${pill(o.scope, 'warn')}</div>`",
     "`<div class=\"num\">${o.side === 'LONG' ? '매수' : '매도'} ${o.quantity} ${esc(o.symbol)} @ ${px(o.limit)} ${pill(o.status)} ${pill(o.scope, 'warn')}</div>`"),
    ("pill('ORDER_' + t.order_state) + ` <span class=\"mute\">NH orders sent: ${t.nh_orders ?? 0}</span>`",
     "pill(t.order_state) + ` <span class=\"mute\">NH로 보낸 주문: ${t.nh_orders ?? 0}건</span>`"),
    ("<h4>8. Fill</h4>", "<h4>8. 체결</h4>"),
    ("<h4>9. P&amp;L / final status</h4>${kv([['Final status', esc(t.final_status)], ['Position after', t.position_after ?? '—'], ['Realized P&L', t.pnl ?? 'none — no fill', 'mute']])}",
     "<h4>9. 손익 / 최종 상태</h4>${kv([['최종 상태', esc(koCode(t.final_status))], ['결정 후 포지션', t.position_after ?? '—'], ['실현 손익', t.pnl ?? '없음 — 체결 없음', 'mute']])}"),
    # cockpit
    ("${kv([['Scheduled KST', kdt(ev.scheduled_utc)], [ev.seconds_since_release != null ? 'Since release @ capture' : 'Until release @ capture', ev.seconds_since_release != null ? Math.round(ev.seconds_since_release / 60) + ' min' : Math.round((ev.seconds_to_release || 0) / 60) + ' min', 'event']])}",
     "${kv([['발표 예정 (KST)', kdt(ev.scheduled_utc)], [ev.seconds_since_release != null ? '발표 후 경과 (저장 시점)' : '발표까지 (저장 시점)', ev.seconds_since_release != null ? Math.round(ev.seconds_since_release / 60) + '분' : Math.round((ev.seconds_to_release || 0) / 60) + '분', 'event']])}"),
    ("<tr><th>Metric</th><th class=\"r\">Cons</th><th class=\"r\">Prev</th><th class=\"r\">Actual</th><th class=\"r\">Surp</th></tr>",
     "<tr><th>지표</th><th class=\"r\">예상</th><th class=\"r\">이전</th><th class=\"r\">실제</th><th class=\"r\">차이</th></tr>"),
    ("`<span class=\"warn\">${ev.state === 'SCHEDULED' ? '—' : 'AWAIT'}</span>`", "`<span class=\"warn\">${ev.state === 'SCHEDULED' ? '—' : '대기'}</span>`"),
    ("${kv([['Data status', esc(ev.data_status), tone(ev.data_status)], ['Last ONS poll', kt(ev.last_poll?.received_at ?? ev.last_poll?.at) + ' · #' + ev.poll_count], ['Consensus locked', kt(ev.consensus_locked_at)], ['Actual received', ev.actual_received_at ? kt(ev.actual_received_at, 1) : '—'], ['Instruments', ev.instruments.filter(Boolean).join(' · ')]])}",
     "${kv([['데이터 상태', esc(koCode(ev.data_status)), tone(ev.data_status)], ['최근 ONS 확인', kt(ev.last_poll?.received_at ?? ev.last_poll?.at) + ' · ' + ev.poll_count + '회'], ['예상치 고정 시각', kt(ev.consensus_locked_at)], ['실제치 수신', ev.actual_received_at ? kt(ev.actual_received_at, 1) : '—'], ['관련 상품', ev.instruments.filter(Boolean).join(' · ')]])}"),
    (">Released together</div>", ">동시 발표</div>"),
    (">Related thesis</div>", ">관련 Thesis</div>"),
    (">Sources</div>", ">출처</div>"),
    ("<div class=\"num mute\" style=\"font-size:10.5px\">${s.as_of ? 'packet ' + kt(s.as_of) + ' · ' : ''}${esc(s.config_version)} · ${esc(s.validation_status)}</div>",
     "<div class=\"num mute\" style=\"font-size:10.5px\">${s.as_of ? '패킷 ' + kt(s.as_of) + ' · ' : ''}${esc(s.config_version)} · ${esc(koText(s.validation_status))}</div>"),
    ("<div class=\"mute\" style=\"font-size:10.5px;letter-spacing:.08em;text-transform:uppercase\">Latest action</div><div class=\"big ${last.action === 'LONG' ? 'pos' : last.action === 'SHORT' ? 'neg' : 'ai'}\">${esc(last.action ?? last.llm_status)}</div>",
     "<div class=\"mute\" style=\"font-size:10.5px;letter-spacing:.08em\">최근 결정</div><div class=\"big ${last.action === 'LONG' ? 'pos' : last.action === 'SHORT' ? 'neg' : 'ai'}\">${esc(actText(last.action, last.llm_status))}</div>"),
    (">Inspect Decision</button>", ">결정 상세 보기</button>"),
    ("${kv([['Decision time', kt(last.timestamp, 1) + ' KST'], ['Model', `${esc(last.model_name)} · ${esc(last.provider)}`], ['Model version', 'not confirmed by server', 'mute'], ['Prompt version', 'not recorded', 'mute'], ['Event', esc(last.event_id)], ['Engine action / side / qty', `${last.engine_action ?? '—'} / ${last.side ?? '—'} / ${last.quantity ?? '—'}`], ['Confidence', last.confidence ?? 'not provided'], ['Rationale code', esc(last.reason_code ?? '—')], ['Economic channel', esc(last.economic_channel ?? '—')], ['Decision latency', msf(last.latency_ms)], ['Thesis', lt?.thesis_links?.[0] ? lt.thesis_links[0].thesis_id + ' v' + lt.thesis_links[0].thesis_version + ' (inferred)' : '—']])}",
     "${kv([['결정 시각', kt(last.timestamp, 1) + ' KST'], ['모델', `${esc(last.model_name)} · ${esc(last.provider)}`], ['모델 버전', '서버 확인 안 됨', 'mute'], ['프롬프트 버전', '기록 없음', 'mute'], ['이벤트', esc(last.event_id)], ['엔진 행동 / 방향 / 수량', `${koCode(last.engine_action) ?? '—'} / ${last.side ?? '—'} / ${last.quantity ?? '—'}`], ['확신도', last.confidence ?? '제공 안 됨'], ['사유 코드', esc(last.reason_code ?? '—')], ['경제적 경로', esc(last.economic_channel ?? '—')], ['결정 소요 시간', msf(last.latency_ms)], ['Thesis', lt?.thesis_links?.[0] ? lt.thesis_links[0].thesis_id + ' v' + lt.thesis_links[0].thesis_version + ' (추론)' : '—']])}"),
    ("<span class=\"mute\">→ RISK</span>${pill(last.risk_result)}<span class=\"mute\">→ ORDER</span>${pill(last.order_state)}<span class=\"mute\">→ FILL</span>",
     "<span class=\"mute\">→ 위험</span>${pill(last.risk_result)}<span class=\"mute\">→ 주문</span>${pill(last.order_state)}<span class=\"mute\">→ 체결</span>"),
    ("<div class=\"mute\" style=\"font-size:10.5px\">POSITION M6B</div><div class=\"num\" style=\"font-size:17px;font-weight:600\">${p.position === 0 ? 'FLAT' : p.position}</div></div><div><div class=\"mute\" style=\"font-size:10.5px\">UNREALIZED</div>",
     "<div class=\"mute\" style=\"font-size:10.5px\">포지션 M6B</div><div class=\"num\" style=\"font-size:17px;font-weight:600\">${p.position === 0 ? '없음' : p.position}</div></div><div><div class=\"mute\" style=\"font-size:10.5px\">평가 손익</div>"),
    ("<div class=\"mute\" style=\"font-size:10.5px\">DAY P&amp;L</div>", "<div class=\"mute\" style=\"font-size:10.5px\">당일 손익</div>"),
    ("${kv([['Avg entry', px(p.average_entry)], ['Order status', O.orders.length ? pill(O.orders[O.orders.length - 1].status) : pill('ORDER_NOT_SUBMITTED')], ['Open orders', O.open_orders.length], ['Entries today', `${p.entries_today} / ${LIM.entries_per_day}`], ['Risk limit / trade · day', `$${LIM.loss_per_trade_usd} · $${LIM.loss_per_day_usd}`], ['Max contracts · hold', `${LIM.max_contracts} · ${LIM.max_holding_minutes}m`], ['Forced exit', p.blocked ? pill('ENTRIES BLOCKED', 'neg') : 'not triggered'], ['Reconciliation', pill(P.reconciliation.status)], ['NH account', `${P.reconciliation.nh_account} · NH orders 0`, 'mute']])}",
     "${kv([['평균 진입가', px(p.average_entry)], ['주문 상태', O.orders.length ? pill(O.orders[O.orders.length - 1].status) : pill('ORDER_NOT_SUBMITTED')], ['미체결 주문', O.open_orders.length + '건'], ['당일 진입', `${p.entries_today} / ${LIM.entries_per_day}회`], ['손실 한도 거래당 · 일', `$${LIM.loss_per_trade_usd} · $${LIM.loss_per_day_usd}`], ['최대 계약 · 보유', `${LIM.max_contracts}계약 · ${LIM.max_holding_minutes}분`], ['강제 청산', p.blocked ? pill('ENTRIES BLOCKED', 'neg') : '발동 안 함'], ['계좌 대사', pill(P.reconciliation.status)], ['NH 계좌', `${koText(P.reconciliation.nh_account)} · NH 주문 0건`, 'mute']])}"),
    ("${panel('Event &amp; Thesis Monitor', evHtml, {src: 'event_manifest · consensus_snapshot · event_capture'})}",
     "${panel('이벤트 · Thesis 모니터', evHtml, {src: 'event_manifest · consensus_snapshot · event_capture'})}"),
    ("<h2><span>Live Market Chart <span class=\"mute\" style=\"text-transform:none;letter-spacing:0\">(snapshot)</span></span>",
     "<h2><span>시세 차트 <span class=\"mute\" style=\"text-transform:none;letter-spacing:0\">(저장본)</span></span>"),
    ('aria-label="Instrument">', 'aria-label="상품">'),
    ('aria-label="Interval">', 'aria-label="간격">'),
    ("${panel('Strategy Signals', strat, {right: pill('mode ' + D.strategies.data.execution_mode)})}${panel('<span class=\"ai\">LLM Decision</span>', llm, {right: pill(S.llm.status, 'ai'), style: 'border-color:rgba(98,168,255,.4)'})}${panel('Execution Monitor', exec, {right: pill('FAKE_BROKER_ONLY', 'warn'), src: 'engine journal vs FakeBroker · fee: ' + E.fee_basis})}",
     "${panel('전략 신호', strat, {right: '<span class=\"pill\">모드 ' + esc(D.strategies.data.execution_mode) + '</span>'})}${panel('<span class=\"ai\">LLM 결정</span>', llm, {right: pill(S.llm.status, 'ai'), style: 'border-color:rgba(98,168,255,.4)'})}${panel('실행 모니터', exec, {right: pill('FAKE_BROKER_ONLY', 'warn'), src: '엔진 저널과 가상 브로커 대조 · 수수료: ' + E.fee_basis})}"),
    ("$('#cst').innerHTML = pill(((D.candles[sym + ':' + iv] || {}).status || 'NO_DATA') + ' @ capture');",
     "$('#cst').innerHTML = '<span class=\"pill\">' + esc(koCode((D.candles[sym + ':' + iv] || {}).status || 'NO_DATA')) + ' (저장 시점)</span>';"),
    # blotter
    ("const tabs = [['dec', `Decisions <span class=\"mute num\">${decisions.length}</span>`, `<table><thead><tr><th>Time KST</th><th>Decision ID</th><th>Model</th><th>LLM</th><th>Action</th><th class=\"r\">Conf</th><th>Reason</th><th class=\"r\">Signals</th><th>Risk gate</th><th>Engine outcome</th><th>Order</th><th>Final</th><th class=\"r\">Latency</th></tr></thead>",
     "const tabs = [['dec', `결정 <span class=\"mute num\">${decisions.length}</span>`, `<table><thead><tr><th>시각 KST</th><th>결정 ID</th><th>모델</th><th>LLM</th><th>행동</th><th class=\"r\">확신도</th><th>사유</th><th class=\"r\">신호</th><th>위험 판정</th><th>엔진 결과</th><th>주문</th><th>최종</th><th class=\"r\">소요</th></tr></thead>"),
    ("<td class=\"num\">${esc(d.final_status)}</td><td class=\"num r\">${msf(d.latency_ms)}</td></tr>`).join('');",
     "<td class=\"num\">${esc(koCode(d.final_status))}</td><td class=\"num r\">${msf(d.latency_ms)}</td></tr>`).join('');"),
    ("['ord', `Orders <span class=\"mute num\">${O.orders.length}</span>`, O.orders.length ? '' : empty('ORDER_NOT_SUBMITTED', `No order has been submitted. NH DEMO orders sent: ${O.nh_orders_submitted ?? 0}. ${O.scope_note}`)],",
     "['ord', `주문 <span class=\"mute num\">${O.orders.length}</span>`, O.orders.length ? '' : empty('ORDER_NOT_SUBMITTED', `제출된 주문이 없습니다. NH DEMO로 보낸 주문: ${O.nh_orders_submitted ?? 0}건. ${O.scope_note}`)],"),
    ("['fil', `Fills <span class=\"mute num\">${F.fills.length}</span>`, F.fills.length ? '' : empty('NO_FILL', 'No fill recorded. An accepted order is never shown as a fill.')],",
     "['fil', `체결 <span class=\"mute num\">${F.fills.length}</span>`, F.fills.length ? '' : empty('NO_FILL', '체결 기록이 없습니다. 접수된 주문을 체결로 표시하지 않습니다.')],"),
    ("['risk', 'Risk Events', `<table><thead><tr><th class=\"r\">Seq</th><th>Engine journal record</th><th>Payload</th></tr></thead>",
     "['risk', '위험 이벤트', `<table><thead><tr><th class=\"r\">순번</th><th>엔진 저널 기록</th><th>내용</th></tr></thead>"),
    ("['log', 'System Logs', `<table><thead><tr><th>Time KST</th><th>Type</th><th>Detail</th></tr></thead>",
     "['log', '시스템 로그', `<table><thead><tr><th>시각 KST</th><th>유형</th><th>내용</th></tr></thead>"),
    # thesis
    ("${esc(d ? d.title : 'document not found in library')}", "${esc(d ? d.title : '라이브러리에 없는 문서')}"),
    (": '<span class=\"mute\">none</span>';\n    const ol", ": '<span class=\"mute\">없음</span>';\n    const ol"),
    ("${panel('Thesis Overview', `", "${panel('Thesis 개요', `"),
    ("${esc(t.thesis_id)} · version ${v.version}", "${esc(t.thesis_id)} · 버전 ${v.version}"),
    ("${kv([['Instrument', esc(v.instrument)], ['Strategy type', esc(v.strategy_type)], ['Confidence', v.confidence ?? 'not assigned', 'mute'], ['Author type', esc(v.author_type)], ['Generated by model', v.generated_by_model ?? 'no', 'mute'], ['Valid from', kdt(v.valid_from)], ['Valid until', v.valid_until ? kdt(v.valid_until) : 'open'], ['Source', `${esc(v.source_document)} @ ${esc(v.source_commit)}`]])}",
     "${kv([['상품', esc(v.instrument)], ['전략 유형', esc(v.strategy_type)], ['확신도', v.confidence ?? '지정 안 됨', 'mute'], ['작성 주체', '연구 문서 가져오기'], ['모델 생성 여부', v.generated_by_model ?? '아니오', 'mute'], ['유효 시작', kdt(v.valid_from)], ['유효 종료', v.valid_until ? kdt(v.valid_until) : '열림'], ['원문', `${esc(v.source_document)} @ ${esc(v.source_commit)}`]])}"),
    ("A thesis is context for a decision. It never creates an order; orders come only from the LLM Decision Engine through the risk engine.",
     "Thesis는 판단의 근거일 뿐 주문을 만들지 않습니다. 주문은 LLM 결정 엔진이 내리고 위험 엔진을 통과해야만 나갑니다."),
    ("${panel('Economic causal chain', ", "${panel('경제적 인과관계', "),
    ("${panel('<span class=\"pos\">Bullish scenario</span>', esc(v.bullish_scenario))}${panel('<span class=\"neg\">Bearish scenario</span>', esc(v.bearish_scenario))}${panel('Neutral scenario', esc(v.neutral_scenario))}",
     "${panel('<span class=\"pos\">강세 시나리오</span>', esc(v.bullish_scenario))}${panel('<span class=\"neg\">약세 시나리오</span>', esc(v.bearish_scenario))}${panel('중립 시나리오', esc(v.neutral_scenario))}"),
    ("${panel('<span class=\"event\">Catalysts</span>', ", "${panel('<span class=\"event\">촉매</span>', "),
    ("${panel('Trigger conditions', ol(v.trigger_conditions))}${panel('<span class=\"neg\">Kill conditions</span>', ol(v.invalidation_conditions))}",
     "${panel('진입 조건', ol(v.trigger_conditions))}${panel('<span class=\"neg\">무효화 조건</span>', ol(v.invalidation_conditions))}"),
    ("${panel('Supporting evidence', refs(v.evidence_refs))}${panel('<span class=\"warn\">Counter-arguments / contradicting evidence</span>', refs(v.counter_evidence_refs))}",
     "${panel('근거 자료', refs(v.evidence_refs))}${panel('<span class=\"warn\">반대 논거 · 상충 근거</span>', refs(v.counter_evidence_refs))}"),
    ("${panel('Version history', `<table><thead><tr><th>Ver</th><th>Status</th><th>Valid from KST</th><th>Commit</th></tr></thead>",
     "${panel('버전 이력', `<table><thead><tr><th>버전</th><th>상태</th><th>유효 시작 KST</th><th>커밋</th></tr></thead>"),
    ("{src: 'corrections are added as new versions, never edited in place'})}", "{src: '정정은 기존 내용을 고치지 않고 새 버전으로 추가'})}"),
    ("${panel('Related decisions → trades', t.related_decisions.length ? `<table><thead><tr><th>Time KST</th><th>Decision</th><th>Action</th><th>Risk</th><th>Order</th><th>Fill</th><th>Final</th></tr></thead>",
     "${panel('관련 결정 → 거래', t.related_decisions.length ? `<table><thead><tr><th>시각 KST</th><th>결정</th><th>행동</th><th>위험</th><th>주문</th><th>체결</th><th>최종</th></tr></thead>"),
    ("<td class=\"num\">${esc(d.final_status)}</td></tr>`).join('')}</tbody></table>` : empty('NO_DECISION', 'No engine decision is linked to this thesis\\' catalyst event.'), {right: pill('INFERRED_BY_EVENT_ID', 'warn'), src: 'performance attribution: ' + t.performance_attribution.status})}",
     "<td class=\"num\">${esc(koCode(d.final_status))}</td></tr>`).join('')}</tbody></table>` : empty('NO_DECISION', '이 Thesis의 촉매 이벤트에 연결된 엔진 결정이 없습니다.'), {right: pill('INFERRED_BY_EVENT_ID', 'warn'), src: '성과 귀속: ' + koCode(t.performance_attribution.status)})}"),
    ("${panel('Theses', `<div id=\"thl\">", "${panel('Thesis 목록', `<div id=\"thl\">"),
    # replay
    ("${panel('Replay Timeline', `", "${panel('재현 타임라인', `"),
    ("<span><span class=\"ai\">▮</span> LLM decision (click)</span><span><span class=\"event\">▮</span> event / consensus</span><span><span class=\"pos\">▮</span> order</span><span><span class=\"neg\">▮</span> stream disconnected</span><span style=\"margin-left:auto\">Each decision is shown with only what was known at its own time t.</span>",
     "<span><span class=\"ai\">▮</span> LLM 결정 (클릭)</span><span><span class=\"event\">▮</span> 이벤트·예상치</span><span><span class=\"pos\">▮</span> 주문</span><span><span class=\"neg\">▮</span> 스트림 끊김</span><span style=\"margin-left:auto\">각 결정은 그 시점 t에 알 수 있던 정보만으로 보여 줍니다.</span>"),
    ("'<button id=\"rprev\" class=\"pill\" style=\"background:none;color:var(--ink);cursor:pointer\">‹ prev</button> <button id=\"rnext\" class=\"pill\" style=\"background:none;color:var(--ink);cursor:pointer\">next ›</button>'",
     "'<button id=\"rprev\" class=\"pill\" style=\"background:none;color:var(--ink);cursor:pointer\">‹ 이전</button> <button id=\"rnext\" class=\"pill\" style=\"background:none;color:var(--ink);cursor:pointer\">다음 ›</button>'"),
    ("<h2><span>Historical Market Chart — as known at t</span>", "<h2><span>과거 시세 차트 — t 시점 기준</span>"),
    ("$('#tcurl').textContent = 't = ' + kt(r.at, 1) + ' KST';", "$('#tcurl').textContent = 't = ' + kt(r.at, 1) + ' KST';"),
    ("$('#rknown').innerHTML = panel('Known at t', kv([['t (KST)', kdt(r.at)], ['Decisions so far', r.decisions_so_far], ['This decision', sid(id)], ['Event state at t', pill(ev?.state, ev?.state === 'RELEASED' ? 'event' : undefined)], ...(ev?.metrics || []).map((m) => [m.metric, `cons ${m.consensus ?? '—'} · act ${m.actual ?? 'null'}`]), ['Last closed candle', kt(r.integrity.max_candle_end)]]) + '<div class=\"mute\" style=\"font-size:11px;margin-top:6px\">Thesis versions valid at t</div>'",
     "$('#rknown').innerHTML = panel('t 시점에 알던 정보', kv([['t (KST)', kdt(r.at)], ['그때까지 결정 수', r.decisions_so_far], ['이 결정', sid(id)], ['t 시점 이벤트 상태', pill(ev?.state, ev?.state === 'RELEASED' ? 'event' : undefined)], ...(ev?.metrics || []).map((m) => [m.metric, `예상 ${m.consensus ?? '—'} · 실제 ${m.actual ?? '없음'}`]), ['마지막 확정 봉', kt(r.integrity.max_candle_end)]]) + '<div class=\"mute\" style=\"font-size:11px;margin-top:6px\">t 시점에 유효한 Thesis 버전</div>'"),
    ("src: 'only minutes closed at or before t; model input checked against t'});", "src: 't 이전에 닫힌 분봉만 사용 · 모델 입력의 시점 검사 완료'});"),
    ("$('#rpost').innerHTML = panel('<span class=\"warn\">After t — post-hoc outcome</span>', '<div class=\"mute\" style=\"font-size:11.5px\">Created after t. Not available to any decision at or before t.</div>' + kv([['Final status', esc(r.outcome?.final_status ?? '—')], ['Fills', (r.outcome?.fills || []).length], ['Later decisions', r.later_decisions]]));",
     "$('#rpost').innerHTML = panel('<span class=\"warn\">t 이후 — 사후 결과</span>', '<div class=\"mute\" style=\"font-size:11.5px\">t 이후에 생긴 정보입니다. t 시점의 어떤 결정에도 쓰일 수 없었습니다.</div>' + kv([['최종 상태', esc(koCode(r.outcome?.final_status ?? '—'))], ['체결', (r.outcome?.fills || []).length + '건'], ['이후 결정', r.later_decisions + '건']]));"),
    ("$('#rinsp').innerHTML = panel('<span class=\"ai\">Decision Inspector</span>', traceHtml(t)", "$('#rinsp').innerHTML = panel('<span class=\"ai\">결정 상세</span>', traceHtml(t)"),
    ("else $('#rinsp').innerHTML = panel('Decision Inspector', empty('NO_DECISION'));", "else $('#rinsp').innerHTML = panel('결정 상세', empty('NO_DECISION'));"),
    # research
    ("${panel('Strategy Research &amp; Evaluation', `", "${panel('전략 연구 · 평가', `"),
    ("${kv([['Offline backtest status', esc(R.offline_backtest.status), 'warn'], ['Deployment gate', esc(R.offline_backtest.deployment_gate), 'warn']])}${kv([['Frozen events (historical)', R.historical_recovery.frozen_events], ['Formal (PIT-eligible) events', R.historical_recovery.formal_events, 'warn'], ['Simulated trades', R.historical_recovery.actual_simulated_trades]])}${kv([['Results shown', 'net of costs'], ['Sharpe', esc(R.sharpe.status), 'mute'], ['Cost scenario', sc]])}",
     "${kv([['오프라인 백테스트', esc(koCode(R.offline_backtest.status)), 'warn'], ['배포 승인', esc(koCode(R.offline_backtest.deployment_gate)), 'warn']])}${kv([['고정한 과거 이벤트', R.historical_recovery.frozen_events + '건'], ['시점 적격(정식) 이벤트', R.historical_recovery.formal_events + '건', 'warn'], ['모의 거래', R.historical_recovery.actual_simulated_trades + '건']])}${kv([['표시 기준', '비용 차감 후'], ['샤프 지수', esc(koCode(R.sharpe.status)), 'mute'], ['비용 시나리오', '슬리피지 편도 1틱']])}"),
    ("No live shadow LLM process exists; policies are compared only by independent offline re-runs on the same events.",
     "실시간 SHADOW LLM 프로세스는 없으며, 정책 비교는 같은 이벤트를 독립적으로 오프라인 재실행해서만 합니다."),
    ("${panel('Strategy comparison', `<table><thead><tr><th>Strategy</th><th>Offline status</th><th class=\"r\">Eligible ev.</th><th class=\"r\">Excluded</th><th class=\"r\">Signals</th><th class=\"r\">Trades</th><th class=\"r\">Net P&amp;L</th><th class=\"r\">Win rate</th><th class=\"r\">PF</th><th class=\"r\">MDD</th></tr></thead><tbody>${rows}</tbody></table>`, {src: 'week05/results/backtest.json · \"n/a\" = not estimable (no eligible event or no trade), never zero'})}",
     "${panel('전략 비교', `<table><thead><tr><th>전략</th><th>오프라인 상태</th><th class=\"r\">적격 이벤트</th><th class=\"r\">제외</th><th class=\"r\">신호</th><th class=\"r\">거래</th><th class=\"r\">순손익</th><th class=\"r\">승률</th><th class=\"r\">손익비</th><th class=\"r\">MDD</th></tr></thead><tbody>${rows}</tbody></table>`, {src: 'week05/results/backtest.json · \"n/a\" = 추정 불가(적격 이벤트나 거래 없음), 0이 아님'})}"),
    ("${panel('Cumulative P&amp;L · Drawdown · Distribution', empty('NOT_COMPUTABLE', 'There are no offline trades and no live fills, so there is no P&L curve, drawdown or return distribution to draw.'))}",
     "${panel('누적 손익 · 낙폭 · 수익 분포', empty('NOT_COMPUTABLE', '오프라인 거래와 실시간 체결이 모두 없어 손익 곡선, 낙폭, 수익 분포를 그릴 수 없습니다.'))}"),
    ("${panel('<span class=\"ai\">LLM decision attribution — live engine</span>', `<div class=\"grid cards2\" style=\"gap:18px\">${kv([['Model calls recorded', L.model_calls], ['Decisions with engine outcome', L.decisions_recorded], ['Valid model answers', L.valid_decisions], ['With quant candidates', L.decisions_with_quant_candidates]])}${kv([['Orders (FakeBroker)', L.orders], ['Fills (FakeBroker)', L.fills], ['NH orders', L.nh_orders], ['Realized P&L', usd(L.realized_pnl_usd)]])}</div>${bars(L.actions, 'var(--ai)')}`)}",
     "${panel('<span class=\"ai\">LLM 결정 기여 — 실시간 엔진</span>', `<div class=\"grid cards2\" style=\"gap:18px\">${kv([['기록된 모델 호출', L.model_calls + '건'], ['엔진 결과가 있는 결정', L.decisions_recorded + '건'], ['유효한 모델 응답', L.valid_decisions + '건'], ['Quant 후보가 있던 결정', L.decisions_with_quant_candidates + '건']])}${kv([['주문 (가상 브로커)', L.orders + '건'], ['체결 (가상 브로커)', L.fills + '건'], ['NH 주문', L.nh_orders + '건'], ['실현 손익', usd(L.realized_pnl_usd)]])}</div>${bars(Object.fromEntries(Object.entries(L.actions || {}).map(([k, n]) => [koCode(k), n])), 'var(--ai)')}`)}"),
    ("${panel('Event eligibility grade', bars(Object.fromEntries(Object.entries(R.event_grades).map(([g, n]) => ['grade ' + g, n])), 'var(--event)'), {src: 'A = formal PIT, B = exploratory, C = excluded'})}${panel('Grade by event type', ",
     "${panel('이벤트 적격 등급', bars(Object.fromEntries(Object.entries(R.event_grades).map(([g, n]) => [g + '등급', n])), 'var(--event)'), {src: 'A = 정식 시점 기준, B = 탐색용, C = 제외'})}${panel('이벤트 유형별 등급', "),
    ("${panel('<span class=\"warn\">Why events are excluded</span>', bars(R.exclusion_reasons, 'var(--warn)'))}", "${panel('<span class=\"warn\">이벤트 제외 사유</span>', bars(R.exclusion_reasons, 'var(--warn)'))}"),
    # evidence
    ("${panel('Library', list, {right: `<span class=\"num\">${docs.length}</span>`, bodyStyle: 'max-height:720px', src: 'internal document library: ' + D.evidence.data.adapter.internal_library})}${panel('Evidence Graph — TH-UKCPI-2026-10 subgraph', svg, {bodyStyle: 'overflow:auto', src: G.nodes.length + ' nodes · ' + G.edges.length + ' edges · dashed = inferred link (not recorded by the engine)'})}",
     "${panel('문서 라이브러리', list, {right: `<span class=\"num\">${docs.length}</span>`, bodyStyle: 'max-height:720px', src: '사내 문서 라이브러리: ' + koCode(D.evidence.data.adapter.internal_library)})}${panel('근거 그래프 — TH-UKCPI-2026-10 관련 부분', svg, {bodyStyle: 'overflow:auto', src: '노드 ' + G.nodes.length + '개 · 연결 ' + G.edges.length + '개 · 점선 = 추론 연결 (엔진 미기록)'})}"),
    ("${d.system_received_at ? ' · received ' + kdt(d.system_received_at) : ''}", "${d.system_received_at ? ' · 수신 ' + kdt(d.system_received_at) : ''}"),
    # health
    ("'no timestamp pair recorded'", "'시각 쌍이 기록되지 않음'"),
    ("<td class=\"num r\">${l ? msf(l.p50_ms) : 'not measured'}</td>", "<td class=\"num r\">${l ? msf(l.p50_ms) : '측정 안 함'}</td>"),
    ("${panel('Connections @ capture', kv([['Feed', pill(H.feed.status)], ['Market session (CME FX)', esc(H.feed.session)], ['Last market tick', kt(H.feed.last_market_message_at, 1) + ' KST'], ['Stale threshold', H.feed.stale_after_s + 's without any message'], ['Last decision', kt(H.last_decision_at) + ' KST'], ['Last fill', H.last_fill ? H.last_fill.price : 'none']]), {right: pill(H.feed.status)})}",
     "${panel('연결 상태 (저장 시점)', kv([['시세 수신', pill(H.feed.status)], ['거래 세션 (CME FX)', esc(koCode(H.feed.session))], ['마지막 시세', kt(H.feed.last_market_message_at, 1) + ' KST'], ['지연 판정 기준', H.feed.stale_after_s + '초 무수신'], ['마지막 결정', kt(H.last_decision_at) + ' KST'], ['마지막 체결', H.last_fill ? H.last_fill.price : '없음']]), {right: pill(H.feed.status)})}"),
    ("${panel('Engine process (week05.live_cpi)', kv([['Collector alive', String(H.collector.alive), H.collector.alive ? 'pos' : 'neg'], ['Runs until', kt(H.collector.until) + ' KST'], ['Mode', esc(es.mode)],",
     "${panel('엔진 프로세스 (week05.live_cpi)', kv([['수집기 실행', H.collector.alive ? '실행 중' : '중지', H.collector.alive ? 'pos' : 'neg'], ['실행 종료 예정', kt(H.collector.until) + ' KST'], ['모드', esc(koCode(es.mode))],"),
    ("['ONS status', esc(es.ons_status)], ['NH orders enabled', String(H.collector.nh_orders_enabled), H.collector.nh_orders_enabled ? 'neg' : 'pos'], ['NH DEMO / REAL orders sent', `${es.nh_demo_orders} / ${es.nh_live_orders}`]]",
     "['ONS 상태', esc(koCode(es.ons_status))], ['NH 주문 허용', H.collector.nh_orders_enabled ? '켜짐' : '꺼짐', H.collector.nh_orders_enabled ? 'neg' : 'pos'], ['NH 주문 (모의 / 실계좌)', `${es.nh_demo_orders} / ${es.nh_live_orders}건`]]"),
    ("${panel('LLM &amp; Risk', kv([['Provider / model (requested)', `${esc(H.llm.provider)} / ${esc(H.llm.model_name)}`], ['Model identity basis', esc(H.llm.model_identity_basis), 'mute'], ['Calls / valid', `${H.llm.calls} / ${H.llm.valid_calls}`], ['Last call', kt(H.llm.last_call_at) + ' · ' + esc(H.llm.last_status)], ['Risk engine', pill(H.risk.status)], ['Reconciled / ownership', `${H.risk.engine_state?.reconciled} / ${H.risk.engine_state?.ownership_ok}`]]), {right: pill(H.llm.status, 'ai')})}",
     "${panel('LLM · 위험관리', kv([['제공자 / 모델 (요청값)', `${esc(H.llm.provider)} / ${esc(H.llm.model_name)}`], ['모델 식별 근거', esc(H.llm.model_identity_basis), 'mute'], ['호출 / 유효', `${H.llm.calls} / ${H.llm.valid_calls}건`], ['마지막 호출', kt(H.llm.last_call_at) + ' · ' + esc(koCode(H.llm.last_status))], ['위험 엔진', pill(H.risk.status)], ['대사 / 소유권 확인', `${H.risk.engine_state?.reconciled ? '완료' : '미완료'} / ${H.risk.engine_state?.ownership_ok ? '정상' : '확인 필요'}`]]), {right: pill(H.llm.status, 'ai')})}"),
    ("${panel('Latency — measured values only', `<table><thead><tr><th>Stage</th><th class=\"r\">p50</th><th class=\"r\">p95</th><th class=\"r\">n</th><th>Definition</th></tr></thead><tbody>${lrow('NH source → collector (6BZ26)', lat['6BZ26'])}${lrow('NH source → collector (M6BZ26)', lat['M6BZ26'])}${lrow('Collector → terminal backend', lat.backend_processing)}${lrow('LLM decision', llmLat.length ? {p50_ms: llmLat[Math.floor(llmLat.length / 2)], p95_ms: llmLat[Math.floor(.95 * (llmLat.length - 1))], n: llmLat.length, definition: 'model call start → response received (engine record)'} : null)}${lrow('Quant signal', null)}${lrow('Order submission / acknowledgement', null)}</tbody></table>`, {src: 'stages without a recorded timestamp pair are shown as \"not measured\", never as 0 ms'})}",
     "${panel('지연 시간 — 측정한 값만 표시', `<table><thead><tr><th>구간</th><th class=\"r\">중앙값</th><th class=\"r\">95%</th><th class=\"r\">표본</th><th>정의</th></tr></thead><tbody>${lrow('NH 원천 → 수집기 (6BZ26)', lat['6BZ26'])}${lrow('NH 원천 → 수집기 (M6BZ26)', lat['M6BZ26'])}${lrow('수집기 → 터미널 백엔드', lat.backend_processing)}${lrow('LLM 결정', llmLat.length ? {p50_ms: llmLat[Math.floor(llmLat.length / 2)], p95_ms: llmLat[Math.floor(.95 * (llmLat.length - 1))], n: llmLat.length, definition: '모델 호출 시작 → 응답 수신 (엔진 기록)'} : null)}${lrow('Quant 신호', null)}${lrow('주문 제출 / 확인', null)}</tbody></table>`, {src: '시각 쌍이 없는 구간은 0 ms가 아니라 \"측정 안 함\"으로 표시'})}"),
    ("${panel('NH stream counters (engine)', ", "${panel('NH 스트림 수신 건수 (엔진)', "),
    ("${panel('NH stream connection log', `<table><thead><tr><th>Time KST</th><th>State</th></tr></thead>", "${panel('NH 스트림 연결 기록', `<table><thead><tr><th>시각 KST</th><th>상태</th></tr></thead>"),
    # footer
    ("$('#foot').innerHTML = `THESIS TERMINAL snapshot · captured ${esc(kdt(D.captured_at))} KST · data: NH DEMO market data and engine records of week05.live_cpi (NH orders disabled, FakeBroker) · branch feat/week05-agentic-trading-terminal · no account numbers, credentials or write capability in this file.`;",
     "$('#foot').innerHTML = `THESIS TERMINAL 저장본 · ${esc(kdt(D.captured_at))} KST 저장 · 데이터: NH DEMO 시세와 week05.live_cpi 엔진 기록 (NH 주문 꺼짐, 가상 브로커) · 브랜치 feat/week05-agentic-trading-terminal · 이 파일에는 계좌번호, 인증 정보, 쓰기 기능이 없습니다. 상태 표시는 한국어이며, 마우스를 올리면 원래 상태 코드가 보입니다.`;"),
]


def main():
    html = SRC.read_text(encoding='utf-8')
    missing = []
    for old, new in R:
        if old not in html:
            missing.append(old[:90])
            continue
        html = html.replace(old, new)
    if missing:
        raise SystemExit('unmatched UI strings:\n' + '\n'.join(missing))
    html = html.replace('<html lang="ko">', '<html lang="ko">', 1)
    marker = '<script>\nconst D = localize('
    assert marker in html
    html = html.replace(marker, '<script>\n' + KO_JS.read_text(encoding='utf-8') + '\n</script>\n' + marker, 1)
    OUT.write_text(html, encoding='utf-8')
    print(OUT, len(R), 'replacements')


if __name__ == '__main__':
    main()
