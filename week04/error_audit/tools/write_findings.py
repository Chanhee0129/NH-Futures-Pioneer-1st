"""Write findings.jsonl, duplicate_index.json and test_matrix.csv for the week04 error audit.

All facts below were established offline from: the developer-center spec JSON (49 APIs),
the official Java SDK (git f667142), the team's saved DEMO logs (week02/week03/journal) and
the third-party capture set (nh-futures-open-api, 2026-09). No live call was made.

Usage: python -X utf8 -I write_findings.py <audit_dir>
"""
import csv
import json
import pathlib
import sys

A = pathlib.Path(sys.argv[1])
DEV = "https://apidev.futures.co.kr/#/api?g={g}&a={a}&v=1"
SDK_API = "https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md"
SDK_ERR = "https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/ERROR_CODES.md"
ERRPAGE = "https://apidev.futures.co.kr/#/api/info/error-code"

KNOWN = [
    ("D01", "국내 분봉 req_qty 2000 상한"), ("D02", "국내 휴장일 예수금 0 응답"), ("D03", "expires_in 타입 불일치"), ("D04", "국내 평균체결가격 0"),
    ("D05", "국내 예수금 5012 오류"), ("D06", "시장가 FAK/FOK 주문 제한 문서 누락"), ("D07", "국내 일봉 전략 GAP 판정"), ("D08", "해외 현재가 잘못된 거래소 코드 빈 줄"),
    ("D09", "해외 현재가 Iccurs1 빈 배열 검증 누락"), ("D10", "해외 현재가 ETR029 일시 장애"), ("D11", "해외 분봉 nxt_key 마지막 페이지 순환"), ("D12", "해외 차트 req_qty 실제 상한"),
    ("D13", "해외 연결 일봉 데이터 이상 및 누락"), ("D14", "WebSocket 구독 응답 code/rt_cd 불일치"), ("D15", "해외 분봉 거래소시간/한국시간 불일치"),
]

F = []


def add(**k):
    base = {"duplicate_of": None, "related_known": [], "submit": False, "root_cause": "원인 미확정", "reproductions": 0, "first_seen": None, "http_status": None, "error_code": None,
            "request": None, "evidence": [], "severity": "medium"}
    base.update(k)
    F.append(base)


add(id="F01", status="CONFIRMED_SDK_BUG", severity="high", submit=True,
    summary="공식 Java SDK 해외_현재가 입력 모델이 Iccurs1을 단일 객체로만 받아 JSON 배열을 만들 수 없고 2종목 이상 조회를 표현할 수 없음",
    api="해외_현재가 POST /trade/v1/overseas/price", urls=[SDK_API + "#api-overseas_price", "https://github.com/NHFutures/Rest-Api-SDK/blob/main/lib/nh-futures-sdk.jar", DEV.format(g=124, a=276)],
    spec_text="SDK API.md: 'API 문서는 Iccurs1을 배열로 설명하지만, 현재 SDK Builder는 단일 Iccurs1 객체를 받습니다.' / jar 바이트코드: OverseasPriceInputBody 필드 iccurs1 타입 Lko/co/futures/nh/model/overseas/overseasprice/OverseasPriceInputBody$Iccurs1; 에 @JsonProperty(\"Iccurs1\") → Jackson 직렬화 결과 {\"Iccurs1\":{\"iccurs1_exch_cd\":..,\"iccurs1_sym\":..}} (객체). 실제 서버는 배열 요청 {\"Iccurs1\":[{...}]}에 배열 Occurs1로 응답(제3자 REAL 캡처 2026-09-09).",
    request="SDK: OverseasPriceInputBody.builder().iccurs1(Iccurs1.builder().iccurs1_exch_cd(\"FCME\").iccurs1_sym(\"MESZ26\").build()).build()",
    expected="REST 계약(배열)대로 List<Iccurs1>를 받아 [{...},{...}] 로 직렬화하고 다종목 조회 가능",
    actual="단일 객체만 수용·직렬화. 2종목 이상 불가. DEMO 실측(T-01b, 2026-11-05 23:14 KST): 객체 형태 {\"Iccurs1\":{...}} 도 서버가 200·정상 응답으로 수용 → 단일 종목은 SDK 로 동작하나 배열(다종목)은 표현 불가. 서버 쪽 다종목 동작은 F24 참조(2종목 이상이면 빈 본문)",
    reproductions=2, first_seen="2026-11-05 정적 분석(jar 클래스 상수풀)", evidence=["evidence/sdk_jar_input_models.txt", "evidence/spec_detail_276_H.json", "evidence/response_corpus_sanitised.json (overseas_price real 2026-09-09)", "evidence/live_readonly_20261105/live_log.json (T-01, T-01b)"],
    impact="SDK 사용자는 다종목 현재가 일괄조회 불가. 시세 LIMIT(10건/초) 안에서 종목 수만큼 호출 증가. REST 계약(배열)과 SDK 전송 형태(객체)가 달라 서버가 객체 수용을 중단하면 SDK 해외 현재가가 전부 중단",
    fix="OverseasPriceInputBody.iccurs1 를 List<Iccurs1>로 변경(@JsonProperty(\"Iccurs1\")), 문서·샘플 갱신", root_cause="SDK 모델 타입 오류(확정)", related_known=["D09"],
    verification="정적 확정 + DEMO 실측(객체 형태 수용)")

add(id="F02", status="CONFIRMED_DOCUMENTATION_ERROR", severity="high", submit=True,
    summary="해외_현재가 공식 명세 내부 모순: 요청 Iccurs1을 '객체·필수N'으로 기술하고 샘플도 객체, 응답 Occurs1은 'Array[{Object}]'인데 응답 샘플은 객체, Excel(SDK 인용)은 배열, 실제 서버는 배열",
    api="해외_현재가 POST /trade/v1/overseas/price", urls=[DEV.format(g=124, a=276), "https://apidev.futures.co.kr/dev-center-api/api/guide/detail?apiId=276&ver=1&apiType=H", SDK_API + "#api-overseas_price"],
    spec_text="웹 명세 요청: Iccurs1 | Type - | 필수 아니오 | 설명 '객체'; 하위 iccurs1_exch_cd/iccurs1_sym 필수 예. 요청 샘플 {\"Iccurs1\": {\"iccurs1_exch_cd\": \"\", \"iccurs1_sym\": \"\"}}. Python 샘플 payload={\"Iccurs1\": {...}} (미사용 변수 Iccurs1 = \"Iccurs1값\" 포함). 응답: Occurs1 설명 'Array[{Object}]' 이나 응답 샘플은 \"Occurs1\": { ... } 객체. 백엔드 IO 포맷(ioformat/get)에는 공개되지 않은 입력 nrec(요청건수, 기본 1)이 존재.",
    request="제3자 REAL 2026-09-09: {\"Iccurs1\":[{\"iccurs1_exch_cd\":\"FCME\",\"iccurs1_sym\":\"MESU26\"}]} → 200, {\"Occurs1\":[{...}],\"nrec\":\"1\"}",
    expected="요청 Iccurs1=배열(필수 Y), 응답 Occurs1=배열로 일관되게 기술. 다종목 요청 시 nrec/입력 개수 규칙 명시",
    actual="세 문서(웹 표·웹 샘플·Excel/SDK)가 서로 다르고, 부모 객체 필수N·자식 필수Y 모순. 다종목 요청 규칙·응답 순서·부분 실패 규칙 미정의",
    http_status=200, reproductions=2, first_seen="2026-11-05 정적 분석 (실응답 근거 2026-09-09)", evidence=["evidence/spec_detail_276_H.json", "evidence/ioformat_276_H.json", "evidence/static_checks.json (PARENT_OPTIONAL_CHILD_REQUIRED)", "evidence/response_corpus_sanitised.json"],
    impact="개발자가 객체/배열 중 무엇을 보내야 하는지 알 수 없음. 다종목 조회의 결과 매칭 규칙이 없어 다종목 전략 구현 불가",
    fix="요청 Iccurs1 'Array[{Object}]', 필수 Y 로 수정, 요청/응답 샘플을 배열로 수정, 최대 종목 수·nrec 의미·응답 순서 규칙 추가", root_cause="명세 작성 오류(확정)", related_known=["D08", "D09"],
    verification="정적 확정. 다종목 동작은 T-01~T-08 승인 후 확인")

add(id="F03", status="CONFIRMED_SPEC_MISMATCH", severity="low", submit=True,
    summary="국내_호가 응답 cum_trd_amt(거래대금)가 '11453180.'처럼 소수점만 남은 숫자 문자열로 반환됨(소수부 0 생략)",
    api="국내_호가 POST /trade/v1/domestic/price-bid", urls=[DEV.format(g=118, a=244)],
    spec_text="응답 cum_trd_amt 거래대금 Type String 길이 9 (형식 정의 없음). 같은 응답의 다른 값은 '7441969.8' 처럼 소수 1자리.",
    request="{\"exch_cd\":\"KSP\",\"sym\":\"A656C000\"} (DEMO)", expected="'11453180' 또는 '11453180.0' 등 완전한 숫자 표기",
    actual="cum_trd_amt=\"11453180.\" — DEMO 2026-10-30 10,366건 중 7,004건(67.6%)이 '정수.' 형태, 3,362건은 '정수.소수1자리'. 길이 9 초과 없음",
    http_status=200, reproductions=7004, first_seen="2026-10-30T02:51:56Z (DEMO)", evidence=["evidence/replay_checks.json (domestic_price_bid_cum_trd_amt_formats)", "evidence/response_corpus_sanitised.json"],
    impact="엄격한 숫자 파서(정규식 ^\\d+(\\.\\d+)?$ 검증 등)에서 파싱 실패. 값 자체는 소수부 0으로 해석되어야 함", fix="소수부가 0이어도 '.0'을 붙이거나 소수점을 제거하도록 포맷 통일",
    root_cause="서버 숫자 포맷(소수부 0 trim) 추정", verification="DEMO 자체 로그 7,004건 재현. REAL 미확인")

add(id="F04", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내_차트(분) 응답 occurs1_rt(등락률)가 모든 행에서 빈 문자열로만 반환됨(DEMO·REAL 공통)",
    api="국내_차트(분) POST /trade/v1/domestic/chart-minute", urls=[DEV.format(g=118, a=236)],
    spec_text="응답 Occurs1.occurs1_rt 등락률 Type String 길이 8 (국내_차트(일)의 occurs1_rt 와 동일 정의). occurs1_diff_rt(전일대비)는 값이 채워짐.",
    request="{\"nght_tp\":\"1\",\"sym\":\"A676C000\",\"inq_strt_dt\":\"20261030\",\"inq_ed_dt\":\"20261030\",\"strt_tm\":\"084500\",\"ed_tm\":\"235959\",\"req_qty\":\"9999\",\"dcnt\":\"1\",\"cidx_yn\":\"0\",\"nxt_key\":\"99999999\",\"fut_cidx_exp_mod\":\"0\"}",
    expected="각 봉의 등락률 값", actual="\"occurs1_rt\": \"\" — 팀 DEMO 저널 21,138행 전부, 커밋된 week02 결과 4,097행 전부(2026-10-27~30), 제3자 REAL 캡처 2026-09-09 10건(총 16·195·58·4·17행) 전부 빈값. 야간(nght_tp=2) 포함",
    http_status=200, reproductions=25235, first_seen="2026-09-09 (REAL, 제3자) / 2026-10-27 (DEMO, 팀)", evidence=["evidence/replay_checks.json (domestic_chart_minute_occurs1_rt_empty)", "evidence/thirdparty_fixture_shapes.txt", "week02/results/*/cutoff_data.json"],
    impact="분봉 등락률을 쓰는 전략은 직접 계산해야 하며, 명세만 보고 구현하면 빈 문자열 변환 오류", fix="값을 채우거나 명세에서 '미제공' 표기", root_cause="서버 미구현 필드 추정", verification="2개 환경·3개 출처에서 100% 재현")

add(id="F05", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내_현재가 life_high_pric/life_low_pric(월물최고가/최저가)가 당일 고가·저가를 반영하지 않아 당일 high_pric > life_high_pric 등 정의상 불가능한 값이 반환됨",
    api="국내_현재가 POST /trade/v1/domestic/price, 국내_현재가(야간) /trade/v1/domestic/price-night", urls=[DEV.format(g=118, a=242), DEV.format(g=119, a=243)],
    spec_text="응답 life_high_pric 월물최고가 / high_pric_dt 최고가일 / life_low_pric 월물최저가 / low_pric_dt 최저가일 (기준 기간·갱신 시점 설명 없음). 해외_현재가는 '해당 월물의 최고가'로 설명.",
    request="{\"sym\":\"A676C000\"} (DEMO 2026-10-30 11:44~15:21 KST 15회)",
    expected="월물 상장 이후 최고가 ≥ 당일 고가, 월물 최저가 ≤ 당일 저가",
    actual="A676C000: high_pric=108.13(당일) 인데 life_high_pric=107.89, high_pric_dt=20261027 (=10/27 일봉 고가와 일치) — 15/15 샘플. A656C000: high 103.51 > life_high 103.39. 제3자 REAL 2026-09-09 현재가(야간) A7569000: low_pric 1340.10 < life_low_pric 1342.70. 같은 시각 현재가 vs 현재가(야간)의 월물최고가가 1554.90 vs 1545.90 으로 상이.",
    http_status=200, reproductions=18, first_seen="2026-09-09 (REAL 야간, 제3자) / 2026-10-30 (DEMO)", evidence=["evidence/replay_checks.json (domestic_price_life_high_vs_day_high)", "evidence/response_corpus_sanitised.json (domestic_price real)", "week02/results/strategy_20261030_151911_281026_646eb3b9/previous_close.json (10/27 일봉 고가 107.89)", "evidence/live_readonly_20261105/live_log.json (T-09)"],
    impact="돌파 전략이 '월물 신고가'를 하루 늦게 판정. 주간/야간 API 정의 차이로 값 불일치", fix="당일 장중 고저가 반영(또는 명세에 '전일까지 기준'과 주간/야간 산정 범위 명시)",
    root_cause="월물 고저가가 전일까지만 집계됨(장 마감 7.5시간 후에도 미반영) — 갱신 주기 미확정", verification="2환경 관측 + DEMO 장마감 후 실측(T-09, 2026-11-05 23:14 KST): A676C000 high 109.19 > life_high 108.74(high_dt 20261104), A656C000 103.69 > 103.63 — 당일 종가 후에도 전일 값")

add(id="F06", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="해외_차트(일)/(분) 응답의 sym(종목코드)이 cidx_yn=0 요청에서 빈 문자열로 반환되고 cidx_yn=1 에서만 채워짐",
    api="해외_차트(분) /trade/v1/overseas/chart-minute, 해외_차트(일) /trade/v1/overseas/chart-daily", urls=[DEV.format(g=124, a=273), DEV.format(g=124, a=274)],
    spec_text="응답 sym 종목코드 Type String 길이 20 '종목코드 예) 6AU26' (조건 없음). 응답 exch_cd 는 채워짐.",
    request="REAL 2026-09-09: {\"exch_cd\":\"FCME\",\"sym\":\"MESU26\",\"inq_strt_dt\":\"20260909\",\"inq_ed_dt\":\"20260909\",\"req_qty\":\"300\",\"cidx_yn\":\"0\",\"nxt_key\":\"99999999\"} / DEMO 2026-11-02: MCLZ26 chart-minute",
    expected="요청 종목코드가 응답 sym 에 반환", actual="\"sym\": \"\" (REAL chart-daily 2건, chart-minute 4건 모두 cidx_yn=0 → 빈값; cidx_yn=1 요청 1건만 \"MESU26\"). 팀 DEMO MCLZ26 분봉 30회 응답 response_symbol \"\" ",
    http_status=200, reproductions=40, first_seen="2026-09-09 (REAL, 제3자) / 2026-11-02 (DEMO, 팀)", evidence=["evidence/replay_checks.json (thirdparty_overseas_chart_sym_field)", "evidence/response_corpus_sanitised.json", "week03 results/commodity_oil_20261102/read_observations.jsonl (zip)", "evidence/live_readonly_round2_20261106/live_log_r2.json (R-21 chart-daily MESZ26 4회 sym '', R-22 chart-minute MCLZ26 2회 sym '')"],
    impact="응답 종목 검증(요청 sym == 응답 sym) 로직이 항상 실패해 방어 코드가 데이터를 폐기. 다종목 병렬 조회 시 응답 식별 불가", fix="cidx_yn 값과 무관하게 sym 반환", root_cause="서버 응답 매핑 누락 추정", related_known=["D13"],
    verification="2환경 관측(제3자 REAL + 팀 DEMO)")

add(id="F07", status="CONFIRMED_DOCUMENTATION_ERROR", severity="high", submit=True,
    summary="오류코드 공식 문서 3종(개발자센터 오류코드 페이지·정의서 Excel·SDK ERROR_CODES.md)의 코드 집합·메시지·자릿수가 서로 다름 (예: EGW023 의미 상반)",
    api="공통 (게이트웨이/주문 오류코드)", urls=[ERRPAGE, SDK_ERR, "https://apidev.futures.co.kr/#/api/info/response-overview (정의서 다운로드 안내)"],
    spec_text="개발자센터 페이지(및 '오류 코드 정의서 다운로드'가 생성하는 Excel, 동일 데이터 141행): EGW023='접근 토큰이 누락되었습니다.(Authorization 헤더가 누락)'. SDK ERROR_CODES.md(오류코드_정의서.xlsx 인용): EGW021='Authorization 헤더가 누락되었습니다.', EGW023='유효하지 않은 토큰입니다.'. 페이지에만 있는 코드: EAU023/EAU025/EAU030, ERC000/ERC002/ERC008, ETR001/ETR018/ETR023/ETR029, EMG_001, ESTAT003. 정의서(xlsx)에만 있는 코드: EG041~EG049, EGW000~015, 017~022, 024~035, 037~040, 051, 052, EST02~EST08 등. 주문오류 코드 자릿수: 페이지 '00000','00052','00901'(5자리) vs SDK 문서 '0','52','901'. 페이지에 '5039 '(후행 공백) 코드가 2개 메시지로 중복.",
    request="정적 비교 + T-10: Authorization 헤더 없이 국내_현재가 1회 호출(DEMO)", expected="단일 권위 있는 코드표, 동일 코드는 동일 의미",
    actual="141 vs 164 코드, 의미 상반(EGW023), 자릿수 상이. 실측(T-10, 2026-11-05 23:14 KST): HTTP 401 {\"errorCode\":\"EGW023\",\"errorMessage\":\"접근토큰이 누락되었습니다: Authorization.\",\"errorStatus\":401,\"errorPath\":\"/trade/v1/domestic/price\",\"errorTime\":...} → 서버는 개발자센터 페이지 의미(헤더 누락)를 따르고 SDK ERROR_CODES.md(EGW023=유효하지 않은 토큰, EGW021=헤더 누락)가 틀림. 오류 본문 구조(errorStatus/errorMessage/errorPath/errorTime/errorCode)는 어느 문서에도 없음",
    http_status=401, error_code="EGW023",
    reproductions=2, first_seen="2026-11-05 정적 비교 / 23:14 KST 실측", evidence=["evidence/error_codes_web_devcenter.json", "sdk ERROR_CODES.md (doc_inventory sha256)", "nh-futures-open-api-main/backend/nh_api/error_codes.py (정의서 전사, 제3자)", "evidence/live_readonly_20261105/live_log.json (T-10)"],
    impact="EGW023 수신 시 SDK 문서대로 '토큰 재발급'을 하면 헤더 누락을 영원히 못 고침. 미기재 코드(ETR023 등)·오류 본문 구조 처리 불가", fix="페이지·Excel·SDK 문서를 단일 소스로 통합, 코드 자릿수 규칙·오류 본문 구조 명시", root_cause="문서 버전 불일치(확정)",
    verification="정적 확정 + DEMO 실측(EGW023 = 헤더 누락)")

add(id="F08", status="CONFIRMED_SPEC_MISMATCH", severity="high", submit=True,
    summary="해외_주문 응답 err_cd 가 성공 시 '00000'(5자리 0패딩)으로 반환되어 SDK 오류문서의 '0 정상처리'와 불일치 → 성공 주문을 거부로 오판하는 사고 발생",
    api="해외_주문 POST /trade/v1/overseas/order", urls=[DEV.format(g=125, a=270), SDK_ERR, ERRPAGE],
    spec_text="웹 명세 응답 err_cd 에러코드 String 길이 5 (값 집합 없음). SDK ERROR_CODES.md 주문오류 표: '0 | 정상처리 되었습니다.'. 개발자센터 페이지: '00000 | 정상처리 되었습니다.'",
    request="DEMO 2026-11-02 00:39 UTC MESZ26 시장가 매수 1계약 (week03 demo-roundtrip)", expected="err_cd '0' (SDK 문서) 또는 문서에 '00000' 명시",
    actual="HTTP 200, ord_no=0000000032, err_cd=\"00000\" → 팀 구현이 '0'만 성공으로 보고 거부로 분류, 포지션 1계약이 잔고에서 발견되어 수동 복구. P-01(2026-11-06, 주문 1971/1972): 주문 응답 err_cd=\"00000\", err_msg '주문이 정상처리 되었습니다.' 인데 같은 주문의 주문내역 occurs1_err_cd=\"0\" → 해외 API 내부에서도 0패딩 불일치", http_status=200, error_code="00000",
    reproductions=2, first_seen="2026-11-02T00:39:07Z (DEMO)", evidence=["week03 docs/DEMO_VALIDATION.md, results/demo_roundtrip_20261102/run_manifest.json (zip)", "evidence/spec_detail_270_H.json"],
    impact="주문 성공을 실패로 판단 → 중복 주문·미청산 위험(실제 발생)", fix="SDK 오류문서와 명세에 성공 코드 '00000' 및 0패딩 규칙 명시(국내 msg_cd 는 성공 시 빈 문자열이라 국내/해외도 상이)", root_cause="문서와 서버 포맷 불일치(확정)",
    verification="DEMO 실주문 2건에서 관측")

add(id="F09", status="CONFIRMED_DOCUMENTATION_ERROR", severity="medium", submit=True,
    summary="공식 SDK 문서(API.md)·SDK 모델의 필수/기본값 표기가 개발자센터 웹 명세와 불일치 (국내 호가 exch_cd·sym, 국내 신규주문 ord_pric, 해외 보유포지션만기조회 nxt_key 기본값, 국내 분봉 req_qty 최대)",
    api="국내_호가 /trade/v1/domestic/price-bid, 국내_신규주문 /trade/v1/domestic/order, 해외_보유포지션만기조회 /trade/v1/overseas/open-interest-expiry, 국내_차트(분)", urls=[SDK_API, DEV.format(g=118, a=244), DEV.format(g=120, a=221), DEV.format(g=125, a=264), DEV.format(g=118, a=236)],
    spec_text="국내_호가 exch_cd/sym: 웹 필수 Y, SDK API.md 'N', SDK jar Builder non-null 미지정(null 전송 가능). 국내_신규주문 ord_pric: 웹 N('시장가·최유리 시 0'), SDK API.md 'Y', jar non-null. 해외_보유포지션만기조회 nxt_key: 웹 설명 '기본 : 공백'·샘플 '000', SDK 기본값 '000'. 국내_차트(분) req_qty: 웹 '최대 2000건', SDK '최대 9999건'(기존 제보 D01 관련).",
    request="정적 비교 (evidence/static_checks.json, tools/sdk_vs_web.py 출력)", expected="SDK 문서·모델과 웹 명세의 필수·기본값 일치",
    actual="4개 API 5개 필드 불일치. 국내_호가는 SDK 로 exch_cd 를 비우면 서버 ETR023(필수 필드 비어있음) 가능성", reproductions=1, first_seen="2026-11-05 정적 비교",
    evidence=["evidence/sdk_jar_input_models.txt", "evidence/spec_detail_244_H.json", "evidence/spec_detail_221_H.json", "evidence/spec_detail_264_H.json"],
    impact="SDK 문서만 보고 구현하면 필수값 누락 오류 또는 불필요한 값 요구", fix="SDK API.md 를 현재 웹 명세(Excel 최신본) 기준으로 재생성, Builder non-null 을 웹 필수와 일치", root_cause="SDK 문서가 구버전 Excel('전체_API_문서 (6).xlsx') 기준(확정)", related_known=["D01"],
    verification="정적 확정")

add(id="F10", status="NOT_REPRODUCED", severity="low", submit=False,
    summary="국내_호가 정상 요청(sym+exch_cd=KSP)에 간헐적으로 HTTP 400 ETR023(필수 필드 값 비어있음) 응답 — 2026-10-27 2회",
    api="국내_호가 POST /trade/v1/domestic/price-bid", urls=[DEV.format(g=118, a=244), ERRPAGE],
    spec_text="ETR023 '필수 필드 값이 비어져있습니다.: %s' (개발자센터 페이지에만 존재, 정의서 미기재)",
    request="{\"sym\":\"A676C000\",\"exch_cd\":\"KSP\"} (week02 run.py e0cea58 라인 1188, 동일 코드로 10/28~30 정상)", expected="200 호가 응답",
    actual="2026-10-27 14:59:15.070 KST, 15:29:30.053 KST 두 번 400 ETR023 (응답 본문 미보존). 2026-10-30 동일 요청 10,366회 성공. T-11(2026-11-05 장마감 후 3회) 모두 200. R-10(2026-11-06 09:17 장중 3회): 2회 200, 1회 20초 무응답(타임아웃); 같은 시각 trend-investor 1회도 20초 무응답 → 장중 간헐 무응답 2/54 관측(ETR023 는 아님)", http_status=400, error_code="ETR023",
    reproductions=2, first_seen="2026-10-27T14:59:15+09:00 (DEMO)", evidence=["evidence/replay_checks.json (week02_price_bid_ETR023_events)", "week02/results/strategy_20261027_143151_963546_70681194/events.jsonl"],
    impact="진입 직전 호가 조회 실패로 전략 중단 가능", fix="재현 시 %s 필드명 확인 필요", root_cause="원인 미확정(응답 본문 미보존)", verification="자체 로그 2회, 본문 없음 → 승인 T-11 재시도")

add(id="F11", status="CONFIRMED_DOCUMENTATION_ERROR", severity="low", submit=True,
    summary="국내_주문내역 명세 vs 응답 명칭 불일치: 요청 ord_div_cd(0:전체,1:거부,2:오류)와 응답 occurs1_ord_div_cd(1:신규,2:정정,3:취소)가 같은 이름·다른 의미이고, 코드 1 의 occurs1_ord_div_nm 이 '신규'가 아닌 '정상'; occurs1_pric_cnd_cd 는 '(미사용)'으로 기술되나 값이 채워짐; exch_rcv_tm 은 HHMMSS 가 아닌 HHMMSSmmm",
    api="국내_주문내역 POST /trade/v1/domestic/order-history", urls=[DEV.format(g=120, a=216)],
    spec_text="요청 ord_div_cd 주문구분코드 '0:전체, 1:거부, 2:오류'. 응답 occurs1_ord_div_cd 주문구분코드 '1:신규, 2:정정, 3:취소', occurs1_ord_div_nm 주문구분명. 응답 occurs1_pric_cnd_cd 가격조건코드 '(미사용)'. occurs1_exch_rcv_tm 거래소접수시간 길이 9 설명 'HHMMSS'.",
    request="{\"trd_div\":\"0\",\"exec_div\":\"0\",\"trd_tm_div_cd\":\"1\",\"ord_div_cd\":\"0\",\"nxt_key\":\"\"} (DEMO 2026-10-30)", expected="신규 시장가 체결 주문 행: occurs1_ord_div_cd='1'(신규), occurs1_pric_cnd_cd 비어있음",
    actual="신규 행 occurs1_ord_div_cd=\"1\", occurs1_ord_div_nm=\"정상\"; P-02(2026-11-06) 정정 행 \"2\"/\"정정\", 취소 행 \"3\"/\"취소\" → 코드 자체는 응답 명세와 일치하고 명칭만 '정상'≠'신규'. occurs1_pric_cnd_cd=\"2\"/\"시장가\", \"1\"/\"지정가\" 로 실제 사용됨. occurs1_exch_rcv_tm=\"152300269\"(HHMMSSmmm). 팀 DEMO 2026-10-27~30, 11-06 + 제3자 DEMO 2026-09-09",
    http_status=200, reproductions=23, first_seen="2026-09-09 (제3자) / 2026-10-27 (팀)", evidence=["evidence/response_corpus_sanitised.json (domestic order-history)", "evidence/spec_detail_216_H.json", "evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_final)"],
    impact="요청/응답의 동명이의 필드와 '정상' 명칭 때문에 신규/정정/취소 식별 로직을 명세만 보고 작성하기 어려움(낮음)", fix="요청 필드명을 다르게 하거나 설명 보강, ord_div_nm '신규' 통일, pric_cnd_cd '(미사용)' 삭제, 시간 형식 HHMMSSmmm 명시", root_cause="명세 기술 오류(확정)",
    verification="2출처 재현 + P-02 정정·취소 행 실측")

add(id="F12", status="SUSPECTED_SERVER_BUG", severity="medium", submit=False,
    summary="해외_보유포지션만기조회 응답 occurs1_exec_pric(체결가격)가 '7,745.25' 천단위 콤마 포함 문자열로 반환됨(다른 가격 필드는 '000000007640.75')",
    api="해외_보유포지션만기조회 POST /trade/v1/overseas/open-interest-expiry", urls=[DEV.format(g=125, a=264)],
    spec_text="응답 occurs1_exec_pric 체결가격 String 길이 100(다른 가격 필드는 15). 형식 정의 없음.", request="{\"nxt_key\":\"000\"} (제3자 DEMO 2026-09-30)",
    expected="다른 API 와 동일한 숫자 문자열(콤마 없음)", actual="\"occurs1_exec_pric\": \"7,745.25\", occurs1_pstn_qty \"00000000000001.000000000\"", http_status=200,
    reproductions=1, first_seen="2026-09-30T00:40:07Z (DEMO, 제3자)", evidence=["evidence/thirdparty_fixture_shapes.txt (overseas_open-interest-expiry)", "evidence/spec_detail_264_H.json"],
    impact="숫자 변환 실패(Decimal('7,745.25') 예외) → 만기 포지션 평가 불가", fix="콤마 제거·포맷 통일 및 길이 15 로 명세 정정", root_cause="서버 포맷(표시용 문자열) 추정",
    verification="제3자 캡처 1건(MES 7,745.25). P-01(2026-11-06) MCLZ26 보유 중 자체 조회: occurs1_exec_pric '91.17' — 다른 가격 필드('000000000091.17')와 달리 0패딩 없는 표시용 포맷임은 확인, 1000 미만이라 콤마 여부는 미확인")

add(id="F13", status="CONFIRMED_DOCUMENTATION_ERROR", severity="medium", submit=True,
    summary="해외_주문 요청 명세의 필수 표기 모순: sym '필수 N'+설명 '필수입력', ord_qty '필수 Y'+'신규·정정 필수입력', org_ord_no '필수 Y'+'기본 0'+'정정·취소 필수입력'; SDK jar 는 sym nullable·org_ord_no non-null 로 구현",
    api="해외_주문 POST /trade/v1/overseas/order, 해외_주문가능수량 /trade/v1/overseas/orderable-quantity, 해외_장운영정보, 차트류", urls=[DEV.format(g=125, a=270), DEV.format(g=125, a=271), SDK_API + "#api-overseas_order"],
    spec_text="자동 검사 REQ_N_BUT_DESC_REQUIRED 8건: 해외_주문 sym('필수입력'), 해외_주문가능수량 stop_pric, 해외_장운영정보 prd_nm('검색구분코드 공백이 아닐경우 필수'), 국내/해외 차트 inq_ed_dt·ed_tm('조건 적용 시 시작일 필수'). 해외_주문 org_ord_no: 필수 Y, 백엔드 기본값 '0', 검증 연산자 '1'/'0'.",
    request="정적 분석", expected="조건부 필수를 별도 컬럼으로 표기하거나 설명과 필수 플래그 일치", actual="필수 플래그와 설명이 상반(8필드). 신규주문 시 org_ord_no 에 '0'을 보내야 하는지 생략 가능한지 불명확(SDK 는 non-null 강제). 실측(R-28, 2026-11-06): 해외_장운영정보 prd_cd='2'(상품코드 검색)에 prd_nm 공백('필수') → 오류 없이 전체 100건 반환(조건부 필수 미검증·검색 무시)",
    reproductions=1, first_seen="2026-11-05 정적 분석", evidence=["evidence/static_checks.json", "evidence/ioformat_270_H.json", "evidence/sdk_jar_input_models.txt"],
    impact="취소 주문에 sym 누락, 신규 주문에 org_ord_no 누락 등 요청 오류 유발", fix="'조건부 필수' 표기 도입, 신규주문 시 org_ord_no='0' 규칙 명시", root_cause="명세 표기 체계 한계(확정)", verification="정적 확정")

add(id="F14", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내 주문/체결 WebSocket 구독 코드 'O1_K'(SDK API.md 표·명세 경로명)를 서버가 거부(RT_FAIL '허용된 action_code가 아닙니다')하고 'O1'만 수용 — SDK 문서 오류",
    api="국내_주문/체결 WebSocket /trade/v1/O1_K", urls=[DEV.format(g=123, a=207), "https://apidev.futures.co.kr/#/api/info/socket-overview", SDK_API + "#웹소켓-실시간-api"],
    spec_text="SDK API.md 웹소켓 표: '| 국내_주문/체결 | O1_K |'. 웹 명세 207 요청 body.action_code 샘플 'O1' (필수 N), 경로 /trade/v1/O1_K. 소켓 안내 3-2 예시 action_code 'O1'. 해외 주문/체결(190)도 'O1'.",
    request="T-05 (DEMO 국내 WebSocket, 2026-11-05 23:14 KST): session_init → {\"header\":{\"api_ver\":\"1\",\"action\":\"A\"},\"body\":{\"action_code\":\"O1_K\"}} → 해제 → 동일 요청을 'O1'로",
    expected="국내/해외 주문체결 구독 코드와 구분 방법이 한 곳에 명시, SDK 표의 코드가 서버에서 수용",
    actual="O1_K 구독/해제: {\"code\":\"RT_FAIL\",\"msg\":\"예외 발생 허용된 action_code가 아닙니다.\",\"data\":{\"action\":\"A\",\"action_code\":\"O1_K\",\"action_sym\":<사용자ID>}}. O1 구독/해제: {\"code\":\"RT_INIT\",\"msg\":\"\",\"data\":{\"action\":\"A\",\"action_code\":\"O1\",\"action_acnt\":<계좌>}}. 오류 메시지도 정의서 EST07 문구('msg_code')와 다르고 오류코드 필드 없음(코드 RT_FAIL)",
    reproductions=2, first_seen="2026-11-05T23:14+09:00 (DEMO)", evidence=["evidence/spec_detail_207_W.json", "evidence/spec_detail_190_W.json", "evidence/live_readonly_20261105/live_log.json (T-05)"],
    impact="SDK 문서대로 'O1_K'를 보내면 국내 체결통보를 받지 못함(주문 상태 추적 실패)", fix="SDK API.md 표를 'O1'로 정정, 명세 207 경로명(O1_K)과 action_code(O1) 관계 및 국내/해외 구분 규칙 명시", root_cause="SDK 문서 오류(확정)", related_known=["D14"],
    verification="DEMO 실측(구독만, 주문 없음)")

add(id="F15", status="CONFIRMED_DOCUMENTATION_ERROR", severity="low", submit=False,
    summary="개발자센터 명세 메타데이터 품질 문제 묶음: 스칼라 필드 60개에 arraySize=1, 필드명·설명 불일치(pre_sett_dy='최종결제일'), 시간 필드 길이 14·설명 HHMMSS, 소켓 명세 간 필수 표기 상이, 응답에 명세 외 비공개 필드 포함",
    api="전 API", urls=[DEV.format(g=124, a=276), DEV.format(g=123, a=207), DEV.format(g=120, a=216)],
    spec_text="ARRAYSIZE_ON_SCALAR 60건(appkey, access_token, life_high_pric, action_code …). 해외_현재가 occurs1_pre_sett_dy 한글명 '최종결제일'·실제값 전일(20260908). O1_K rcv_tm/exec_tm 길이 14·설명 HHMMSS. KA 는 header.action/body.action_code 필수 Y, FA/O1 은 N. 국내_주문내역 실제 응답에 명세 외 필드 16개(occurs1_avg_exec_pric 등) 포함. nrec 길이 4/5 표기와 실제 자릿수(미패딩 '411', 4자리 '0001', 5자리 '00100') 혼재.",
    request="정적 분석 + 응답 코퍼스", expected="메타데이터 정확성", actual="상기", reproductions=1, first_seen="2026-11-05", evidence=["evidence/static_checks.json", "evidence/corpus_vs_spec.json", "evidence/ioformat_vs_public_spec.json"],
    impact="자동 코드 생성·검증에 혼란(낮음)", fix="메타데이터 일괄 점검", root_cause="명세 데이터 품질(확정)", related_known=["D04"], verification="정적 확정")

add(id="F16", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내_차트(분)/(일) 페이징 미작동: req_qty 를 무시하고 전부 반환(5건 요청→32/24행), nxt_key 는 마지막 페이지에서도 값(첫 봉 시각)을 반환하며 그 값으로 재요청하면 동일 페이지를 다시 돌려줘 무한 순환",
    api="국내_차트(분)/(일) /trade/v1/domestic/chart-minute, chart-daily", urls=[DEV.format(g=118, a=236), DEV.format(g=118, a=237), DEV.format(g=124, a=273)],
    spec_text="요청·응답 nxt_key '기본:99999999, 응답 데이터가 요청 건수를 초과하는 경우 다음 데이터를 조회하기 위해 응답에서 받은 값을 재요청에 사용' (길이 24). 마지막 페이지 값 정의 없음.",
    request="T-06 (DEMO 2026-11-05 23:14 KST): {\"nght_tp\":\"1\",\"sym\":\"A676C000\",\"inq_strt_dt\":\"20261105\",\"inq_ed_dt\":\"20261105\",\"strt_tm\":\"084500\",\"ed_tm\":\"235959\",\"req_qty\":\"9999\",\"dcnt\":\"1\",\"cidx_yn\":\"0\",\"nxt_key\":\"99999999\",\"fut_cidx_exp_mod\":\"0\"} → 응답 nxt_key 로 재요청",
    expected="명세: '응답 데이터가 요청 건수를 초과하는 경우' 에만 다음 키 사용 → 초과하지 않으면 종료 표식(빈값/99999999 등)",
    actual="1회차: nrec 411, 행 411(154500→084500), nxt_key='20261105084500'(첫 봉 시각). 2회차(동일 nxt_key): nrec 411, 동일 411행, nxt_key 동일 → 순환. R-04/R-05(2026-11-06): 차트(일) req_qty=5 → 24행 전부·nxt_key '20261001'(마지막 행 날짜) → 재요청 시 동일 24행; 차트(분) req_qty=5 → 32행 전부·nxt_key '20261106084500' → 재요청 동일 32행. 저장 로그도 동일(DEMO 10/27~30; REAL 제3자 '30919151086003' 불투명 키). 해외 차트는 마지막 페이지에 32자리 9 표식(단 해외도 req_qty 는 무시, F27)",
    http_status=200, reproductions=18, first_seen="2026-10-27 (DEMO) / 2026-11-05 실측", evidence=["evidence/live_readonly_20261105/live_log.json (T-06 x2)", "evidence/live_readonly_round2_20261106/live_log_r2.json (R-04, R-05)", "evidence/corpus_vs_spec.json", "evidence/response_corpus_sanitised.json"],
    impact="nxt_key 유무로 종료를 판단하는 표준 페이징 구현은 무한 루프·중복 데이터. nrec<req_qty 로만 종료 가능하나 문서에 없음", fix="마지막 페이지에 종료 표식 반환(해외와 통일) 및 규칙 명시", root_cause="서버 페이징 종료 표식 미구현(확정)", related_known=["D11"], verification="DEMO 실측 2회 + 저장 로그")

add(id="F17", status="CONFIRMED_DOCUMENTATION_ERROR", severity="medium", submit=True, live_evidence="P-01(2026-11-06) 주문 1971/1972 주문내역: occurs1_ord_div '0'(DAY), occurs1_ord_ed_dt '20261106'(당일). P-03 지정가 1973/정정 1974/STOP-M 1976 도 모두 ord_div '0', ord_ed_dt 당일 → 시장가·지정가·STOP 전부 DAY 고정 실측. 문서 어디에도 'REST 주문은 당일 유효' 기재 없음(FAQ 는 STOP 주문이 '서버에 접수되어 유지'라고만 설명)",
    summary="해외_주문 REST 는 주문유효구분을 받지 않고 DAY(당일)로 고정 접수되며(실측 ord_div '0', ord_ed_dt 당일) 명세 응답에 정의된 GTC/GTD 를 설정할 수 없음 — 문서 미기재",
    api="해외_주문 /trade/v1/overseas/order, 해외_주문내역 /trade/v1/overseas/order-history", urls=[DEV.format(g=125, a=270), DEV.format(g=125, a=263)],
    spec_text="해외_주문내역 응답 occurs1_ord_div 주문구분 '0:DAY, 1:GTC, 6:GTD', occurs1_ord_ed_dt 주문종료일자. 해외_주문 요청 8필드에 유효구분 없음. 백엔드 IO: glb_ord_div_cd(비공개, 기본 '0'), ord_ed_dt(비공개).",
    request="정적 분석", expected="GTC 미지원이면 문서에 'REST 주문은 DAY 고정' 명시", actual="미기재", reproductions=1, first_seen="2026-11-05", evidence=["evidence/ioformat_270_H.json", "evidence/spec_detail_263_H.json"],
    impact="STOP 손절 주문이 DAY 로 당일 만료되는지 알 수 없음(FAQ 는 '서버 보관'만 언급)", fix="유효구분 고정값 문서화 또는 입력 필드 공개", root_cause="명세 미정의", verification="운영진 문의")

add(id="F18", status="NEEDS_POLICY_CLARIFICATION", severity="medium", submit=False, verification_live="T-14/T-16 실측(2026-11-05): 해외_주문가능수량 응답 키 9개, 해외_품목별세부정보 응답 키 11개 모두 공개 명세와 일치 — 비공개 증거금 필드는 응답에 없음(확정). 국내는 T-15 에서 product-detail 10KTB occurs1_init_mrgn 3.03%·mtn 2.02%·계약당 3,305,124원이 주문가능수량(1억/3,305,124=30.25→30)과 정합",
    summary="해외 상품 증거금(개시/유지·계약당 증거금)을 조회할 공개 API 가 없음 — 백엔드 IO 에는 해외_품목별세부정보 occurs1_mrgn_rt/occurs1_ctr_mrgn_amt/occurs1_mtn_mrgn, 해외_주문가능수량 init_mrgn/buy_ctr_mrgn/sel_ctr_mrgn 이 비공개로 존재",
    api="해외_품목별세부정보 /trade/v1/overseas/product-detail, 해외_주문가능수량, 해외_예수금조회", urls=[DEV.format(g=124, a=275), DEV.format(g=125, a=271), DEV.format(g=125, a=265)],
    spec_text="국내_품목별세부정보 응답은 occurs1_init_mrgn('21.75%'), occurs1_mtn_mrgn, occurs1_ctr_init_mrgn 제공. 해외 공개 명세엔 없음. 해외_예수금 rsk_rt(위험비율)·mtn_mrgn·adt_mrgn 는 계좌 합계만 제공.",
    request="정적 분석 + DEMO 관측(2026-11-02 MCLZ26 new_buy_ord_psb_qty=94, 예탁 99,989.75 USD → 계약당 약 1,063 USD 역산만 가능)", expected="국내와 동일한 상품별 증거금 조회 수단",
    actual="역산만 가능. 위험관리 엔진이 공식 증거금률을 API 로 얻을 수 없음", reproductions=1, first_seen="2026-11-05", evidence=["evidence/ioformat_275_H.json", "evidence/ioformat_271_H.json", "evidence/offline_margin_audit.json"],
    impact="해외 다종목 증거금 사전 계산 불가(단순 합산 가정 금지)", fix="비공개 증거금 필드 공개 또는 별도 API", root_cause="명세 범위 결정(정책)", verification="운영진 문의")

add(id="F19", status="NEEDS_POLICY_CLARIFICATION", severity="low", submit=False,
    summary="모의거래 해외 운영시간이 문서마다 다름: 개발자센터 FAQ '해외선물 07시~23시59분' vs 홈페이지 모의거래안내 '실제 상품별 거래시간과 동일하게 운영' vs 장운영정보 API(MCL 08:00~07:00)",
    api="해외_장운영정보 /trade/v1/overseas/market-operations", urls=["https://apidev.futures.co.kr/#/support/faq (REST API를 통해 모의거래도 가능한가요?)", "https://futures.co.kr/content/Getcontent.do?content=1050400", DEV.format(g=124, a=268)],
    spec_text="FAQ: '모의거래 가능 시간 - 국내선물 08시45분~15시45분 - 해외선물 07시~23시59분'. 모의거래안내: '실제 국내/해외 상품 별 거래시간과 동일하게 운영'. 장운영정보 DEMO 응답(2026-11-02) MCL occurs1_trd_tm_inf '08:00 ~ 07:00'.",
    request="정적 비교", expected="모의 주문 가능 시간의 단일 정의", actual="세 자료 상이. 팀 week03 는 보수적으로 08:00~24:00 채택", reproductions=1, first_seen="2026-11-05", evidence=["evidence/devcenter_faq_notice_details.json", "week03 results/commodity_oil_20261102/read_validation.json (zip)"],
    impact="야간(00:00~07:00) 모의 주문·청산 가능 여부 불명 → 보유 포지션 관리 계획 수립 불가", fix="모의 운영시간 명시", root_cause="문서 불일치", verification="운영진 문의 또는 T-13(장운영정보 재조회)")

add(id="F20", status="CONFIRMED_DOCUMENTATION_ERROR", severity="medium", submit=True,
    summary="국내/해외 주문내역 API 는 당일 주문만 반환하며(전일 이전 주문 0건) 조회 범위가 어느 문서에도 없음(백엔드 inq_dt 비공개)",
    api="국내_주문내역 /trade/v1/domestic/order-history, 해외_주문내역 /trade/v1/overseas/order-history", urls=[DEV.format(g=120, a=216), DEV.format(g=125, a=263)],
    spec_text="요청 필드에 일자 없음(trd_tm_div_cd/inq_div 등만). 주문오류내역(235/272)은 inq_dt 필수. 백엔드 IO 216: inq_dt 비공개.",
    request="T-07 (DEMO 2026-11-05 23:14 KST): 국내 {\"trd_div\":\"0\",\"exec_div\":\"0\",\"trd_tm_div_cd\":\"0\",\"ord_div_cd\":\"0\",\"nxt_key\":\"\"}, 해외 {\"nxt_key\":\"\",\"inq_div\":\"0\",\"prd_cd\":\"\",\"trd_div_cd\":\"0\"}",
    expected="조회 범위(당일/최근 N일) 명시; 전일 체결 주문(국내 10/30 2건, 해외 11/02 2건)이 '전체' 조회에 포함되거나 미포함 규칙 명시",
    actual="국내 nrec '0000', 해외 nrec '0000' — 10/30·11/02 체결 주문이 조회되지 않음(당일 한정)", http_status=200, reproductions=2, first_seen="2026-11-05T23:14+09:00 (DEMO)",
    evidence=["evidence/live_readonly_20261105/live_log.json (T-07)", "evidence/ioformat_216_H.json"], impact="익일 재시작 시 전일 미체결·체결 대조를 REST 로 할 수 없음(야간 보유 포지션 관리 불가). 문서 미기재", fix="'당일 주문만 조회' 명시 또는 조회일자 입력 공개", root_cause="조회 범위 미문서화(확정)", verification="DEMO 실측 2건")

add(id="F21", status="DUPLICATE", severity="low", submit=False, duplicate_of="D04",
    summary="국내_주문내역 occurs1_avg_exec_pric 항상 0 (기존 제보 '국내 평균체결가격 0'과 동일)", api="국내_주문내역", urls=[DEV.format(g=120, a=216)],
    spec_text="비공개 필드(백엔드 IO occurs1_avg_exec_pric)", request="-", expected="-", actual="DEMO 2026-10-27~30 전 행 '00000000000000.000000000'", reproductions=20, first_seen="2026-10-27", evidence=["evidence/response_corpus_sanitised.json"],
    impact="-", fix="-", root_cause="기존 제보", verification="DUPLICATE")

add(id="F22", status="DUPLICATE", severity="low", submit=False, duplicate_of="D03",
    summary="접근토큰 expires_in 이 문자열 '86400' (기존 제보 'expires_in 타입 불일치'와 동일)", api="접근토큰 발급", urls=[DEV.format(g=10, a=8)],
    spec_text="expires_in 토큰 만료 기한 String 길이 5 '초 단위'", request="-", expected="-", actual="응답 샘플 \"expires_in\": \"86400\"", reproductions=1, first_seen="-", evidence=["evidence/spec_detail_8_H.json"], impact="-", fix="-", root_cause="기존 제보", verification="DUPLICATE")

add(id="F23", status="DUPLICATE", severity="low", submit=False, duplicate_of="D01",
    summary="국내_차트(분) req_qty 최대값 웹 2000 vs SDK 9999 (기존 제보 '국내 분봉 req_qty 2000 상한' 관련)", api="국내_차트(분)", urls=[DEV.format(g=118, a=236), SDK_API],
    spec_text="웹 '(최대 2000건)', SDK API.md '(최대 9999건)', 백엔드 검증 req_qty < 10000", request="-", expected="-", actual="문서 간 상이", reproductions=1, first_seen="2026-11-05", evidence=["evidence/spec_detail_236_H.json", "evidence/ioformat_236_H.json"], impact="-", fix="-", root_cause="기존 제보", verification="DUPLICATE")

add(id="F24", status="SUSPECTED_SERVER_BUG", severity="high", submit=True,
    summary="해외_현재가 Iccurs1 에 종목을 2개 이상 넣으면(유효 종목만이어도) HTTP 200 에 본문이 비어 있음(Content-Length 0, Content-Type 없음) — 다종목 조회가 오류 신호 없이 조용히 실패",
    api="해외_현재가 POST /trade/v1/overseas/price", urls=[DEV.format(g=124, a=276)],
    spec_text="명세: Iccurs1 '객체'(F02), 응답 Occurs1 'Array[{Object}]', nrec 처리건수. 백엔드 IO: 비공개 입력 nrec(요청건수) 기본 '1'. 다종목 규칙 없음.",
    request="T-02 {\"Iccurs1\":[{\"iccurs1_exch_cd\":\"FCME\",\"iccurs1_sym\":\"MESZ26\"},{\"iccurs1_exch_cd\":\"FCME\",\"iccurs1_sym\":\"MNQZ26\"}]} 외 T-03(3종목), T-04(FCME+FSGX), T-05x(순서 변경), T-06x(동일 종목 중복), T-07x(유효+XXXX99), T-08(2종목+nrec=\"2\"), T-02r(10분 후 재시도), T-02s(MCLZ26+MGCZ26). 대조군 T-01/T-01b/T-01s(1종목 배열·객체)",
    expected="공식 규칙 없음. 최소한 배열 응답(Occurs1 n행, nrec n) 또는 명시적 오류코드",
    actual="2종목 이상 9/9: HTTP 200, 응답 헤더 Content-Length 0, 본문 빈 문자열(JSON 아님), errorCode 없음. nrec=\"2\" 명시해도 동일. 1종목 3/3: 200, Occurs1 1행, nrec \"1\". 순서·중복·혼합·거래소 차이와 무관하게 '개수 ≥ 2' 만으로 빈 본문. (2026-11-05 23:14~23:16 KST, CME 정규장 중 가격 수신 확인)",
    http_status=200, error_code=None, reproductions=9, first_seen="2026-11-05T23:14:04+09:00 (DEMO)",
    evidence=["evidence/live_readonly_20261105/live_log.json (T-02~T-08)", "evidence/live_readonly_20261105/live_log_confirm.json (T-02r, T-02s, T-01s)", "evidence/ioformat_276_H.json"],
    impact="명세·마스터·SDK 어디에도 '1종목만 가능'이 없어 다종목 시세 전략이 200 응답을 성공으로 오인하고 빈 데이터로 진행. JSON 파서 예외로 전략 중단",
    fix="다종목 처리 구현 또는 명세에 '1건만 허용' 명시 + 2건 이상 시 400/오류코드 반환", root_cause="서버가 배열 2건 이상을 처리하지 못하고 빈 본문 반환(원인 미확정, 기존 제보 D08 '잘못된 거래소 코드 빈 줄'과 같은 증상 계열 가능)", related_known=["D08", "D09"],
    verification="DEMO 실측 9/9 재현, 대조군 3/3 정상. REAL 미확인")

add(id="F25", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="해외_주문가능수량 응답 prd_cd(품목코드)에 통화코드 'USD'가 들어감(cur_cd 와 동일 값), 요청 종목 MCLZ26 의 품목코드 MCL 아님",
    api="해외_주문가능수량 POST /trade/v1/overseas/orderable-quantity", urls=[DEV.format(g=125, a=271)],
    spec_text="응답 prd_cd 품목코드 String 길이 10, cur_cd 통화코드 길이 3.",
    request="T-14 (DEMO 2026-11-05 23:14 KST): {\"sym\":\"MCLZ26\",\"glb_ord_tp_cd\":\"1\",\"ord_pric\":\"0\",\"stop_pric\":\"\"}", expected="prd_cd='MCL'",
    actual="{\"prd_cd\":\"USD\",\"cur_cd\":\"USD\",\"ord_psb_amt\":\"00000000000000099989.750\",\"new_buy_ord_psb_qty\":\"00000000000105.000000000\",...} (9개 키는 명세와 일치). R-31(2026-11-06): MESZ26 지정가 7700.00 → prd_cd 'USD'(MES 아님), MCLZ26 시장가 재조회 → 'USD'. P-01 보유 중·P-03 지정가 대기 중 조회도 'USD'", http_status=200,
    reproductions=5, first_seen="2026-11-05T23:14+09:00 (DEMO)", evidence=["evidence/live_readonly_20261105/live_log.json (T-14)", "evidence/live_readonly_round2_20261106/live_log_r2.json (R-31 x2)"],
    impact="응답을 품목별로 집계하거나 요청 종목과 대조하는 로직 오동작", fix="prd_cd 에 품목코드 반환", root_cause="응답 필드 매핑 오류(cur_cd 값 복사) 추정", verification="DEMO 3회 재현(MCL 2, MES 1)")

add(id="F26", status="NEEDS_POLICY_CLARIFICATION", severity="low", submit=False,
    summary="해외_예수금조회 cvs_div(환산구분 1:개별, 2:환산) 변경 시 58개 필드 중 fx_psb_amt(환전가능금액)만 달라지고(99,989.75 → 0) 금액 통화·환율 적용 결과는 동일 — '환산'의 의미 미정의",
    api="해외_예수금조회 POST /trade/v1/overseas/deposit", urls=[DEV.format(g=125, a=265)],
    spec_text="요청 cvs_div 환산구분 '1:개별, 2:환산'. 응답 ref_exrt 기준환율, cur_cd 통화코드.", request="T-16: {\"biz_dt\":\"20261105\",\"cur_cd\":\"USD\",\"cvs_div\":\"1\"} vs \"2\"",
    expected="환산 시 KRW 환산 금액 또는 환산 기준 명시", actual="두 응답 동일(cur_cd USD, dps_aset_amt 99989.750, ref_exrt 1340.70), fx_psb_amt 만 99989.750 vs 0.000", http_status=200,
    reproductions=1, first_seen="2026-11-05T23:14+09:00 (DEMO)", evidence=["evidence/live_readonly_20261105/live_log.json (T-16)"], impact="다통화 계좌 증거금 환산 로직 설계 불가", fix="cvs_div 의미와 영향 필드 명시", root_cause="명세 미정의", verification="DEMO 1회")

add(id="F27", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="차트 API 가 req_qty(요청건수)를 무시하고 가용 행을 모두(해외는 약 495행 상한까지) 반환 — 국내 차트(일/분)·해외 차트(일/분) 공통",
    api="국내_차트(일) 237, 국내_차트(분) 236, 해외_차트(일) 274, 해외_차트(분) 273", urls=[DEV.format(g=118, a=236), DEV.format(g=118, a=237), DEV.format(g=124, a=273), DEV.format(g=124, a=274)],
    spec_text="req_qty 요청건수/요청개수(조회수) '기본 300건 (최대 2000건/9999건)'. 응답 nrec 처리건수. nxt_key '응답 데이터가 요청 건수를 초과하는 경우' 다음 데이터 조회. 백엔드 검증 req_qty < 10000.",
    request="R-04 국내 일봉 {\"req_qty\":\"5\", 20261001~20261106}; R-05 국내 분봉 {\"req_qty\":\"5\", 11/06}; R-21 해외 일봉 MESZ26 {\"req_qty\":\"5\"}; R-22 해외 분봉 MCLZ26 {\"req_qty\":\"5\",\"dcnt\":\"1\"} (DEMO 2026-11-06 09:17 KST)",
    expected="5행 + 다음 키", actual="국내 일봉 nrec 24(전체), 국내 분봉 nrec 32(전체), 해외 일봉 nrec 0027(전체), 해외 분봉 nrec 0495 + 2페이지 0004(= 전체 499행을 약 495행 단위로 분할). req_qty 값은 결과에 영향 없음",
    http_status=200, reproductions=4, first_seen="2026-11-06T09:17+09:00 (DEMO)", evidence=["evidence/live_readonly_round2_20261106/live_log_r2.json (R-04, R-05, R-21, R-22)"],
    impact="소량만 필요한 조회도 전체 데이터를 수신(지연·대역폭), 명세의 req_qty·페이징 모델로는 동작을 예측할 수 없음", fix="req_qty 적용 또는 명세에 '요청건수 미적용·페이지 크기 고정' 명시", root_cause="서버가 req_qty 를 적용하지 않음(확정)", related_known=["D01", "D12"],
    verification="DEMO 4개 API 실측. 기존 제보 D01/D12 는 상한(2000/실제 상한) 관련이며 '소량 요청 무시'는 별도 증상 — 채널 재확인 필요")

add(id="F28", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내 시세 API 가 잘못된 입력을 오류 없이 수용: 존재하지 않는 종목코드 현재가 → HTTP 200 에 51개 필드 전부 빈 문자열, 국내_호가 exch_cd 'XXX' → 정상 주간 호가 반환",
    api="국내_현재가 POST /trade/v1/domestic/price, 국내_호가 POST /trade/v1/domestic/price-bid", urls=[DEV.format(g=118, a=242), DEV.format(g=118, a=244), ERRPAGE],
    spec_text="현재가 요청 sym 종목코드 필수 Y. 호가 요청 exch_cd 거래소코드 필수 Y 'KSP:주간, NDV:야간'. 오류코드 페이지: ETR029 '해당 종목에 대한 종목 정보를 찾을 수 없습니다. [종목: %s]', EMG_001 '[%s] 거래소를 찾을 수 없습니다.' (해외는 실제로 EMG_001/400 반환, R-20)",
    request="R-11: {\"sym\":\"ZZZZ9999\"} / {\"sym\":\"A676C000\",\"exch_cd\":\"XXX\"} (DEMO 2026-11-06 09:17 KST)",
    expected="400 + ETR029 / EMG_001 (해외 API 와 동일한 검증)", actual="현재가: 200, {\"sym_exch\":\"\",\"last_pric\":\"\",... 51필드 모두 \"\"}. 호가: 200, A676C000 주간 호가 10단 정상 데이터(exch_cd 무시)",
    http_status=200, reproductions=2, first_seen="2026-11-06T09:17+09:00 (DEMO)", evidence=["evidence/live_readonly_round2_20261106/live_log_r2.json (R-11 unknown symbol / invalid exch_cd, R-20)"],
    impact="종목코드 오타가 오류가 아닌 빈 데이터로 전파(전략이 ''→0 변환 시 잘못된 신호). 야간 호가(NDV) 요청 오타가 주간 데이터로 조용히 대체", fix="국내 시세도 해외처럼 미존재 종목/거래소 코드에 오류코드 반환", root_cause="국내 시세 백엔드 입력 검증 부재(확정)",
    verification="DEMO 실측 2건, 해외 대조군 1건")

add(id="F30", status="CONFIRMED_DOCUMENTATION_ERROR", severity="medium", submit=True,
    summary="실측 오류 응답이 문서와 다름: 미기재 코드 ETR015(req_qty 범위 초과), ERC002 가 405 아닌 400·일반 문구, EMG_001 문구 상이, 인증 오류 errorStatus 가 숫자/문자열(\"BAD_REQUEST\") 혼재, errorPath 가 내부 경로(/v1/oauth2/token)",
    api="공통 오류 응답 (게이트웨이/인증/시세)", urls=[ERRPAGE, "https://apidev.futures.co.kr/#/api/info/response-overview"],
    spec_text="오류코드 페이지: ERC002 '허용되지 않는 HTTP Method 전송', EMG_001 '[%s] 거래소를 찾을 수 없습니다.', ETR018 '필드 [%s] 입력값이 허용된 형식과 일치하지 않습니다', EAU030 '필수 파라미터 누락 : [%s]'. ETR015 는 페이지·정의서 어디에도 없음. 오류 본문 구조(errorStatus/errorMessage/errorPath/errorTime/errorCode)는 문서화되지 않음.",
    request="R-11/R-12 (DEMO 2026-11-06 09:17 KST): req_qty 20000, GET /trade/v1/domestic/price, 해외 호가 exch_cd 'CME', 토큰 요청 appsecret 누락, grant_type 'foo', Content-Type text/plain, 잘못된 토큰, 해외 토큰으로 국내 호출, 존재하지 않는 경로",
    expected="문서화된 코드·메시지, 일관된 본문 타입",
    actual="req_qty 20000 → 400 ETR015 '필드 [req_qty] 값은 10000 값보다 작아야합니다.'(미기재; 명세 최대 2000/9999 와도 불일치). GET → 400 ERC002 '오류가 발생 하였습니다.\\n관리자에게 문의 하세요.'. exch_cd CME → 400 EMG_001 '[]종목을 찾을 수 없습니다. [PIBO7012@fts]'. appsecret 누락 → 400 EAU030 이지만 errorStatus \"BAD_REQUEST\"(문자열), errorPath '/v1/oauth2/token'(공개 경로는 /auth-service/v1/token). 일치: ETR023(nght_tp), ERC000(415), ESTAT003, EG047(401), EGW016(403), EAU023, EGW053(야간 API 모의 미지원, 명세에 기재됨)",
    http_status=400, error_code="ETR015", reproductions=9, first_seen="2026-11-06T09:17+09:00 (DEMO)", evidence=["evidence/live_readonly_round2_20261106/live_log_r2.json (R-11, R-12, R-20)"],
    impact="errorStatus 를 정수로 파싱하는 클라이언트가 인증 오류에서 예외, 미기재 코드 분기 불가", fix="ETR015 등 전체 코드 문서화, errorStatus 타입·errorPath 통일, 오류 본문 구조 명세화", root_cause="오류 응답 구현·문서 불일치(확정)", related_known=["D10"],
    verification="DEMO 실측 9건")

add(id="F31", status="NEEDS_POLICY_CLARIFICATION", severity="low", submit=False,
    summary="해외_누적손익현황 KRW 환산 합계행(occurs1_prd_nm 'USD의 KRW환산합계')의 occurs1_cur_cd 가 'USD' 로 반환되고 환산 환율(≈1342.08)이 예수금 ref_exrt(1340.70)와 다름",
    api="해외_누적손익현황 POST /trade/v1/overseas/cumulative-pl", urls=[DEV.format(g=125, a=261)],
    spec_text="occurs1_prd_cd '마지막 행데이터 총합값 : --------', occurs1_cur_cd 'USD, KRW, 등', cvs_cur_cd 환산통화코드 'USD, KRW'",
    request="R-27 {\"inq_strt_dt\":\"20261101\",\"inq_ed_dt\":\"20261106\",\"cvs_cur_cd\":\"KRW\"} (DEMO)", expected="환산 합계행 cur_cd 'KRW'",
    actual="합계행 prd_cd '-----', prd_nm 'USD의 KRW환산합계', cur_cd 'USD', cls_pl -8388.000, fee 5368.000 (−6.25 USD × 1342.08). USD 합계행은 정상", http_status=200, reproductions=1, first_seen="2026-11-06T09:17+09:00 (DEMO)",
    evidence=["evidence/live_readonly_round2_20261106/live_log_r2.json (R-27)"], impact="환산 합계행을 통화코드로 구분하는 집계 로직 오류", fix="합계행 cur_cd 를 환산통화로 반환, 적용 환율 명시", root_cause="미확정", verification="DEMO 1회")

add(id="F32", status="CONFIRMED_SPEC_MISMATCH", severity="high", submit=True,
    summary="국내_주문내역 occurs1_ord_sts 가 '미체결·정정완료·취소완료' 세 상태에 모두 '3'을 반환해 명세(1:접수,3:확인,4:부분체결,6:전체체결,8:자동취소,9:거부)와 상태명 집합(접수,확인,체결,취소,거부)으로는 살아있는 주문과 끝난 주문을 구분할 수 없음",
    api="국내_주문내역 POST /trade/v1/domestic/order-history", urls=[DEV.format(g=120, a=216), DEV.format(g=120, a=230), DEV.format(g=120, a=238)],
    spec_text="응답 occurs1_ord_sts 주문상태 '1:접수, 3:확인, 4:부분체결, 6:전체체결, 8:자동취소, 9:거부'; occurs1_ord_sts_nm 처리상태명 '접수, 확인, 체결, 취소, 거부'.",
    request="P-02 (DEMO 2026-11-06 09:36 KST): 10KTB 지정가 매수 1계약 @109.11(미체결 유도) → 정정 @109.12 → 취소. 각 단계 후 주문내역 조회",
    expected="미체결=접수/확인 코드, 정정·취소 완료 주문은 종료 상태 코드(또는 명세에 코드 추가)",
    actual="주문 76(원주문): ord_sts '3' 상태명 '미체결' → 정정 후 '3' '정정완료'(rem 0, mod_qty 1). 주문 77(정정 주문): '3' '미체결' → 취소 후 '3' '정정완료'(cxl_qty 1). 주문 78(취소 주문): '3' '취소완료'. 세 행 모두 코드 '3'. 상태명 '미체결/정정완료/취소완료'는 명세 집합에 없음. 명세대로 ord_sts∈{1,3,4} 를 미체결로 간주한 감사 스크립트가 포지션 0·잔량 0 상태를 '미체결 3건'으로 오판(UNRESOLVED) → 실제 영향 재현",
    http_status=200, reproductions=3, first_seen="2026-11-06T09:36+09:00 (DEMO)", evidence=["evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_after_modify, rows_final)", "evidence/paper_orders_20261106/manual_verdict.json", "evidence/spec_detail_216_H.json"],
    impact="미체결 수량 계산·중복 취소·재주문 방지 로직이 코드만으로 불가능. 상태명 문자열 파싱 강제. 대조: 해외(P-03)는 미체결 지정가·정정·STOP 모두 ord_sts '3'(확인)으로 명세와 일치하고, 끝난 주문은 목록에서 사라짐(F36)", fix="종료 상태 코드(정정완료/취소완료) 추가 또는 rem_ord_qty 기준 판정 규칙 명시, 상태명 집합 문서화", root_cause="상태 코드 체계가 상태명보다 좁음(확정)",
    verification="DEMO 모의주문 3건 실측(승인 하) + 해외 대조")

add(id="F33", status="CONFIRMED_SPEC_MISMATCH", severity="medium", submit=True,
    summary="국내 정정주문으로 생성된 새 주문 행의 occurs1_org_ord_no(원주문번호)가 빈 문자열이라 정정 체인(원주문→정정주문)을 응답만으로 복원할 수 없음(취소 행은 원주문번호 정상)",
    api="국내_주문내역 POST /trade/v1/domestic/order-history, 국내_정정주문 /trade/v1/domestic/modify", urls=[DEV.format(g=120, a=216), DEV.format(g=120, a=230)],
    spec_text="응답 occurs1_org_ord_no 원주문번호 len 10. 정정주문 요청 org_ord_no 원주문번호 필수 Y.",
    request="P-02: modify {\"sym\":\"A676C000\",\"trd_div\":\"1\",\"ord_tp_cd\":\"1\",\"ord_qty\":\"1\",\"ord_pric\":\"109.12\",\"exec_cnd_cd\":\"1\",\"org_ord_no\":\"0000000076\"} → ord_no 0000000077",
    expected="주문 77 행의 occurs1_org_ord_no = 0000000076", actual="주문 77 행 occurs1_org_ord_no = \"\"(공백). 신규 주문 76 행은 org_ord_no = 자기 번호(0000000076), 취소 주문 78 행은 org_ord_no = 0000000077(정상). 2026-10-27~30 신규 주문들도 org_ord_no = 자기 번호",
    http_status=200, reproductions=1, first_seen="2026-11-06T09:36+09:00 (DEMO)", evidence=["evidence/paper_orders_20261106/p02/paper_orders_state.json (rows_after_modify)"],
    impact="정정 후 주문번호 연결(시나리오 G) 불가 → 주문 수량 보존·미체결 추적을 주문내역만으로 할 수 없음. 대조: 해외 정정(P-03, 1973→1974)은 occurs1_org_ord_no 1973·occurs1_mo_ord_no 1973 으로 체인이 유지됨 → 국내만의 결함", fix="정정 주문 행에 원주문번호 기록, 신규 주문은 공백 또는 규칙 명시", root_cause="국내 원장 원주문번호 매핑 누락 추정", verification="DEMO 1회(정정 1건) + 해외 대조군 1건")

add(id="F34", status="CONFIRMED_SPEC_MISMATCH", severity="low", submit=True,
    summary="주문내역의 건별체결량(occurs1_per_exec_qty)이 전량 체결된 주문에서도 0 — 국내·해외 공통",
    api="국내_주문내역 216, 해외_주문내역 263", urls=[DEV.format(g=120, a=216), DEV.format(g=125, a=263)],
    spec_text="국내 occurs1_per_exec_qty 건별체결수량 len 24; 해외 occurs1_per_exec_qty 건별체결량 len 7. 해외 occurs1_exec_no 체결번호.",
    request="P-01 해외 1971/1972(시장가 1계약 전량 체결), 국내 2026-10-27~30 시장가 10계약 전량 체결 행",
    expected="체결 건별 수량(1 또는 10)", actual="해외: occurs1_exec_qty '0000001' 인데 occurs1_per_exec_qty '0000000'(exec_no 1079/1080 존재). 국내: occurs1_exec_qty 10, occurs1_per_exec_qty '00000000000000.000000000', occurs1_ptt_exec_cnt '00000000000' (10/27~30 전 행)",
    http_status=200, reproductions=8, first_seen="2026-10-27 (국내) / 2026-11-06 (해외)", evidence=["evidence/paper_orders_20261106/paper_orders_state.json (entry_row, exit_row)", "evidence/response_corpus_sanitised.json (domestic order-history)"],
    impact="부분체결 분해·VWAP 계산에 건별체결량을 쓸 수 없음(누적 체결수량만 사용 가능)", fix="값 채우거나 '미제공' 표기", root_cause="필드 미구현 추정", related_known=["D04"], verification="2시장 실측")

add(id="F36", status="CONFIRMED_SPEC_MISMATCH", severity="high", submit=True,
    summary="해외_주문내역이 정정으로 대체된 원주문·취소된 주문·취소/정정 주문 자체를 모든 조회구분(inq_div 0 전체/1 주문/2 체결/3 미체결/4)에서 반환하지 않아 당일 주문 이력(주문번호 1973~1977)이 API 로 복원 불가",
    api="해외_주문내역 POST /trade/v1/overseas/order-history, 해외_주문 /trade/v1/overseas/order (qt_div_cd 2·3)", urls=[DEV.format(g=125, a=263), DEV.format(g=125, a=270)],
    spec_text="요청 inq_div 조회구분 '0.전체 1.주문 2.체결 3.미체결 4.미체결(지정청산)'. 응답 occurs1_qt_tp 주문구분 '1:신규, 2:정정, 3:취소', occurs1_cxl_qty 취소수량, occurs1_mod_qty 정정수량, occurs1_ord_sts '8:자동취소'. 주문 응답은 취소 주문에도 ord_no(1975, 1977)를 발급.",
    request="P-03 (DEMO 2026-11-06 09:52~09:53 KST): 지정가 매수 1973 @90.77 → 정정 1974 @90.78(org_ord_no 1973) → 취소 1975(org 1974) → STOP-M 매도 1976 → 취소 1977. 이후 inq_div 0/1/2/3/4 조회 + 주문오류내역",
    expected="'전체' 조회에 1973(정정됨)·1974(취소됨)·1975/1977(취소 주문)·1976(취소됨)이 상태·취소수량과 함께 남음(국내는 정정완료/취소완료 행이 남음)",
    actual="정정 직후 1973 행 소멸(1974 만 존재). 취소 직후 1974·1975 소멸. STOP 취소 후 1976·1977 소멸. 모든 inq_div 에서 당일 행은 체결된 1971/1972 뿐(nrec 0002), 주문오류내역 0건. 취소 주문번호 1975/1977 은 어느 응답에도 없음",
    http_status=200, reproductions=2, first_seen="2026-11-06T09:53+09:00 (DEMO)", evidence=["evidence/paper_orders_20261106/p03_overseas/paper_orders_ovs_state.json (rows_after_modify, rows_after_cancel, rows_after_stop_cancel)", "evidence/paper_orders_20261106/p03_overseas/post_cancel_views.json"],
    impact="취소 응답 유실·타임아웃 후 '취소가 됐는지' 를 주문내역으로 확인할 수 없음(미체결 목록 부재로만 추정). 주문번호 체인·수량 보존 감사 불가, 국내와 동작 상이", fix="취소·정정된 주문을 상태(취소완료 등)와 함께 '전체' 조회에 유지하거나, 이력 조회 수단(일자 지정) 제공", root_cause="해외 원장이 종료 주문을 조회 대상에서 제외(확정, 설계 의도 미문서화)", related_known=[],
    verification="DEMO 모의주문 5건·조회 6종 실측")

add(id="F35", status="NEEDS_POLICY_CLARIFICATION", severity="low", submit=False,
    summary="해외_예수금조회 rsk_rt(위험비율)가 포지션 보유 중(위탁증거금 938 USD, 유지 853 USD)에도 0.000000 — 산식·갱신 시점 미정의",
    api="해외_예수금조회 /trade/v1/overseas/deposit", urls=[DEV.format(g=125, a=265)], spec_text="rsk_rt 위험비율 len 22 (설명 없음)",
    request="P-01 보유 중 {\"biz_dt\":\"20261106\",\"cur_cd\":\"USD\",\"cvs_div\":\"1\"}", expected="보유 중 위험비율 값",
    actual="init_mrgn 938.000, mtn_mrgn 853.000, pstn_mrgn 938.000, dps_aset_amt 99,986.750, ord_psb_amt 99,048.750(=99,986.75−938 정합), rsk_rt '000000000000000.000000'. 청산 후 모두 0. P-03 지정가 미체결 대기 중: init_mrgn 938 = ord_mrgn 938 = fut_ord_mrgn 938, pstn_mrgn 0, rsk_rt 0 (주문증거금 차감은 정합)", http_status=200, reproductions=2, first_seen="2026-11-06T09:36+09:00 (DEMO)",
    evidence=["evidence/paper_orders_20261106/paper_orders_log.json (deposit WHILE HOLDING)"], impact="위험률 기반 강제청산 판단을 API 로 추적 불가", fix="rsk_rt 정의·산식 명시", root_cause="미확정(모의환경 미계산 가능성)", verification="DEMO 1회")

with open(A / "findings.jsonl", "w", encoding="utf-8") as fh:
    for f in F:
        fh.write(json.dumps(f, ensure_ascii=False) + "\n")

dup = {"known_reports": [{"id": i, "title": t} for i, t in KNOWN],
       "mapping": [{"finding": f["id"], "duplicate_of": f["duplicate_of"], "related_known": f["related_known"], "status": f["status"]} for f in F],
       "manual_check_required": "최신 오류-문의 채널(팀 Slack/Notion)에 직접 접근하지 못함. 제출 전 F01~F09, F11, F13, F14 를 채널 최신 글과 대조할 것."}
json.dump(dup, open(A / "duplicate_index.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# test matrix -------------------------------------------------------------------------
rows = []


def t(tid, api, dim, inputs, record, status, finding, note="", approval="읽기 전용 모의서버 조회 승인 필요"):
    rows.append({"test_id": tid, "api": api, "dimension": dim, "input": inputs, "record": record, "status": status, "finding": finding, "approval": approval, "note": note})


# Section 4 Iccurs1 axis — executed 2026-11-05 23:14~23:16 KST (DEMO, read-only, approved)
EXEC = "EXECUTED 2026-11-05 (DEMO 읽기 전용, 승인)"
for tid, dim, inp, rec in [("T-01", "유효 종목 1개(배열)", "[FCME/MESZ26]", "200, nrec 1, 1행 MESZ26 7715.25, 순서 n/a"), ("T-01b", "유효 종목 1개(객체, SDK 직렬화 형태)", "{FCME/MESZ26}", "200, nrec 1, 1행 — 객체 수용"),
                           ("T-02", "유효 종목 2개 같은 거래소", "[FCME/MESZ26, FCME/MNQZ26]", "200, Content-Length 0, 본문 빈 문자열, nrec/행 없음 (재시도 T-02r 동일)"), ("T-03", "유효 종목 3개", "[FCME/MESZ26, FCME/MNQZ26, FCME/MCLZ26]", "200, 빈 본문"),
                           ("T-04", "서로 다른 거래소", "[FCME/MESZ26, FSGX/FCHX26]", "200, 빈 본문"), ("T-05x", "순서 변경", "[FCME/MNQZ26, FCME/MESZ26]", "200, 빈 본문"), ("T-06x", "동일 종목 중복", "[FCME/MESZ26, FCME/MESZ26]", "200, 빈 본문"),
                           ("T-07x", "유효+잘못된 종목 혼합", "[FCME/MESZ26, FCME/XXXX99]", "200, 빈 본문 (부분 성공/전체 실패 구분 불가)"), ("T-08", "2종목 + nrec=\"2\" 명시", "[2 valid] + nrec", "200, 빈 본문"), ("T-02s", "유효 2종목 다른 조합", "[FCME/MCLZ26, FCME/MGCZ26]", "200, 빈 본문"), ("T-01s", "1종목 대조군", "[FCME/MNQZ26]", "200, nrec 1, 1행 MNQZ26")]:
    t(tid, "해외_현재가", dim, inp, rec, EXEC, "F24/F01/F02", "evidence/live_readonly_20261105/", approval="승인됨(읽기 전용)")
t("T-05", "국내_주문/체결 WebSocket", "action_code O1_K vs O1 구독", "session_init 후 action A/D, action_code O1_K 그리고 O1", "O1_K: RT_FAIL '허용된 action_code가 아닙니다' / O1: RT_INIT", EXEC, "F14", "주문 없음", approval="승인됨")
t("T-06", "국내_차트(분)", "nxt_key 재요청 순환 여부", "11/05 분봉 req_qty 9999 → 응답 nxt_key 20261105084500 로 재요청", "두 응답 동일(nrec 411, 411행, 동일 nxt_key) → 순환", EXEC, "F16", "", approval="승인됨")
t("T-07", "국내/해외 주문내역", "과거일 주문 조회", "전체 조건으로 11/05 조회", "국내 nrec 0000(10/30 주문 미포함), 해외 nrec 0000(11/02 주문 미포함)", EXEC, "F20", "", approval="승인됨")
t("T-09", "국내_현재가", "장 마감 후 월물최고가 갱신", "23:14 KST A676C000/A656C000", "high 109.19 > life_high 108.74(dt 20261104); 103.69 > 103.63 — 마감 후에도 전일 값", EXEC, "F05", "", approval="승인됨")
t("T-10", "공통 게이트웨이", "Authorization 헤더 누락 호출", "국내_현재가 헤더 없이 1회", "401 EGW023 '접근토큰이 누락되었습니다: Authorization.' (SDK 문서 EGW021 아님)", EXEC, "F07", "", approval="승인됨")
t("T-11", "국내_호가", "ETR023 재현", "정상 요청 3회(장마감 후)", "3/3 200, cum_trd_amt '8885687.7'", EXEC, "F10", "장중 재시도 필요", approval="승인됨")
t("T-12", "해외_보유포지션만기조회", "exec_pric 콤마 포맷", "보유 포지션 1계약 상태에서 조회", "occurs1_exec_pric 형식", "NOT_TESTED", "F12", "보유 포지션 필요 → 모의주문 승인 별도", approval="모의주문 P-01 승인 필요")
t("T-13", "해외_장운영정보", "모의 운영시간", "CME 에너지 선물 7개", "MCL 08:00 ~ 07:00 (FAQ 07~23:59 와 상이)", EXEC, "F19", "", approval="승인됨")
t("T-14", "해외_주문가능수량", "비공개 증거금 필드 노출 여부", "MCLZ26 시장가", "키 9개 = 명세(비공개 필드 없음); prd_cd='USD' 오류 발견", EXEC, "F18,F25", "", approval="승인됨")
t("T-15", "국내 품목별세부정보·주문가능수량·예수금", "증거금 정합", "10KTB", "init 3.03%/mtn 2.02%/계약당 3,305,124원 ↔ 1억/3,305,124=30.25→ord_psb_qty 30 정합; 예수금 증거금 0(무포지션)", EXEC, "증거금 감사", "", approval="승인됨")
t("T-16", "해외 예수금·품목별세부정보", "cvs_div 1 vs 2, 비공개 필드", "USD", "fx_psb_amt 만 상이(F26); product-detail 키 11개 = 명세", EXEC, "F18,F26", "", approval="승인됨")
# round 2 (2026-11-06 09:16~09:19 KST, DEMO read-only, 54 HTTP + 2 WebSocket sessions)
EX2 = "EXECUTED 2026-11-06 (DEMO 읽기 전용)"
for tid, api, dim, inp, rec, fnd in [
    ("R-01", "국내_선물전체시세", "미탐색 API", "prd 67 / 01", "200, nrec '2'/'7'(미패딩, 명세 len 5), 필드 명세 일치", "F15"),
    ("R-02", "국내_옵션전체시세", "nxt_stkr_pric 페이징", "01/261210, 2페이지", "261행 + 261행(942.5→292.5), 페이징 정상", "-"),
    ("R-03", "국내_종목예상체결가", "미탐색 API", "A676C000", "200, 100행 예상체결(08:42~08:44)", "-"),
    ("R-04", "국내_차트(일)", "req_qty=5 + nxt_key 2페이지", "A676C000 10/01~11/06", "24행 전부 ×2, 동일 nxt_key → req_qty 무시·순환", "F27,F16"),
    ("R-05", "국내_차트(분)", "req_qty=5 + nxt_key 2페이지", "A676C000 11/06", "32행 전부 ×2 → req_qty 무시·순환", "F27,F16"),
    ("R-06", "국내_투자자직전매매동향", "미탐색 API", "011/20261105, 671/20261106", "1회 20초 무응답, 1회 200 정상", "F10"),
    ("R-07", "국내_현재가(야간)·옵션전체시세(야간)", "모의 지원 여부", "주간 시간대 호출", "400 EGW053 '모의투자에서 호출 불가' (명세에 '모의 환경 미지원' 기재됨 → 정상)", "-"),
    ("R-08", "국내_잔고내역", "무포지션", "-", "nrec 0000, Occurs1 생략", "F15"),
    ("R-09", "국내_주문오류내역", "당일/과거일", "20261106, 20261027", "둘 다 nrec 0000 (오류 주문 없음)", "-"),
    ("R-10", "국내_호가", "장중 ETR023 재현", "3회", "2회 200, 1회 20초 무응답", "F10"),
    ("R-11", "오류 경로 9종", "입력 검증·오류코드", "미존재 종목, exch_cd XXX, nght_tp 누락, text/plain, GET, 미존재 경로, 잘못된 토큰, 해외 토큰, req_qty 20000", "200 공백/200 무시/ETR023/415 ERC000/400 ERC002/400 ESTAT003/401 EG047/403 EGW016/400 ETR015", "F28,F30"),
    ("R-12", "접근토큰 발급 오류", "grant_type 오류, appsecret 누락", "-", "400 EAU023 / 400 EAU030(errorStatus 'BAD_REQUEST' 문자열, errorPath /v1/oauth2/token)", "F30"),
    ("R-20", "해외_호가", "정상 / exch_cd 접두어 누락", "FCME·CME MESZ26", "200 정상 / 400 EMG_001 '[]종목을 찾을 수 없습니다'", "F30"),
    ("R-21", "해외_차트(일)", "req_qty=5, sym 공백, 2페이지", "MESZ26", "27행 전부, sym '', nxt_key 32자리 9 → 재요청 동일", "F27,F06"),
    ("R-22", "해외_차트(분)", "req_qty=5 페이징", "MCLZ26 dcnt 1", "495행 + 4행(정상 분할), sym '', 종료 표식 32자리 9", "F27,F06"),
    ("R-23", "해외_옵션전체시세", "미탐색 API", "OCME O_ESZ26", "211행, rem_dy 44", "-"),
    ("R-24", "해외_만기일조회", "rem_dy 기본값", "MCL 999 / MES 생략 / MES 공백", "1행 / 0행 / 0행 (MES 42일 > 기본 30 → 문서와 정합)", "-"),
    ("R-25", "해외_잔고·보유포지션만기", "무포지션", "-", "nrec 0000", "-"),
    ("R-26", "해외_주문오류내역", "11/02, 11/06", "-", "nrec 0000", "-"),
    ("R-27", "해외_누적손익현황", "USD / KRW 환산", "11/01~11/06", "MES −6.25/수수료 4/순 −10.25 USD (예수금과 정합); KRW 합계행 cur_cd 'USD'", "F31"),
    ("R-28", "해외_장운영정보", "prd_cd=2 검색, prd_nm 공백", "MCL / ''", "1행 / 100행(조건부 필수 미검증)", "F13"),
    ("R-31", "해외_주문가능수량", "prd_cd 값 재현", "MESZ26 지정가, MCLZ26 시장가", "prd_cd 'USD' ×2", "F25"),
    ("R-40", "WebSocket KA/KB", "실시간 시세 필드 vs 명세", "A676C000 12초", "KA 12건·KB 20건, 필드 집합 명세와 100% 일치, KB est_exec_pric/seq_no 공백", "-"),
    ("R-41", "WebSocket FA/FB", "실시간 시세 필드 vs 명세", "MESZ26 12초", "FA 29건·FB 9건, 필드 집합 명세와 100% 일치, FA opint/exec_div 공백", "-"),
]:
    t(tid, api, dim, inp, rec, EX2, fnd, "evidence/live_readonly_round2_20261106/", approval="승인됨(읽기 전용, '계속 진행')")
# paper orders (user approval "모의주문 승인", 2026-11-06 09:36 KST, DEMO)
t("P-01", "해외_주문 + 보유 중 계좌 조회", "MCLZ26 1계약 시장가 왕복", "매수 1971 @91.17 → 예수금/잔고/만기/주문가능/누적손익 조회 → 매도 1972 @91.15", "체결 2/2, 잔고 0, 미체결 0, 순손익 −6 USD(틱 2 + 수수료 4) 예수금 정합. 보유 중 init_mrgn 938/mtn 853/pstn 938, rsk_rt 0, per_exec_qty 0, ord_div DAY, err_cd '00000' vs 주문내역 '0'", "EXECUTED 2026-11-06 (DEMO 모의주문 승인)", "F08,F12,F17,F34,F35,F25", "evidence/paper_orders_20261106/", approval="승인됨(모의주문)")
t("P-02", "국내 신규·정정·취소 + 대기 중 예수금", "A676C000 1계약 지정가 @bid−0.20", "주문 76 미체결 → 정정 77 @109.12 → 취소 78", "체결 0, 잔고 0. 대기 중 init_mrgn 3,305,124(=product-detail 계약당 개시증거금), ord_psb 96,694,876, 인출가능 90,000,000, 주문가능 29계약; 취소 후 전액 복원. ord_sts 세 행 모두 '3'(미체결/정정완료/취소완료), 정정 행 org_ord_no 공백, ord_div_cd 1/2/3 명세 일치", "EXECUTED 2026-11-06 (DEMO 모의주문 승인)", "F32,F33,F11,증거금 감사", "evidence/paper_orders_20261106/p02/", approval="승인됨(모의주문)")
t("P-03", "해외 지정가·정정·취소·STOP-M", "MCLZ26 1계약 지정가 @bid−0.30", "1973 지정가 → 1974 정정(org 1973) → 1975 취소 → 1976 STOP-M 매도 @last−0.50 → 1977 취소; inq_div 0/1/2/3/4·주문오류 조회", "체결 0, 잔고 0, 수수료 0. 대기 중 ord_mrgn 938 차감·복원 정합. 정정 행 org/mo_ord_no 체인 유지(국내와 다름), 미체결 ord_sts 3 명세 일치, 모든 주문 DAY. 정정·취소된 주문과 취소 주문 자체가 모든 조회에서 소멸(F36)", "EXECUTED 2026-11-06 (DEMO 모의주문 승인)", "F36,F17,F33,F32,F25,F35", "evidence/paper_orders_20261106/p03_overseas/", approval="승인됨(모의주문)")
# offline / static tests already executed
for tid, api, dim, inp, rec, st, fnd, note in [
    ("S-01", "전 API(49)", "명세 정적 검사", "spec_contracts.json", "모순 유형별 건수", "EXECUTED", "F02,F13,F15", "tools/static_checks.py"),
    ("S-02", "전 API", "SDK 문서/jar vs 웹 명세", "API.md, jar 상수풀", "필수/기본값/필드 차이", "EXECUTED", "F01,F09", "tools/sdk_vs_web.py"),
    ("S-03", "응답 코퍼스 233건", "실제 응답 vs 명세", "fixtures+journal+week02/03", "누락/비공개/길이/형식", "EXECUTED", "F03,F04,F05,F06,F11,F12,F15", "tools/corpus_vs_spec.py"),
    ("S-04", "오류코드", "3문서 비교", "web/SDK/정의서 전사", "코드 집합·메시지", "EXECUTED", "F07,F08", "tools/errcodes.py"),
    ("S-05", "거래정합성 시나리오 A~K", "오프라인 합성", "offline_trade_scenarios.py", "불변식 검사 11/11 통과", "EXECUTED", "-", "서버 미호출"),
    ("S-06", "증거금 감사", "오프라인", "offline_margin_scenarios.py", "정의·미정의 항목", "EXECUTED", "F18", "강제청산 가정 없음"),
]:
    t(tid, api, dim, inp, rec, st, fnd, note, approval="불필요(오프라인)")
with open(A / "test_matrix.csv", "w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
print("findings", len(F), "| submit:", [f["id"] for f in F if f["submit"]], "| tests:", len(rows))
