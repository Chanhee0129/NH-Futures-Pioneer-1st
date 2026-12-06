# 전체 상위 2쌍 · NH 해외선물 모의운영

기존 전체 상위 2쌍 전략과 `89570f4`에서 검증한 DEMO 주문 기능을 결합한 공개 실행 패키지다. **현재 상품별 상위 2쌍 운영 worktree·프로세스·예약은 변경하지 않는다.** 이 패키지를 같은 계좌에서 동시에 실행하지 않는다.

- 동결 12쌍에서 LLM 경제적 점수 내림차순, 기존 통계 순위 순으로 **전체 2쌍**을 선택한다. 이번 고정 후보에서 두 쌍 모두 ZT이며 MES는 선정 관계가 없어 관망한다.
- 방향은 Leader 확률 변화 × 통계 부호 × 선물 매핑 부호다. LLM 부호는 거래에 사용하지 않는다. 상품별 2쌍 계산은 참고 원장에만 남는다.
- 신규 진입은 2026-12-07~09 KST 08:35 이상 08:36 미만, 상품당 정수 1계약이다. 12-10은 보유 계약 청산만 허용한다. 지연 시작은 소급 진입하지 않는다.
- `paper.overseas` 설정, DEMO 호스트·scope, 정확한 계좌 해시, 공식 계약 조건, 상품별 증거금·주문가능수량·호가 시각·잔량을 검증한다. 통과한 상품만 허용한다.
- 주문 의도를 먼저 영속화하며 응답 불명은 재전송하지 않는다. 기존 보유·미확정 주문은 신규 진입을 차단한다. 본 서비스 소유 주문·포지션만 취소·청산한다.
- 판단·관망·거절·체결·청산 시 독립 프로세스로 PNG를 저장한다. 웹은 읽기 전용이며 주문 API를 제공하지 않는다.

## 설치와 오프라인 검증

저장소 루트에서 Python 3.10 이상, Windows를 사용한다.

```powershell
python -m pip install -r week07/nh_3day/requirements.txt
python -X utf8 week07/run.py --verify
cd week07
python -X utf8 -B -m unittest discover -s nh_3day/tests -v 2>&1 | Tee-Object nh_3day/artifacts/ACTIVATION_TESTS.txt
python -X utf8 -B -m nh_3day.web
```

화면은 `http://127.0.0.1:8808/`이며 기존 운영 8807과 분리된다. PNG는 설치된 Edge의 headless 모드를 사용한다. `private/`, `runtime/`는 Git 제외이며 토큰·계좌·원시 시세를 커밋하지 않는다. 공개 고정 캐시는 실제 기존 LLM 응답이며 새 유료 호출은 기본 비활성이다.

## 지정 DEMO 계좌 활성화와 예약

로컬 `~/NHFutures/config/config.yaml`의 `paper.overseas` 키만 읽는다. 인증정보는 포함하지 않는다. 검증된 원래 운영 모듈의 증빙과 과거 DEMO 주문/취소 증빙을 읽기 전용으로 지정한다. 원래 증빙, 현재 계좌 응답 2회, API 공식 필드 및 로컬 테스트를 대조한다. 증빙이 없거나 일치하지 않으면 활성화하지 않는다.

```powershell
# week07에서 실행. 기존 서비스가 같은 계좌를 사용 중이면 차단된다.
python -X utf8 -B -m nh_3day.activation --evidence-root "<검증된 기존 nh_3day 폴더>" --historical-order-log "<기존 DEMO 주문·취소 증빙 JSON>"
python -X utf8 -B -m nh_3day.service preflight
# pythonw.exe가 PATH에 있어야 한다. 이번 main 반영 과정에서는 등록하지 않는다.
powershell -NoProfile -ExecutionPolicy Bypass -File nh_3day/RegisterTasks.ps1 -EnableGlobalDemo
powershell -NoProfile -ExecutionPolicy Bypass -File nh_3day/TaskStatus.ps1
```

예약 접두사는 `E2A-GLOBAL2-20261207-`로 기존 예약과 다르다. 같은 PC의 계좌 잠금은 기존 서비스와 공유하여 중복 실행을 차단한다. 예약은 로그인된 Windows 사용자의 독립 pythonw 프로세스로 실행되며 PC와 로그인 세션이 유지되어야 한다. 브라우저·Codex는 필요 없다. 오늘의 기존 서비스를 종료하거나 예약을 바꾸는 명령은 실행하지 않았다.

운영 기록: `runtime/ledger.sqlite3`, `runtime/signals/`, `runtime/screenshots/YYYY-MM-DD/`, `runtime/logs/`. 신규 진입만 중지하려면 `python -m nh_3day.service stop-new`를 사용한다. 보유 포지션 청산 경로는 유지한다.

## 검증 범위

원본 연구 성과·매핑 CSV·백테스트 코드는 그대로 보존했다. 모의 주문 생명주기·거절·응답 유실·계좌와 상품 격리·날짜 제한·전체 2쌍 전용 주문 경로는 네트워크 없는 테스트로 검증한다. 실제 ZT/MES 체결 성공은 브로커 체결 기록이 확인되어야 하며, 오프라인 테스트 성공을 실제 체결로 표현하지 않는다. 개인 계좌 증빙과 원시 NH 시세는 공개 패키지에 없다. 과거 5일 참고 신호는 사후 재구성 연구이며 실제 주문 기록이 아니다.
