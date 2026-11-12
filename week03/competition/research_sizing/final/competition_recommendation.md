# 11/13 15:00~18:00 KST 대회 운용 권고

## 결정: MGC 1계약, MCL 1계약 (현재 설정 그대로)

| 항목 | 값 |
|---|---|
| 설정 | `week03/competition/config/default.json` (변경 없음) |
| 실행 | 기존대로 `week03/competition/scripts/competition_day.ps1 -Orders` (14:20 KST까지) |
| 최대 명목 / 증거금 | 5,531만 원 (MGC 1계약) / 2,209 USD (자산의 2.2%) |
| 손실 한도 | −150 USD (실현 + 미실현). 1분 급변 시 한도를 넘어 체결될 수 있음 (극단 가정 최대 초과 +41) |
| 손절 1회 예상 | 중앙 38 / 최악 49 / 보수 53 USD |
| OOS 14일 | 53거래 −267, 하루 평균 −19.1, MDD 312, 최악일 −91.5, 최고일 +35, 수익일 6/14 |
| 11/12 재생 | +183 (실제 +197) |
| 실행 검증 | 11/12 DEMO 실주문 10건 / 체결 10건, 18:00 계좌 평탄, 예탁금 대사 일치 |

### 이유 (숫자)

1. **H1 엣지는 검증되지 않았습니다.** OOS 평균이 모든 수량·한도·체결 가정에서 음수입니다. 따라서 수량을 늘리면 기대손실도 같은 배수로 커집니다.
   - 2계약 (MGC만): −28.6 USD/일
   - 3계약 (MGC만): −42.9 USD/일
2. **수량을 늘려야 할 근거는 11/12 하루뿐입니다.** 11/12의 1계약 +183은 OOS 최고일 +35의 5배를 넘는 이례적인 금 일방향 하락일이었습니다.
3. **현재 한도로는 2계약 이상이 불가능합니다.** `max_contracts` 1이고, MGC 2계약 명목 1억 450만 원이 1억 원 한도를 넘습니다. 2·3계약은 설정을 바꾸고 다시 preflight를 해야 합니다. 5계약 이상은 코드를 바꿔야 합니다(코드 상한 3계약, 손실 한도 500).
4. **2계약 이상 주문은 NH DEMO에서 보낸 적이 없습니다.** 대회 당일 첫 실행이 되는 셈입니다.

## 사용자가 수익률 변동성을 원할 때의 선택지 (권고 아님)

| | 중립: MGC 2 / MCL 0 | 공격: MGC 3 / MCL 0 |
|---|---|---|
| 설정 | `research_sizing/final/candidates/neutral_mgc2.json` | `research_sizing/final/candidates/aggressive_mgc3.json` |
| 바뀌는 값 | `max_contracts` 2, `max_gross_krw` 2억, 손실 한도 300 | 3, 2억, 500 |
| 최대 명목 / 증거금 | 1억 1,060만 / 4,418 (4.4%) | 1억 6,590만 / 6,627 (6.6%) |
| 손절 1회 (중앙 / 최악 / 보수) | 76 / 98 / 108 | 114 / 147 / 163 |
| 1분 급변 1봉 추가 손실 | 최대 274 | 최대 411 |
| OOS (B / 보수 몬테카를로 평균 [5%~95%]) | −400 / −662 [−914 ~ −362] | −600 / −879 [−1,483 ~ −346] |
| OOS MDD / 최악일 / 최고일 | 573 / −209 / +233 | 860 / −313.5 / +349.5 |
| 11/12 재생 (결정적 / 보수 평균 [5%~95%]) | +404 / +277 [+95 ~ +392] | +606 / +270 [−332 ~ +566] |
| 진입 통과율 (최우선 잔량 ≥ 수량, 추정) | 82% | 67% |
| 판단 | 유일하게 방어 가능한 확대안 | 권하지 않음: 3계약은 잔량 부족으로 진입 1/3이 막혀 11/12 기대수익이 2계약보다 낫지 않고, 손실 노출만 커짐 |

MCL은 확대하지 않고 빼는 편이 낫습니다. MCL H1은 OOS(30거래 −209), 11/12(−18), research_v2 비교("거래 안 함"이 유의하게 우세) 모두에서 손실이었고, MCL을 늘린 모든 조합이 OOS와 11/12를 함께 나쁘게 만들었습니다.

### 중립안을 쓰기로 한다면 (사용자 승인 후에만)

```bash
python -m week03.competition.research_sizing.final.candidates check
```

```bash
python -X utf8 -m week03.competition preflight --config week03/competition/research_sizing/final/candidates/neutral_mgc2.json --clock <오늘 clock.json>
```

```bash
python -X utf8 -u -m week03.competition demo --config week03/competition/research_sizing/final/candidates/neutral_mgc2.json --roots MGC --edge-mode EXPERIMENTAL_DEMO --history <오늘 history> --llm-env week04/.env --demo-orders
```

- `competition_day.ps1`에는 `--config` 옵션이 없습니다. 이 스크립트를 그대로 돌리면 기본 설정으로 실시간 루프까지 들어갑니다. 그래서 준비 단계(스크립트 32~37행: discovery, bar clock 캡처·보정, history, research)를 같은 인자로 직접 실행한 뒤 위 두 명령을 실행해야 합니다. 기본 설정으로 서명된 readiness는 후보 설정에서 `READINESS_NOT_PASS_OR_CONFIG_CHANGED`로 거부됩니다.
- 15:00 이전에 2계약 DEMO 왕복 시험을 먼저 하기를 권합니다(별도 승인 필요). 현재 `--roundtrip` 명령은 1계약 시험만 지원합니다.
- 대회 규정에 계약 수·명목 제한이 있는지 공지에서 직접 확인하세요. 저장소에는 규정 문서가 없습니다.

## 하지 않은 것

- 실행 설정·실행 코드 변경, `competition_day.ps1` 변경, 대회 브랜치 반영: 없음
- 실주문: 없음 (NH 조회는 23:25 KST 읽기 전용 1회, REST 27건)
