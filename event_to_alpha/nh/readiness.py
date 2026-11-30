"""NH execution readiness — READ-ONLY. Reuses futures_alpha_graph.connectors.nh_readonly (DEMO host only, no order path).

python -m event_to_alpha.nh.readiness check     # ~10 read-only calls: quotes, contracts, orderable qty, deposit (masked)

Never sends REAL or DEMO orders. Account values are rounded/masked before they reach outputs/; raw account responses
are not cached. Credential file path comes from the Futures Alpha Graph local .env (FAG_NH_DOMESTIC_ENV), never printed.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from event_to_alpha import config as C

PRD = {"MINI_KOSPI200": "05", "KTB3": "65", "KTB10": "67", "USDKRW": "75"}
KST = timezone(timedelta(hours=9))


class OrderBlocked(RuntimeError):
    """Raised by any attempt to place, modify or cancel an order from this project."""


def place_order(*_a, **_k):
    raise OrderBlocked("Event-to-Alpha has no order path. REAL orders: never. DEMO orders: only after a separate explicit user "
                       "approval in a dedicated, reviewed runbook step (DEMO_RUNBOOK.md).")


modify_order = cancel_order = place_order


def assert_no_order_endpoints() -> dict:
    from futures_alpha_graph.connectors import nh_readonly as R
    allowed = set().union(*R.MARKET_APIS.values(), *R.ACCOUNT_READ_APIS.values())
    bad = sorted(a for a in allowed if any(k in a for k in ("new-order", "modify", "cancel", "order-new", "place")) )
    return {"allowlisted_apis": sorted(allowed), "order_like_endpoints": bad, "ok": not bad}


def _env():
    fag_env = C.REPO.parent / "futures-alpha-graph-beta-940a72" / "futures_alpha_graph" / ".env"
    if not os.environ.get("FAG_NH_DOMESTIC_ENV") and fag_env.exists():
        for line in fag_env.read_text(encoding="utf-8").splitlines():
            if line.startswith("FAG_NH_DOMESTIC_ENV="):
                os.environ["FAG_NH_DOMESTIC_ENV"] = line.split("=", 1)[1].strip().strip('"')


def check() -> dict:
    _env()
    from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
    now = datetime.now(KST)
    res = {"checked_at": now.isoformat(timespec="seconds"), "mode": "READ_ONLY_DEMO_HOST", "orders_sent": 0, "checks": [], "contracts": {}}
    guard = assert_no_order_endpoints()
    res["checks"].append({"item": "order endpoints absent from client allowlist", "status": "PASS" if guard["ok"] else "FAIL",
                          "detail": f"{len(guard['allowlisted_apis'])} read APIs; order-like: {guard['order_like_endpoints']}"})
    try:
        c = NHReadOnly("domestic", allow_account_reads=True, cache=False)
        c.authenticate()
        res["checks"].append({"item": "DEMO token (read-only client)", "status": "PASS", "detail": "domestic DEMO app key; token kept in memory"})
    except Exception as e:  # noqa: BLE001
        res["checks"].append({"item": "DEMO token", "status": "FAIL", "detail": str(e)[:160]})
        res["status"] = "NH_UNAVAILABLE"
        return res
    for a, prd in PRD.items():
        try:
            rows = c.rows(c.call("price-all-futures", {"prd": prd}, use_cache=False))
            fut = [r for r in rows if r.get("occurs1_exp_mon") and "SP" not in (r.get("occurs1_sym_nm") or "")]
            front = max(fut, key=lambda r: float(r.get("occurs1_opint") or 0)) if fut else None
            if not front:
                raise NHError("no contract rows")
            tick = C.UNIVERSE[a]["tick"]
            bid, ask = float(front.get("occurs1_bid_pric") or 0), float(front.get("occurs1_ask_pric") or 0)
            res["contracts"][a] = {"nh_symbol": front["occurs1_sym_exch"].strip(), "name": front.get("occurs1_sym_nm", "").strip(),
                                   "expiry_month": front.get("occurs1_exp_mon"), "last_trade_date": front.get("occurs1_lst_trd_dt"),
                                   "last": float(front.get("occurs1_last_pric") or 0), "bid": bid, "ask": ask,
                                   "spread_ticks": round((ask - bid) / tick, 2) if bid > 0 and ask > 0 else None,
                                   "open_interest": int(float(front.get("occurs1_opint") or 0)), "volume": int(float(front.get("occurs1_trd_qty") or 0)),
                                   "n_listed_months": len(fut)}
            res["checks"].append({"item": f"{a} quote ({prd})", "status": "PASS",
                                  "detail": f"{res['contracts'][a]['nh_symbol']} last {res['contracts'][a]['last']} spread {res['contracts'][a]['spread_ticks']} ticks"})
        except Exception as e:  # noqa: BLE001
            res["checks"].append({"item": f"{a} quote", "status": "FAIL", "detail": str(e)[:160]})
    for a, info in res["contracts"].items():
        try:
            # domestic body as used by week04 shared/account_parser.py (ord_sts 1, rt_tp 2, trd_div 1=BUY 2=SELL, limit price)
            px = f"{info['last']:.2f}"
            db = c.call("orderable-quantity", {"ord_sts": "1", "rt_tp": "2", "sym": info["nh_symbol"], "trd_div": "1", "ord_pric": px}, use_cache=False)
            ds = c.call("orderable-quantity", {"ord_sts": "1", "rt_tp": "2", "sym": info["nh_symbol"], "trd_div": "2", "ord_pric": px}, use_cache=False)
            buy, sel = db.get("ord_psb_qty"), ds.get("ord_psb_qty")
            info["orderable_buy"] = int(float(buy)) if buy not in (None, "") else None
            info["orderable_sell"] = int(float(sel)) if sel not in (None, "") else None
            res["checks"].append({"item": f"{a} orderable quantity (read)", "status": "PASS" if info["orderable_buy"] is not None else "PARTIAL",
                                  "detail": f"buy {info['orderable_buy']} / sell {info['orderable_sell']} (limit at last price)"})
        except Exception as e:  # noqa: BLE001
            res["checks"].append({"item": f"{a} orderable quantity", "status": "FAIL", "detail": str(e)[:160]})
    try:
        d = c.call("deposit", {"biz_dt": now.strftime("%Y%m%d")}, use_cache=False)  # body as in week04 demo_broker
        keys = [k for k in d if isinstance(d.get(k), (str, int, float))]
        cand = [k for k in keys if any(s in k for s in ("dpst", "tot", "ord_psb", "evl"))]
        vals = {}
        for k in cand[:6]:
            try:
                vals[k] = round(float(d[k]) / 1e7) * 1e7  # rounded to 10M KRW; no account identifiers kept
            except (TypeError, ValueError):
                pass
        res["deposit_rounded_10m_krw"] = vals
        res["checks"].append({"item": "DEMO deposit (read, rounded 10M)", "status": "PASS" if vals else "PARTIAL", "detail": json.dumps(vals)})
    except Exception as e:  # noqa: BLE001
        res["checks"].append({"item": "DEMO deposit", "status": "FAIL", "detail": str(e)[:160]})
    try:
        d = c.call("open-interest", {}, use_cache=False)
        n = len(c.rows(d))
        res["checks"].append({"item": "open positions (read)", "status": "PASS", "detail": f"{n} position rows (details not stored)"})
    except Exception as e:  # noqa: BLE001
        res["checks"].append({"item": "open positions", "status": "FAIL", "detail": str(e)[:160]})
    h = now.hour + now.minute / 60
    res["market_session_now"] = "DAY" if 8.75 <= h < 15.75 else ("NIGHT" if h >= 18 or h < 6 else "CLOSED")
    res["checks"].append({"item": "data freshness", "status": "INFO",
                          "detail": f"checked {now:%H:%M} KST ({res['market_session_now']}); quotes are last-session values unless the day/night session is open"})
    res["calls"] = c.call_summary()
    res["status"] = "READ_ONLY_OK" if all(x["status"] in ("PASS", "INFO", "PARTIAL") for x in res["checks"]) else "PARTIAL"
    C.write_json(C.OUT / "NH_READINESS.json", res)
    return res


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        print(json.dumps(check(), indent=1, ensure_ascii=False))
    else:
        print(json.dumps(assert_no_order_endpoints(), indent=1))
