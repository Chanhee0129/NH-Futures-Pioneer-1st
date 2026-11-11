"""세 주식선물과 같은 월물 미니 지수를 제한된 조회로 비교한다. 주문은 없다."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .daily_history import _empty_leg, _read_daily_leg
from .diagnostics import DiagnosticFailure
from .history import HistoryFailure, SOURCE, _failure_details
from .models import KST, parse_time
from .stock_comparison_analysis import analyze_stocks
from .stock_comparison_market import (ComparisonHTTP, discover_stock_contracts,
                                      master_name_diagnostics, parse_quote)


def comparison_failure(exc):
    """오류 본문·URL·인증값 대신 통신 상태와 정해진 실패 유형만 전달한다."""
    reason, details = _failure_details(exc)
    if isinstance(exc, (DiagnosticFailure, HistoryFailure)):
        # 이 모듈과 고정 경로 어댑터가 생성하는 식별자만 받는다.
        category = exc.category
        if isinstance(category, str) and len(category) <= 80 and all(
                c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in category):
            reason = category
    return {"status": "failed", "reason": reason, **details}


def validate_comparison_config(config):
    month = config.index.contract_month
    if not month or config.naver.contract_month != month:
        raise ValueError("개별주식선물과 미니 지수의 같은 계약월 설정이 필요합니다.")
    if not config.index.expiry_date or not config.naver.expiry_date:
        raise ValueError("두 종목의 만기일 설정이 필요합니다.")
    if config.index.expiry_date != config.naver.expiry_date:
        raise ValueError("비교할 주식선물과 미니 지수의 만기일이 같아야 합니다.")
    if any("REQUIRED" in item.symbol or item.symbol.startswith("SYN_")
           for item in (config.naver, config.index)):
        raise ValueError("실제 개별주식선물과 미니 지수의 종목 설정이 필요합니다.")
    return month


def collect_stock_comparison(config, token, *, now, calendar_days=180,
                             http=None, clock=None, progress=None):
    """마스터 1회, 현재가 최대 4회, 일봉 최대 4회. 재시도·연속조회 없음."""
    month = validate_comparison_config(config)
    if type(calendar_days) is not int or not 30 <= calendar_days <= 365:
        raise ValueError("일봉 조회 범위는 30~365 달력일입니다.")
    if not isinstance(token, str) or not token:
        raise ValueError("시세 비교에 접근토큰이 필요합니다.")
    as_of = parse_time(now)
    clock = clock or (lambda: datetime.now(KST))
    progress = progress or (lambda message: None)
    http = http if http is not None else ComparisonHTTP(
        (config.naver.symbol, config.index.symbol))
    # inq_ed_dt is exclusive on NH chart-daily; request through today and let
    # _read_daily_leg drop today's partial row (see daily_history.probe_daily_history).
    start, end = as_of.date() - timedelta(days=calendar_days), as_of.date()
    report = {
        "mode": "domestic_demo_stock_comparison", "source": SOURCE,
        "status": "pending", "as_of": as_of.isoformat(),
        "contract_month": month, "contract_series": "same_month_without_roll",
        "requested_start_date": start.isoformat(), "requested_end_date": end.isoformat(),
        "requests": 0, "max_market_requests": 8, "master_requests": 0,
        "quote_requests": 0, "chart_requests": 0, "stopped_reason": None,
        "discovery": {"status": "not_checked"}, "stocks": [],
        "index": {"name": "미니코스피200", "symbol": config.index.symbol,
                  "kind": "index", "contract_month": month,
                  "expiry_date": config.index.expiry_date,
                  "multiplier": config.index.multiplier},
        "quotes": {}, "legs": {}, "raw_daily_rows": {}, "analysis": None,
        "orders_sent": 0, "fills_generated": 0, "execution_mode": "none",
        "live_configuration_changed": False, "calibration_ready": False,
        "calendar_continuity_verified": False,
        "notice": "동일 월물·동일 날짜의 일별 수익률 비교입니다. 장중 수렴·비용 차감 수익성·실제 체결 검증은 별도입니다.",
    }

    def finish():
        report["completed_at"] = parse_time(clock()).isoformat()
        return report

    if date.fromisoformat(config.index.expiry_date) < as_of.date():
        report.update(status="failed", stopped_reason="configured_contract_expired")
        return finish()
    progress("공개 마스터에서 같은 월물의 NAVER·삼성전자·SK하이닉스를 확인합니다.")
    report["master_requests"] = 1
    try:
        master_text = http.master()
        report["discovery"]["master_fields"] = master_name_diagnostics(master_text, month)
        stocks = discover_stock_contracts(master_text, month)
        # 선택한 주식 레그는 비교 대상 세 종목 중 하나면 된다. 목록 순서는
        # 비교 표의 표시 순서이므로 첫 항목을 실제 선택 종목으로 가정하지 않는다.
        selected = [item for item in stocks if item["symbol"] == config.naver.symbol]
        if (len(selected) != 1
                or selected[0]["contract_month"] != config.naver.contract_month
                or selected[0]["expiry_date"] != config.naver.expiry_date
                or (config.naver.multiplier is not None
                    and selected[0]["master_multiplier"] != config.naver.multiplier)
                or any(item["expiry_date"] != config.index.expiry_date for item in stocks)):
            raise DiagnosticFailure("configured_contract_mismatch")
        http.allow_compared_symbols(stocks, config.index.symbol)
        report["stocks"] = stocks
        report["discovery"].update(status="available", source="public_stock_master",
                                   identity_crosscheck="current_price_response")
    except Exception as exc:
        report["discovery"].update(comparison_failure(exc))
        report.update(status="failed", stopped_reason="contract_discovery_failed")
        return finish()

    contracts = [*stocks, report["index"]]
    for contract in contracts:
        symbol = contract["symbol"]
        report["quotes"][symbol] = {"status": "not_checked", "identity_verified": False}
        report["legs"][symbol] = _empty_leg(symbol)
        report["raw_daily_rows"][symbol] = []
    for contract in contracts:
        if report["stopped_reason"]:
            break
        symbol = contract["symbol"]
        progress(f"{contract['name']} {month}: 현재가·종목 정보 조회 ({report['requests'] + 1}/8)")
        report["requests"] += 1
        report["quote_requests"] += 1
        try:
            response = http.fetch_quote(symbol, token)
            report["quotes"][symbol] = parse_quote(response, contract, collected_at=clock())
        except Exception as exc:
            failure = comparison_failure(exc)
            report["quotes"][symbol] = {**failure, "identity_verified": False}
            report["legs"][symbol].update(status="not_checked", reason="contract_identity_unverified")
            if failure.get("http_status") in (401, 403, 429):
                report["stopped_reason"] = "http_authorization_or_rate_limit"
            continue
        if not report["quotes"][symbol].get("identity_verified"):
            report["legs"][symbol].update(reason="contract_identity_unverified")
            continue
        progress(f"{contract['name']} {month}: 과거 일봉 조회 ({report['requests'] + 1}/8)")
        report["requests"] += 1
        report["chart_requests"] += 1
        leg = report["legs"][symbol]
        try:
            records = _read_daily_leg(http, token, symbol, start, end, as_of.date(), leg)
            report["raw_daily_rows"][symbol] = [
                {"symbol": symbol, "date": day.isoformat(), "close": str(close), "volume": volume}
                for day, (close, volume) in sorted(records.items())]
        except Exception as exc:
            failure = comparison_failure(exc)
            leg.update(failure)
            if failure.get("http_status") in (401, 403, 429):
                report["stopped_reason"] = "http_authorization_or_rate_limit"
    try:
        report["analysis"] = analyze_stocks(report["raw_daily_rows"], stocks,
                                            config.index.symbol, as_of=as_of)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        report["analysis"] = {"status": "failed", "reason": "invalid_comparison_data"}
    has_fit = any(item.get("ready") for item in report["analysis"].get(
        "all_available", {}).get("fits", {}).values())
    all_daily = all(leg["status"] == "available" for leg in report["legs"].values())
    all_quotes = all(quote.get("status") == "available" for quote in report["quotes"].values())
    report["status"] = ("success" if has_fit and all_daily and all_quotes else
                        "partial" if any(report["raw_daily_rows"].values()) else "failed")
    return finish()


def comparison_summary(report):
    analysis = report.get("analysis") or {}
    windows = dict(analysis.get("windows", {}))
    if analysis.get("all_available"):
        windows["all_available"] = analysis["all_available"]
    compact = {}
    for label, window in windows.items():
        compact[label] = {key: window.get(key) for key in (
            "status", "samples", "available_samples", "first_price_date", "last_price_date")}
        compact[label]["fits"] = {
            stock["name"]: {key: window.get("fits", {}).get(stock["symbol"], {}).get(key)
                            for key in ("ready", "beta", "r_squared", "reason")}
            for stock in report.get("stocks", [])}
    liquidity = {}
    for contract in [*report.get("stocks", []), report.get("index", {})]:
        if not contract.get("symbol"):
            continue
        symbol = contract["symbol"]
        quote = report.get("quotes", {}).get(symbol, {})
        instrument = analysis.get("instruments", {}).get(symbol, {})
        liquidity[contract["name"]] = {
            "symbol": symbol, "quote_status": quote.get("status", "not_checked"),
            "collected_at": quote.get("collected_at"),
            "volume": quote.get("volume"), "open_interest": quote.get("open_interest"),
            "bid_ask_spread_bps": quote.get("bid_ask_spread_bps"),
            "median_daily_volume": instrument.get("median_daily_volume"),
            "volume_sample_count": instrument.get("volume_sample_count"),
            "daily_status": report.get("legs", {}).get(symbol, {}).get("status"),
        }
    discovery = dict(report.get("discovery", {}))
    # 성공 시 콘솔은 간략히 유지하고, 실패한 경우 이름 형식 확인 자료를 함께 보여 준다.
    if discovery.get("status") == "available":
        discovery.pop("master_fields", None)
    return {
        "mode": report["mode"], "availability_status": report["status"],
        "contract_month": report.get("contract_month"),
        "requests": report.get("requests", 0), "master_requests": report.get("master_requests", 0),
        "stopped_reason": report.get("stopped_reason"),
        "discovery": discovery,
        "common_return_samples": analysis.get("common_return_samples", 0),
        "windows": compact, "liquidity": liquidity,
        "failures": {symbol: {kind: value for kind, value in (
            ("quote", report.get("quotes", {}).get(symbol, {})),
            ("daily", report.get("legs", {}).get(symbol, {}))) if value.get("reason")}
            for symbol in report.get("legs", {})
            if report["legs"][symbol].get("reason") or report.get("quotes", {}).get(symbol, {}).get("reason")},
        "orders_sent": 0, "fills_generated": 0, "execution_mode": "none",
        "live_configuration_changed": False,
        "report": "stock_comparison_report.json", "table": "stock_comparison.md",
        "notice": report.get("notice"),
    }


def comparison_markdown(report):
    summary = comparison_summary(report)

    def number(value):
        return "미확보" if value is None else f"{value:,.4f}".rstrip("0").rstrip(".")

    lines = ["# 주식선물–미니코스피200 비교", "",
             f"- 수집 시작: {report['as_of']}",
             f"- 비교 월물: {report.get('contract_month')}",
             f"- 수집 상태: {report['status']}",
             "- 같은 날짜쌍의 일별 단순수익률을 절편 포함 회귀로 비교합니다.",
             "- 거래량 0·한 종목 누락 날짜를 건너뛴 수익률은 만들지 않습니다. 거래일 달력은 별도 검증 전입니다.",
             "- 10·20·30·60은 수익률 개수입니다. 연속 자료라면 가격은 각각 한 개 더 필요합니다.", "",
             "| 수익률 표본 | 가격 시작 | 가격 끝 | 종목 | 베타 | R² | 추정 가능 |",
             "| --- | --- | --- | --- | ---: | ---: | --- |"]
    for label, window in summary["windows"].items():
        title = f"전체 {window.get('samples', 0)}개" if label == "all_available" else f"{label}개"
        for name, fit in window["fits"].items():
            lines.append(f"| {title} | {window.get('first_price_date') or '—'} | "
                         f"{window.get('last_price_date') or '—'} | {name} | "
                         f"{number(fit['beta'])} | {number(fit['r_squared'])} | "
                         f"{'예' if fit['ready'] else '아니요'} |")
    lines += ["", "| 종목 | 종목코드 | 조회 시 누적 거래량 | 공통 최근 최대 20일 거래량 중앙값 | 호가 차이(bp) |",
              "| --- | --- | ---: | ---: | ---: |"]
    for name, row in summary["liquidity"].items():
        lines.append(f"| {name} | {row['symbol']} | {number(row['volume'])} | "
                     f"{number(row['median_daily_volume'])} | {number(row['bid_ask_spread_bps'])} |")
    lines += ["", "현재가는 순차로 조회한 스냅샷입니다. 거래소 갱신시각·호가 잔량·실제 체결은 확인하지 않았습니다.",
              "거래량은 계약 수이며 종목별 가격·승수가 달라 거래대금과 같지 않습니다. 호가 차이는 (매도호가−매수호가)/중간가격×10,000입니다.",
              "", "R²가 높으면 이 표본에서 지수로 설명되는 변동이 많다는 뜻입니다. 당일 스프레드 수렴이나 수익을 보장하지 않습니다.",
              "60개 표본이 부족한 경우 추정 불가로 표시합니다. 전체 가용 표본의 탐색 추정은 별도로 남깁니다.",
              "일봉 첫 페이지만 조회했고 다른 월물로 연결하지 않았습니다. 만기 이후에는 새 월물로 자료·유동성을 다시 확인해야 합니다.",
              "기존 실시간 엔진의 베타·임계치·선택 종목 설정은 변경하지 않았습니다. 다음 단계는 적합한 후보의 장중 수렴·비용·정수 계약 헤지 검증입니다.", ""]
    if summary.get("stopped_reason"):
        lines += [f"중단 사유: `{summary['stopped_reason']}`", ""]
    return "\n".join(lines)
