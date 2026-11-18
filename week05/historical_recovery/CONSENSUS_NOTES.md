# 과거 Consensus 복원 근거

기존 48개 이벤트마다 검색을 실행하고, 공급원별 값과 실패를 `consensus_pit.csv` 209행에 보존했다. 새로운 이벤트를 추가하지 않았다. 숫자를 하나 이상 찾은 이벤트는 48개이지만 **발표 직전 최종 Consensus의 시점 버전을 검증한 이벤트는 0개**다.

| 확인 범위 | 실제 확보 결과 | 근거 |
|---|---:|---|
| 이벤트별 개별 사전 기사 검색 | 48건, 요청 검색 결과 144개 | `consensus_search_audit.json` |
| CME Econoday 공개 과거 페이지 | 44개 이벤트 | `consensus_cme_sources.json` |
| CME Actual과 날짜별 ONS Actual 대조 | 88개 지표 셀 모두 일치 | `consensus_cme_validation.csv` |
| Kaohoon 공개 API | HTTP 200 2회, 128개 게시물 | `consensus_http_probe.json` |
| Kaohoon 발표 전 주간 예상치 | 39개 이벤트, 숫자 76행 | `consensus_pit.csv` |
| 발표 전 게시된 예상치: 모든 공급원 | 44개 이벤트 | `consensus_event_audit.csv` |
| Consensus 정의와 발표 전 게시 시각 확인 | 15개 이벤트, 21개 지표·공급원 행 | `consensus_article_sources.json` |
| 검증한 최종 발표 직전 snapshot | 0개 | 모든 행의 `final_snapshot_verified=False` |

`pre_release_verified=True`는 현재 내려받은 기사에서 게시 및 수정 시각이 발표보다 이전이고, 본문에 해당 월·지표·예상치가 있다는 의미다. 독립적으로 보존된 과거 웹 snapshot을 확보했다는 뜻이 아니다. `consensus_definition_verified=True`는 본문에서 Bloomberg Consensus, MNI가 수집한 애널리스트 예상, 시장 예상치와 은행 자체 전망을 구분할 수 있을 때만 부여했다. 주간 전망은 발표 수일 전에 공개된 값일 수 있으므로 발표 직전 최종값으로 치환할 수 없다. 실제 정보 수신 지연도 복원하지 못했다.

CME의 `Market Consensus Before Announcement` 표시는 현재 과거 페이지에 남아 있는 설명이다. 시점 버전이나 사전 게시 시각이 없어 모든 CME 행은 `PIT_UNVERIFIED_ARCHIVE` 또는 `ARCHIVE_NO_CONSENSUS`로 남겼다. 2024년 10월·11월 CPI와 소매판매의 CME 페이지 4개는 검색으로 식별하지 못했다. 2025년 11월 소매판매는 연속 ID 추정이 실패하여 실제 검색 결과의 675710 페이지로 교체했다. 월물이나 경제지표 날짜를 ID 산술만으로 확정하지 않았다. CME 본문에 연도가 없는 경우 연도 연결은 인접 ID와 ONS 수치 대조에 의존한다는 한계를 별도 검증 CSV에 남겼다.

Kaohoon의 열 이름은 `Consensus /Forecast`이므로 숫자가 있어도 설문 Consensus로 확정하지 않았다. API의 `date_gmt`와 `modified_gmt`를 UTC로 처리하고, 제목의 정확한 주간 날짜 범위·요일·국가·기준 월을 모두 확인했다. 48개 이벤트를 찾기 위해 사용한 두 API 응답은 원본 해시와 수집 시각을 보존했다.

기사 25개를 직접 조회하여 23개 HTTP 200, 2개 HTTP 403을 확인했다. MNI와 FXStreet의 JSON-LD 게시·수정 시각을 사용했다. .NET의 7자리 소수 초는 6자리 이후가 0인 패딩만 제거한다. 실제 추가 정밀도가 있는 시각은 임의 절삭하지 않는다.

서로 다른 값은 평균을 내지 않았다. 예를 들어 2025년 3월 CPI의 MNI median 2.62와 같은 글에 인용된 Bloomberg Consensus 2.7은 서로 다른 공급원 기준으로 보존했다. 2026년 6월 CPI core 기사에는 2.6과 2.5가 함께 있어 `AMBIGUOUS_WITHIN_SOURCE`로 남겼다. 2025년 11월 CPI의 MNI 기사는 최초 게시 시각이 발표 전이어도 수정 시각이 발표 후여서 사전 검증에서 제외했다. 은행 자체 전망과 괄호 속 `mkt` 수치를 구별했고 TEForecast를 Consensus로 사용하지 않았다.

Trading Economics는 실제로 다음 접근 결과를 받았다. PIT 설명 문서는 HTTP 200, 공개 guest의 영국 과거 Calendar 조회는 **HTTP 410: guest account discontinued**, 가격 페이지는 HTTP 403이었다. TE·Econoday 유료 인증 정보가 없어 정식 인증 PIT 조회는 `BLOCKED_CREDENTIALS`다. CME 직접 HTTP 조회는 8초 제한에서 `ReadTimeout`이었고, 공개 페이지 내용은 연결된 Exa 읽기 도구로 확보했다. 직접 HTTP 실패와 Exa 성공은 별개로 기록했다. 구독·가입·결제·NH API 호출은 수행하지 않았다.

원문 기사·공급원 페이지·검색 응답은 저작권과 재배포 권한을 고려해 `_private/consensus_sources/`에만 보관했다. Git에는 수치, 공개 URL, 게시 시각, 해시, 검증 결과와 코드만 포함한다. 유료 데이터 권한이나 원문 재배포 권한을 확보했다고 주장하지 않는다.

재실행은 worktree 루트에서 다음 명령으로 수행한다. 기본 재생성은 캐시만 읽고 네트워크를 사용하지 않는다. `_private` 원본은 Git에 없으므로 별도 보존한 입력이 필요하다.

```powershell
python -X utf8 -m week05.historical_recovery.extract_consensus_articles
python -X utf8 -m week05.historical_recovery.recover_consensus
python -X utf8 -m unittest week05.historical_recovery.tests.test_consensus_recovery -v
```

공개 API의 제한적 재수집은 `recover_consensus --collect`, 선정 기사 재수집은 `--collect-articles`, 소규모 공급원 접근 검사는 `probe_consensus_providers`로 명시적으로 실행한다. 기사 원본이 캐시에 있으면 다시 요청하지 않는다. 자동 무한 재시도는 없다.
