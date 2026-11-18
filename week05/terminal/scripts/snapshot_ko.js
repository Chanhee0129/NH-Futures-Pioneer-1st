// 한국어 표시 계층: 스냅샷 데이터의 영어 문구와 상태 코드를 한국어로 바꿔 보여 준다.
// 원본 값(상태 코드, ID)은 판정과 색상 계산에 그대로 쓰고, 화면 글자만 바꾼다.

const KO_CODE = {
  // 연결·상태
  LIVE: '실시간', STALE: '지연', DISCONNECTED: '연결 끊김', MARKET_CLOSED: '장 마감', NO_DATA: '데이터 없음', SNAPSHOT: '저장본',
  CONNECTED: '연결됨', LLM_NOT_CONNECTED: 'LLM 미연결', LAST_CALL_FAILED: '최근 호출 실패', READY: '준비', BLOCKED: '차단',
  NOT_RECONCILED: '대사 전', NO_ENGINE_STATE: '엔진 상태 없음', RECONCILED: '대사 일치', MISMATCH: '대사 불일치',
  OPEN: '거래 중', OK: '정상', GO: '가능', RUNNING: '실행 중', NOT_RUNNING: '중지', UNKNOWN: '알 수 없음',
  HISTORICAL_SNAPSHOT: '과거 저장본', 'FRESH': '최신', 'NO_QUOTE': '호가 없음',
  // 이벤트
  SCHEDULED: '발표 전', AWAITING_DATA: '수신 대기', RELEASED: '발표됨', REVISION_DETECTED: '수정 감지',
  PRE_RELEASE_ACTUAL_NULL: '발표 전 · 실제치 없음', WAITING_FOR_OFFICIAL_RELEASE: '공식 발표 대기', CAPTURED: '수집 완료',
  // 결정
  WAIT: '관망', LONG: '매수 진입', SHORT: '매도 진입', EXIT: '청산', ENTER_LONG: '매수 진입', ENTER_SHORT: '매도 진입',
  NO_TRADE: '거래 안 함', HOLD: '보유 유지', NO_DECISION: '결정 없음', NO_ACTION: '행동 없음', LLM_FAIL: 'LLM 실패',
  VALID: '유효', LLM_FAILED_NO_ENTRY: 'LLM 실패 · 진입 없음', LLM_FAILED_NO_ORDER: 'LLM 실패 · 주문 없음',
  ENGINE_OUTCOME_NOT_RECORDED: '엔진 결과 미기록', AS_OF_T: 't 시점 상태',
  // 위험·주문·체결
  PASSED: '통과', REJECTED: '거부', NOT_EVALUATED: '평가 불필요', NOT_REACHED: '도달 안 함', NOT_RECORDED: '기록 없음',
  NOT_YET_RECORDED_AT_T: 't 시점 미기록', UNCLASSIFIED: '미분류',
  NOT_SUBMITTED: '미제출', ORDER_NOT_SUBMITTED: '주문 미제출', ORDER_NOT_SUBMITTED_AT_T: 't 시점 미제출', SUBMITTED: '제출됨',
  ACCEPTED: '접수', FILLED: '체결', CANCELLED: '취소', REJECTED_BY_BROKER: '브로커 거부', REQUESTED: '요청됨',
  ACKNOWLEDGED: '확인됨', NO_FILL: '체결 없음', FAKE_BROKER_ONLY: '가상 브로커 전용', 'ENTRIES BLOCKED': '진입 차단',
  // 신호·검증
  NO_SIGNAL: '신호 없음', UNAVAILABLE: '사용 불가', NEUTRAL: '중립', INVALID: '무효',
  UNVERIFIED: '미검증', NOT_VERIFIED: '미검증', ACTIVE_OBSERVATION: '관찰 중', INSUFFICIENT: '근거 부족',
  NOT_COMPUTABLE: '계산 불가', NOT_CONNECTED: '연결 안 됨', NOTHING_SELECTED: '선택 없음',
  VALID_AT_T: 't 시점 유효', NO_VERSION_VALID_AT_T: 't 시점 유효 버전 없음', INFERRED_BY_EVENT_ID: '이벤트 ID로 추론',
  NO_FUTURE_DATA: '미래 데이터 없음', FUTURE_DATA_LEAK: '미래 데이터 혼입',
  PARTIAL_PRE_RELEASE: '부분 · 발표 전', NO_GO_NH_ORDERS_DISABLED: '불가 · NH 주문 꺼짐',
  NO_VALIDATED_OUT_OF_SAMPLE_EDGE: '검증된 표본 외 우위 없음', ACTUAL_ACCOUNT_FEES_NOT_VERIFIED: '실제 수수료 미검증',
  OFFICIAL_ACTUAL_PENDING: '공식 실제치 대기', BLOCKED_NO_ELIGIBLE_EVENTS: '차단 · 적격 이벤트 없음',
  VALIDATED_POLICY_REPLAY: '검증 정책 재실행', RESEARCH_UNVALIDATED: '연구용 · 미검증',
  BLOCKED_NO_PIT_ELIGIBLE_TEST_EVENTS: '차단 · 시점 적격 시험 이벤트 없음', BLOCKED_NO_A_OR_B_EVENTS: '차단 · A/B 등급 이벤트 없음',
  STRATEGY_REPORT: '전략 보고서', RESEARCH_NOTE: '연구 노트', THESIS_DOCUMENT: 'Thesis 문서', SYSTEM_STATUS: '시스템 상태',
  ECONOMIC_CALENDAR: '경제 캘린더', ECONOMIC_RELEASE: '경제지표 발표', POLICY_ANNOUNCEMENT: '정책 발표', DECISION_RECORD: '결정 기록',
  CONNECTING: '연결 중', DEMO: 'DEMO', BUY: '매수', SELL: '매도',
};

const KO_TEXT = {
  // 전략 신호 사유
  'Reaction features are only computed from release + 3 min': '반응 지표는 발표 3분 뒤부터 계산됩니다',
  'Candidate in engine packet': '엔진 입력 패킷에 후보가 있습니다',
  'Engine computed features but produced no candidate': '엔진이 지표를 계산했지만 후보가 없습니다',
  'No engine decision packet recorded': '엔진 결정 패킷이 기록되지 않았습니다',
  'Reaction features missing in engine packet': '엔진 패킷에 반응 지표가 없습니다',
  'Independent QUANT_BASELINE mode is not running; the live process runs LLM_DECISION only (no background shadow). Offline results are in Strategy Research.':
    '독립 QUANT_BASELINE 모드는 실행되지 않습니다. 실시간 프로세스는 LLM_DECISION 모드만 실행하며 백그라운드 SHADOW도 없습니다. 오프라인 결과는 전략 연구 화면에 있습니다.',
  'UNVERIFIED (no eligible OOS events)': '미검증 (적격 표본 외 이벤트 없음)',
  Continuation: '지속형 (Continuation)', Reversal: '반전형 (Reversal)', 'Quant Baseline': 'Quant 기준선',
  // 위험 판정 설명
  'Model chose no trade; risk gate not needed': '모델이 거래하지 않기로 해 위험 검사가 필요 없었습니다',
  'Model chose to keep the current position': '모델이 현재 포지션 유지를 선택했습니다',
  'Model call failed; engine waits, no Quant fallback order': '모델 호출 실패. 엔진은 관망하며 Quant 대체 주문은 내지 않습니다',
  'Model call failed; no entry': '모델 호출 실패. 진입하지 않습니다',
  'Model unavailable; no entry': '모델을 쓸 수 없어 진입하지 않습니다',
  'Model answer older than 40 s; no order authority': '모델 응답이 40초보다 오래되어 주문 권한이 없습니다',
  'Answer did not match the frozen input packet': '응답이 고정된 입력 패킷과 일치하지 않았습니다',
  'Engine guard: no fresh executable quote': '엔진 보호 장치: 체결 가능한 최신 호가 없음',
  'Engine guard: official Actual not yet captured': '엔진 보호 장치: 공식 실제치 미수집',
  'Engine guard: ONS revision detected': '엔진 보호 장치: ONS 수정 감지',
  'Engine guard: market stream disconnected': '엔진 보호 장치: 시세 스트림 끊김',
  'Engine guard: data unavailable': '엔진 보호 장치: 데이터 없음',
  'Model direction has no validated policy': '모델이 고른 방향에 검증된 정책이 없습니다',
  'Conflicting candidates': '후보 신호가 서로 충돌합니다',
  'Decision id already used': '이미 사용된 결정 ID입니다',
  'Order state unknown; entries halted': '주문 상태를 알 수 없어 진입을 멈췄습니다',
  'Order request written before submission': '제출 전에 주문 요청을 기록했습니다',
  'Order acknowledged, not filled': '주문이 확인됐지만 체결되지 않았습니다',
  'Broker rejected the order': '브로커가 주문을 거부했습니다',
  'Fill reconciled': '체결 대사 완료',
  'Order reached the broker adapter': '주문이 브로커 어댑터에 도달했습니다',
  'Engine wrote no outcome for this model call': '이 모델 호출에 대한 엔진 결과가 없습니다',
  'The engine wrote its outcome after t': '엔진이 결과를 t 이후에 기록했습니다',
  // 이벤트·지표
  'Consumer price inflation, UK: October 2026': '영국 2026년 10월 소비자물가 (ONS)',
  'CPI YoY %': 'CPI 전년비 %', 'Core CPI YoY %': '근원 CPI 전년비 %',
  'core CPI': '근원 CPI', 'services inflation': '서비스 물가', 'producer price inflation': '생산자물가', 'services CPI': '서비스 CPI',
  'ONS release page': 'ONS 발표 페이지', 'Consensus source': '예상치 출처',
  'UK CPI YoY / Core CPI YoY': '영국 CPI 전년비 / 근원 CPI 전년비',
  // 타임라인
  'UK CPI scheduled release': '영국 CPI 발표 예정 시각', 'Consensus snapshot locked': '사전 예상치 고정',
  'NH stream connected': 'NH 스트림 연결', 'NH stream disconnected': 'NH 스트림 끊김', SUPERVISOR_START: '감독 프로세스 시작',
  // 연구
  'No-trade baseline (theoretical zero)': '무거래 기준선 (이론상 0)',
  'Quant baseline: initial momentum after t0+3m': 'Quant 기준선: 발표 3분 뒤 초기 모멘텀',
  'Week05 Continuation / Reversal rules': 'Week05 지속형·반전형 규칙',
  'LLM decision policy': 'LLM 결정 정책',
  'No A/B sample means profitability, win rate, net P&L and MDD are not estimable, not zero.':
    'A/B 등급 표본이 없어 수익성·승률·순손익·MDD를 추정할 수 없습니다. 0이라는 뜻이 아닙니다.',
  'live engine session(s) on 2026-11-18, FakeBroker': '2026-11-18 실시간 엔진 세션, 가상 브로커',
  // 실행
  'assumed USD 1 per side (not a verified account fee)': '편도 USD 1 가정 (검증된 계좌 수수료 아님)',
  'Engine runs with FakeBroker: these are NOT NH DEMO orders. NH order API is never called.':
    '엔진은 가상 브로커(FakeBroker)로 동작합니다. NH DEMO 주문이 아니며 NH 주문 API는 호출되지 않습니다.',
  NOT_QUERIED: '조회 안 함',
  // 지연 정의
  'collector receive time minus NH source time (1-second resolution); not a pure exchange->backend network latency':
    '수집기 수신 시각 − NH 원천 시각 (1초 해상도). 거래소→백엔드 순수 네트워크 지연이 아닙니다',
  'terminal processing time minus collector receive time (includes file-tail polling interval)':
    '터미널 처리 시각 − 수집기 수신 시각 (파일 읽기 주기 포함)',
  // 근거 문서
  'Week05 macro event study (research report)': 'Week05 거시 이벤트 연구 보고서',
  'Week05 cost-aware backtest result': 'Week05 비용 반영 백테스트 결과',
  'Week05 completion verdict (NO_GO)': 'Week05 최종 판정 (NO_GO)',
  'Historical PIT recovery of 48 UK releases': '영국 지표 48건 시점 기준(PIT) 과거 복원',
  'Historical recovery backtest summary (BLOCKED)': '과거 복원 백테스트 요약 (차단)',
  'UK CPI 2026-11-18 live capture design': '2026-11-18 영국 CPI 실시간 수집 설계',
  'Live capture status (ORDER_GO / STRATEGY_EVIDENCE)': '실시간 수집 상태 (ORDER_GO / STRATEGY_EVIDENCE)',
  'Locked pre-release consensus snapshot (headline 3.7 / core 2.8)': '발표 전 고정 예상치 (헤드라인 3.7 / 근원 2.8)',
  'BoE Monetary Policy Summary, November 2026 (Bank Rate 4%)': '영란은행 2026년 11월 통화정책 요약 (기준금리 4%)',
  'ONS release page: Consumer price inflation, UK: October 2026': 'ONS 발표 페이지: 영국 2026년 10월 소비자물가',
  'repository file': '저장소 파일',
  'HTTP capture (week05.live_cpi.sources)': 'HTTP 수집 (week05.live_cpi.sources)',
  'No authorised API to an internal document library is configured; evidence comes from repository files and captured public sources.':
    '사내 문서 라이브러리에 연결할 승인된 API가 없습니다. 근거는 저장소 파일과 수집한 공개 자료에서 가져옵니다.',
};

// 사전에 없는 문장은 앞부분이 일치하는 규칙으로 바꾼다.
const KO_PATTERNS = [
  [/^Consensus source: (.*)$/, '예상치 출처: $1'],
  [/^engine session end: (.*)$/, '엔진 세션 종료: $1'],
  [/^Decision record (\w+) \((.*)\)$/, '결정 기록 $1 ($2)'],
  [/^Risk engine rejected: (.*)$/, '위험 엔진 거부: $1'],
  [/^(WAIT|LONG|SHORT|EXIT|LLM_FAILED_NO_ENTRY|VALID) -> (.*)$/, (m, a, b) => `${KO_CODE[a] ?? a} → ${KO_CODE[b] ?? b}`],
];

function koText(s) {
  if (typeof s !== 'string') return s;
  if (KO_TEXT[s] !== undefined) return KO_TEXT[s];
  for (const [re, rep] of KO_PATTERNS) if (re.test(s)) return s.replace(re, rep);
  return s;
}
const koCode = (s) => (s == null ? s : KO_CODE[s] ?? KO_CODE[String(s).toUpperCase()] ?? koText(String(s)));

// Thesis 본문 한국어판 (week05/README.md §1, week05/live_cpi/README.md 기준)
const THESIS_KO = {
  'TH-W05-H1-CONTINUATION': {
    title: '영국 거시지표 발표 충격이 GBP 선물에서 이어진다',
    economic_hypothesis: '영국 CPI·소매판매 발표가 영란은행 정책 기대를 바꾸고, 정보가 점진적으로 반영되면 발표 직후 GBP의 첫 움직임이 5~30분간 이어진다.',
    causal_mechanism: ['영국 지표 발표 (CPI·소매판매)', '영란은행 금리 경로 기대 수정', 'GBP 재평가', '주문 유입이 첫 방향을 유지', '발표 후 3분 극값 돌파'],
    bullish_scenario: '예상보다 높은 물가에 근원·서비스 물가가 동조하고, 확정 봉 기준으로 GBP가 발표 전 범위와 3분 고점을 1틱 이상 돌파한다.',
    bearish_scenario: '예상보다 낮은 지표로 확정 봉 기준 GBP가 발표 전 범위와 3분 저점을 1틱 이상 하향 돌파한다.',
    neutral_scenario: '|Z| < 1.5이거나 확정 봉 돌파가 없으면 후보 없음 (SMALL_IMPULSE / WAIT_CONFIRMATION).',
    catalyst: ['영국 CPI', '영국 소매판매'],
    trigger_conditions: ['|Z| ≥ 1.5, Z = log(P[t0+3분]/Ppre) / (sigma_1분 × √3)', '종가가 발표 전 범위를 벗어남', 't0+3분 이후 확정 봉이 첫 극값을 1틱 이상, 직전 종가를 넘어섬'],
    invalidation_conditions: ['손절 = ceil(1.5 × sigma × √3 × 가격 / 틱) 틱', '최대 보유 30분', '구조 붕괴', '일일 손실 USD 75', '17:30 KST 이후 진입 금지'],
    status_reason: 'README §1 표: H1 미검증. 백테스트 상태 BLOCKED_NO_PIT_ELIGIBLE_TEST_EVENTS, 적격 이벤트 창 없음.',
  },
  'TH-W05-H2-REVERSAL': {
    title: '영국 지표 발표 직후의 과잉 반응은 되돌려진다',
    economic_hypothesis: '참가자가 헤드라인에 과잉 반응한 뒤 세부 내용(근원·서비스 물가, PPI, 성장 위험)을 읽으면서 첫 움직임이 발표 전 가격 쪽으로 되돌아간다.',
    causal_mechanism: ['영국 지표 발표', '헤드라인 중심의 첫 충격', '세부 내용이 헤드라인과 상충', '50% 이상 되돌림', '첫 충격 반대 방향 종가'],
    bullish_scenario: '첫 GBP 급락이 50% 이상 되돌려지고 아직 발표 전 가격 아래에서 상승 종가가 나오면 발표 전 가격 쪽으로 매수.',
    bearish_scenario: '첫 GBP 급등이 50% 이상 되돌려지고 아직 발표 전 가격 위에서 하락 종가가 나오면 발표 전 가격 쪽으로 매도.',
    neutral_scenario: '되돌림이 50% 미만이거나 발표 전 가격까지 남은 공간이 없으면 후보 없음.',
    catalyst: ['영국 CPI', '영국 소매판매'],
    trigger_conditions: ['유의미한 첫 충격 (|Z| ≥ 1.5)', '되돌림 ≥ 0.5', '직전 종가 대비 충격 반대 방향 이동', '가격이 현재가와 발표 전 가격 사이에 있음'],
    invalidation_conditions: ['변동성 손절', '목표 = 발표 전 가격까지의 틱 수', '최대 보유 30분', '지속형 후보와 충돌하면 거래 안 함'],
    status_reason: 'README §1 표: H2 미검증.',
  },
  'TH-W05-H3-SURPRISE': {
    title: '발표 시점 기준 예상치 대비 서프라이즈가 가격 규칙을 개선한다',
    economic_hypothesis: '실제치 − 발표 전 예상치(같은 단위)를 조건으로 쓰면, 같은 이벤트에서 가격만 쓰는 기준선보다 표본 외 성과가 나아진다.',
    causal_mechanism: ['발표 전 예상치 고정', '최초 발표 실제치 관측', '%p 단위 서프라이즈', '기대 충격의 크기', '서프라이즈에 따른 가격 반응'],
    bullish_scenario: '근원·서비스 물가가 동조하고 성장 우려가 없는 양(+)의 CPI 서프라이즈.',
    bearish_scenario: '음(−)의 서프라이즈, 또는 스태그플레이션으로 읽히는 양의 서프라이즈.',
    neutral_scenario: '예상 부합: 서프라이즈 ≈ 0.',
    catalyst: ['영국 CPI'],
    trigger_conditions: ['예상치 확보 시각 < 발표 시각', '최초 발표값 검증, 수정 없음', '실제치 이용 가능 시각 ≤ 판단 시각'],
    invalidation_conditions: ['예상치 스냅숏 변경', '수정 감지', '단위 불일치'],
    status_reason: 'README §1 표: H3는 예상치 부재로 차단. 과거 복원: 정식 이벤트 0건.',
  },
  'TH-UKCPI-2026-10': {
    title: '영국 2026년 10월 CPI (11/18 16:00 KST) — GBP 반응, 방향 자동 결정 없음',
    economic_hypothesis: '10월 CPI가 고정된 발표 전 예상치(헤드라인 3.7%, 근원 2.8%, 이전 3.5% / 2.8%)와 다르면 영란은행 기대(기준금리 4%)가 바뀌어 GBP가 재평가될 수 있다. 높은 CPI를 자동으로 GBP 매수로 연결하지 않는다.',
    causal_mechanism: ['ONS 공식 실제치 수집', '서프라이즈 = 실제치 − 고정 예상치 (%p)', '영란은행 기대 경로 (가설)', 'M6B/6B 확정 봉 가격 반응', '기존 지속형·반전형 후보', 'LLM LONG/SHORT/WAIT/EXIT', '위험 엔진', '가상 브로커'],
    bullish_scenario: '헤드라인·근원이 예상을 웃돌고 서비스 물가가 동조하면 t0+3분 이후 지속형 매수 후보.',
    bearish_scenario: '예상 하회, 또는 에너지 주도·성장 부담으로 읽히는 예상 상회면 지속형 매도 또는 반전형.',
    neutral_scenario: '예상 부합이거나 확정 봉이 부족하면(MISSING_BARS) 관망 → 거래 안 함.',
    catalyst: ['UK_CPI_OCT_2026_RELEASE_2026_11_18'],
    trigger_conditions: ['공식 실제치 수집·검증 (CPIH·전월비 아님)', '체결 가능한 최신 M6B 호가', '기존 전략 후보 존재', '모델이 후보 방향을 선택'],
    invalidation_conditions: ['ONS 수정 → 신규 진입 차단', '오래된 호가', '17:30 KST 진입 마감', '17:55 KST 전량 정리', '검증된 표본 외 우위 없음'],
    status_reason: '실시간 수집 중. ORDER_GO = NO_GO_NH_ORDERS_DISABLED, STRATEGY_EVIDENCE = INSUFFICIENT.',
  },
};

function localize(D) {
  for (const t of D.theses.data) {
    const ko = THESIS_KO[t.thesis_id];
    if (!ko) continue;
    for (const v of t.versions) Object.assign(v, ko);
    Object.assign(t.current, ko);
  }
  const deep = (o) => {
    if (Array.isArray(o)) return o.map(deep);
    if (o && typeof o === 'object') { for (const k of Object.keys(o)) o[k] = deep(o[k]); return o; }
    return koText(o);
  };
  // 사람이 읽는 문장만 번역한다. ID, 상태 코드, 숫자, URL은 바뀌지 않는다(사전에 없는 값은 그대로).
  deep(D.strategies); deep(D.traces); deep(D.events); deep(D.timeline); deep(D.research); deep(D.evidence); deep(D.graph);
  deep(D.pnl); deep(D.orders); deep(D.health); deep(D.status); deep(D.replays); deep(D.decisions);
  const titleById = Object.fromEntries(D.theses.data.map((t) => [t.thesis_id, t.current.title]));
  for (const n of D.graph.nodes) if (n.type === 'Thesis' && titleById[n.id]) n.label = titleById[n.id];
  return D;
}
