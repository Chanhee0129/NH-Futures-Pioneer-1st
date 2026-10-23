# Week 01 — NH Futures REST API Connection

**NH Futures REST API Pioneer 1기**

**Team:** 주식리딩방03  
**Date:** 2026-10-23  
**Status:** Completed

## 1. Overview

NH선물 REST API Pioneer 1주차 과제로 모의투자 환경의 API 인증 및 국내선물 시세 조회 기능을 테스트했습니다.

NH선물에서 제공하는 REST API를 활용하여 Access Token 인증을 확인하고, KOSPI200 선물의 현재가와 호가 데이터를 정상적으로 수신했습니다.

## 2. Objectives

- [x] NH선물 모의투자 계좌 개설
- [x] APP Key / Secret Key 발급
- [x] 모의투자 환경 API 인증 확인
- [x] 국내선물 현재가 조회
- [x] API 응답 및 시세 수신 확인
- [x] 팀 GitHub 저장소 생성

## 3. Development Environment

| 항목 | 내용 |
|---|---|
| OS | Windows |
| Language | Python |
| API | NH Futures REST API |
| Environment | Paper Trading (모의투자) |
| Reference | [NH Futures Open API](https://github.com/PetterChanHyuk/nh-futures-open-api) |

## 4. API Test Results

### 4.1 Authentication

NH선물에서 발급받은 모의투자용 APP Key와 Secret Key를 이용해 인증을 진행했습니다.

- Environment: Paper Trading
- Market: Domestic Futures
- Authentication Status: Verified

애플리케이션에서 `모의 국내 — 인증 확인됨` 상태를 확인했습니다.
<img width="922" height="332" alt="image" src="https://github.com/user-attachments/assets/0776fc24-8f32-4492-8af5-2a8f8154ebef" />

### 4.2 Domestic Futures Price Inquiry

KOSPI200 선물의 현재가 조회를 테스트했습니다.

| 항목 | 결과 |
|---|---|
| API | 국내선물 현재가 조회 |
| HTTP Method | POST |
| Endpoint | `/trade/v1/domestic/price` |
| Instrument | KOSPI200 Futures |
| Contract | 2026-12 |
| Symbol | `A016C000` |
| Displayed Price | 843.80 |
| Connection | Connected |
| Test Date | 2026-10-23 |
| Result | Success |

프로그램의 일반주문 화면에서 현재가, 호가 및 시세체결 데이터가 정상적으로 표시되는 것을 확인했습니다.

### 4.3 API Connection Screenshot

<img width="1113" height="665" alt="스크린샷 2026-10-23 오후 12 23 30" src="https://github.com/user-attachments/assets/e817c338-691b-47f5-ac57-23a7aa192b72" />

**확인 내용**

- 모의투자 환경 연결
- API 인증 확인
- KOSPI200 선물 현재가 표시
- 매수·매도 호가 및 시세체결 데이터 수신

## 5. Security

- APP Key 및 Secret Key는 로컬 환경에서만 관리합니다.
- 인증정보와 Access Token은 GitHub 저장소에 업로드하지 않습니다.
- 민감정보가 포함된 설정 파일 및 로그는 공유하지 않습니다.

## 6. Conclusion

NH선물 모의투자 환경에서 API 인증과 국내선물 시세 조회 기능을 정상적으로 확인했습니다.

향후 REST API 기반 데이터 수집 및 선물 거래 전략 개발을 진행할 예정입니다.

## References

- [NH Futures REST API Developer Center](https://apidev.futures.co.kr/)
- [NH Futures Open API — Official Pioneer Reference](https://github.com/PetterChanHyuk/nh-futures-open-api)
