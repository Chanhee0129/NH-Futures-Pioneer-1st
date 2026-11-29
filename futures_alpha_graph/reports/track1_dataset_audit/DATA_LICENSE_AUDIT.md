# DATA_LICENSE_AUDIT — 데이터 이용·재배포 조건

| 데이터 | 연구 사용 | 재배포 (GitHub) | 이번 처리 |
|---|---|---|---|
| NH REST 시세 (연결 일봉, 분봉) | 계좌 보유자 연구 사용 | **불가로 취급** (재배포 허용 근거 없음) | `artifacts/track1_dataset/raw`, `panel`, `continuous`, `spot` 모두 git 제외. 해시·행 수·재수집 명령만 공개 |
| NH 공개 master 파일 (상품 명세) | 가능 | 파생 목록(상품 코드·명세)만 공개 | `NH_UNIVERSE_CATALOG.parquet` (가격 없음) |
| FRED — Fed H.10, EIA, Treasury 계열 | 가능 | 원 계열은 미국 정부 공공 저작물 | 원본 CSV는 git 제외(일관성), 매핑·통계만 공개 |
| FRED — S&P 500, NASDAQ-100 | 가능(개인 연구) | **불가** (지수 사업자 저작권) | git 제외 |
| LBMA 금·은 | — | — | FRED에서 삭제(404); 유료 라이선스 필요 |
| EIA XLS | 가능 | 공공 저작물 | git 제외 |
| Massive Futures Basic | **개인용**만 | **불가** | 원본 응답 git 제외. 교차검증 통계(일치일 수 등)만 공개 |
| Databento / 거래소 공식 / Bloomberg·LSEG·Wind | 계약 조건별 | 일반적으로 불가 | 구매·다운로드하지 않음 |
| KRX Data | 비상업 연구 | 제한 | 접근하지 않음 |
| arXiv 논문 HTML | 열람 | 원문 재배포 안 함 | 캐시 git 제외. Table A1 품목 목록(사실 정보)과 우리 분류만 CSV로 공개 |

원칙: 원시 가격 데이터는 공급원이 무료라도 저장소에 올리지 않고, [DATASET_MANIFEST.json](DATASET_MANIFEST.json)에 경로·크기·SHA-256과 재수집 명령을 남긴다.
