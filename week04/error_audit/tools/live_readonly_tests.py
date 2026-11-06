"""Approved read-only DEMO tests (T-01..T-16). No order endpoint is ever called.

Credentials: ~/NHFutures/config/config.yaml (paper.domestic / paper.overseas). Values are never
printed or written. Every response is sanitised (account no/name, order id, IP, tokens masked)
before being saved under evidence/live_readonly_<stamp>/.

Rate: one request at a time, >= 0.7 s between calls (<= ~1.4 req/s, below the 10/s quote and
account limits and the 3/s auth limit). Token issuance: 2 calls.
"""
import datetime
import json
import pathlib
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = "https://apidemo.futures.co.kr"
WS_HOST = "wss://apidemo.futures.co.kr"
OUT = pathlib.Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
GAP = 0.7
MASK_KEYS = {"occurs1_ac_no", "occurs1_ac_nm", "ac_no", "ac_nm", "occurs1_ord_id", "occurs1_user_ip_addr", "occurs1_ip_addr", "occurs1_user_id",
             "access_token", "access_key", "appkey", "appsecret", "occurs1_mac_addr", "occurs1_cust_nm", "session_token", "action_acnt", "action_sym"}
# note: action_sym is masked because the O1 subscription echo carries the user id in that field
IP_RE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
LOG = []
_last = [0.0]


def sanitise(o):
    if isinstance(o, dict):
        return {k: ("***MASKED***" if k in MASK_KEYS and o[k] not in (None, "") else sanitise(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [sanitise(x) for x in o]
    if isinstance(o, str):
        return IP_RE.sub("***.***.***.***", o)
    return o


def load_keys():
    cfg = pathlib.Path.home() / "NHFutures" / "config" / "config.yaml"
    txt = cfg.read_text(encoding="utf-8")
    keys = {}
    section = None
    market = None
    for line in txt.splitlines():
        s = line.rstrip()
        if not s.strip() or s.strip().startswith("#"):
            continue
        indent = len(s) - len(s.lstrip())
        k, _, v = s.strip().partition(":")
        v = v.strip().strip("'\"")
        if indent == 0:
            section = k
            market = None
        elif indent == 2 and section == "paper":
            market = k
        elif indent == 4 and section == "paper" and market:
            keys.setdefault(market, {})[k] = v
    return keys


def pace():
    wait = GAP - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.monotonic()


def http(method, path, body=None, headers=None, form=False, test_id=None, note=""):
    pace()
    url = HOST + path
    data = None
    h = {"Accept": "application/json, text/plain, */*"}
    if headers:
        h.update(headers)
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    sent = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status = r.status
            raw = r.read().decode("utf-8", "replace")
            rh = dict(r.headers)
    except urllib.error.HTTPError as e:
        status = e.code
        raw = e.read().decode("utf-8", "replace")
        rh = dict(e.headers)
    except Exception as e:  # network failure: record, never retry orders (none here)
        status = None
        raw = f"EXCEPTION {type(e).__name__}: {e}"
        rh = {}
    elapsed = round((time.monotonic() - t0) * 1000, 1)
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = None
    rec = {"test_id": test_id, "note": note, "method": method, "path": path, "request": sanitise(body) if not form else "<form: grant_type/appkey/appsecret>",
           "request_headers": {k: ("Bearer ***" if k == "Authorization" else v) for k, v in h.items()}, "sent_at": sent, "elapsed_ms": elapsed, "http_status": status,
           "response_headers": {k: v for k, v in rh.items() if k.lower() in ("content-type", "date", "content-length")},
           "response": sanitise(parsed) if parsed is not None else sanitise(raw[:2000])}
    LOG.append(rec)
    print(f"{test_id or '-':6} {method} {path} -> {status} {elapsed}ms {note}")
    return status, parsed if parsed is not None else raw


def token(market, keys):
    st, body = http("POST", "/auth-service/v1/token", {"grant_type": "client_credentials", "appkey": keys[market]["app_key"], "appsecret": keys[market]["app_secret"]}, form=True, test_id="AUTH", note=market)
    if st != 200 or not isinstance(body, dict) or "access_token" not in body:
        raise SystemExit(f"token failed for {market}: {st}")
    return body["access_token"], {k: v for k, v in body.items() if k != "access_token"}


def main():
    keys = load_keys()
    dom_tok, dom_meta = token("domestic", keys)
    ovs_tok, ovs_meta = token("overseas", keys)
    LOG.append({"test_id": "AUTH-META", "domestic": dom_meta, "overseas": ovs_meta})
    D = {"Authorization": f"Bearer {dom_tok}"}
    O = {"Authorization": f"Bearer {ovs_tok}"}
    P = "/trade/v1/overseas/price"

    def icc(*pairs):
        return {"Iccurs1": [{"iccurs1_exch_cd": e, "iccurs1_sym": s} for e, s in pairs]}

    # ---- section 4: Iccurs1 axis (overseas, quote limit) ----
    http("POST", P, icc(("FCME", "MESZ26")), O, test_id="T-01", note="valid 1, array")
    http("POST", P, {"Iccurs1": {"iccurs1_exch_cd": "FCME", "iccurs1_sym": "MESZ26"}}, O, test_id="T-01b", note="valid 1, OBJECT (SDK form)")
    http("POST", P, icc(("FCME", "MESZ26"), ("FCME", "MNQZ26")), O, test_id="T-02", note="valid 2 same exchange")
    http("POST", P, icc(("FCME", "MESZ26"), ("FCME", "MNQZ26"), ("FCME", "MCLZ26")), O, test_id="T-03", note="valid 3")
    http("POST", P, icc(("FCME", "MESZ26"), ("FSGX", "FCHX26")), O, test_id="T-04", note="two exchanges")
    http("POST", P, icc(("FCME", "MNQZ26"), ("FCME", "MESZ26")), O, test_id="T-05x", note="order swapped")
    http("POST", P, icc(("FCME", "MESZ26"), ("FCME", "MESZ26")), O, test_id="T-06x", note="duplicate symbol")
    http("POST", P, icc(("FCME", "MESZ26"), ("FCME", "XXXX99")), O, test_id="T-07x", note="valid + invalid")
    body = icc(("FCME", "MESZ26"), ("FCME", "MNQZ26"))
    body["nrec"] = "2"
    http("POST", P, body, O, test_id="T-08", note="2 valid + nrec=2")
    # ---- T-06 domestic chart-minute pagination end ----
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y%m%d")
    st, b = http("POST", "/trade/v1/domestic/chart-minute", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": today, "inq_ed_dt": today, "strt_tm": "084500", "ed_tm": "235959", "req_qty": "9999", "dcnt": "1", "cidx_yn": "0", "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}, D, test_id="T-06", note="full day, first page")
    if isinstance(b, dict) and b.get("nxt_key"):
        http("POST", "/trade/v1/domestic/chart-minute", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": today, "inq_ed_dt": today, "strt_tm": "084500", "ed_tm": "235959", "req_qty": "9999", "dcnt": "1", "cidx_yn": "0", "nxt_key": b["nxt_key"], "fut_cidx_exp_mod": "0"}, D, test_id="T-06", note="re-request with returned nxt_key=" + b["nxt_key"])
    # ---- T-07 order history across days ----
    http("POST", "/trade/v1/domestic/order-history", {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "0", "ord_div_cd": "0", "nxt_key": ""}, D, test_id="T-07", note="today; last DEMO orders were 2026-10-30")
    http("POST", "/trade/v1/overseas/order-history", {"nxt_key": "", "inq_div": "0", "prd_cd": "", "trd_div_cd": "0"}, O, test_id="T-07", note="overseas; last DEMO orders were 2026-11-02")
    # ---- T-09 month high after close ----
    for sym in ("A676C000", "A656C000"):
        http("POST", "/trade/v1/domestic/price", {"sym": sym}, D, test_id="T-09", note="after 15:45 close")
    # ---- T-10 missing Authorization ----
    http("POST", "/trade/v1/domestic/price", {"sym": "A676C000"}, None, test_id="T-10", note="no Authorization header")
    # ---- T-11 price-bid x3 ----
    for i in range(3):
        http("POST", "/trade/v1/domestic/price-bid", {"sym": "A676C000", "exch_cd": "KSP"}, D, test_id="T-11", note=f"normal request {i+1}/3 (market closed)")
    # ---- T-13 market operations ----
    http("POST", "/trade/v1/overseas/market-operations", {"nxt_key": "", "fut_opt_div_cd": "F", "prd_grp_cd": "FG6", "exch_cd": "CME", "cur_cd": "USD", "prd_cd": "", "prd_nm": ""}, O, test_id="T-13", note="CME energy futures")
    # ---- T-14 overseas orderable quantity (no order) ----
    http("POST", "/trade/v1/overseas/orderable-quantity", {"sym": "MCLZ26", "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""}, O, test_id="T-14", note="market, MCLZ26")
    # ---- T-15 domestic product detail + orderable quantity ----
    http("POST", "/trade/v1/domestic/product-detail", {}, D, test_id="T-15", note="all products")
    http("POST", "/trade/v1/domestic/orderable-quantity", {"ord_sts": "1", "sym": "A676C000", "trd_div": "1", "ord_pric": "107.50"}, D, test_id="T-15", note="10KTB buy at 107.50 (public fields only, no rt_tp)")
    http("POST", "/trade/v1/domestic/deposit", {"biz_dt": today}, D, test_id="T-15", note="domestic deposit today")
    # ---- T-16 overseas deposit ----
    http("POST", "/trade/v1/overseas/deposit", {"biz_dt": today, "cur_cd": "USD", "cvs_div": "1"}, O, test_id="T-16", note="USD individual")
    http("POST", "/trade/v1/overseas/deposit", {"biz_dt": today, "cur_cd": "USD", "cvs_div": "2"}, O, test_id="T-16", note="USD converted")
    http("POST", "/trade/v1/overseas/product-detail", {"nxt_key": "", "fut_opt_div_cd": "F", "prd_grp_cd": "FG6", "exch_cd": "CME", "cur_cd": "USD", "sett_cd": "", "prd_cd": "", "prd_nm": ""}, O, test_id="T-16", note="overseas product detail (public keys vs hidden margin fields)")
    # ---- T-05 websocket O1_K vs O1 (subscribe only) ----
    try:
        import websockets  # noqa
        ws_test(O, dom_tok, keys)
    except ImportError:
        LOG.append({"test_id": "T-05", "skipped": "websockets library not installed"})
        print("T-05 skipped (no websockets lib)")
    json.dump(LOG, open(OUT / "live_log.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", OUT / "live_log.json", "calls:", sum(1 for r in LOG if "path" in r))


def ws_test(O, dom_tok, keys):
    import asyncio
    import websockets
    st, b = http("GET", "/permission/v1/web-socket-key", None, {"Authorization": f"Bearer {dom_tok}"}, test_id="T-05", note="websocket key (domestic)")
    if st != 200 or not isinstance(b, dict) or "access_key" not in b:
        LOG.append({"test_id": "T-05", "skipped": f"no access_key ({st})"})
        return
    key = b["access_key"]

    async def run():
        msgs = []
        async with websockets.connect(f"{WS_HOST}/trade/ws-stream?access_key={key}", open_timeout=15) as ws:
            async def send(obj, label):
                await ws.send(json.dumps(obj))
                try:
                    r = await asyncio.wait_for(ws.recv(), timeout=8)
                except asyncio.TimeoutError:
                    r = None
                msgs.append({"sent": sanitise(obj), "label": label, "recv": sanitise(json.loads(r)) if r else None})
            await send({"header": {"api_ver": "1", "action": "0"}, "body": {"action_code": "session_init", "session_token": dom_tok}}, "session_init")
            await send({"header": {"api_ver": "1", "action": "A"}, "body": {"action_code": "O1_K"}}, "subscribe O1_K")
            await send({"header": {"api_ver": "1", "action": "D"}, "body": {"action_code": "O1_K"}}, "unsubscribe O1_K")
            await send({"header": {"api_ver": "1", "action": "A"}, "body": {"action_code": "O1"}}, "subscribe O1")
            await send({"header": {"api_ver": "1", "action": "D"}, "body": {"action_code": "O1"}}, "unsubscribe O1")
        return msgs
    try:
        msgs = asyncio.run(run())
        LOG.append({"test_id": "T-05", "websocket": msgs})
        for m in msgs:
            print("T-05", m["label"], "->", json.dumps(m["recv"], ensure_ascii=False)[:200])
    except Exception as e:
        LOG.append({"test_id": "T-05", "error": f"{type(e).__name__}: {e}"})
        print("T-05 error", type(e).__name__, e)


if __name__ == "__main__":
    main()
