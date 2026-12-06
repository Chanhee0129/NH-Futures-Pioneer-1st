# 7주차 연구 코드 재현

신호 평가 범위는 **2026-09-01~2026-11-29 KST**다. 기존 60달력일 학습·30달력일 후보 고정 창을 그대로 사용한다. 8월부터 시작하는 첫 창, 12월 3일에 끝나는 마지막 창은 후보 유효기간이며, 그 기간 전체의 성과를 제출하는 것은 아니다. 신호 생성은 90일에서 잘린다.

## 공개본만으로 확인

저장소 루트에서 다음을 실행한다. Python 3.10 이상, 외부 패키지·네트워크·키가 필요 없다.

```powershell
python -X utf8 week07/run.py --verify
```

검증 대상은 `results/signal_ledger.csv`의 900행과 성과표다. 90일·개장 64일·공통 15일, 방향과 틱 수, 비용, 공통일별 합계 및 9월 16일 차이를 재계산한다. 포함된 `week07/FOLLOWER_FUTURES_MAPPING.csv`의 SHA-256도 검사한다. 이 검산만으로 NH 원시 봉의 진위를 확인하는 것은 아니다.

## 로컬 연구 입력이 있을 때

검증 환경은 Windows / Python 3.10.11이며 의존성 버전은 `requirements.txt`에 고정했다. 기존 프로젝트 환경에 영향을 주지 않도록 별도 가상환경을 권장한다.

```powershell
python -m venv week07/.venv
week07/.venv/Scripts/python -m pip install -r week07/backtest/requirements.txt
week07/.venv/Scripts/python -X utf8 week07/run.py --research --inputs week07/.local/inputs.json --output week07/.local/research_output
week07/.venv/Scripts/python -X utf8 -m unittest discover -s week07/tests -v
```

`INPUTS.example.json`을 `week07/.local/inputs.json` 등 비공개 위치에 복사하고 파일 경로를 입력한다. 명시한 상대경로는 입력 JSON이 있는 디렉터리를 기준으로 해석한다. 매핑은 저장소의 `week07/FOLLOWER_FUTURES_MAPPING.csv`를 사용하며, 예시와 `.local/inputs.json`에서는 `../FOLLOWER_FUTURES_MAPPING.csv`로 찾는다. `mapping` 항목을 생략하면 입력 JSON 위치와 무관하게 이 포함 파일을 기본으로 읽는다. 명시적인 다른 매핑 경로도 기존처럼 해시를 검증한다. 명세의 SHA-256은 실제 검증에 사용한 체크포인트 해시다. 파일이 없거나 해시가 다르면 중단하며 새 데이터를 다운로드하지 않는다. 출력은 새로운 빈 디렉터리여야 한다. `week07/.local/`은 Git에서 제외한다. 출력 원장에는 입력 봉의 가격이 들어가므로 공개 저장소에 추가하지 않는다.

| 입력 키 | 기존 연구 파일 | 필수 내용 |
| --- | --- | --- |
| `base_daily` | Phase 2.6 `inputs/daily_prices.parquet` | 계약별 date, ticker, cutoff_utc, P1, last_timestamp, life_valid, last_repeated, ambiguous_last, daily_trades 등. 이전 창의 학습용 정제 가격 |
| `evaluation_daily` | 3개월 연구 `private/kalshi_daily.parquet` | 기존 보충 체결을 반영한 같은 형식의 정제 가격. 마지막 창 학습과 매일 신호 계산용 |
| `metadata` | Phase 2.6 `inputs/metadata.json` | ticker, title, event_ticker, open_time, close_time, _family, _series_requested를 포함한 계약 배열 |
| `quality` | Phase 2.6 `MARKET_QUALITY_V26.csv` | window, ticker, L0 등 기존 시장 필터 결과. 이전 창의 원래 적격 집합 재사용 |
| `liquidity` | Phase 2.6 `inputs/prior_liquidity.csv` | ticker, history_complete로 수집 완전성 확인 |
| `mapping` (생략 가능) | 포함된 `week07/FOLLOWER_FUTURES_MAPPING.csv` | ticker, tier, futures_asset, expected_direction. 원본 바이트 보존, Tier A의 ZT/MES만 사용 |
| `bars` | 3개월 연구 `private/bars.parquet` | symbol, asset, start_utc, business_date, open/high/low/close, volume. 정확한 개별 월물의 5분봉, 시각은 봉 시작 |
| `supplement_manifest` | 3개월 연구 `outputs/KALSHI_DOWNLOAD.json` | ticker와 complete. 기존 보충 수집의 완전성 기록 |

위 입력 중 **매핑 CSV는 공개본에 포함**하며 나머지 7개 파일은 재배포하지 않는다. 매핑 원본 SHA-256은 `2ea7ace98428e583443ebfcd1147d23f628c76fc1f50fa7786e027aa80ace69d`다. 계약 판정 문구의 한계와 집계는 [매핑 분석](../MAPPING_ANALYSIS.md)에 기록했다. 공개 예시 manifest에는 상대경로와 SHA-256만 있으며 개인 경로는 없다. 수집기, 인증정보, 계좌 식별자, NH 주문 경로도 포함하지 않는다. `supplement_prices()`의 체결→P1 구성 함수는 보존했지만 기본 연구 재생은 기존 정제 체크포인트를 읽는다. 원체결부터 수집·정제를 모두 다시 수행하는 기능은 이 제출본의 범위 밖이다.

## 코드와 동결 기준

| 모듈 | 역할 / 이관 범위 |
| --- | --- |
| `statistics.py`, `discover.py` | 기존 logit/ADF 및 동일 표본 OLS Granger F 검정, p-value 순위, Top-K. 입출력 경로만 매개변수화 |
| `ranking.py` | 방향이 같은 계약쌍·제목·프롬프트·모델을 확인한 실제 응답 캐시, 점수와 기존 통계 순위 동점 처리 |
| `backtest.py`, `research.py` | 원래 관계별 부호 곱·상품별 투표, K≥10, M=min(20,floor(K/5)), 결측과 휴장 상태 보존 |
| `session_calendar.py`, `common.py` | 2026년 해당 기간 CME/DST·휴장, 월물 규칙, 첫 적격 봉과 다음 실제 세션의 동일 진입 시각 |
| `price_baseline.py` | Kalshi와 무관한 동일 월물 완료 봉 종가 추세 |
| `accounting.py` | 원본 Decimal 손익 함수, 편도 수수료와 진입·청산 각 1틱. 1계약, 별도 일일 왕복 |
| `capital.py` | 기존 $100,000 계좌의 사후 동시 보유·증거금 검산. 주문 거절 전략을 새로 도입하지 않음 |
| `mapping_input.py` | 포함 매핑의 위치·해시 검증. 기본 경로는 실행 위치나 외부 worktree에 의존하지 않음 |

캘린더는 이 3개월 연구에 필요한 휴장 정의이며 범용 미래 거래 캘린더가 아니다. ZT는 계약월 첫날 14일 전, MES는 세 번째 금요일 8일 전 교체하는 기존 규칙을 유지한다. 진입 후 청산까지 월물을 바꾸지 않는다. 08:35 봉이 없으면 실제 발견된 봉 시각을 기록하고 다음 세션도 그 진입 시각을 기준으로 찾는다.

LLM 캐시는 GPT-5-nano-2025-08-07, title-only Figure 3, reasoning minimal, 최대 출력 2048토큰이다. 실제 요청과 JSON 응답을 `frozen/LLM_RESPONSES.jsonl`에 보존했다. 응답 생성은 재생 시점 이후이며 계약 제목의 역사적 동일성도 미검증이다. 새 LLM 호출은 0회다. 부호나 설명의 오류를 수정하지 않았다. 점수는 메커니즘 없음 0, 있음일 때 none/low/medium/high를 0/1/2/3으로 둔다. 동점은 기존 통계 순위, ticker, lag 순이다.

## 실행 검증 결과

- 4개 창에서 후보 수 **0 / 15 / 3 / 4**, 선정 수 **0 / 3 / 0 / 0**. 기존 후보·p-value·선정·부호 일치.
- 제출 원장의 **900행 모두** 행동, 엄격 판단 상태, 월물, 진입·청산 KST, 틱 변화, 3단계 손익 일치.
- 다섯 전략의 공통 **15일** 비용 후 손익: 가격 추세 −724.3750, 통계 965.9375, 관계 재정렬 1250.0000, LLM 방향 −268.4375, 재정렬·방향 674.0625 USD.
- 공통 표본의 기존 $100,000 계좌 검산과 최대 동시 계약·기말 잔액·$25,000 증거금 여유·누락 가격 구간 수가 일치. 당시 NH 증거금은 미확인이다. 최대 동시 보유는 2계약 이하다.
- 연구 이관 과정에서 공개 CSV의 시간 표현을 맞췄다: 원본 내부 UTC offset 시각을 공개 CSV의 `YYYY-MM-DD HH:MM` KST로 변환하고, 관망·미평가 행의 체결 시각·틱 변화는 원래처럼 공란으로 내보낸다. 이는 표시/직렬화 수정이며 판단·손익 변경이 아니다.
- `--verify`와 연구 재생을 네트워크 연결을 차단한 상태에서 실행했다. 단위 검증은 신호 cutoff, 동일 월물, 지연 시각, 부호, 중복 비용 방지, 결측, 캐시 일치와 회귀 계산을 검사한다.

NH 원시 분봉·호가 및 과거 증거금의 새로운 외부 검증, 실제 체결, 새로운 성과 실험은 실행하지 않았다. 운영 웹의 전체 아카이브 대신 3개월 캡처 4장과 제출 파생 원장을 유지했다.
