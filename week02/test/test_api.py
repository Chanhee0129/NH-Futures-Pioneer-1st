"""국내 모의 API 조회 테스트. 주문 기능은 없으며 --online일 때만 통신합니다."""
from __future__ import annotations

import argparse
import json
import re
import socket
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib import error, parse, request
from uuid import uuid4

TEST_DIR = Path(__file__).resolve().parent
ENV_FILE = TEST_DIR.parent / ".env"
RESULT_DIR = TEST_DIR / "results"
BASE_URL = "https://apidemo.futures.co.kr"
KST = timezone(timedelta(hours=9))
TOKEN_PATH = "/auth-service/v1/token"
READ_PATHS = {
    name: "/trade/v1/domestic/" + name
    for name in (
        "price-all-futures", "product-detail", "open-interest",
        "price", "price-bid", "chart-minute", "chart-daily",
    )
}
SENSITIVE_FIELD = re.compile(
    r"token|secret|app.?key|authorization|password|passwd|"
    r"acnt|acct|account|customer|cust_|계좌|성명",
    re.IGNORECASE,
)


def read_settings(path: Path = ENV_FILE) -> dict[str, str]:
    """단순 KEY=VALUE 형식만 읽습니다. 변수 치환이나 명령 실행은 하지 않습니다."""
    settings: dict[str, str] = {}
    if not path.is_file():
        return settings
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        settings[name.strip()] = value
    return settings


def settings_problem(settings: dict[str, str]) -> str | None:
    if settings.get("NH_ENV", "").upper() != "DEMO":
        return "NH_ENV를 DEMO로 설정해야 합니다. 실전 서버는 지원하지 않습니다."
    missing = [name for name in ("NH_APP_KEY", "NH_APP_SECRET") if not settings.get(name)]
    if missing:
        return "입력 필요: " + ", ".join(missing)
    return None


def redact(value, secrets: tuple[str, ...]):
    """공개 시세 응답에서도 인증정보와 개인 식별 필드는 제거합니다."""
    if isinstance(value, dict):
        return {
            str(key): "[제외]" if SENSITIVE_FIELD.search(str(key)) else redact(item, secrets)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[제외]")
    return value


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 인증정보가 다른 주소로 전달되지 않도록 리다이렉트를 허용하지 않습니다.
        return None


def post(path: str, payload: dict, authorization: str | None = None):
    if path not in {TOKEN_PATH, *READ_PATHS.values()}:
        raise ValueError("허용된 인증·조회 경로가 아닙니다.")
    headers = {"Accept": "application/json"}
    if path == TOKEN_PATH:
        encoded = parse.urlencode(payload).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        if not authorization:
            raise ValueError("조회용 인증정보가 없습니다.")
        encoded = json.dumps(payload).encode("utf-8")
        headers.update({"Content-Type": "application/json", "Authorization": authorization})
    req = request.Request(BASE_URL + path, data=encoded, headers=headers, method="POST")
    opener = request.build_opener(NoRedirect())
    try:
        response = opener.open(req, timeout=10)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(2_000_001)
        status = response.code
    if len(raw) > 2_000_000:
        raise ValueError("응답 크기 제한 초과")
    return status, json.loads(raw)


def response_state(http_status: int, body, *, token: bool = False) -> str:
    if not 200 <= http_status < 300 or not isinstance(body, dict) or not body:
        return "실패"
    success_codes = {"", "0"}
    if token:
        success_codes.add("EGW002")
    for field in ("errorCode", "msg_cd"):
        value = body.get(field)
        if value is not None and str(value).strip() not in success_codes:
            return "응답 코드 확인 필요"
    return "응답 수신"


def public_codes(body: dict) -> dict[str, str]:
    codes = {}
    for field in ("errorCode", "msg_cd"):
        if field in body:
            code = str(body[field])
            codes[field] = code if re.fullmatch(r"[A-Za-z0-9_-]{0,32}", code) else "[제외]"
    return codes


def query_check(name: str, payload: dict, authorization: str, secrets: tuple[str, ...]):
    started = time.perf_counter()
    status, body = post(READ_PATHS[name], payload, authorization)
    check = {"name": name, "http_status": status, "status": response_state(status, body),
             "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
             "request_parameters": payload}
    if not isinstance(body, dict):
        check["response_type"] = type(body).__name__
        return check
    check["response_fields"] = sorted(body.keys())
    check["codes"] = public_codes(body)
    if name == "open-interest":
        # 잔고 원문은 저장하지 않고, 첫 페이지의 구조와 건수만 확인합니다.
        rows = body.get("Occurs1")
        count_text = str(body.get("nrec", "")).strip()
        count = int(count_text) if re.fullmatch(r"[0-9]{1,9}", count_text) else None
        empty_omitted = count == 0 and "Occurs1" not in body
        valid_rows = isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
        check["scope"] = "첫 페이지 응답 구조만 확인; 전체 잔고 확인 아님"
        check["has_next_page"] = bool(str(body.get("nxt_key") or "").strip())
        check["reported_records"] = count
        check["records_on_page"] = 0 if empty_omitted else len(rows) if isinstance(rows, list) else None
        check["row_fields"] = sorted(rows[0]) if valid_rows and rows else []
        check["expected_fields_present"] = all(key in body for key in ("nrec", "nxt_key")) and ("Occurs1" in body or empty_omitted)
        check["response_structure_valid"] = (
            check["expected_fields_present"] and isinstance(body.get("nxt_key"), str)
            and count is not None and (empty_omitted or valid_rows)
            and count == check["records_on_page"]
        )
        if check["status"] == "응답 수신" and not check["response_structure_valid"]:
            check["status"] = "응답 구조 확인 필요"
    elif check["status"] == "응답 수신":
        check["market_response"] = redact(body, secrets)
        check["validation"] = "연결 응답 기록; 가격 필드·시각·최신성은 별도 확인 필요"
    return check



def history_check(report: dict, symbol: str, day: str, authorization: str, secrets: tuple[str, ...]):
    """일봉에서 전 거래일을 찾고 같은 날짜의 마지막 분봉 종가와 대조합니다."""
    base_date = datetime.strptime(day, "%Y%m%d")
    common = {"sym": symbol, "nght_tp": "1", "req_qty": "9999", "cidx_yn": "0",
              "fut_cidx_exp_mod": "0", "nxt_key": "99999999"}
    report["requests_attempted"] += 1
    daily = query_check("chart-daily", {
        **common, "inq_strt_dt": (base_date - timedelta(days=30)).strftime("%Y%m%d"),
        "inq_ed_dt": day,
    }, authorization, secrets)
    report["checks"].append(daily)
    result = {"name": "previous-close-check", "status": "확인 필요", "reference_date": day}
    report["checks"].append(result)
    body = daily.get("market_response", {})
    rows = body.get("Occurs1", [])
    if daily["status"] != "응답 수신" or body.get("sym", symbol) != symbol or not isinstance(rows, list):
        result["reason"] = "일봉 응답 구조 확인 필요"
        return
    dated_rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        date = str(row.get("occurs1_ref_dt", ""))
        try:
            datetime.strptime(date, "%Y%m%d")
        except ValueError:
            continue
        if re.fullmatch(r"[0-9]{8}", date) and date < day:
            dated_rows.append((date, row))
    if not dated_rows:
        result["reason"] = "최근 30일 응답에서 전 거래일을 찾지 못함; 필드·페이지 확인 필요"
        return
    previous_date = max(date for date, _ in dated_rows)
    try:
        close_values = [Decimal(str(row.get("occurs1_close_pric", "")))
                        for date, row in dated_rows if date == previous_date]
    except InvalidOperation:
        close_values = []
    # sNaN cannot be hashed; validate Decimal values before forming a set.
    valid_closes = bool(close_values) and all(value.is_finite() and value > 0 for value in close_values)
    closes = set(close_values) if valid_closes else set()
    if len(closes) != 1:
        result["reason"] = "가장 최근 거래일의 종가가 없거나 비정상·상충함; 이전 날짜로 대체하지 않음"
        return
    previous_close = next(iter(closes))
    result.update({"previous_trading_date": previous_date, "daily_close": str(previous_close)})
    time.sleep(1)
    report["requests_attempted"] += 1
    minute = query_check("chart-minute", {
        **common, "dcnt": "1", "inq_strt_dt": previous_date, "inq_ed_dt": previous_date,
        "strt_tm": "000000", "ed_tm": "235959",
    }, authorization, secrets)
    minute["name"] = "previous-day-minute"
    report["checks"].append(minute)
    minute_body = minute.get("market_response", {})
    if minute_body.get("sym", symbol) != symbol:
        result["reason"] = "전 거래일 분봉의 종목코드 불일치"
        return
    records = minute_body.get("Occurs1", [])
    dated_bars = []
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        result["reason"] = "전 거래일 분봉 목록의 응답 구조 확인 필요"
        return
    for row in records:
        if str(row.get("occurs1_ref_dt", "")) != previous_date:
            continue
        stamp = str(row.get("occurs1_exch_tm", ""))
        try:
            datetime.strptime(stamp, "%H%M%S")
        except ValueError:
            result["reason"] = "전 거래일 분봉 시각이 비정상; 마지막 봉을 확정할 수 없음"
            return
        if not re.fullmatch(r"[0-9]{6}", stamp):
            result["reason"] = "전 거래일 분봉 시각의 형식 확인 필요"
            return
        dated_bars.append((stamp, row))
    if not dated_bars:
        result["reason"] = "전 거래일 분봉을 찾지 못함; 응답 필드·조회 범위 확인 필요"
        return
    # Choose the last timestamp first. An invalid latest price must never cause
    # fallback to an earlier bar, and duplicate last bars must agree on close.
    last_time = max(stamp for stamp, _ in dated_bars)
    last_rows = [row for stamp, row in dated_bars if stamp == last_time]
    result.update({"last_bar_time": last_time, "minute_rows": len(dated_bars),
                   "last_bar_duplicates": len(last_rows) - 1,
                   "expected_regular_close_time": "154500"})
    try:
        last_values = [Decimal(str(row.get("occurs1_close_pric", ""))) for row in last_rows]
    except InvalidOperation:
        last_values = []
    valid_values = bool(last_values) and all(value.is_finite() and value > 0 for value in last_values)
    last_closes = set(last_values) if valid_values else set()
    if len(last_closes) != 1:
        result["reason"] = "마지막 분봉 종가가 없거나 비정상·상충함; 이전 봉으로 대체하지 않음"
        return
    last_close = next(iter(last_closes))
    result.update({"last_bar_close": str(last_close), "prices_match": last_close == previous_close})
    if minute["status"] == "응답 수신" and last_time == "154500" and last_close == previous_close:
        result["status"] = "통과"
    else:
        result["reason"] = "전 거래일 15:45 봉과 일봉 종가의 일치 여부 확인 필요"



def finish(report: dict) -> int:
    report["finished_at"] = datetime.now(KST).isoformat(timespec="seconds")
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f")
    target = RESULT_DIR / ("api_check_" + stamp + "_" + uuid4().hex[:8] + ".json")
    with target.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    for item in report["checks"]:
        print(f'{item["name"]}: {item["status"]}')
    print(f'요청 시도: {report["requests_attempted"]}회')
    print("결과:", target)
    good = {"통과", "응답 수신"}
    return 0 if all(item["status"] in good for item in report["checks"]) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="국내 모의 서버에 인증·조회 요청")
    parser.add_argument("--symbol", help="조회로 확인한 종목코드. 지정하면 현재가·호가·1분봉도 조회")
    parser.add_argument("--date", help="분봉·과거 조회 기준일 YYYYMMDD. 생략하면 한국시간 오늘")
    parser.add_argument("--history-check", action="store_true", help="전 거래일 일봉·분봉 종가 대조 추가")
    args = parser.parse_args(argv)
    if args.history_check and (not args.online or not args.symbol):
        parser.error("--history-check는 --online 및 --symbol과 함께 사용합니다.")
    reference_date = args.date or datetime.now(KST).strftime("%Y%m%d")
    try:
        datetime.strptime(reference_date, "%Y%m%d")
        if not re.fullmatch(r"[0-9]{8}", reference_date):
            raise ValueError
    except ValueError:
        parser.error("--date는 유효한 YYYYMMDD 날짜여야 합니다.")
    if args.symbol and not re.fullmatch(r"[A-Za-z0-9]{6,20}", args.symbol):
        parser.error("종목코드는 영문·숫자 6~20자로 입력합니다.")
    report = {
        "started_at": datetime.now(KST).isoformat(timespec="seconds"),
        "mode": "모의 서버 조회" if args.online else "설정 점검",
        "server": BASE_URL,
        "requests_attempted": 0,
        "orders_sent": 0,
        "reference_date": reference_date,
        "checks": [],
    }
    settings = {}
    secrets: tuple[str, ...] = ()
    current = "설정"
    try:
        settings = read_settings()
        problem = settings_problem(settings)
        report["checks"].append({"name": current, "status": "입력 필요" if problem else "통과"})
        if problem:
            report["checks"][-1]["reason"] = problem
            return finish(report)
        if not args.online:
            return finish(report)
        secrets = (settings["NH_APP_KEY"], settings["NH_APP_SECRET"])
        current = "token"
        report["requests_attempted"] += 1
        token_started = time.perf_counter()
        status, body = post(TOKEN_PATH, {
            "grant_type": "client_credentials",
            "appkey": settings["NH_APP_KEY"],
            "appsecret": settings["NH_APP_SECRET"],
        })
        token_check = {"name": current, "http_status": status, "status": response_state(status, body, token=True),
                       "elapsed_ms": round((time.perf_counter() - token_started) * 1000, 2)}
        if isinstance(body, dict):
            token_check["codes"] = public_codes(body)
        token = body.get("access_token") if isinstance(body, dict) else None
        if token_check["status"] == "응답 수신" and isinstance(token, str) and token:
            token_check["status"] = "통과"
        elif token_check["status"] == "응답 수신":
            token_check["status"] = "실패"
            token_check["reason"] = "접근토큰이 없습니다."
        report["checks"].append(token_check)
        if token_check["status"] != "통과":
            return finish(report)
        secrets += (token,)
        authorization = str(body.get("token_type") or "Bearer").strip() + " " + token
        checks = [
            ("price-all-futures", {"prd": "65"}),
            ("product-detail", {}),
            ("open-interest", {"nxt_key": ""}),
        ]
        if args.symbol:
            today = reference_date
            checks += [
                ("price", {"sym": args.symbol}),
                ("price-bid", {"sym": args.symbol, "exch_cd": "KSP"}),
                ("chart-minute", {
                    "sym": args.symbol, "nght_tp": "1", "dcnt": "1",
                    "inq_strt_dt": today, "inq_ed_dt": today,
                    "strt_tm": "000000", "ed_tm": "235959", "req_qty": "5",
                    "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999",
                }),
            ]
        for current, payload in checks:
            time.sleep(1)
            report["requests_attempted"] += 1
            report["checks"].append(query_check(current, payload, authorization, secrets))
        if args.history_check:
            current = "previous-close-check"
            time.sleep(1)
            history_check(report, args.symbol, reference_date, authorization, secrets)
    except Exception as exc:
        # 예외 문자열에는 요청·응답 정보가 섞일 수 있어 유형만 남깁니다.
        reason = getattr(exc, "reason", None)
        category = "DNS 연결 실패" if isinstance(reason, socket.gaierror) else type(exc).__name__
        report["checks"].append({"name": current, "status": "실패", "error_type": category})
    return finish(report)


if __name__ == "__main__":
    raise SystemExit(main())
