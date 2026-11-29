"""One-request-per-endpoint probe of manager ETF data endpoints (shape discovery). Output: artifacts/audit/manager_probe.json"""
from __future__ import annotations

from etf_flow_lab.data.collectors.http import PoliteFetcher
from etf_flow_lab.settings import ARTIFACTS, write_json

PROBES = [
    ("kiwoom_hold", "POST", "https://www.kiwoometf.com/service/etf/KO02010200MAjax4", {"schGubun1": "0194N0", "startDate": "20261127"}),
    ("kiwoom_price", "POST", "https://www.kiwoometf.com/service/etf/KO02010200MAjax2",
     {"gubun": "price", "schGubun1": "3283", "startDate": "2026-05-27", "endDate": "2026-11-27", "pageNo": "1"}),
    ("kodex_prod", "GET", "https://www.samsungfund.com/api/v1/kodex/product/2ETFV5.do", None),
    ("kodex_pdf", "GET", "https://www.samsungfund.com/api/v1/kodex/product-pdf/2ETFV5.do?gijunYMD=2026.11.27", None),
    ("kodex_price", "GET", "https://www.samsungfund.com/api/v1/kodex/product-price/2ETFV5.do?srchTerm=", None),
    ("tiger_nav", "POST", "https://investments.miraeasset.com/tigeretf/ko/product/search/detail/navAjax.ajax",
     {"ksdFund": "KR70195R0008", "strtDt": "2026.05.27", "endDt": "2026.11.27", "pageIndex": "1", "firstIndex": "0", "listCnt": "200"}),
    ("tiger_pdf", "POST", "https://investments.miraeasset.com/tigeretf/ko/product/search/detail/pdfListAjax.ajax",
     {"ksdFund": "KR70195R0008", "fixDate": "2026.11.27", "listCnt": "100"}),
    ("ace_pdf", "GET", "https://papi.aceetf.co.kr/api/funds/K55101EV7093/pdf?page=1&size=1000&std_dt=20261127", None),
    ("ace_perf", "GET", "https://papi.aceetf.co.kr/api/funds/K55101EV7093/performance", None),
    ("plus_pdf", "GET", "https://www.plusetf.co.kr/api/v1/product/pdf/list?n=006405&page=0&d=20261127&pageSize=50", None),
    ("plus_nav", "GET", "https://www.plusetf.co.kr/api/v1/product/standardPrice/list?n=006405&f=20260527&t=20261127", None),
    ("sol_pdf", "GET", "https://www.soletf.com/api/fund/pdfList?fund_cd=211114&work_dt=20261127", None),
]


def main():
    f = PoliteFetcher()
    out = {}
    for name, method, url, data in PROBES:
        r = f.fetch(url, method=method, data=data)
        text = r.content.decode("utf-8", errors="replace")
        out[name] = {"status": r.status, "content_type": r.content_type, "bytes": len(r.content), "head": text[:2500],
                     "cache": r.path}
        print(f"== {name} {r.status} {r.content_type} {len(r.content)}")
        print(text[:600].replace("\n", " "))
    write_json(ARTIFACTS / "audit" / "manager_probe.json", out)


if __name__ == "__main__":
    main()
