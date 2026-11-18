"""조회 전용 사전점검. 주문·취소 API는 호출하지 않는다(orders_enabled=False).

후보 3종목(미니코스피200·코스닥150·삼성전자 주식선물 12월물)의 시세·상품정보·
주문가능수량·계좌 상태와 KA/KB 실시간 수신 여부를 확인해 JSON으로 남긴다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import threading
import time

from . import nh
from .config import CANDIDATES, MAX_NOTIONAL_KRW

OUT = nh.WEEK04 / "orderflow" / "runtime"


def _num(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def ws_probe(symbol, provider, seconds):
    counts = {"KA": 0, "KB": 0}
    sample = {}
    disconnects = []

    def on_message(msg, received_at):
        code = msg["header"].get("action_code")
        counts[code] = counts.get(code, 0) + 1
        if code == "KB":
            b = msg["body"]
            sample["kb_levels_present"] = sorted(k for k in b if k.startswith(("ask_qty_", "bid_qty_")))
            sample["kb_exch_tm"] = b.get("exch_tm")
            sample["received_at"] = received_at.isoformat()

    def on_disconnect(at, reason):
        if reason != "stream_stopped":
            disconnects.append(reason)

    stream = nh.BookStream(symbol, provider, max_reconnects=0)
    error = None
    try:
        stream.run(on_message, on_disconnect, duration=seconds)
    except Exception as exc:  # 원문 대신 분류만
        error = type(exc).__name__
    return {"symbol": symbol, "seconds": seconds, "counts": counts, "sample": sample,
            "disconnects": disconnects, "error": error,
            "disconnect_details": stream.client.disconnect_details}


def main(argv=None):
    p = argparse.ArgumentParser(description="NH 국내 DEMO 조회 전용 사전점검(주문 없음)")
    p.add_argument("--env-file", default=str(nh.WEEK04 / ".env"))
    p.add_argument("--use-app-token", action="store_true")
    p.add_argument("--ws-seconds", type=float, default=20.0)
    p.add_argument("--out")
    a = p.parse_args(argv)
    env = nh.load_env(Path(a.env_file))
    provider = nh.make_provider(env, use_app_token=a.use_app_token)
    broker = nh.OrderflowBroker(provider=provider, orders_enabled=False)
    report = {"checked_at": nh.now_kst().isoformat(), "orders_sent": 0, "token_source":
              "app_cache" if a.use_app_token else "issued", "candidates": {}, "errors": []}

    def step(label, fn):
        try:
            return fn()
        except Exception as exc:
            report["errors"].append({"step": label, "error": type(exc).__name__, "reason": str(exc)[:80],
                                     "last_request": {k: v for k, v in broker.last_request.items()
                                                      if k in ("api", "http_status", "codes")}})
            return None

    broker.connect()
    details = step("product-detail", broker.product_detail) or []
    report["product_detail"] = [
        {"name": r.get("occurs1_dtl_cd_ko_nm"), "tick": r.get("occurs1_cd_val_inf_1"),
         "tick_value": r.get("occurs1_tick_val"), "multiplier": r.get("occurs1_mltplr"),
         "hours": r.get("occurs1_cd_val_inf_4"), "init_margin_rate": r.get("occurs1_init_mrgn"),
         "maint_margin_rate": r.get("occurs1_mtn_mrgn"), "init_margin_per_contract": r.get("occurs1_ctr_init_mrgn"),
         "expiry": r.get("occurs1_exp_dt")}
        for r in details if any(w in str(r.get("occurs1_dtl_cd_ko_nm")) for w in ("미니", "코스닥", "삼성", "KOSPI", "KOSDAQ"))]
    boards = {}
    for prd in ("05", "06"):
        rows = step("price-all-futures:" + prd, lambda: broker.futures_board(prd)) or []
        boards[prd] = [{"sym": r.get("occurs1_sym_exch"), "name": r.get("occurs1_sym_nm"),
                        "exp_mon": r.get("occurs1_exp_mon"), "last": r.get("occurs1_last_pric"),
                        "bid": r.get("occurs1_bid_pric"), "ask": r.get("occurs1_ask_pric"),
                        "bid_qty": r.get("occurs1_bid_qty"), "ask_qty": r.get("occurs1_ask_qty"),
                        "volume": r.get("occurs1_trd_qty"), "prev_volume": r.get("occurs1_pd_trd_qty"),
                        "open_interest": r.get("occurs1_opint")} for r in rows]
    report["boards"] = boards
    positions = step("open-interest", broker.positions)
    orders = step("order-history", broker.orders)
    deposit = step("deposit", broker.deposit)
    report["account"] = {"positions": positions, "pending_orders": None if orders is None else
                         sum(1 for o in orders if o["kind"] == "1" and o["remaining"] > 0),
                         "orders_today": None if orders is None else len(orders), "deposit": deposit}
    for key, spec in CANDIDATES.items():
        snap = step("price:" + spec["symbol"], lambda: broker.price_snapshot(spec["symbol"])) or {}
        last = _num(snap.get("last_pric")) or _num(snap.get("pd_sett_pric"))
        mult = _num(snap.get("mltplr")) or spec["multiplier"]
        notional = last * mult if last else None
        orderable = {}
        if last:
            for side in ("BUY", "SELL"):
                orderable[side] = step(f"orderable:{spec['symbol']}:{side}",
                                       lambda: broker.orderable(spec["symbol"], side, last))
        report["candidates"][key] = {
            **spec, "price": snap, "notional_per_contract_krw": notional,
            "notional_ok_1e8": None if notional is None else notional <= MAX_NOTIONAL_KRW,
            "orderable_qty": orderable,
            "tick_value_krw": spec["tick_size"] * mult,
        }
    if a.ws_seconds > 0:
        report["websocket"] = [step("ws:" + spec["symbol"], lambda: ws_probe(spec["symbol"], provider, a.ws_seconds))
                               for spec in CANDIDATES.values()]
        need = {f"{s}_qty_{i}" for s in ("ask", "bid") for i in range(1, 6)}
        report["kb_ready"] = {w["symbol"]: bool(w and w["counts"].get("KB") and
                                                 need <= set(w["sample"].get("kb_levels_present", [])))
                              for w in report["websocket"] if w}
    acct = report["account"]
    report["verdict"] = {
        "account_clear": acct["positions"] == [] and acct["pending_orders"] == 0,
        "kb_5level_live": report.get("kb_ready", {}),
        "note": "kb_5level_live가 False면 실시간 호가 미수신 → live 실행 금지(신호를 만들지 않음)"}
    report["requests_attempted"] = broker.requests_attempted
    report["orders_sent"] = broker.orders_sent
    OUT.mkdir(parents=True, exist_ok=True)
    out = Path(a.out) if a.out else OUT / ("precheck_" + nh.now_kst().strftime("%Y%m%d_%H%M%S") + ".json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str)[:6000])
    print("saved", out)


if __name__ == "__main__":
    main()
