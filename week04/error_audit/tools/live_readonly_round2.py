"""Round-2 read-only DEMO probes (2026-11-06, market hours). No order / revoke endpoint is called.

Covers APIs not exercised in round 1, truncated-page pagination, documented defaults, and the
error-path codes the three error-code documents disagree on. Rate: >= 0.7 s between calls.
Sanitised log -> evidence/live_readonly_round2_<date>/live_log_r2.json

Usage: python -X utf8 live_readonly_round2.py <out_dir>
"""
import asyncio
import datetime
import json
import pathlib
import re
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
             "access_token", "access_key", "appkey", "appsecret", "occurs1_mac_addr", "occurs1_cust_nm", "session_token", "action_acnt"}
IP_RE = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
USERID_RE = re.compile(r"^[a-z][a-z0-9]{3,}$")
LOG = []
_last = [0.0]


def sanitise(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in MASK_KEYS and v not in (None, ""):
                out[k] = "***MASKED***"
            elif k == "action_sym" and isinstance(v, str) and USERID_RE.match(v):
                out[k] = "***MASKED***"
            else:
                out[k] = sanitise(v)
        return out
    if isinstance(o, list):
        return [sanitise(x) for x in o]
    if isinstance(o, str):
        return IP_RE.sub("***.***.***.***", o)
    return o


def load_keys():
    cfg = pathlib.Path.home() / "NHFutures" / "config" / "config.yaml"
    keys = {}
    section = market = None
    for line in cfg.read_text(encoding="utf-8").splitlines():
        s = line.rstrip()
        if not s.strip() or s.strip().startswith("#"):
            continue
        indent = len(s) - len(s.lstrip())
        k, _, v = s.strip().partition(":")
        v = v.strip().strip("'\"")
        if indent == 0:
            section, market = k, None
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


def http(method, path, body=None, headers=None, form=False, raw_body=None, test_id=None, note=""):
    pace()
    url = HOST + path
    h = {"Accept": "application/json, text/plain, */*"}
    if headers:
        h.update(headers)
    data = None
    if raw_body is not None:
        data = raw_body.encode("utf-8")
    elif body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    sent = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status, raw, rh = r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        status, raw, rh = e.code, e.read().decode("utf-8", "replace"), dict(e.headers)
    except Exception as e:
        status, raw, rh = None, f"EXCEPTION {type(e).__name__}: {e}", {}
    elapsed = round((time.monotonic() - t0) * 1000, 1)
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = None
    rec = {"test_id": test_id, "note": note, "method": method, "path": path,
           "request": (sanitise(body) if not form else "<form: masked>") if raw_body is None else raw_body[:200],
           "request_headers": {k: ("Bearer ***" if k == "Authorization" else v) for k, v in h.items()}, "sent_at": sent, "elapsed_ms": elapsed, "http_status": status,
           "response_headers": {k: v for k, v in rh.items() if k.lower() in ("content-type", "date", "content-length")},
           "response": sanitise(parsed) if parsed is not None else sanitise(raw[:2000])}
    LOG.append(rec)
    print(f"{test_id or '-':7} {method} {path} -> {status} {elapsed}ms {note}")
    return status, parsed if parsed is not None else raw


def token(market, keys):
    st, body = http("POST", "/auth-service/v1/token", {"grant_type": "client_credentials", "appkey": keys[market]["app_key"], "appsecret": keys[market]["app_secret"]}, form=True, test_id="AUTH", note=market)
    if st != 200 or not isinstance(body, dict) or "access_token" not in body:
        raise SystemExit(f"token failed for {market}: {st}")
    return body["access_token"]


async def ws_capture(ws_key, session_token, subs, seconds, label):
    import websockets
    msgs = []
    try:
        async with websockets.connect(f"{WS_HOST}/trade/ws-stream?access_key={ws_key}", open_timeout=15) as ws:
            await ws.send(json.dumps({"header": {"api_ver": "1", "action": "0"}, "body": {"action_code": "session_init", "session_token": session_token}}))
            msgs.append({"label": "session_init", "recv": sanitise(json.loads(await asyncio.wait_for(ws.recv(), timeout=8)))})
            for code, sym in subs:
                await ws.send(json.dumps({"header": {"api_ver": "1", "action": "A"}, "body": {"action_code": code, "action_sym": sym}}))
            end = time.monotonic() + seconds
            n = 0
            while time.monotonic() < end and n < 40:
                try:
                    r = await asyncio.wait_for(ws.recv(), timeout=max(0.5, end - time.monotonic()))
                except asyncio.TimeoutError:
                    break
                try:
                    j = json.loads(r)
                except Exception:
                    j = r[:300]
                if isinstance(j, dict) and j.get("code") == "pingpong":
                    await ws.send(r)
                    msgs.append({"label": "pingpong-echoed"})
                    continue
                msgs.append({"label": "recv", "recv": sanitise(j)})
                n += 1
            for code, sym in subs:
                await ws.send(json.dumps({"header": {"api_ver": "1", "action": "D"}, "body": {"action_code": code, "action_sym": sym}}))
                try:
                    msgs.append({"label": f"unsubscribe {code}", "recv": sanitise(json.loads(await asyncio.wait_for(ws.recv(), timeout=5)))})
                except asyncio.TimeoutError:
                    pass
    except Exception as e:
        msgs.append({"label": "error", "error": f"{type(e).__name__}: {e}"})
    LOG.append({"test_id": label, "websocket": msgs})
    print(label, "messages:", len(msgs))


def main():
    keys = load_keys()
    dom = token("domestic", keys)
    ovs = token("overseas", keys)
    D = {"Authorization": f"Bearer {dom}"}
    O = {"Authorization": f"Bearer {ovs}"}
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y%m%d")

    # ---------- domestic, unexercised APIs ----------
    http("POST", "/trade/v1/domestic/price-all-futures", {"prd": "67"}, D, test_id="R-01", note="10KTB all futures")
    http("POST", "/trade/v1/domestic/price-all-futures", {"prd": "01"}, D, test_id="R-01", note="KOSPI200 all futures")
    st, b = http("POST", "/trade/v1/domestic/price-all-option", {"prd": "01", "exp_mon": "261210", "nxt_stkr_pric": "99999999"}, D, test_id="R-02", note="KOSPI200 options Dec, page1")
    if isinstance(b, dict) and b.get("nxt_stkr_pric"):
        http("POST", "/trade/v1/domestic/price-all-option", {"prd": "01", "exp_mon": "261210", "nxt_stkr_pric": b["nxt_stkr_pric"]}, D, test_id="R-02", note="page2 with returned nxt_stkr_pric=" + str(b["nxt_stkr_pric"]))
    http("POST", "/trade/v1/domestic/price-expect-fill", {"sym": "A676C000"}, D, test_id="R-03", note="expected fill, continuous session")
    st, b = http("POST", "/trade/v1/domestic/chart-daily", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": "20261001", "inq_ed_dt": today, "req_qty": "5", "cidx_yn": "0", "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}, D, test_id="R-04", note="daily req_qty=5 page1")
    if isinstance(b, dict) and b.get("nxt_key"):
        http("POST", "/trade/v1/domestic/chart-daily", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": "20261001", "inq_ed_dt": today, "req_qty": "5", "cidx_yn": "0", "nxt_key": b["nxt_key"], "fut_cidx_exp_mod": "0"}, D, test_id="R-04", note="daily page2 nxt_key=" + b["nxt_key"])
    st, b = http("POST", "/trade/v1/domestic/chart-minute", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": today, "inq_ed_dt": today, "strt_tm": "084500", "ed_tm": "235959", "req_qty": "5", "dcnt": "1", "cidx_yn": "0", "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}, D, test_id="R-05", note="minute req_qty=5 page1")
    if isinstance(b, dict) and b.get("nxt_key"):
        http("POST", "/trade/v1/domestic/chart-minute", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": today, "inq_ed_dt": today, "strt_tm": "084500", "ed_tm": "235959", "req_qty": "5", "dcnt": "1", "cidx_yn": "0", "nxt_key": b["nxt_key"], "fut_cidx_exp_mod": "0"}, D, test_id="R-05", note="minute page2 nxt_key=" + b["nxt_key"])
    http("POST", "/trade/v1/domestic/trend-investor", {"opt_prd": "011", "ref_dt": "20261105", "inq_tp": "1"}, D, test_id="R-06", note="KOSPI futures investors, yesterday")
    http("POST", "/trade/v1/domestic/trend-investor", {"opt_prd": "671", "ref_dt": today, "inq_tp": "1"}, D, test_id="R-06", note="10KTB futures investors, today intraday")
    http("POST", "/trade/v1/domestic/price-night", {"sym": "A676C000"}, D, test_id="R-07", note="night price during day session")
    http("POST", "/trade/v1/domestic/price-all-option-night", {"prd": "01", "exp_mon": "261210", "nxt_stkr_pric": "99999999"}, D, test_id="R-07", note="night options during day")
    http("POST", "/trade/v1/domestic/open-interest", {"nxt_key": ""}, D, test_id="R-08", note="no positions expected")
    http("POST", "/trade/v1/domestic/order-error", {"inq_dt": today, "trd_div_cd": "0", "nxt_key": ""}, D, test_id="R-09", note="today")
    http("POST", "/trade/v1/domestic/order-error", {"inq_dt": "20261027", "trd_div_cd": "0", "nxt_key": ""}, D, test_id="R-09", note="past date 10/27 (had orders)")
    for i in range(3):
        http("POST", "/trade/v1/domestic/price-bid", {"sym": "A676C000", "exch_cd": "KSP"}, D, test_id="R-10", note=f"price-bid during session {i+1}/3")
    # ---------- error paths (documented codes vs actual) ----------
    http("POST", "/trade/v1/domestic/price", {"sym": "ZZZZ9999"}, D, test_id="R-11", note="unknown domestic symbol")
    http("POST", "/trade/v1/domestic/price-bid", {"sym": "A676C000", "exch_cd": "XXX"}, D, test_id="R-11", note="invalid exch_cd")
    http("POST", "/trade/v1/domestic/chart-minute", {"sym": "A676C000"}, D, test_id="R-11", note="missing required nght_tp (others defaulted)")
    http("POST", "/trade/v1/domestic/price", None, dict(D, **{"Content-Type": "text/plain"}), raw_body='{"sym":"A676C000"}', test_id="R-11", note="Content-Type text/plain")
    http("GET", "/trade/v1/domestic/price", None, D, test_id="R-11", note="GET on POST endpoint")
    http("POST", "/trade/v1/domestic/nothing", {"sym": "A676C000"}, D, test_id="R-11", note="unknown path")
    http("POST", "/trade/v1/domestic/price", {"sym": "A676C000"}, {"Authorization": "Bearer not.a.valid.token"}, test_id="R-11", note="invalid token")
    http("POST", "/trade/v1/domestic/price", {"sym": "A676C000"}, {"Authorization": f"Bearer {ovs}"}, test_id="R-11", note="overseas token on domestic API")
    http("POST", "/trade/v1/domestic/chart-minute", {"nght_tp": "1", "sym": "A676C000", "inq_strt_dt": today, "inq_ed_dt": today, "req_qty": "20000", "dcnt": "1"}, D, test_id="R-11", note="req_qty 20000 (backend validator <10000)")
    http("POST", "/auth-service/v1/token", {"grant_type": "foo", "appkey": keys["domestic"]["app_key"], "appsecret": keys["domestic"]["app_secret"]}, form=True, test_id="R-12", note="wrong grant_type")
    http("POST", "/auth-service/v1/token", {"grant_type": "client_credentials", "appkey": keys["domestic"]["app_key"]}, form=True, test_id="R-12", note="missing appsecret")
    # ---------- overseas ----------
    http("POST", "/trade/v1/overseas/bid-price", {"exch_cd": "FCME", "sym": "MESZ26"}, O, test_id="R-20", note="bid-price MES")
    http("POST", "/trade/v1/overseas/bid-price", {"exch_cd": "CME", "sym": "MESZ26"}, O, test_id="R-20", note="exch_cd without F prefix")
    st, b = http("POST", "/trade/v1/overseas/chart-daily", {"exch_cd": "FCME", "sym": "MESZ26", "inq_strt_dt": "20261001", "inq_ed_dt": today, "req_qty": "5", "cidx_yn": "0", "nxt_key": "99999999"}, O, test_id="R-21", note="ovs daily req_qty=5 page1 (sym empty?)")
    if isinstance(b, dict) and b.get("nxt_key"):
        http("POST", "/trade/v1/overseas/chart-daily", {"exch_cd": "FCME", "sym": "MESZ26", "inq_strt_dt": "20261001", "inq_ed_dt": today, "req_qty": "5", "cidx_yn": "0", "nxt_key": b["nxt_key"]}, O, test_id="R-21", note="ovs daily page2 nxt_key=" + b["nxt_key"][:40])
    st, b = http("POST", "/trade/v1/overseas/chart-minute", {"exch_cd": "FCME", "sym": "MCLZ26", "inq_strt_dt": today, "strt_tm": "000000", "inq_ed_dt": today, "ed_tm": "235959", "req_qty": "5", "dcnt": "1", "cidx_yn": "0", "nxt_key": "99999999"}, O, test_id="R-22", note="ovs minute req_qty=5 page1")
    if isinstance(b, dict) and b.get("nxt_key"):
        http("POST", "/trade/v1/overseas/chart-minute", {"exch_cd": "FCME", "sym": "MCLZ26", "inq_strt_dt": today, "strt_tm": "000000", "inq_ed_dt": today, "ed_tm": "235959", "req_qty": "5", "dcnt": "1", "cidx_yn": "0", "nxt_key": b["nxt_key"]}, O, test_id="R-22", note="ovs minute page2 nxt_key=" + b["nxt_key"][:40])
    http("POST", "/trade/v1/overseas/price-all-option", {"exch_cd": "OCME", "sym": "O_ESZ26"}, O, test_id="R-23", note="ES Dec options")
    http("POST", "/trade/v1/overseas/product-expiry", {"nxt_key": "", "rem_dy": "999", "sym": "MCLZ26", "fut_opt_div_cd": "F"}, O, test_id="R-24", note="MCL rem_dy 999")
    http("POST", "/trade/v1/overseas/product-expiry", {"nxt_key": "", "sym": "MESZ26", "fut_opt_div_cd": "F"}, O, test_id="R-24", note="MES rem_dy omitted (doc default 30; MES expires 20261218 = 42d)")
    http("POST", "/trade/v1/overseas/product-expiry", {"nxt_key": "", "rem_dy": "", "sym": "MESZ26", "fut_opt_div_cd": ""}, O, test_id="R-24", note="MES rem_dy empty string")
    http("POST", "/trade/v1/overseas/open-interest", {"nxt_key": ""}, O, test_id="R-25", note="no positions")
    http("POST", "/trade/v1/overseas/open-interest-expiry", {"nxt_key": "", "und_sym": "", "inq_dy_cnt": ""}, O, test_id="R-25", note="no positions, defaults")
    http("POST", "/trade/v1/overseas/order-error", {"nxt_key": "", "inq_dt": "20261102"}, O, test_id="R-26", note="order-error on 11/02 (orders existed)")
    http("POST", "/trade/v1/overseas/order-error", {"nxt_key": "", "inq_dt": today}, O, test_id="R-26", note="today")
    http("POST", "/trade/v1/overseas/cumulative-pl", {"nxt_key": "", "inq_strt_dt": "20261101", "inq_ed_dt": today, "prd_cd": "", "cvs_cur_cd": "USD", "cur_cd": ""}, O, test_id="R-27", note="cumulative P/L Nov, USD")
    http("POST", "/trade/v1/overseas/cumulative-pl", {"nxt_key": "", "inq_strt_dt": "20261101", "inq_ed_dt": today, "prd_cd": "", "cvs_cur_cd": "KRW", "cur_cd": ""}, O, test_id="R-27", note="cumulative P/L Nov, KRW converted")
    http("POST", "/trade/v1/overseas/market-operations", {"nxt_key": "", "fut_opt_div_cd": "", "prd_grp_cd": "", "exch_cd": "", "cur_cd": "", "prd_cd": "2", "prd_nm": "MCL"}, O, test_id="R-28", note="search by product code MCL")
    http("POST", "/trade/v1/overseas/market-operations", {"nxt_key": "", "fut_opt_div_cd": "", "prd_grp_cd": "", "exch_cd": "", "cur_cd": "", "prd_cd": "2", "prd_nm": ""}, O, test_id="R-28", note="prd_cd=2 with empty prd_nm (doc: required)")
    http("POST", "/trade/v1/overseas/orderable-quantity", {"sym": "MESZ26", "glb_ord_tp_cd": "2", "ord_pric": "7700.00", "stop_pric": ""}, O, test_id="R-31", note="limit MES -> prd_cd value?")
    http("POST", "/trade/v1/overseas/orderable-quantity", {"sym": "MCLZ26", "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""}, O, test_id="R-31", note="MCL market again (F25 repro)")
    # ---------- websocket quote capture ----------
    try:
        import websockets  # noqa
        st, b = http("GET", "/permission/v1/web-socket-key", None, D, test_id="R-40", note="ws key domestic")
        if st == 200 and isinstance(b, dict):
            asyncio.run(ws_capture(b["access_key"], dom, [("KA", "A676C000"), ("KB", "A676C000")], 12, "R-40 KA/KB A676C000"))
        st, b = http("GET", "/permission/v1/web-socket-key", None, O, test_id="R-41", note="ws key overseas")
        if st == 200 and isinstance(b, dict):
            asyncio.run(ws_capture(b["access_key"], ovs, [("FA", "MESZ26"), ("FB", "MESZ26")], 12, "R-41 FA/FB MESZ26"))
    except ImportError:
        LOG.append({"test_id": "R-40", "skipped": "websockets not installed"})
    json.dump(LOG, open(OUT / "live_log_r2.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", OUT / "live_log_r2.json", "http calls:", sum(1 for r in LOG if "path" in r))


if __name__ == "__main__":
    main()
