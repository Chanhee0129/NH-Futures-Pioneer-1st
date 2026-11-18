# Massive 과거 파운드 선물 분봉 수집

`week05/.env`에 `MASSIVE_API_KEY=발급받은_키`를 저장합니다. 기존 Week05 의존성을 사용합니다.

저장소 최상위 폴더에서 실행합니다.

```powershell
python week05/data_massive/collect.py
```

기본 대상은 `results/economic_events.csv`의 과거 영국 CPI 발표 24회와 마이크로 파운드 선물 `M6B`입니다.
각 발표의 직전 30분부터 직후 65분까지 1분봉을 받습니다. 최근 8시간 이내의 데이터는 무료 계정의 지연 범위에 따라 제외합니다.
월물은 발표일 당시 거래 가능했던 3·6·9·12월 단일 계약 중 최종거래일이 가장 가까운 계약으로 선택합니다.
표준 `6B`도 같은 분기월을 선택해 `M6B`와 비교합니다.

| 목적 | 실행 명령 |
|---|---|
| 대상 발표 목록 확인 | `python week05/data_massive/collect.py --dry-run` |
| 첫 발표 한 건 확인 | `python week05/data_massive/collect.py --max-events 1 --out week05/data_massive/output/sample` |
| 표준 파운드 선물 수집 | `python week05/data_massive/collect.py --product 6B` |
| 날짜 범위 지정 | `python week05/data_massive/collect.py --start-date 2026-01-01 --end-date 2026-10-31` |
| 소매판매 발표 수집 | `python week05/data_massive/collect.py --event-type RETAIL_SALES` |

실제 HTTP 요청 시작 간격은 최소 13초입니다. 다음 페이지와 실패 재시도에도 같은 제한을 적용합니다.
429 응답에서는 최소 65초와 서버가 지정한 대기 시간 중 더 긴 시간을 기다립니다.
동시에 수집기를 실행하면 두 번째 실행은 중단됩니다. 이 제한은 이 수집기로 보내는 요청에 적용됩니다.
성공한 응답은 `.cache`에 저장하므로 같은 명령으로 재시작하면 내려받은 응답을 재사용합니다.
`--refresh`를 붙이면 캐시도 다시 요청합니다. 호출 대기 상태는 재시작 후에도 유지합니다.

결과는 `output/M6B/CPI`에 생성됩니다. 상품과 이벤트 종류를 바꾸면 각각 다른 폴더에 저장합니다.

| 파일 | 내용 |
|---|---|
| `bars_1min.csv` | 발표별 월물, UTC·한국시간, OHLCV, 실제 다운로드 시각 |
| `coverage.csv` | 발표별 95분 확보 상태와 초기 신호에 필요한 33분 확보 여부 |
| `missing_minutes.csv` | 반환되지 않은 분봉의 시각 |
| `events.csv` | 이번 수집의 대상 발표 목록과 ONS 출처 |
| `summary.json` | 수집 상태, 봉 수, 요청 수, 누락 집계 |

체결이 없는 분에는 원천 분봉이 없을 수 있습니다. 원천 분봉의 시각을 유지하며 누락 시각을 목록으로 남깁니다.
`FINISHED`는 선택한 발표의 수집 요청을 마쳤다는 뜻입니다. 분봉 완전성은 `coverage.csv`로 확인합니다.
후속 검증에서는 `run_backtest.py`에 CSV 입력을 연결하고 과거 재생 처리를 적용해야 합니다.
출력과 원본 캐시는 `.gitignore`에 등록돼 있습니다.

공식 문서

- [무료 선물 요금제](https://massive.com/futures)
- [당시 거래 가능했던 월물 조회](https://massive.com/docs/rest/futures/contracts)
- [선물 분봉 조회](https://massive.com/docs/rest/futures/aggregates)

## 두 상품의 오프라인 검증

수집을 마친 뒤 같은 폴더의 검증 코드를 실행합니다.

```powershell
python week05/data_massive/validate.py
```

기본 설정은 시간순 앞 16회로 후보를 비교하고, 뒤 8회로 평가합니다.
초기 3분 방향의 추종·반전과 5·15·30분 보유를 비교하며, 후보 선택에는 학습 구간의 공통 사건을 사용합니다.
초기 신호는 T+3분에 완성되고 진입은 T+4분봉 시가, 청산은 T+9·19·34분봉 시가로 가정합니다.
필요한 시각의 가격이 누락된 사건은 사유를 기록합니다. 기존 신호·체결 함수의 재생 결과도 함께 계산합니다.

두 상품의 편도 수수료 기본값은 각각 1달러라는 연구 가정입니다.
기본 비용은 여기에 왕복 스프레드 2틱과 편도 슬리피지 1틱을 더합니다.
수수료 가정은 옵션으로 지정할 수 있습니다.

```powershell
python week05/data_massive/validate.py --commission-6b 1 --commission-m6b 1
```

결과는 `output/validation/report.md`와 같은 폴더의 JSON·CSV·PNG로 저장합니다.
`protocol.json`에는 검증 조건과 입력 파일·검증 코드의 해시가 저장됩니다.

## 기존 규칙의 Z 임계값 탐색

```powershell
python week05/data_massive/validate_z.py --fetch-seeds
```

앞선 기준 가격이 필요한 발표만 추가 조회합니다. 이후에는 같은 명령의 성공 캐시를 재사용하며,
이미 확보한 기준 가격으로 계산할 때는 `--fetch-seeds`를 생략합니다.
Z 임계값 0.5·1·1.5·2·2.5·3을 비교하고 손절 배수·되돌림 비율·돌파 틱 수를 개별 변경한 결과도 저장합니다.
발표 전 결측 분은 과거 관찰 종가로 전진 채운다는 연구 가정이며, 발표 후·진입·청산은 실제 관찰 분봉을 사용합니다.
결과는 `output/z_validation/report.md`와 같은 폴더의 CSV·JSON에 저장됩니다.
이미 후속 평가 결과를 본 뒤 수행하는 추가 탐색입니다.

실행 코드에는 `--z-threshold`, `--holding-minutes`, `--reversal-fraction`,
`--stop-vol-multiplier`, `--carry-pre-close` 옵션을 연결했습니다.
`--carry-pre-close`를 켜면 발표 전 기준 가격을 얻기 위해 조회 시작을 발표 60분 전으로 설정합니다.

`run.py --demo-orders`는 NH 해외 모의계좌의 연구용 1계약 주문 경로입니다.
연구용 수수료와 분봉 시각 해석 가정을 시작 로그에 표시하며, 실제 활성 매개변수도 기록합니다.
오늘 모의실험의 기준값을 명시해 실행하는 예시는 다음과 같습니다.

```powershell
python week05/run.py --demo-orders --z-threshold 1.5 --holding-minutes 15 --reversal-fraction 0.5 --stop-vol-multiplier 1.5 --carry-pre-close
```

현재 기본 이벤트는 2026년 11월 18일 16시 CPI 발표입니다. 시작 대기는 발표 5분 전까지이며,
초기 반응을 확인한 뒤 진입 조건과 계좌·주문·호가 조건이 충족되면 주문합니다.
이 기준값은 수익 우위를 입증한 최적값이라는 근거가 부족한 모의실험 기준입니다.
