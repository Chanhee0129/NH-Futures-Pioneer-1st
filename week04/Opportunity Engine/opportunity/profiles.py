"""저장한 동일 월물 비교 자료로 단일 주식–시장 설정을 만든다. 통신·주문 없음."""
from dataclasses import replace

from .calibration import build_daily_calibration
from .models import Instrument, finite


STOCK_NAMES = {"samsung": "삼성전자", "hynix": "SK하이닉스", "naver": "NAVER"}


def prepare_stock_config(base, report, stock, now, *, window=20,
                         stock_fee=None, index_fee=None):
    if stock not in STOCK_NAMES:
        raise ValueError("지원하는 종목은 samsung, hynix, naver입니다.")
    matches = [item for item in report.get("stocks", []) if item.get("name") == STOCK_NAMES[stock]]
    if len(matches) != 1:
        raise ValueError("비교 보고서에 선택한 주식선물이 하나 있어야 합니다.")
    item = matches[0]
    quotes = report.get("quotes", {})
    quote = quotes.get(item["symbol"], {})
    index = report.get("index", {})
    index_quote = quotes.get(base.index.symbol, {})
    for data, leg in ((quote, item), (index_quote, index)):
        if data.get("status") != "available" or data.get("identity_verified") is not True:
            raise ValueError("현재가 응답과 교차 확인한 종목 정보가 필요합니다.")
        if any(data.get(key) != leg.get(key) for key in ("symbol", "contract_month", "expiry_date")):
            raise ValueError("비교 보고서의 종목 정보가 일치하지 않습니다.")
    if index.get("symbol") != base.index.symbol:
        raise ValueError("비교 보고서의 지수 종목이 설정과 다릅니다.")
    multiplier = finite(quote.get("multiplier"), "stock_multiplier", positive=True)
    if multiplier != item.get("master_multiplier"):
        raise ValueError("현재가와 종목 마스터의 주식선물 승수가 다릅니다.")
    if base.index.multiplier != index_quote.get("multiplier"):
        raise ValueError("지수선물 승수를 현재가 응답과 먼저 확인해야 합니다.")
    stock_rate = base.stock.fee_rate if stock_fee is None and base.stock.symbol == item["symbol"] else None
    index_rate = base.index.fee_rate if index_fee is None else None
    stock_source = base.stock.fee_source if stock_fee is None and base.stock.symbol == item["symbol"] else None
    index_source = base.index.fee_source if index_fee is None else None
    stock_fee = (base.stock.fee_per_contract if base.stock.symbol == item["symbol"] else None) if stock_fee is None else stock_fee
    index_fee = base.index.fee_per_contract if index_fee is None else index_fee
    instrument = Instrument(symbol=item["symbol"], name=f'{item["name"]} 주식선물 {item["contract_month"]}',
                            underlying_name=item["name"], multiplier=multiplier,
                            tick_rule="krx_stock_futures", fee_per_contract=stock_fee,
                            max_contracts=base.stock.max_contracts,
                            contract_month=item["contract_month"], expiry_date=item["expiry_date"])
    instrument = replace(instrument, tick_size=instrument.tick_at(quote["last_price"]),
                         fee_rate=stock_rate, fee_source=stock_source)
    selected = replace(base, naver=instrument, index=replace(base.index, fee_per_contract=index_fee,
                       fee_rate=index_rate, fee_source=index_source),
                       beta_calibration=None)
    calibration = build_daily_calibration(report, selected, now, window)
    return replace(selected, beta_calibration=calibration)


def public_config(config):
    """배포하는 설정은 stock, 과거 기록과 LLM 내부의 naver 별칭은 계속 지원한다."""
    result = config.to_dict()
    result["stock"] = result.pop("naver")
    return result
