"""삼성전자·미니코스피의 두 월물을 읽기 전용 스냅샷으로 비교한다."""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from urllib import request
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "trading" / "Opportunity Engine"))

from opportunity.app_token import AppTokenSessionProvider
from opportunity.diagnostics import DiagnosticFailure, JSON_LIMIT, MINI_PATH, ReadOnlyHTTP, _json_object, _market_rows
from opportunity.environment import load_live_environment
from opportunity.models import EngineConfig, KST
from opportunity.nh_websocket import DEMO_HTTP
from opportunity.stock_comparison import comparison_failure
from opportunity.stock_comparison_market import (PRICE_PATH, _INDEX_NAME, _SYMBOL, _compact,
    _expiry, _month, _number, discover_stock_contracts, parse_quote)


class MonthComparisonHTTP(ReadOnlyHTTP):
    """공개 마스터·고정 미니 목록·검증된 네 계약의 현재가만 허용한다."""
    def __init__(self, *, clock=time.monotonic, sleep=time.sleep):
        super().__init__(timeout=10)
        self._clock, self._sleep = clock, sleep
        self._last_started = None
        self.symbols = frozenset()

    def _read(self, req, limit):
        current = self._clock()
        if self._last_started is not None:
            wait = 1 - (current - self._last_started)
            if wait > 0:
                self._sleep(wait)
        self._last_started = self._clock()
        return super()._read(req, limit)

    def allow_contracts(self, contracts):
        symbols = [item["symbol"] for item in contracts]
        if len(symbols) != 4 or len(set(symbols)) != 4 or any(not _SYMBOL.fullmatch(s) for s in symbols):
            raise DiagnosticFailure("comparison_symbols_not_allowed")
        self.symbols = frozenset(symbols)

    def fetch_quote(self, symbol, token):
        if symbol not in self.symbols or not isinstance(token, str) or not token.strip():
            raise DiagnosticFailure("request_not_allowed")
        req = request.Request(DEMO_HTTP + PRICE_PATH, data=json.dumps({"sym": symbol}).encode(),
            headers={"Accept": "application/json", "Content-Type": "application/json",
                     "Authorization": "Bearer " + token}, method="POST")
        return _json_object(self._read(req, JSON_LIMIT))


def _months(values):
    if len(values) != 2 or len(set(values)) != 2:
        raise ValueError("서로 다른 두 계약월이 필요합니다.")
    for value in values:
        _month(value)
    return tuple(sorted(values))


def discover_contracts(master, mini_response, months, config):
    """코드를 추측하지 않고 공식 마스터·미니 목록과 설정을 대조한다."""
    if (config.stock.underlying_name != "삼성전자" and "삼성전자" not in config.stock.name
            or config.stock.multiplier != 10 or config.index.multiplier != 50000
            or config.index.tick_size != 0.02):
        raise DiagnosticFailure("comparison_config_product_mismatch")
    rows, _ = _market_rows(mini_response)
    contracts = []
    for month in months:
        compact_month = _month(month)
        stock = next(item for item in discover_stock_contracts(master, month) if item["name"] == "삼성전자")
        matches = []
        for row in rows:
            label = _INDEX_NAME.fullmatch(_compact(row.get("occurs1_sym_nm")))
            if label is None or label[1] != compact_month:
                continue
            symbol = row.get("occurs1_sym_exch")
            expiry = _expiry(row.get("occurs1_lst_trd_dt"))
            expiration_label = row.get("occurs1_exp_mon")
            allowed_labels = (compact_month, compact_month[2:4] + "/" + compact_month[4:])
            if (not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) or not symbol.startswith("A05")
                    or expiration_label not in allowed_labels
                    or expiry.strftime("%Y%m") != compact_month
                    or label[2] is not None and _number(label[2], positive=True) != 50000):
                raise DiagnosticFailure("comparison_mini_identity_mismatch")
            matches.append({"name": "미니코스피200", "symbol": symbol, "kind": "index",
                "contract_month": month, "expiry_date": expiry.isoformat(), "multiplier": 50000})
        if len(matches) != 1:
            raise DiagnosticFailure("comparison_mini_contract_missing_or_ambiguous")
        mini = matches[0]
        if mini["expiry_date"] != stock["expiry_date"]:
            raise DiagnosticFailure("comparison_pair_expiry_mismatch")
        if month == config.stock.contract_month and stock["symbol"] != config.stock.symbol:
            raise DiagnosticFailure("comparison_configured_stock_mismatch")
        if month == config.index.contract_month and mini["symbol"] != config.index.symbol:
            raise DiagnosticFailure("comparison_configured_index_mismatch")
        contracts.extend([dict(stock, kind="stock"), mini])
    if len({item["symbol"] for item in contracts}) != 4:
        raise DiagnosticFailure("comparison_contracts_not_unique")
    return contracts


def _quote_metrics(raw, contract, config, collected_at):
    quote = parse_quote(raw, contract, collected_at=collected_at)
    for target, key in (("bid_quantity", "bid_qty"), ("ask_quantity", "ask_qty")):
        value = _number(raw.get(key), integer=True)
        quote[target] = None if value is None or value < 0 else int(value)
        if value is None or value < 0:
            quote["quality_flags"].append(target + "_missing_or_invalid")
    bid, ask = quote["bid_price"], quote["ask_price"]
    spread = ask - bid if bid is not None and ask is not None and ask > bid else None
    instrument = config.stock if contract["kind"] == "stock" else config.index
    instrument = replace(instrument, tick_rule="krx_stock_futures") if contract["kind"] == "stock" else instrument
    quote.update(bid_ask_spread=spread, spread_ticks=None, spread_cost_per_contract_krw=None)
    if spread is not None:
        quote["spread_cost_per_contract_krw"] = round(spread * instrument.multiplier, 8)
        bid_tick, ask_tick = instrument.tick_at(bid), instrument.tick_at(ask)
        if bid_tick == ask_tick and bid_tick is not None:
            quote["spread_ticks"] = round(spread / bid_tick, 8)
        else:
            quote["quality_flags"].append("cross_price_tier_tick_count_not_computed")
    quote["metrics_complete"] = all(quote[key] is not None for key in
        ("volume", "open_interest", "bid_price", "ask_price", "multiplier", "bid_ask_spread"))
    return quote


def _comparisons(quotes, contracts, months):
    result = {}
    for kind in ("stock", "index"):
        entries = {c["contract_month"]: quotes.get(c["symbol"]) for c in contracts if c["kind"] == kind}
        first, second = entries.get(months[0]), entries.get(months[1])
        ratios = {}
        for metric in ("volume", "open_interest", "bid_ask_spread_bps"):
            a, b = (first or {}).get(metric), (second or {}).get(metric)
            ratios[metric] = b / a if a is not None and b is not None and a > 0 else None
        result[kind] = {"months": entries, "ratio_second_to_first": ratios}
    return result


def collect(config, token, months, *, http=None, clock=None):
    months = _months(months)
    http = http if http is not None else MonthComparisonHTTP()
    clock = clock or (lambda: datetime.now(KST))
    began = clock()
    report = {"mode": "domestic_demo_contract_month_comparison", "months": list(months),
        "started_at": began.isoformat(), "success": False, "stage": "stock_master", "requests_attempted": 0,
        "max_requests": 6, "contracts": [], "quotes": {}, "comparisons": {},
        "orders_sent": 0, "broker_account_queries": 0, "llm_calls": 0,
        "execution_allowed": False, "live_configuration_changed": False,
        "freshness_verified": False,
        "notice": "짧은 구간에서 순서대로 조회한 REST 스냅샷입니다. 거래소 호가 시각·체결 가능성은 검증하지 않으며 월물을 자동 선택하지 않습니다."}
    try:
        report["requests_attempted"] += 1
        master = http.master()
        report["stage"] = "mini_contract_list"
        report["requests_attempted"] += 1
        mini = http.market(MINI_PATH, {"prd": "05"}, token)
        contracts = discover_contracts(master, mini, months, config)
        report["contracts"] = contracts
        http.allow_contracts(contracts)
        for contract in contracts:
            report["stage"] = "price"
            report["requests_attempted"] += 1
            raw = http.fetch_quote(contract["symbol"], token)
            report["quotes"][contract["symbol"]] = _quote_metrics(raw, contract, config, clock())
        report["success"] = all(q["metrics_complete"] for q in report["quotes"].values())
        report["reason"] = "comparison_collected" if report["success"] else "liquidity_fields_incomplete"
    except Exception as exc:
        report["failure"] = comparison_failure(exc)
        report["reason"] = "comparison_failed"
    report["comparisons"] = _comparisons(report["quotes"], report["contracts"], months)
    ended = clock()
    report.update(completed_at=ended.isoformat(), collection_span_seconds=max(0, (ended-began).total_seconds()))
    return report


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="삼성전자·미니코스피 두 월물의 조회 전용 유동성 비교")
    parser.add_argument("--use-app-token", action="store_true", required=True, help="앱의 국내 DEMO 토큰만 읽음. 자동 발급 없음")
    parser.add_argument("--config", default=str(BASE / "trading" / "Opportunity Engine" / "config.local.json"))
    parser.add_argument("--env-file", default=str(BASE / ".env"))
    parser.add_argument("--months", nargs=2, default=("2026-11", "2026-12"), metavar="YYYY-MM")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        args.months = _months(args.months)
    except (ValueError, DiagnosticFailure):
        parser.error("--months에는 서로 다른 YYYY-MM 계약월 두 개가 필요합니다.")
    return args


def main(argv=None):
    args = arguments(argv)
    output = Path(args.output).resolve() if args.output else BASE / "results" / (
        "month_compare_" + datetime.now(KST).strftime("%m%d_%H%M%S_") + uuid4().hex[:6])
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(json.dumps({"success": False, "reason": "new_output_directory_required",
                          "error_type": type(exc).__name__}, ensure_ascii=False))
        return 2
    try:
        config = EngineConfig.from_dict(json.loads(Path(args.config).read_text(encoding="utf-8-sig")))
        credentials = load_live_environment(BASE / ".env", env_file=args.env_file)
        provider = AppTokenSessionProvider(credentials, clock=lambda: datetime.now(KST))
        token = provider.get_access_token()
        report = collect(config, token, args.months)
        report["authentication"] = provider.authentication_metadata
    except Exception as exc:
        report = {"success": False, "reason": "comparison_setup_failed", "error_type": type(exc).__name__,
                  "orders_sent": 0, "llm_calls": 0, "execution_allowed": False, "live_configuration_changed": False}
    report["output"] = str(output)
    try:
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        report.update(success=False, reason="report_write_failed", error_type=type(exc).__name__)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
