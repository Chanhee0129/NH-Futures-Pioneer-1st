"""Recorded-response adapter and capability catalogue.

Selected DEMO capabilities were observed on 2026-11-02 through execution.nh_demo.
This recorded-response interface still blocks autonomous live strategy execution;
Shadow minute-bar semantics have observed evidence; multi-fill execution IDs and
autonomous strategy execution remain unverified. No REAL orders exist.
"""
from ..common import finite
from .http import ReadError

CATALOG={
 "token":{"path":"/auth-service/v1/token","method":"POST form","limit_rps":3,
          "request":["grant_type","appkey","appsecret"],"response":["access_token","token_type"]},
 "price":{"path":"/trade/v1/overseas/price","method":"POST","limit_rps":10,
          "request":["Iccurs1[].iccurs1_exch_cd","Iccurs1[].iccurs1_sym"],
          "response":["Occurs1[].occurs1_sym","Occurs1[].occurs1_last_pric"]},
 "book":{"path":"/trade/v1/overseas/bid-price","method":"POST","limit_rps":10,
         "request":["exch_cd","sym"],"response":["sym","bid_pric_1","ask_pric_1","qt_rcv_tm"]},
 "bars":{"path":"/trade/v1/overseas/chart-minute","method":"POST","limit_rps":10,
         "request":["exch_cd","sym","inq_strt_dt","inq_ed_dt","strt_tm","ed_tm","req_qty","dcnt","cidx_yn","nxt_key"],
         "response":["Occurs1"],"timestamp_semantics":"NOT VERIFIED"},
 "product":{"path":"/trade/v1/overseas/product-detail","method":"POST","limit_rps":10,
            "request":["nxt_key","fut_opt_div_cd","prd_grp_cd","exch_cd","cur_cd","sett_cd","prd_cd","prd_nm"],"response":["Occurs1; detailed fields NOT VERIFIED"]},
 "session":{"path":"/trade/v1/overseas/market-operations","method":"POST","limit_rps":10,
            "request":["nxt_key","fut_opt_div_cd","prd_grp_cd","exch_cd","cur_cd","prd_cd","prd_nm"],"response":["Occurs1; session permission NOT VERIFIED"]},
 "expiry":{"path":"/trade/v1/overseas/product-expiry","method":"POST","limit_rps":10,
           "request":["nxt_key","rem_dy","sym","fut_opt_div_cd"],"response":["Occurs1"]},
 "orderable":{"path":"/trade/v1/overseas/orderable-quantity","method":"POST","limit_rps":10,
              "request":["sym","glb_ord_tp_cd","ord_pric","stop_pric"],"response":["NOT VERIFIED"]},
 "order":{"path":"/trade/v1/overseas/order","method":"POST","limit_rps":5,
          "request":["qt_div_cd","sym","trd_div_cd","glb_ord_tp_cd","ord_qty","ord_pric","stop_pric","org_ord_no"],
          "response":["ord_no","err_cd","err_msg"],"enabled":False},
 "orders":{"path":"/trade/v1/overseas/order-history","method":"POST","limit_rps":10,
           "request":["inq_div","trd_div_cd","prd_cd","nxt_key"],
           "response":["Occurs1[].occurs1_ord_no","Occurs1[].occurs1_exec_qty",
                       "Occurs1[].occurs1_exec_pric","Occurs1[].occurs1_ord_avg_pric"]},
 "positions":{"path":"/trade/v1/overseas/open-interest","method":"POST","limit_rps":10,
              "request":["nxt_key"],"response":["Occurs1"]},
}
for spec in CATALOG.values():
    spec.update({"verification":"LOCAL_REFERENCE_ONLY","demo_support":"NOT VERIFIED",
                 "tr_id":"not present in local reference","auth":"Bearer (token excepted)"})
    spec['request_reference'] = 'https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md'
    spec['request_status'] = 'OFFICIAL_SDK_FIELDS_REVIEWED'
    spec['response_status'] = 'LOCAL_REFERENCE_ONLY_NOT_LIVE_VERIFIED'

for kind in ('token', 'price', 'book', 'session', 'orderable', 'orders', 'positions'):
    CATALOG[kind].update(verification='VERIFIED_DEMO_OBSERVATION_2026_11_02',
        demo_support='VERIFIED_SELECTED_REQUESTS',
        response_status='ACTUAL_DEMO_RESPONSE_OBSERVED',
        evidence='results/demo_roundtrip_20261102/run_manifest.json')
CATALOG['order'].update(verification='VERIFIED_DEMO_MES_ONE_CONTRACT_ROUNDTRIP',
    demo_support='VERIFIED_MARKET_ENTRY_AND_EXIT_ONLY',
    response_status='ACTUAL_DEMO_ACK_AND_SINGLE_UNIT_FILL_OBSERVED',
    evidence='results/demo_roundtrip_20261102/run_manifest.json',
    note='Explicit demo-roundtrip command only; autonomous EIST, cancellation and STOP/OCO remain unverified.')
CATALOG['bars'].update(verification='VERIFIED_DEMO_READ_SHADOW_CLOCK_OBSERVED',
    demo_support='VERIFIED_MES_MNQ_1MIN_READ_2026_11_02',
    response_status='ACTUAL_DEMO_RESPONSE_OBSERVED',
    timestamp_semantics='OBSERVED_START_KST_FOR_CAPTURED_DEMO_1MIN_FEED',
    evidence='results/election_shadow_20261102/bar_semantics.json',
    note='Use NHReadFeed with prior calibration evidence; generic autonomous adapter remains blocked. Blank response sym is bound to the single-symbol request.')

# Current assignment is crude oil. Historical MES proof is not MCL fill evidence.
for kind in ('token','book','session','orderable','bars'):
    CATALOG[kind].update(verification='VERIFIED_MCL_DEMO_READ_2026_11_02',
        demo_support='OBSERVED_READ_ONLY_MCL', evidence='results/commodity_oil_20261102/read_validation.json')
CATALOG['bars'].update(timestamp_semantics='NOT_VERIFIED_MCL_CURRENT_BAR_UPDATES_DELAYED',
    evidence='results/commodity_oil_20261102/bar_semantics.json',
    note='MCL minute responses observed; strict calibration failed on delayed/missing current-minute rows. Do not reuse MES/MNQ clock evidence or relax freshness limits.')
CATALOG['order'].update(verification='NOT_VERIFIED_MCL_FILLS',demo_support='MCL_ORDER_NOT_EXECUTED',
    response_status='MCL_FILL_RESPONSE_NOT_OBSERVED',evidence=None,
    legacy_MES_evidence='results/demo_roundtrip_20261102/run_manifest.json',
    note='Only MCLZ26 may use the network order transport. Index order transport is disabled. MCL fills and protection/cancel orders remain unverified.')

def verify_instrument(symbol, row):
    from ..instruments import SPECS
    expected=tuple(SPECS[symbol][k] for k in ('multiplier','tick','tick_value'))
    if row.get("status")!="VERIFIED" or not row.get("nh_symbol") or not row.get("evidence_sha256"):
        raise ReadError("nh_symbol_not_verified")
    if row.get("contract_month")!="2026-12" or row.get("currency")!="USD":
        raise ReadError("contract_month_or_currency_mismatch")
    if tuple(row.get(k) for k in ("multiplier","tick","tick_value"))!=expected:
        raise ReadError("nh_contract_spec_mismatch")
    return row["nh_symbol"]

class NHOverseas:
    def __init__(self,transport=None):
        # transport is dependency injection for offline tests only.
        self.transport=transport
    def read(self,kind,payload):
        if kind not in {"price","book","bars","product","session","expiry","orderable","orders","positions"}:
            raise ReadError("not_a_read_api")
        if self.transport is None:
            raise ReadError("NH_LIVE_BLOCKED_official_spec_and_connection_unverified")
        return self.transport(kind,payload)
    def normalize_book(self,raw,*,symbol,metadata,received_at,observed_at):
        code=verify_instrument(symbol,metadata)
        if raw.get("sym")!=code:
            raise ReadError("wrong_nh_symbol")
        if not metadata.get("timestamp_semantics_verified"):
            raise ReadError("nh_timestamp_semantics_not_verified")
        return {"kind":"quote","symbol":symbol,"nh_symbol":code,"received_at":received_at,
                "observed_at":observed_at,"bid":float(raw["bid_pric_1"]),
                "ask":float(raw["ask_pric_1"]),"session_open":False,
                "source":"NH_RECORDED_RESPONSE","data_kind":"REAL"}
    def normalize_bar(self,*args,**kwargs):
        raise ReadError("NH_BAR_START_END_SEMANTICS_NOT_VERIFIED")
    def execution_records(self,raw):
        # Cumulative quantity + last price does NOT establish individual fills/VWAP.
        raise ReadError("NH_EXECUTION_ID_AND_INCREMENTAL_FILL_SCHEMA_NOT_VERIFIED")
