"""월물 비교의 공개 시세 범위·정체성·인증 실패 경계를 오프라인 검증한다."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from week04.validation import compare_contract_months as module
from opportunity.diagnostics import DiagnosticFailure
from opportunity.models import EngineConfig, KST


MONTHS = ("2026-11", "2026-12")
AT = datetime(2026, 11, 11, 9, 30, tzinfo=KST)
SYMBOLS = {"2026-11": ("A116B000", "A056B000"), "2026-12": ("A116C000", "A056C000")}
EXPIRIES = {"2026-11": "20261112", "2026-12": "20261210"}


def configuration():
    return EngineConfig.from_dict({"stock": {"symbol": SYMBOLS[MONTHS[0]][0], "name": "삼성전자",
        "multiplier": 10, "tick_rule": "krx_stock_futures", "contract_month": "2026-11",
        "expiry_date": "2026-11-12", "underlying_name": "삼성전자"},
        "index": {"symbol": SYMBOLS[MONTHS[0]][1], "name": "미니코스피200", "multiplier": 50000,
        "tick_size": .02, "contract_month": "2026-11", "expiry_date": "2026-11-12"}})


def master_text():
    lines = []
    for month, (symbol, _) in SYMBOLS.items():
        names = (("삼성전자", symbol), ("NAVER", "A566"+symbol[4:]), ("SK하이닉스", "A126"+symbol[4:]))
        for name, code in names:
            row = [""] * 26
            for index, value in {1:"F", 2:"1", 4:EXPIRIES[month], 5:"day", 7:"STKFBASE", 8:code,
                    9:code, 10:name+" F "+month.replace("-", "")+" (10)",
                    11:name+" F "+month.replace("-", "")+" (10)",17:"10",22:code}.items():
                row[index] = value
            lines.append(";".join(row))
    return "\n".join(lines)


class FakeHTTP:
    def __init__(self):
        self.calls = []
        self.master_text = master_text()
        self.mini = {"nrec": 2, "Occurs1": [{"occurs1_sym_nm": "미니코스피 F "+month.replace("-", ""),
            "occurs1_sym_exch": symbols[1], "occurs1_exp_mon": month[2:].replace("-", "/"),
            "occurs1_lst_trd_dt": EXPIRIES[month]} for month, symbols in SYMBOLS.items()]}
        self.quotes = {}
        self.fail_symbol = None
        for month, symbols in SYMBOLS.items():
            for index, symbol in enumerate(symbols):
                self.quotes[symbol] = {"sym_exch": symbol,
                    "sym_nm": ("삼성전자" if index==0 else "미니코스피")+" F "+month.replace("-", ""),
                    "lst_trd_dt": EXPIRIES[month], "mltplr": "10" if index==0 else "50000",
                    "last_pric": "199000" if index==0 else "800", "bid_pric": "198900" if index==0 else "799.98",
                    "ask_pric": "199000" if index==0 else "800", "trd_qty": "1000" if month==MONTHS[0] else "100",
                    "pd_trd_qty": "200", "opint": "300", "bid_qty":"2", "ask_qty":"3",
                    "ignored_secret": "PRIVATE_TOKEN_MUST_NOT_APPEAR"}

    def master(self):
        self.calls.append("master")
        return self.master_text

    def market(self, path, body, token):
        assert path==module.MINI_PATH and body=={"prd":"05"}
        self.calls.append("mini")
        return deepcopy(self.mini)

    def allow_contracts(self, contracts):
        self.allowed = {c["symbol"] for c in contracts}

    def fetch_quote(self, symbol, token):
        assert symbol in self.allowed
        self.calls.append(symbol)
        if symbol==self.fail_symbol:
            raise DiagnosticFailure("http_error", http_status=401, codes={"errorCode":"EGW023"})
        return deepcopy(self.quotes[symbol])


def collect(client):
    return module.collect(configuration(), "PRIVATE_TOKEN_MUST_NOT_APPEAR", MONTHS, http=client, clock=lambda:AT)


def test_comparison_uses_six_readonly_requests_and_safe_projection():
    http=FakeHTTP()
    result=collect(http)
    assert result["success"] is True
    assert result["requests_attempted"]==6 and len(http.calls)==6
    assert http.calls[:2]==["master","mini"]
    assert http.calls[2:]==[symbol for pair in SYMBOLS.values() for symbol in pair]
    assert result["comparisons"]["stock"]["ratio_second_to_first"]["volume"]==.1
    assert result["quotes"]["A116B000"]["spread_ticks"]==1
    assert result["quotes"]["A056B000"]["spread_ticks"]==1
    assert result["quotes"]["A116B000"]["spread_cost_per_contract_krw"]==1000
    assert result["orders_sent"]==result["llm_calls"]==0
    assert result["execution_allowed"] is result["freshness_verified"] is result["live_configuration_changed"] is False
    assert "PRIVATE_TOKEN" not in json.dumps(result)


def test_auth_failure_stops_remaining_quotes_without_retry_and_preserves_prior_snapshot():
    http=FakeHTTP();http.fail_symbol="A056B000"
    result=collect(http)
    assert result["success"] is False
    assert http.calls==["master","mini","A116B000","A056B000"]
    assert set(result["quotes"])=={"A116B000"}
    assert result["failure"]["http_status"]==401
    assert result["comparisons"]["stock"]["months"]["2026-12"] is None


@pytest.mark.parametrize("field,value", [("occurs1_exp_mon","26/10"),
    ("occurs1_lst_trd_dt","20261210"),("occurs1_sym_exch","UNKNOWN")])
def test_discovery_mismatch_prevents_any_quote(field,value):
    http=FakeHTTP();http.mini["Occurs1"][0][field]=value
    result=collect(http)
    assert result["success"] is False and http.calls==["master","mini"]


def test_unavailable_numbers_are_null_and_never_promote_missing_to_zero():
    http=FakeHTTP();http.quotes["A116C000"].pop("opint")
    http.quotes["A116C000"]["bid_qty"]="-1"
    result=collect(http)
    assert not result["success"]
    assert result["quotes"]["A116C000"]["open_interest"] is None
    assert result["quotes"]["A116C000"]["bid_quantity"] is None
    assert result["comparisons"]["stock"]["ratio_second_to_first"]["open_interest"] is None


def test_cross_tier_stock_spread_does_not_use_incorrect_single_tick():
    http=FakeHTTP();http.quotes["A116C000"].update(bid_pric="199900",ask_pric="200500",last_pric="200000")
    result=collect(http)
    assert result["quotes"]["A116C000"]["spread_ticks"] is None
    assert result["quotes"]["A116C000"]["spread_cost_per_contract_krw"]==6000


def test_transport_rejects_unknown_symbols_and_paces_all_requests():
    at=[0.0];waits=[]
    def sleep(seconds):waits.append(seconds);at[0]+=seconds
    transport=module.MonthComparisonHTTP(clock=lambda:at[0],sleep=sleep)
    with pytest.raises(DiagnosticFailure):transport.fetch_quote("A116B000","token")
    with patch.object(module.ReadOnlyHTTP,"_read",return_value=b"{}"):
        transport._read(None,1);transport._read(None,1);transport._read(None,1)
    assert waits==[1,1]


@pytest.mark.parametrize("flags", [[],["--months","2026-11","2026-11"],
    ["--months","2026-13","2026-12"]])
def test_cli_requires_app_token_and_valid_distinct_months(flags):
    argv=flags if not flags else ["--use-app-token",*flags]
    with pytest.raises(SystemExit) as error:module.arguments(argv)
    assert error.value.code==2


def test_existing_output_is_never_overwritten_and_auth_does_not_start(tmp_path):
    with patch.object(module,"AppTokenSessionProvider") as provider:
        assert module.main(["--use-app-token","--output",str(tmp_path)])==2
    provider.assert_not_called()


def test_expired_app_token_stops_before_any_market_request(tmp_path,capsys):
    config=tmp_path/"market.json";config.write_text(json.dumps(configuration().to_dict()),encoding="utf-8")
    with patch.object(module,"load_live_environment",return_value={"NH_ENV":"DEMO"}), \
        patch.object(module,"AppTokenSessionProvider") as provider, patch.object(module,"collect") as fetch:
        provider.return_value.get_access_token.side_effect=ValueError("PRIVATE_TOKEN_MUST_NOT_APPEAR")
        assert module.main(["--use-app-token","--config",str(config),"--output",str(tmp_path/"out")])==1
    fetch.assert_not_called()
    assert "PRIVATE_TOKEN" not in capsys.readouterr().out
