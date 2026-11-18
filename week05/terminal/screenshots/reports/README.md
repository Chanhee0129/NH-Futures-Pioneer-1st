# 결정 보고 캡처 (5주차 보고서용)

THESIS TERMINAL의 결정 보고 화면(`/report?decision=<ID>`)을 결정마다 1920×1080 PNG로 저장했다.

- **실제 데이터:** CPI 수집기 운영 세션이 만든 읽기 전용 Export `export_20261118T080305Z`(17:03 KST, 175개 파일 sha256 검증, manifest `248580662f63…c831`)에서 만들었다. 실시간 수집기 폴더는 읽지 않았다.
- **SAMPLE:** 테스트용 가상 데이터로 만들었고, 상단에 `SAMPLE DATA` 표시가 붙는다.

| 구분 | 폴더 | 이미지 | 내용 |
|---|---|---:|---|
| 실제 | [`real/`](real/) | 14 | 16:00~16:30 KST 실제 LLM 결정 7건 × (`_at_t` 판단 시점, `_post` 30분 사후 포함) |
| SAMPLE | [`sample/`](sample/) | 12 (+대표 사본 2) | 가상 결정 6건 × 2. `sample_trade_*`는 매수 → 체결 예시 |

결정마다 `<decision_id>.json`(결정 기록 원본)이 같은 폴더에 있다. 이미지별 메타데이터는 [`report_index.json`](report_index.json)에 있다(결정 ID, 이벤트 ID, 판단 시각, 데이터 출처, 실제/SAMPLE, sha256, 크기, 캡처 시각). 검증 결과는 [`capture_validation.json`](capture_validation.json)에 있다(1920×1080, 페이지 넘침 없음, 결정 ID 표시, 실제/SAMPLE 배지, 미래 데이터 없음, 사후 구간 표시 여부, 글자 잘림, 스크립트 오류). Export 검증 기록은 [`real/stage_manifest.json`](real/stage_manifest.json)이다.

## 실제 결정 7건 (2026-11-18 영국 10월 CPI)

발표 결과는 CPI 3.6%(예상 3.7%, −0.1%p), 근원 2.8%(예상 2.8%)다. 실제치는 16:00:30.7 KST에 수신됐다.

| 판단 시각 KST | 결정 ID | LLM | 위험 판정 | 주문 | 판단 시점 | 사후 30분 |
|---|---|---|---|---|---|---|
| 16:00:18 | `96778993…` | 관망 (WAIT) | 평가 불필요 | 미제출 | [at_t](real/96778993029c4db198e7f4f97daae61d_at_t.png) | [post](real/96778993029c4db198e7f4f97daae61d_post.png) |
| 16:00:48 | `331adde0…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/331adde0e7c24182b711c443c34fca2d_at_t.png) | [post](real/331adde0e7c24182b711c443c34fca2d_post.png) |
| 16:03:16 | `90bbca35…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/90bbca352a724702b8fac153fd3552f0_at_t.png) | [post](real/90bbca352a724702b8fac153fd3552f0_post.png) |
| 16:05:16 | `a405fbce…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/a405fbce47ef44d789eb55da3ee9197f_at_t.png) | [post](real/a405fbce47ef44d789eb55da3ee9197f_post.png) |
| 16:10:18 | `9cef5e63…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/9cef5e6352404d278aaa3f2f64495a80_at_t.png) | [post](real/9cef5e6352404d278aaa3f2f64495a80_post.png) |
| 16:15:21 | `24e49273…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/24e492735b7c40169e1a4ca7c034c7b8_at_t.png) | [post](real/24e492735b7c40169e1a4ca7c034c7b8_post.png) |
| 16:30:18 | `251f2876…` | 관망 | 평가 불필요 | 미제출 | [at_t](real/251f28765ee6423ba56368caf44b7bf1_at_t.png) | [post](real/251f28765ee6423ba56368caf44b7bf1_post.png) |

모든 결정이 `WAIT → NO_TRADE → ORDER_NOT_SUBMITTED`로 끝났다. NH 모의투자 주문은 0건이고 FakeBroker 주문도 0건이다. 따라서 NH 주문번호·체결·청산·실현손익을 대조할 거래가 없다(요청 B는 해당 없음).

## 보고서 대표 이미지

1. **발표 직후, 실제치 수신 전의 판단** — [`real/96778993029c4db198e7f4f97daae61d_at_t.png`](real/96778993029c4db198e7f4f97daae61d_at_t.png)
   16:00:18 판단이다. 실제치는 12초 뒤(16:00:30)에 수신됐으므로 화면에 "실제 미발표"로 나오고, 모델 입력에도 실제치가 없다. 모델은 `ACTUAL_NOT_AVAILABLE` 등을 반대 근거로 들고 관망했다. 미래 정보가 판단에 쓰이지 않았음을 보여 준다.
2. **실제치 반영 후 첫 판단과 이후 가격 반응** — [`real/331adde0e7c24182b711c443c34fca2d_post.png`](real/331adde0e7c24182b711c443c34fca2d_post.png)
   16:00:48 판단이다. CPI 3.6%(−0.1%p)를 받은 모델은 경제적 경로를 `POLICY_REPRICING`으로 보면서도 근원·헤드라인 괴리, 동시 발표, 가격 반응 미확인, 비용, 검증된 우위 없음을 근거로 관망했다. 사후 구간에서 6B는 5분 뒤 −15틱, 30분 뒤 −14틱 움직였다. 관망으로 하락 구간을 놓친 사례이며, 이 결과는 판단에 쓰이지 않은 사후 정보로 구분해 표시한다.
3. **Quant 지표를 계산할 수 없었던 판단** — [`real/90bbca352a724702b8fac153fd3552f0_at_t.png`](real/90bbca352a724702b8fac153fd3552f0_at_t.png)
   16:03:16 판단이다. 전략 반응 지표가 계산되기 시작하는 시점이지만, 엔진이 M6B의 확정 1분봉 부족(`MISSING_BARS`)으로 Quant 후보를 만들지 못했다. LLM은 후보 없이 관망했다.
4. **마지막 판단(발표 30분 후)과 전체 반응** — [`real/251f28765ee6423ba56368caf44b7bf1_post.png`](real/251f28765ee6423ba56368caf44b7bf1_post.png)
   16:30:18 판단이다. 발표 전후 가격 흐름, 일곱 번의 관망 판단 마커, 판단 이후 30분 사후 구간이 한 화면에 들어 있다.
5. **매매 체인 예시 (SAMPLE DATA)** — [`sample/sample_trade_post.png`](sample/sample_trade_post.png)
   가상 데이터로 Quant 지속형 매수 신호 → LLM 매수 진입 → 위험 판정 통과 → 주문 → 체결까지 보여 준다. 실제 엔진은 거래하지 않았으므로 화면 구성 설명용이며, 상단에 `SAMPLE DATA` 표시가 있다.

## 데이터 주의사항

- **시세 시작 시각:** Export의 시세는 15:00 KST부터라 16:00 판단의 차트는 판단 전 약 60분만 보인다.
- **수집기가 거부한 틱:** 로컬 시계가 NH보다 0~0.16초 늦어, 수집기가 음수 지연 틱을 거부(`accepted=false`)했다. 그래서 6B 16:00~16:04 1분봉 일부가 엔진 기준 미완성이다. 차트 봉은 수집기가 받아들인 체결만으로 만들었다(보간 없음).
- **사후 가격 변화 기준:** 사후 5·15·30분 가격 변화는 호가(FB) 중간값 기준이다.
- **모델 식별:** 모델명은 요청값(`gpt-6-astra`, codex_cli)이다. 서버가 확인한 모델 버전은 아니다.
- **수집 조기 종료:** 수집기는 17:36:15 KST에 status.json 교체 경합으로 종료됐고 재시작되지 않았다. 17:36~18:00 수집분은 없다. 최종 Export `export_20261118T083647Z`(241개 파일, manifest `0e1a8ec1…3212`)를 확인한 결과, 16:00 이후 결정은 위 7건뿐이며 새 결정은 없다. 그래서 위 이미지(17:03 Export 기준)를 그대로 쓴다.

## 다시 만들기

수집기 폴더를 읽지 않는 일괄 캡처다. 시작한 두 프로세스(8720/3020)만 종료한다.

```powershell
powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\report_from_export.ps1 -Kind real `
  -Export D:\PycharmProjects\nhrestapipionner\.claude\worktrees\cpi-live-system-ops-2891b0\cpi_ops_A\exports\latest_export.json `
  -Since 2026-11-18T06:59:00Z
powershell -ExecutionPolicy Bypass -File week05\terminal\scripts\report_from_export.ps1 -Kind sample
```
