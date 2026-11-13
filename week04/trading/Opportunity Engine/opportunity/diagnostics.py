"""일회성 국내 모의 API 진단. 인증·시세 조회만 허용하고 원문 응답은 저장하지 않는다."""
from __future__ import annotations

from datetime import datetime
import gzip
import io
import json
import math
from pathlib import Path
import re
import socket
import ssl
from urllib import error, parse, request
from uuid import uuid4

from .environment import load_live_environment
from .models import KST
from .nh_websocket import DEMO_HTTP, DemoSessionProvider


PRODUCT_PATH = "/trade/v1/domestic/product-detail"
MINI_PATH = "/trade/v1/domestic/price-all-futures"
MASTER_URL = "https://apidev.futures.co.kr/guide/master/stk_fut_opt.mst.gz"
JSON_LIMIT = 4 * 1024 * 1024
HTTP_ERROR_BODY_LIMIT = 16 * 1024
ERROR_CODE_FIELDS = ("code", "error_code", "errorCode", "err_cd", "msg_cd", "rt_cd")
ERROR_CODE_PATTERN = re.compile(r"(?:(?:EAU|EGW|ETR|ERC|ESTAT)[0-9]{3}|EG[0-9]{3}|EST[0-9]{2}|EMG_[0-9]{3}|[0-9]{5})\Z")
OAUTH_ERRORS = frozenset({"invalid_token", "invalid_client", "invalid_grant",
                          "insufficient_scope", "unauthorized", "too_many_requests"})
MASTER_COMPRESSED_LIMIT = 8 * 1024 * 1024
MASTER_TEXT_LIMIT = 32 * 1024 * 1024
PRODUCT_FIELDS = (
    "occurs1_dtl_cd_ko_nm", "occurs1_cd_val_inf_1", "occurs1_tick_val", "occurs1_mltplr",
    "occurs1_cd_val_inf_4", "occurs1_cd_val_inf_2", "occurs1_cd_val_inf_3",
    "occurs1_cd_val_inf_5", "occurs1_sett_nm", "occurs1_exp_dt", "occurs1_init_mrgn",
    "occurs1_mtn_mrgn", "occurs1_ctr_init_mrgn",
)
MINI_FIELDS = (
    "occurs1_prd", "occurs1_sym_exch", "occurs1_sym_nm", "occurs1_exp_mon",
    "occurs1_last_pric", "occurs1_ask_pric", "occurs1_bid_pric", "occurs1_trd_qty",
    "occurs1_opint", "occurs1_lst_trd_dt", "occurs1_ask_qty", "occurs1_bid_qty",
)


class DiagnosticFailure(RuntimeError):
    def __init__(self, category, *, http_status=None, codes=None):
        super().__init__(category)
        self.category = category
        self.http_status = http_status
        self.codes = codes or {}


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _json_object(raw):
    def invalid_number(value):
        raise ValueError("invalid_number")
    try:
        value = json.loads(raw.decode("utf-8-sig"), parse_constant=invalid_number)
    except (ValueError, UnicodeError):
        raise DiagnosticFailure("invalid_json") from None
    if not isinstance(value, dict):
        raise DiagnosticFailure("invalid_response_structure")
    return value


def _http_error_codes(exc, req):
    """최대 16KB의 오류 JSON에서 정해진 코드만 남기고 응답 스트림을 닫는다."""
    try:
        raw = exc.read(HTTP_ERROR_BODY_LIMIT)
    except Exception:
        return {}
    finally:
        try:
            exc.close()
        except Exception:
            pass  # 본문/종료 오류가 원래 HTTP 상태를 가리지 않게 한다.
    try:
        body = _json_object(raw)
    except (DiagnosticFailure, RecursionError):
        return {}
    private_values = set()
    authorization = req.get_header("Authorization")
    if isinstance(authorization, str):
        private_values.add(authorization)
        if authorization.lower().startswith("bearer "):
            private_values.add(authorization[7:].strip())
    if req.full_url == DEMO_HTTP + "/auth-service/v1/token" and isinstance(req.data, bytes):
        try:
            form = parse.parse_qs(req.data.decode("utf-8"), max_num_fields=10)
            for field in ("appkey", "appsecret"):
                private_values.update(form.get(field, []))
        except (ValueError, UnicodeError):
            pass
    result = {}
    groups = [("", body)]
    error_value = body.get("error")
    if isinstance(error_value, dict):
        groups.append(("error.", error_value))
    elif isinstance(error_value, str) and error_value in OAUTH_ERRORS:
        if error_value not in private_values:
            result["error"] = error_value
    for prefix, group in groups:
        for field in ERROR_CODE_FIELDS:
            value = group.get(field)
            if isinstance(value, int) and not isinstance(value, bool):
                value = str(value)
            if isinstance(value, str) and ERROR_CODE_PATTERN.fullmatch(value) and value not in private_values:
                result[prefix + field] = value
    return result


class ReadOnlyHTTP:
    """고정된 네 경로와 공개 마스터만 요청한다. 공개 요청에는 인증 헤더가 없다."""
    def __init__(self, timeout=10.0):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("진단 제한시간은 0초 초과 60초 이하입니다.")
        self.timeout = timeout

    def _read(self, req, limit):
        opener = request.build_opener(NoRedirect(), request.HTTPSHandler(context=ssl.create_default_context()))
        try:
            with opener.open(req, timeout=self.timeout) as response:
                status = response.getcode()
                if status != 200:
                    raise DiagnosticFailure("http_error", http_status=status)
                data = response.read(limit + 1)
            if len(data) > limit:
                raise DiagnosticFailure("response_too_large")
            return data
        except error.HTTPError as exc:
            category = "redirect_refused" if 300 <= exc.code < 400 else "http_error"
            codes = _http_error_codes(exc, req)
            raise DiagnosticFailure(category, http_status=exc.code, codes=codes) from None
        except error.URLError as exc:
            if isinstance(exc.reason, socket.gaierror):
                category = "dns_error"
            elif isinstance(exc.reason, (TimeoutError, socket.timeout)):
                category = "timeout"
            elif isinstance(exc.reason, ssl.SSLError):
                category = "tls_error"
            else:
                category = "network_error"
            raise DiagnosticFailure(category) from None
        except (TimeoutError, socket.timeout):
            raise DiagnosticFailure("timeout") from None
        except ssl.SSLError:
            raise DiagnosticFailure("tls_error") from None
        except OSError:
            raise DiagnosticFailure("network_error") from None

    def auth(self, method, path, body=None, token=None):
        headers = {"Accept": "application/json"}
        if (method, path) == ("POST", "/auth-service/v1/token"):
            if not isinstance(body, dict) or set(body) != {"grant_type", "appkey", "appsecret"} or body["grant_type"] != "client_credentials":
                raise DiagnosticFailure("request_not_allowed")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = parse.urlencode(body).encode("utf-8")
        elif (method, path) == ("GET", "/permission/v1/web-socket-key") and body is None and token:
            headers["Authorization"] = "Bearer " + token
            data = None
        else:
            raise DiagnosticFailure("request_not_allowed")
        return _json_object(self._read(request.Request(DEMO_HTTP + path, data=data, headers=headers, method=method), JSON_LIMIT))

    def market(self, path, body, token):
        expected = {PRODUCT_PATH: {}, MINI_PATH: {"prd": "05"}}
        if path not in expected or body != expected[path] or not isinstance(token, str) or not token:
            raise DiagnosticFailure("request_not_allowed")
        headers = {"Accept": "application/json", "Content-Type": "application/json", "Authorization": "Bearer " + token}
        req = request.Request(DEMO_HTTP + path, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        return _json_object(self._read(req, JSON_LIMIT))

    def master(self):
        req = request.Request(MASTER_URL, headers={"Accept": "application/gzip"}, method="GET")
        compressed = self._read(req, MASTER_COMPRESSED_LIMIT)
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
                raw = stream.read(MASTER_TEXT_LIMIT + 1)
        except (OSError, EOFError):
            raise DiagnosticFailure("invalid_master_archive") from None
        if len(raw) > MASTER_TEXT_LIMIT:
            raise DiagnosticFailure("master_too_large")
        for encoding in ("utf-8-sig", "cp949"):
            try:
                return raw.decode(encoding)
            except UnicodeError:
                continue
        raise DiagnosticFailure("invalid_master_encoding")


def _codes(response):
    result = {}
    for field in ("rt_cd", "msg_cd", "err_cd", "error_code"):
        value = response.get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{0,24}", value.strip()):
            result[field] = value.strip()
        elif field in response:
            result[field] = "unrecognized_code"
    return result


def _reject_server_error(response):
    if not isinstance(response, dict):
        raise DiagnosticFailure("invalid_response_structure")
    codes = _codes(response)
    for code in codes.values():
        if code and not re.fullmatch(r"0+", code):
            raise DiagnosticFailure("server_error", codes=codes)
    if response.get("error") or response.get("errors"):
        raise DiagnosticFailure("server_error", codes=codes)
    status = response.get("status")
    if isinstance(status, str) and status.lower() in {"error", "failed", "failure", "fail", "unauthorized", "forbidden"}:
        raise DiagnosticFailure("server_error", codes=codes)
    if isinstance(status, int) and status >= 400:
        raise DiagnosticFailure("server_error", codes=codes)
    return codes


def _market_rows(response):
    codes = _reject_server_error(response)
    rows, count = response.get("Occurs1"), response.get("nrec")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise DiagnosticFailure("invalid_response_structure", codes=codes)
    if isinstance(count, bool) or not isinstance(count, (int, str)) or not str(count).strip().isdigit():
        raise DiagnosticFailure("invalid_response_structure", codes=codes)
    if int(str(count).strip()) != len(rows):
        raise DiagnosticFailure("response_count_mismatch", codes=codes)
    return rows, codes


def _filtered(row, fields):
    result = {}
    for field in fields:
        value = row.get(field)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            text = str(value).strip()
            if len(text) <= 200 and not any(mark in text.lower() for mark in ("://", "access_key=", "bearer ", "\n", "\r")):
                result[field] = value
    return result


def _redact(value, secrets):
    if isinstance(value, dict):
        return {key: _redact(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in sorted(secrets, key=len, reverse=True):
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    return value


def _remember(secrets, value):
    if isinstance(value, str) and value:
        secrets.update((value, parse.quote(value, safe=""), parse.quote_plus(value)))
        if value.lower().startswith("bearer "):
            _remember(secrets, value[7:].strip())


def _diagnostic_stock(config):
    """설정의 회사명을 공개 상품 검색어로 바꾼다. 계약의 실제 정체성을 확정하지 않는다."""
    instrument = None
    if config is not None:
        instrument = getattr(config, "stock", None) or getattr(config, "naver", None)
        if instrument is None:
            raise ValueError("진단할 개별주식선물 설정이 필요합니다.")
    label = (getattr(instrument, "underlying_name", None)
             or getattr(instrument, "name", None) or "NAVER")
    normalized = "".join(label.upper().split())
    groups = (("NAVER", "035420", ("NAVER", "네이버", "035420")),
              ("삼성전자", "005930", ("삼성전자", "005930")),
              ("SK하이닉스", "000660", ("SK하이닉스", "하이닉스", "000660")))
    matches = [item for item in groups if any(word in normalized for word in item[2])]
    if len(matches) != 1:
        raise ValueError("진단 회사명은 NAVER·삼성전자·SK하이닉스 중 하나여야 합니다.")
    name, underlying_symbol, search_terms = matches[0]
    return {
        "name": name, "underlying_symbol": underlying_symbol,
        "configured_symbol": getattr(instrument, "symbol", None),
        "contract_month": getattr(instrument, "contract_month", None),
        "expiry_date": getattr(instrument, "expiry_date", None),
        "selection_source": "configuration" if instrument is not None else "legacy_default",
        "identity_verified": False,
    }, search_terms


def check_api(default_env_path, *, env_file=None, timeout=10.0, transport=None, environ=None,
              config=None):
    """조회 결과의 허용 필드만 반환한다. transport는 가짜 HTTP 검사에 주입한다."""
    selected_stock, stock_terms = _diagnostic_stock(config)
    http = transport if transport is not None else ReadOnlyHTTP(timeout)
    report = {
        "mode": "domestic_demo_api_check", "environment": "DEMO", "timeout_seconds": timeout,
        "started_at": datetime.now(KST).isoformat(), "orders_sent": 0,
        "authentication_succeeded": False, "websocket_key_issued": False,
        "websocket_connection_tested": False, "stages": [], "mini_futures": [],
        "naver_product_details": [], "stock_product_details": [],
        "selected_stock": selected_stock,
        "mini_product_details": [], "stock_master_matches": None,
        "notice": "일회성 인증·종목 조회입니다. 웹소켓 수신·주문·종목코드 확정은 수행하지 않습니다.",
    }
    secrets = set()

    def failed(stage, exc):
        entry = {"stage": stage, "status": "failed", "error": "unexpected_error"}
        if isinstance(exc, DiagnosticFailure):
            entry["error"] = exc.category
            if exc.http_status is not None:
                entry["http_status"] = exc.http_status
            if exc.codes:
                entry["codes"] = exc.codes
        report["stages"].append(entry)

    def finish():
        report["failed_steps"] = [row["stage"] for row in report["stages"] if row["status"] == "failed"]
        report["success"] = not report["failed_steps"]
        report["completed_at"] = datetime.now(KST).isoformat()
        return _redact(report, secrets)

    try:
        credentials = load_live_environment(default_env_path, env_file=env_file, environ=environ)
        for key in ("NH_APP_KEY", "NH_APP_SECRET", "NH_ACCESS_TOKEN"):
            _remember(secrets, credentials.get(key))
        report["stages"].append({"stage": "environment", "status": "ok"})
    except (ValueError, OSError):
        failed("environment", DiagnosticFailure("invalid_environment"))
        return finish()

    active_stage = "authentication"
    retained_token = str(credentials.get("NH_ACCESS_TOKEN", "")).strip()
    if retained_token.lower().startswith("bearer "):
        retained_token = retained_token[7:].strip()

    def tracked_auth(method, path, body=None, token=None):
        nonlocal active_stage, retained_token
        active_stage = "access_token" if method == "POST" else "websocket_key"
        response = http.auth(method, path, body, token)
        if isinstance(response, dict):
            for field in ("access_token", "access_key"):
                _remember(secrets, response.get(field))
        codes = _reject_server_error(response)
        field = "access_token" if method == "POST" else "access_key"
        if not isinstance(response.get(field), str) or not response[field].strip():
            raise DiagnosticFailure("missing_authentication_field", codes=codes)
        report["stages"].append({"stage": active_stage, "status": "ok"})
        if method == "POST":
            report["authentication_succeeded"] = True
            retained_token = response["access_token"]
        return response

    token = None
    try:
        token, _ = DemoSessionProvider(environ=credentials, transport=tracked_auth)()
        report["authentication_succeeded"] = True
        report["websocket_key_issued"] = True
    except Exception as exc:
        if active_stage == "authentication":
            exc = DiagnosticFailure("missing_credentials")
        failed(active_stage, exc)
        if active_stage == "websocket_key":
            token = retained_token

    if token:
        for stage, path, body, fields in (
            ("product_detail", PRODUCT_PATH, {}, PRODUCT_FIELDS),
            ("mini_futures", MINI_PATH, {"prd": "05"}, MINI_FIELDS),
        ):
            try:
                rows, codes = _market_rows(http.market(path, body, token))
                report["authentication_succeeded"] = True
                cleaned = [_filtered(row, fields) for row in rows]
                if stage == "product_detail":
                    report["stock_product_details"] = [row for row in cleaned if any(
                        word in "".join(str(row.get("occurs1_dtl_cd_ko_nm", "")).upper().split())
                        for word in stock_terms)]
                    if selected_stock["name"] == "NAVER":
                        report["naver_product_details"] = report["stock_product_details"]
                    report["mini_product_details"] = [row for row in cleaned if any(word in "".join(str(row.get("occurs1_dtl_cd_ko_nm", "")).upper().split()) for word in ("미니코스피", "MKOSPI"))]
                    cleaned = report["stock_product_details"] + report["mini_product_details"]
                else:
                    report["mini_futures"] = cleaned
                report["stages"].append({"stage": stage, "status": "ok", "response_count": len(rows), "matched_count": len(cleaned), "codes": codes})
            except Exception as exc:
                failed(stage, exc)
    else:
        for stage in ("product_detail", "mini_futures"):
            report["stages"].append({"stage": stage, "status": "skipped", "reason": "authentication_not_ready"})

    try:
        text = http.master()
        matches = [line for line in text.splitlines()
                   if any(word in "".join(line.upper().split()) for word in stock_terms)]
        report["stock_master_matches"] = {
            "source": MASTER_URL, "match_count": len(matches), "rows": [line[:2000] for line in matches[:50]],
            "truncated": len(matches) > 50 or any(len(line) > 2000 for line in matches[:50]),
            "layout_verified": False, "symbols_auto_selected": False,
        }
        report["stages"].append({"stage": "stock_master", "status": "ok", "matched_count": len(matches)})
    except Exception as exc:
        failed("stock_master", exc)
    return finish()


def save_report(report, base: Path, output=None):
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f")
    directory = Path(output) if output else base / "results" / f"api_check_{stamp}_{uuid4().hex[:6]}"
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    return directory
