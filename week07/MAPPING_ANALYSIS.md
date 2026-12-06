# Follower–Futures 매핑 파일 분석

`FOLLOWER_FUTURES_MAPPING.csv`는 **Kalshi Follower 계약을 어떤 선물에, 어떤 경제적 부호로 연결할지 정한 가설 사전**이다. Granger 검정 결과, LLM 평가 점수, 실제 선물 수익률을 담은 파일이 아니다. Phase 2.6에서 Family·계약 표현·임계값 유형을 이용한 사전 규칙으로 만들었다. 이번에는 원본 8,864,700바이트와 SHA-256을 그대로 보존해 `week07`에 포함했다. 분석 기준은 이 동결 스냅샷이며 현재 시장 상태를 새로 조회하지 않았다.

## 1. 구조와 집계 단위

| 항목 | 값 |
|---|---:|
| 매핑 행 | 8,965 |
| 열 | 24 |
| 고유 Kalshi 계약 | 5,546 |
| 경제 사건 ID | 317 |
| 경제 Family | 20 |
| 연결 선물 상품 | 6 |
| 완전히 같은 행 중복 | 0 |
| 같은 ticker×선물 상품 중복 | 0 |

한 계약을 여러 선물에 연결하므로 행 수가 계약 수보다 많다. 예를 들어 금리 상방 계약은 ZT에 Tier A, 한국 3년 국채선물에 Tier B로 연결될 수 있다. 이 행들을 독립적인 경제 사건이나 통계적 발견 수로 세면 안 된다. Family가 달라도 동일 FOMC의 경제 사건 ID를 공유할 수 있다.

| 핵심 필드 | 읽는 방법 |
|---|---|
| `ticker`, `title`, `description` | Kalshi 계약 식별자·제목·부제. `description`은 원본 메타데이터의 subtitle이며 항상 완전한 설명문은 아니다. |
| `rules_primary`, `rules_secondary` | 계약의 판정 조건과 부가 규칙. 제목·ticker보다 경계값 해석에 중요하다. |
| `historical_text_verified` | 이 문구가 당시에도 같았는지 확인했는가. 전 행 False다. |
| `event_family`, `economic_event` | 발표 종류와 경제 사건 식별자. 계약 수와 구별한다. |
| `tier`, `futures_asset`, `nh_code` | 연결 가설의 자체 등급, 선물 자산, NH 상품 코드. 개별 만기월물 코드가 아니다. |
| `expected_direction` | Follower의 YES 확률 상승에 대한 **선물 가격**의 예상 부호. +1, −1 또는 UNCLEAR다. |
| `economic_meaning`, `counter_condition`, `direction_uncertainty` | 전달 가설, 반대 조건, 방향의 불확실성. 입증된 알파를 뜻하지 않는다. |
| 가격·세션·NH 검증 열 | Phase 2.6 작성 당시의 상품별 검증 스냅샷. 각 Kalshi 계약의 체결을 검증한 기록은 아니다. |

## 2. 상품·등급 분포

| 연결 선물 | 전체 매핑 행 | Tier A | Tier B | Tier C |
|---|---:|---:|---:|---:|
| ZT · 미국 2년 국채선물 | 2,271 | 856 | 1,415 | 0 |
| ZN · 미국 10년 국채선물 | 2,637 | 0 | 2,637 | 0 |
| MES · 마이크로 S&P 500 선물 | 397 | 6 | 226 | 165 |
| MGC · 마이크로 금 선물 | 2,637 | 0 | 2,637 | 0 |
| MCL · 마이크로 원유 선물 | 241 | 0 | 241 | 0 |
| KTB3 · 한국 3년 국채선물 | 782 | 0 | 782 | 0 |
| 합계 | **8,965** | **862** | **7,938** | **165** |

Tier A는 구체적인 전달 가설, B는 조건부 또는 불명확한 연결, C는 일반적인 거시 연관을 뜻한다. LLM이 매긴 high/medium/low 점수와는 다른 등급이다. Tier별 고유 계약은 A 862개, B 5,301개, C 165개이며, 한 계약이 서로 다른 상품에 여러 등급으로 연결될 수 있어 이 수를 합산하면 안 된다.

주요 연결은 정책금리 기대→ZT, 물가→ZN·MGC, 고용·실업→ZT, 성장·침체→MES, 원유 재고·생산·가격→MCL이다. Tier A 862개 중 856개가 ZT이고 MES는 경기침체 계약 6개뿐이다. 따라서 연결 가능한 계약 수는 많아도 주 분석의 경제적 다양성은 금리 쪽에 크게 집중돼 있다.

## 3. 부호의 의미와 7주차에서 실제 쓰는 범위

전체 매핑은 −1 **4,730행**, +1 **825행**, UNCLEAR **3,410행**이다. UNCLEAR를 0이나 관망 지시로 읽으면 안 된다. 선물 방향을 고정하기 어렵다는 뜻이다. 예를 들어 물가와 금의 관계는 인플레이션 헤지와 실질금리 경로가 반대일 수 있어 MGC 2,637행이 모두 UNCLEAR다.

현재 코드 `backtest/discover.py`는 **Tier A이면서 자산이 ZT 또는 MES인 862행**만 Follower 연결에 사용한다. 이 집합에는 ticker 중복이나 UNCLEAR 부호가 없다. 그 다음에 계약 생존·거래 활동·관측 가능성·ADF·Granger·Top-K를 적용하므로 862개 전부를 거래하는 것은 아니다.

7주차의 네 평가창에 실제 남은 후보는 **22개 관계×창**이고, Follower는 다음 **3개 계약**이다. 22개 중 MES 방향 17개, ZT 방향 5개이며, 창별 후보 수는 0·15·3·4개다. K≥10을 충족한 창만 전략을 가동한다.

| 실제 후보의 Follower | 선물 | 매핑 부호 |
|---|---|---:|
| `KXFEDDECISION-26SEP-H26` | ZT | −1 |
| `KXRECSSNBER-26` | MES | −1 |
| `KXRECSSNBER-27` | MES | −1 |

최종 관계별 투표는 **Leader 변화 부호 × Leader→Follower 관계 부호 × 이 CSV의 Follower→선물 부호**다. 통계 전략과 H-Rank는 가운데 부호를 통계값으로 유지하고, H-Sign과 H-Full은 LLM 부호를 적용한다. 이 CSV의 −1은 해당 날짜에 무조건 매도하라는 지시가 아니다.

## 4. 해석에서 중요한 문제

**제목과 판정문이 다른 계약 31개.** FED_DECISION 중 제목에는 `>25bps`가 있지만 `rules_primary`에는 `of 25bps`라고 적힌 계약 31개를 확인했다. 모두 Tier A이며 `KXFEDDECISION-26SEP-H26`도 포함된다. 제목과 판정문의 어느 쪽이 실제 역사적 계약 조건인지는 이 CSV만으로 확정할 수 없다. [행별 검토 목록](results/mapping_review_flags.csv)에 기록했으며, 이번에 문구·등급·부호를 고치지 않았다.

9월 H26의 경우 제목은 **25bp 초과 인상**, 판정문은 **25bp 인상**이라고 적혀 있다. 과거 분류 코드는 제목·부제와 H26/C26 접미사를 사용해 Tier A로 분류하며, 판정문과의 충돌을 해결하지 않는다. 금리 상방 기대와 ZT 가격의 −1 연결 자체는 사전 가설이지만, 정확한 25bp bucket의 확률 증가가 더 큰 인상 기대에서 옮겨온 것인지 동결 기대에서 옮겨온 것인지에 따라 해석이 달라질 수 있다. 따라서 이 부호가 항상 옳다고 보증할 수 없다. 기존 +$284.0625 차이의 계산 재현과 경제적 전제의 타당성은 구분해야 한다.

**경기침체의 판정 조건.** `RECSSNBER`라는 ticker만 보고 NBER 공식 경기침체 선언 계약이라고 해석하면 안 된다. 저장된 6개 계약의 판정문은 BEA 자료의 연속 두 분기 GDP 감소를 기술한다. 2026 계약에는 “2025 또는 2026”, 2027 계약에는 “Q4 2026~Q4 2027”이 적혀 있어 제목의 연도만으로 판정 기간을 읽기도 어렵다. 이 역시 저장된 문구의 내용이며 실제 당시 원문과 일치하는지 미검증이다.

**먼 미래 정책금리도 Tier A다.** Tier A에는 제목상 2030년 이후 금리 수준 계약도 147개 있다. 구체적인 경제 연결 가설이 있다는 등급이 그날 ZT의 짧은 보유 수익률을 잘 예측한다는 뜻은 아니다. 만기·예측 지평의 불일치는 별도 연구 문제다.

**설명·판정문 누락.** description은 770행, rules_primary는 2행, rules_secondary는 224행이 비어 있다. 주요 판정문이 없는 2행은 `OIL-22APR04-P120`, `OIL-22APR04-T100`의 MCL 연결이며 현재 Tier A ZT/MES 분석에는 들어가지 않는다.

## 5. 검증 플래그를 읽는 한계

- `historical_text_verified=False`: 8,965행 전부. 당시 문구 동일성은 보장되지 않는다.
- `historical_daily_verified=True`, `session_contract_verified=True`: KTB3 782행뿐이며 기록된 기간은 2020-01-06~2025-06-05다. 나머지 8,183행은 False다.
- `nh_readonly_orderability=True`: 전 행. 상품별 기존 읽기 전용 조회 결과가 매핑마다 반복된 것이며, 8,965개 독립 주문 검증이 아니다.
- `nh_demo_fill_verified=False`: 전 행. 일부 `nh_demo_evidence`의 과거 다른 실험 체결 설명을 이번 Kalshi 관계의 체결 검증으로 읽으면 안 된다.

이 플래그는 **Phase 2.6 당시의 동결 스냅샷**이다. 이후 확보한 ZT·MES 자료로 공통 15일을 평가한 결과와 혼동하지 않는다. 이번 파일 복사는 최신 거래 가능성 인증이나 새로운 데이터 확보 작업이 아니다.

## 6. 이번 변경과 검산

원본 SHA-256: `2ea7ace98428e583443ebfcd1147d23f628c76fc1f50fa7786e027aa80ace69d`.

매핑은 `week07/FOLLOWER_FUTURES_MAPPING.csv`로 복사하고 바이트를 보존했다. 예시 입력·실제 로컬 입력은 `../FOLLOWER_FUTURES_MAPPING.csv`를 가리킨다. private manifest에서 mapping을 생략하면 코드가 포함 파일을 기본으로 사용한다. `--verify`도 이 파일의 해시를 확인한다. 계약 설명·등급·부호·후보·LLM 응답은 바꾸지 않았다.

집계 재현: `python -X utf8 week07/analyze_mapping.py`. 상세 수치는 [MAPPING_ANALYSIS.json](results/MAPPING_ANALYSIS.json), 경로 이전 후 전체 연구 재생과 원본 보존 검산은 [MAPPING_MIGRATION_VERIFICATION.json](results/MAPPING_MIGRATION_VERIFICATION.json)에 기록한다. 원본 판정문과의 차이는 향후 별도 검토 대상으로 남기며, 이번에 기존 결과를 사후 수정하지 않았다.
