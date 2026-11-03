# PECO 자동 모의거래 준비 상태 — 2026-11-03 저녁 실제 조회

## 결론

**AUTO_DEMO_READY = BLOCKED. 오늘 확인한 NH MCL 계약·세션·읽기 전용 API는 정상이나, Polymarket 확률의 원천 시점은 검증하지 못했다.**

신선도 차단을 해제하지 않았다. 실제 주문·취소 0건, 거래 프로세스 시작 0건이다. 기존 수집 프로세스, `run.py`, 정치 확률 ±2%p 전략, Qwen Shadow, 손절·청산·복구 코드는 변경하지 않았다.

| 항목 | 판정 | 이번에 직접 확인한 내용 |
|---|---|---|
| RESEARCH_READY | PASS | 확률 관측·후보·차단·Shadow 비교의 오프라인 회귀 테스트 통과 |
| DEMO_API_READY | PASS — 읽기 전용 범위 | NH DEMO 인증, MCL 계약·호가·주문 가능 수량·잔고·미체결 조회 |
| AUTO_DEMO_READY | BLOCKED | Gamma 표시 확률의 원천 가격 시각 미확인, 공식 공개 Market WebSocket HTTP 451 |
| 실제 주문·체결 검증 | 미실행 | 읽기 조회 성공과 실제 주문 접수·체결 성공을 구분 |

## 1. NH선물 확인 결과

조회: **2026-11-03 22:39:35~22:39:40 KST / 13:39:35~13:39:40 UTC**.

- 고정 DEMO 호스트 `https://apidemo.futures.co.kr`만 인증했다. `ReadOnlyNH`의 전송 계층은 주문·취소를 거부한다.
- 공식 CME 종목 마스터와 상품 만기 API에서 **MCLZ26 / 2026-12 / 100 barrels / 0.01 USD tick / 1 USD tick value**를 확인했다. NH 그룹 코드는 CME이며 상품 상장 거래소는 NYMEX다.
- NH `market-operations` 응답의 MCL 세션: **08:00 ~ 다음 날 07:00 KST**. 현재 표준시 구간의 정기 중단은 07:00~08:00이다. [CME 공식 상품·거래시간 FAQ](https://www.cmegroup.com/education/articles-and-reports/micro-wti-crude-oil-futures-faq)와 대조했다.
- 22:39:37 KST 호가: **bid 94.73 / ask 94.75**, 수량 6 / 4, 스프레드 2틱. NH `biz_dt`와 `qt_rcv_tm`을 KST로 해석하면 로컬 수신까지 **0.800868초**다. 이는 NH 호가수신 필드 기준이며 거래소 원천 이벤트까지의 전체 지연을 측정한 것은 아니다. 공식 필드 설명에는 시간대가 명시되지 않아 장중 실측과의 일치를 확인한 범위로 한정한다.
- **매수·매도 각 1계약 주문 가능 수량 조회 통과**, 주문 조회 0건, 미체결 0건, 순/총/청산가능 포지션 0.
- 공식 REST API 명세의 선택한 8개 엔드포인트를 저장했다. 주문·취소 필드는 명세만 조회했다. 실제 주문 응답/체결 행은 이번 감사에서 검증하지 않았다.
- 프로그램의 보수적 만기 차단은 `2026-11-19 00:00 KST`; 실제 최종 거래시각 자체의 증빙으로 사용하지 않는다.

**모의 운영시간의 공식 근거도 확보했다.** NH 개발자센터 FAQ 「REST API를 통해 모의거래도 가능한가요?」(등록 2026-09-14, ID 201944274406)는 해외선물 모의시간을 **07:00~23:59**로 안내한다. 22:44:57 KST에 공개 FAQ 응답을 조회했다. 한국 서비스 운영시간을 KST로 해석했으며 원문에는 시간대 라벨이 없다. 출처·조회시각·원본 해시는 `nh_demo_hours.json`에 보존하고 담당자 정보는 제외했다. [공식 FAQ](https://apidev.futures.co.kr/#/support/faq)

오늘의 NH 모의시간과 MCL 세션 교집합은 **08:00~23:59 KST**다. 기존 23:30 종료 설정은 이 범위 안에 있다. 코드의 자정 직전 허용 경계와 FAQ의 23:59 표현은 완전히 같다고 단정하지 않으며, 마지막 1분을 이용하지 않는다. 휴장·임시 중단과 주문 가능 수량은 실제 시작 직전에 다시 확인해야 한다.

## 2. Polymarket 원천 시점 확인 결과

Gamma 실제 조회: **22:42:48.629 KST / 13:42:48.629 UTC**.

- 시장 `562793`, 민주당 상원 장악 질문, 판정 규칙, YES outcome/token, condition ID를 확인했다. 활성 상태이며 closed=false다.
- 표시 확률 **77.5%**, 표시 bid/ask **77% / 78%**. 이는 `GAMMA_DISPLAY_ONLY`이며 자동주문 적격 호가가 아니다.
- `updatedAt = 22:39:58.324 KST`는 메타데이터 갱신시각이다. 이 시각과 조회시각의 차이를 원천 가격 나이로 해석하지 않는다. 이번 응답의 다른 시간 필드도 accepting/deploying 시각으로, 현재 가격의 원천 시점을 제공하지 않았다.
- [공식 실시간 문서](https://docs.polymarket.com/market-data/realtime-data)와 [AsyncAPI 스키마](https://docs.polymarket.com/asyncapi.json)를 확인한 뒤 공식 공개 Market WebSocket에 단 한 번 접속했다. **22:42:49.281 KST에 HTTP 451**, 이벤트·유효 book 표본 모두 0건이었다. 이번 WebSocket 응답에서 별도 Cloudflare 오류 번호는 확인하지 못했다.
- 이전 CLOB REST/Data API 접근 제한은 해소됐다고 가정하지 않았고 재요청하지 않았다. 프록시, VPN, 다른 경로 우회, 자동 재시도도 사용하지 않았다. 451의 구체적인 법적·지리적 원인은 이번 감사로 확정할 수 없다.

[공식 book 명세](https://docs.polymarket.com/api-reference/market-data/get-order-book)의 timestamp는 **호가 스냅샷 시각**이다. 정치 사건 발생시각이나 마지막 가격 변화시각과 다르다. 원천 시점이 포함된 공식 호가를 받았다면 시장·토큰·상태·양방향 호가·수량·시각 순서를 검사할 수 있으나, 이번에는 실제 표본이 없었다. 새 읽기 전용 진단기의 15초 표본 기준은 조사 기준일 뿐 기존 운영 임계값 변경이 아니다.

Data API의 서비스 freshness 지표도 인덱서/체인 수집 상태에 관한 것으로, Gamma 개별 outcome 가격의 신선도를 대신 증명하지 않는다. 새로 HTTP 응답을 받거나 LLM이 ALLOW했다고 `source_price_freshness_verified=true`로 바꾸지 않는다.

## 3. 오늘 시작할 수 있는가

**현재 확인된 데이터만으로 자동 모의거래 시작은 불가하다.** NH 쪽 불확실성은 읽기 전용 범위에서 줄였지만, Polymarket 접근 제한을 코드 수정으로 해소하지는 못했다.

23:30 종료를 넣은 실제 CLI 미리보기에서는 신규 진입 마감 **23:15**, 청산 시작 목표 **23:28**, 종료 **23:30 KST**가 생성됐다. `session_preview.json`의 RUNNING 문자열은 생성된 설정 값일 뿐 실행 중인 거래 프로세스를 뜻하지 않는다. 22:51 시점에는 기본 최대 보유 60분을 모두 사용할 수 없고 종료 청산이 먼저 적용된다. 이 시간표가 있어도 데이터 차단은 그대로다.

읽기 전용 확률 관찰과 Shadow 연구는 가능하다. 기존 collect 상태 파일에는 보유 포지션 없음이 기록돼 있으나, 이 파일 확인만으로 현재 수집 프로세스의 생존이나 지속 수집을 보증하지 않는다. 새 장기 수집기는 시작하지 않았다.

자동 진입 해제에 남은 조건:

1. 제공자가 허용한 공식 경로에서 해당 YES outcome의 원천 시각이 포함된 실제 호가를 수신해야 한다. 접근 제한 해제 또는 제공자가 명시적으로 허용하는 데이터 제공 방식이 필요하다.
2. 현재 `run.py`는 Gamma만 사용하므로, 정상 표본 한 건만으로도 자동 해제되지 않는다. 지속적인 검증 피드 연결, 누락/지연 시 차단, 기준 확률·후보의 출처 일관성 및 재시작 검증이 필요하다. 기존 Gamma 기준 확률을 검증된 기준으로 소급 승격하지 않는다.
3. 그 후 최신 NH 계약·세션·호가·포지션 및 단일 writer 상태를 다시 확인한다. 실제 모의주문은 별도로 승인된 범위에서만 검증한다.

실제 MCL 왕복 체결과 실현손익은 여전히 미검증이다. 현 조회 결과를 이후 시점의 체결 보장으로 사용하지 않는다.

## 4. 테스트 및 변경 범위

**102 PASS / 0 FAIL / 0 SKIP**, 별도 subtest 15 PASS. JUnit의 tests=117은 102개 테스트와 15개 subtest를 합산한 값이다.

- 원천 시점 없는 최신 Gamma 수신값 차단, 시장/토큰/condition 변경 거부, 미래·오래된 book 거부, 451 단일 접속 종료, 결과 덮어쓰기 방지.
- 일일 2회 / $50 기본값, 주문 응답 유실·중복 전송 방지·재시작·미완료 청산·잔고 불일치, LLM 장애와 S1 독립성.
- 1계약에서 0.5계약 체결을 정상 부분체결로 인정하지 않음.
- collect → candidate → execution blocker → offline Shadow/report 경로와 standalone 독립 실행.

첫 샌드박스 실행은 27건 후 진행 출력이 없어 중단했다. 성공으로 세지 않았으며, Windows 권한 확장 후 프로젝트 내부 새 basetemp에서 동일한 전체 범위가 1.68초에 통과했다. 이번에는 저장소 전체 테스트를 다시 실행하지 않았으므로 과거 PASS 수를 재사용하지 않는다.

신규: `week03/scripts/audit_political_freshness.py`, `week03/tests/test_readiness_freshness.py`, 이 결과 폴더. 기존 `audit_nh_readonly.py`를 재사용했다. `run.py`와 HEAD 내용 일치를 manifest에서 확인했다. 원격 Push나 PR은 하지 않았다.

## 5. 재현 명령

PECO worktree 루트에서 실행한다. 기존 결과 폴더 덮어쓰기는 금지하며 새 출력 경로를 사용한다.

```powershell
python week03/scripts/audit_nh_readonly.py --nh-readonly --output week03/results/nh_readonly_next
python week03/run.py --mode demo --date 2026-11-03 --end 23:30 --max-entries 2 --daily-loss-usd 50 --preview
python -m pytest week03/tests/test_readiness_freshness.py week03/tests/test_peco_gate.py week03/test/test_single_run.py -q --basetemp=week03/runtime/pytest_readiness_next
```

Polymarket 실측에 사용한 명령은 아래와 같다. **현재 451 상태에서 반복 실행하지 않으며**, 제공자가 접근 가능 상태를 확인한 뒤에만 새로운 조사로 실행한다.

```powershell
python week03/scripts/audit_political_freshness.py --output week03/results/peco_readiness_20261103_2240/polymarket --seconds 30
```

## 증빙

- `nh_readonly/read_only_audit.json`: 실제 조회별 시각·계약·호가·포지션, 주문 0건.
- `nh_readonly/official_specs.json`: 공식 8개 API 명세 스냅샷.
- `nh_demo_hours.json`: 공식 모의시간 FAQ의 최소 공개 증빙.
- `polymarket/freshness_audit.json`, `gamma_metadata.json`: 실제 표시 확률과 WebSocket 거부 결과.
- `session_preview.json`: 주문 없는 오늘 일정 미리보기.
- `validation_summary.json`, `test_results.txt`: 이번 실제 테스트 결과.
- `readiness_summary.json`, `run_manifest.json`: 판정·데이터 유형·코드 해시.

NH 계좌번호·키·토큰·잔고 금액은 결과에 저장하지 않았다. Polymarket outcome token ID는 공개 시장 식별자이며 API 자격증명이 아니다. 합성 테스트와 실제 관측값의 성과를 합산하지 않았다.
