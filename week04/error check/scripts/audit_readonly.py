"""NH 모의 REST API 조회 전용 재검증. 기본 실행은 통신 없는 계획 출력입니다.

실행: python -X utf8 "week04/error check/scripts/audit_readonly.py" --online
선택: --only domestic|overseas, --domestic-symbol A676C000
월물이 만료되면 --overseas-symbol/--second-overseas-symbol로 교체하세요.
날짜 미지정 차트의 날짜 기본값 허용 여부는 기존 공식 명세 스냅샷에 근거합니다.
기록은 error check/evidence/run_<KST>/에 저장하며 주문 기능은 없습니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, parse, request

BASE = "https://apidemo.futures.co.kr"
TOKEN_PATH = "/auth-service/v1/token"
ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT.parents[1]
KST = timezone(timedelta(hours=9))
MAX_CALLS = 70
GAP = 0.8
TIMEOUT = 10
READ_NAMES = {
    "domestic": {"price", "price-bid", "chart-daily", "chart-minute", "product-detail",
                 "open-interest", "order-history", "deposit"},
    "overseas": {"price", "bid-price", "chart-daily", "chart-minute", "product-detail",
                 "product-expiry", "open-interest", "order-history", "deposit", "orderable-quantity"},
}
READ_PATHS = {f"/trade/v1/{market}/{name}" for market, names in READ_NAMES.items() for name in names}
SENSITIVE = re.compile(
    r"token|secret|app.?key|access.?key|authorization|password|passwd|acnt|acct|account|cust|"
    r"(?:^|_)(?:ac_no|ac_nm|user_id|user_nm|ord_id|ip_addr|mac_addr|email|phone|mobile)(?:$|_)|계좌|성명", re.I
)
IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(url: str) -> None:
    u = parse.urlsplit(url)
    if (u.scheme != "https" or u.netloc != "apidemo.futures.co.kr" or u.query or u.fragment
            or u.path not in READ_PATHS | {TOKEN_PATH}):
        raise ValueError("모의 인증·조회 허용 경로가 아닙니다.")


def read_settings(path: Path) -> dict:
    result = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.strip()] = value
    return result


def credentials(market: str) -> tuple[str, str]:
    path = PROJECT / ("week02" if market == "domestic" else "week03") / ".env"
    cfg = read_settings(path)
    if cfg.get("NH_ENV", "").upper() != "DEMO":
        raise ValueError("해당 시장 설정의 NH_ENV=DEMO 확인이 필요합니다.")
    prefix = "NH_" if market == "domestic" else "NH_OVERSEAS_DEMO_"
    key, secret = cfg.get(prefix + "APP_KEY", ""), cfg.get(prefix + "APP_SECRET", "")
    if not key or not secret:
        raise ValueError("해당 시장의 모의 APP_KEY/APP_SECRET 설정이 없습니다.")
    return key, secret


def redact(value, secrets=()):
    if isinstance(value, dict):
        return {str(k): "[제외]" if SENSITIVE.search(str(k)) else redact(v, secrets)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(x, secrets) for x in value]
    if isinstance(value, str):
        for secret in sorted(set(secrets), key=len, reverse=True):
            if secret:
                value = value.replace(secret, "[제외]")
        return IP.sub("[IP 제외]", value)
    return value


def rows(body):
    if not isinstance(body, dict):
        return []
    value = body.get("Occurs1", [])
    return value if isinstance(value, list) else []


class Client:
    def __init__(self, output: Path):
        output = output.resolve()
        if not output.is_relative_to(ROOT):
            raise ValueError("기록은 error check 폴더 안에만 저장할 수 있습니다.")
        output.mkdir(parents=True, exist_ok=False)
        self.output = output
        self.log = (output / "requests.jsonl").open("x", encoding="utf-8")
        self.opener = request.build_opener(NoRedirect())
        self.secrets = []
        self.tokens = {}
        self.calls = 0
        self.last_call = 0.0
        self.records = []

    def record(self, data):
        safe = redact(data, self.secrets)
        self.log.write(json.dumps(safe, ensure_ascii=False) + "\n")
        self.log.flush()
        self.records.append(safe)

    def post(self, market, name, body, case, *, auth=False):
        if market not in READ_NAMES:
            raise ValueError("지원하지 않는 시장입니다.")
        path = TOKEN_PATH if auth else f"/trade/v1/{market}/{name}"
        url = BASE + path
        validate_url(url)
        if auth and (name != "token" or case != "AUTH"):
            raise ValueError("인증 요청 용도가 올바르지 않습니다.")
        if auth:
            self.secrets.extend(str(body[key]) for key in ("appkey", "appsecret") if body.get(key))
        if not auth and market not in self.tokens:
            raise ValueError("인증된 시장만 조회할 수 있습니다.")
        if self.calls >= MAX_CALLS:
            raise RuntimeError("실행당 최대 호출 횟수에 도달했습니다.")
        time.sleep(max(0, GAP - (time.monotonic() - self.last_call)))
        self.last_call = time.monotonic()
        self.calls += 1
        headers = {"Content-Type": "application/x-www-form-urlencoded" if auth else "application/json"}
        if not auth:
            headers["Authorization"] = "Bearer " + self.tokens[market]
        payload = parse.urlencode(body).encode() if auth else json.dumps(body).encode()
        sent = datetime.now(timezone.utc)
        started = time.monotonic()
        status, raw, response_headers, network_error = None, b"", {}, None
        try:
            with self.opener.open(request.Request(url, data=payload, headers=headers, method="POST"),
                                  timeout=TIMEOUT) as response:
                status, raw, response_headers = response.status, response.read(), dict(response.headers)
        except error.HTTPError as exc:
            status, raw, response_headers = exc.code, exc.read(), dict(exc.headers)
        except (error.URLError, TimeoutError, OSError) as exc:
            # 통신 환경 오류는 API 결함으로 분류하지 않으며 자동 재시도하지 않습니다.
            network_error = {"type": type(exc).__name__, "message": str(exc), "classification": "실행 환경·통신 실패"}
        decoded = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(decoded)
        except (ValueError, TypeError):
            parsed = decoded
        if auth and isinstance(parsed, dict) and isinstance(parsed.get("access_token"), str):
            self.secrets.append(parsed["access_token"])
        received = datetime.now(timezone.utc)
        retained_headers = {k: v for k, v in response_headers.items()
                            if k.lower() in {"date", "content-type", "content-length"}}
        record = {
            "case": case, "market": market, "path": path, "request": body,
            "sent_utc": sent.isoformat(), "sent_kst": sent.astimezone(KST).isoformat(),
            "received_utc": received.isoformat(), "received_kst": received.astimezone(KST).isoformat(),
            "http_status": status, "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "response_headers": retained_headers, "response_bytes": len(raw), "response": parsed,
            "network_error": network_error,
        }
        self.record(record)
        print(f"{case} {market}/{name}: HTTP {status}, {len(raw)}바이트", flush=True)
        return status, parsed

    def authenticate(self, market):
        try:
            key, secret = credentials(market)
        except (OSError, ValueError) as exc:
            self.record({"case": "AUTH_SKIPPED", "market": market, "reason": str(exc)})
            print(f"{market}: 모의 설정 확인 실패", flush=True)
            return False
        self.secrets.extend([key, secret])
        status, body = self.post(market, "token", {"grant_type": "client_credentials", "appkey": key,
                                                 "appsecret": secret}, "AUTH", auth=True)
        if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
            self.record({"case": "MARKET_ABORTED", "market": market,
                         "reason": "인증 실패: 해당 시장의 조회를 수행하지 않음"})
            return False
        if body.get("scopes") != "S":
            self.record({"case": "MARKET_ABORTED", "market": market,
                         "reason": "인증 응답의 모의 scopes=S를 확인하지 못해 중단함"})
            return False
        self.tokens[market] = body["access_token"]
        return True

    def close(self):
        summary = {"http_calls": self.calls, "orders_sent": 0,
                   "network_failures": sum(bool(r.get("network_error")) for r in self.records),
                   "note": "관측 기록이며 오류 확정 판정이 아닙니다. 시간대·유효 종목·명세를 대조해야 합니다."}
        (self.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log.close()
        self.tokens.clear()
        self.secrets.clear()


def chart_cases(client, market, symbol, today):
    start = (datetime.strptime(today, "%Y%m%d") - timedelta(days=30)).strftime("%Y%m%d")
    for kind in ("daily", "minute"):
        path = "chart-" + kind
        core = {"sym": symbol, "cidx_yn": "0", "nxt_key": "99999999"}
        core.update({"nght_tp": "1", "fut_cidx_exp_mod": "0"} if market == "domestic" else {"exch_cd": "FCME"})
        if kind == "minute":
            core["dcnt"] = "1"
        for bounded in (True, False):
            for qty in (1, 5, 50):
                body = dict(core, req_qty=str(qty))
                if bounded:
                    body.update(inq_strt_dt=start if kind == "daily" else today, inq_ed_dt=today)
                    if kind == "minute":
                        body.update(strt_tm="000000", ed_tm="235959")
                label = f"CHART_{kind}_{'DATED' if bounded else 'DEFAULT'}_Q{qty}"
                status, response = client.post(market, path, body, label)
                if status != 200 or not isinstance(response, dict) or qty != 5:
                    continue
                # 첫 페이지 이후 조회는 최대 2회이며 동일 페이지가 나오면 중단합니다.
                seen = {hashlib.sha256(json.dumps(rows(response), sort_keys=True).encode()).hexdigest()}
                for page in (2, 3):
                    cursor = response.get("nxt_key")
                    if not cursor:
                        break
                    body = dict(body, nxt_key=cursor)
                    status, response = client.post(market, path, body, f"{label}_PAGE{page}")
                    if status != 200 or not isinstance(response, dict):
                        break
                    digest = hashlib.sha256(json.dumps(rows(response), sort_keys=True).encode()).hexdigest()
                    if digest in seen or not rows(response):
                        client.record({"case": "PAGING_STOP", "market": market, "path": path,
                                       "reason": "동일 페이지 또는 0행을 발견함", "source_case": label})
                        break
                    seen.add(digest)


def probe_market(client, market, args):
    today = args.date
    symbol = args.domestic_symbol if market == "domestic" else args.overseas_symbol
    client.post(market, "open-interest", {"nxt_key": ""}, "POSITIONS")
    if market == "domestic":
        history = {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "0", "ord_div_cd": "0", "nxt_key": ""}
        client.post(market, "order-history", history, "HISTORY_ALL")
        client.post(market, "deposit", {"biz_dt": today}, "DEPOSIT")
        client.post(market, "product-detail", {}, "PRODUCTS")
        client.post(market, "price", {"sym": symbol}, "PRICE")
        client.post(market, "price-bid", {"exch_cd": "KSP", "sym": symbol}, "BID")
    else:
        client.post(market, "order-history", {"nxt_key": "", "inq_div": "0", "prd_cd": "", "trd_div_cd": "0"}, "HISTORY_ALL")
        client.post(market, "deposit", {"biz_dt": today, "cur_cd": "USD", "cvs_div": "1"}, "DEPOSIT")
        client.post(market, "product-detail", {"nxt_key": "", "fut_opt_div_cd": "F", "prd_grp_cd": "FG3",
                                              "exch_cd": "CME", "cur_cd": "USD", "sett_cd": "", "prd_cd": "", "prd_nm": ""}, "PRODUCTS")
        items = [{"iccurs1_exch_cd": "FCME", "iccurs1_sym": s} for s in (symbol, args.second_overseas_symbol)]
        client.post(market, "price", {"Iccurs1": items[0]}, "PRICE_SINGLE_OBJECT")
        one = client.post(market, "price", {"Iccurs1": items[:1]}, "PRICE_SINGLE_ARRAY")
        two = client.post(market, "price", {"Iccurs1": items[1:]}, "PRICE_SECOND_SINGLE")
        # 각 단건 응답에서 종목 식별을 확인한 뒤 배열 요청을 비교합니다.
        def valid(pair, expected):
            status, result = pair
            return status == 200 and any(str(r.get("occurs1_sym", "")).strip() == expected for r in rows(result))
        if valid(one, symbol) and valid(two, args.second_overseas_symbol):
            client.post(market, "price", {"Iccurs1": items}, "PRICE_MULTI_ARRAY")
            client.post(market, "price", {"Iccurs1": list(reversed(items))}, "PRICE_MULTI_REVERSED")
        else:
            client.record({"case": "MULTI_SKIPPED", "reason": "각 단건 조회에서 종목 유효성을 확인하지 못함"})
        client.post(market, "product-expiry", {"nxt_key": "", "rem_dy": "999", "sym": symbol,
                                              "fut_opt_div_cd": "F"}, "EXPIRY")
        client.post(market, "orderable-quantity", {"sym": symbol, "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""}, "ORDERABLE_QUANTITY")
    chart_cases(client, market, symbol, today)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="모의 서버 인증·조회 수행")
    parser.add_argument("--only", choices=("domestic", "overseas"))
    parser.add_argument("--date", default=datetime.now(KST).strftime("%Y%m%d"))
    parser.add_argument("--domestic-symbol", default="A676C000")
    parser.add_argument("--overseas-symbol", default="MESZ26")
    parser.add_argument("--second-overseas-symbol", default="MNQZ26")
    args = parser.parse_args(argv)
    datetime.strptime(args.date, "%Y%m%d")
    if not args.online:
        print("계획: 모의 전용, 주문 0회, 최대 70회, 호출 간격 0.8초 이상")
        print("범위: 잔고·주문내역·예수금·상품정보·만기·현재가·차트 날짜/건수/페이징 대조")
        print("기본 실행은 인증정보를 읽지 않으며 서버에 연결하지 않습니다. --online으로 조회를 실행합니다.")
        return 0
    output = ROOT / "evidence" / ("run_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f"))
    client = Client(output)
    try:
        for market in ([args.only] if args.only else ["domestic", "overseas"]):
            if client.authenticate(market):
                probe_market(client, market, args)
    finally:
        client.close()
    print("기록:", output)
    return 2 if any(r.get("network_error") or r.get("case") in {"AUTH_SKIPPED", "MARKET_ABORTED"}
                    for r in client.records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
