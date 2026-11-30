"""China replication — free, resumable raw-data collection through AKShare (run inside the isolated .venv_ak).

  .venv_ak/Scripts/python -m futures_alpha_graph.research.china_replication.collect exchange SHFE
  .venv_ak/Scripts/python -m futures_alpha_graph.research.china_replication.collect exchange CZCE|CFFEX|INE
  .venv_ak/Scripts/python -m futures_alpha_graph.research.china_replication.collect dce_sina
  .venv_ak/Scripts/python -m futures_alpha_graph.research.china_replication.collect spot
  .venv_ak/Scripts/python -m futures_alpha_graph.research.china_replication.collect misc

Sources (all public, no key, no payment):
  exchange  akshare.get_futures_daily  -> the exchanges' own daily statistics (SHFE / CZCE / CFFEX / INE), one call per day
  dce_sina  akshare.futures_zh_daily_sina per DCE contract. The DCE website answers scripted requests with an anti-bot
            JavaScript challenge (HTTP 412); it is NOT circumvented. Sina keeps expired contracts only from ~2018-09.
  spot      akshare.futures_spot_price (100ppi spot, near/dominant contract basis), one call per day (data from 2013)
  misc      CSI index closes (Sina), futures_rule snapshots (2021+), futures_fees_info (current)
Every response is cached as one CSV (an empty file marks "no data"); reruns skip cached days. Raw files stay under
artifacts/china_replication/raw/ (git-ignored; exchange data is not redistributed).
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import socket
import sys
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "artifacts" / "china_replication" / "raw"
START = {"SHFE": "20100104", "CZCE": "20100825", "CFFEX": "20100416", "INE": "20180326"}
END = "20261127"
DCE_PRODUCTS = ["A", "B", "CS", "C", "EB", "EG", "I", "JD", "JM", "J", "LH", "L", "M", "PG", "PP", "P", "V", "Y"]
PAUSE = 0.25
socket.setdefaulttimeout(40)                                         # akshare calls requests without a timeout; never hang forever


def log(name: str, msg: str) -> None:
    with open(RAW / f"{name}.log", "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}\n")


def trading_days(start: str, end: str) -> list[str]:
    from akshare.futures import cons
    cal = cons.get_calendar()
    return [d for d in cal if start <= d <= end]


def exchange(mk: str, reverse: bool = False) -> None:
    import akshare as ak
    out = RAW / "exchange" / mk
    days = trading_days(START[mk], END)
    if reverse:                                                     # a second worker from the other end; both skip cached days
        days = days[::-1]
    errs = 0
    for i, d in enumerate(days):
        f = out / d[:4] / f"{d}.csv"
        if f.exists():
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(3):
            try:
                df = ak.get_futures_daily(start_date=d, end_date=d, market=mk)
                (df.to_csv(f, index=False, encoding="utf-8") if df is not None and len(df) else f.write_text("", encoding="utf-8"))
                break
            except Exception as e:                                   # noqa: BLE001 — logged, retried, then recorded
                if attempt == 2:
                    errs += 1
                    log(f"exchange_{mk}", f"ERROR {d} {repr(e)[:300]}")
                    (out / "_errors").mkdir(parents=True, exist_ok=True)
                    (out / "_errors" / f"{d}.txt").write_text(repr(e)[:2000], encoding="utf-8")
                time.sleep(2 * (attempt + 1))
        time.sleep(PAUSE)
        if i % 250 == 0:
            log(f"exchange_{mk}", f"progress {i}/{len(days)} errors={errs}")
    log(f"exchange_{mk}", f"done {len(days)} days errors={errs}")


def dce_sina() -> None:
    import akshare as ak
    out = RAW / "dce_sina"
    out.mkdir(parents=True, exist_ok=True)
    months = [f"{y % 100:02d}{m:02d}" for y in range(2018, 2028) for m in range(1, 13)]
    for p in DCE_PRODUCTS:
        for ym in months:
            sym = f"{p}{ym}"
            f = out / f"{sym}.csv"
            if f.exists():
                continue
            try:
                df = ak.futures_zh_daily_sina(symbol=sym)
                (df.to_csv(f, index=False, encoding="utf-8") if df is not None and len(df) else f.write_text("", encoding="utf-8"))
            except Exception as e:                                   # noqa: BLE001 — Sina raises on unknown symbols
                f.write_text("", encoding="utf-8")
                if "Length mismatch" not in repr(e):
                    log("dce_sina", f"ERROR {sym} {repr(e)[:200]}")
            time.sleep(PAUSE)
        log("dce_sina", f"product {p} done")
    # independent-source cross-check sample (non-DCE contracts that also come from the exchanges)
    for sym in ["RB2105", "CU2105", "AU2112", "TA2105", "SR2105", "IF2106", "SC2106", "MA2305", "AG2312", "RU2401"]:
        f = out / "xcheck" / f"{sym}.csv"
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists():
            try:
                ak.futures_zh_daily_sina(symbol=sym).to_csv(f, index=False, encoding="utf-8")
            except Exception as e:                                   # noqa: BLE001
                f.write_text("", encoding="utf-8")
                log("dce_sina", f"xcheck ERROR {sym} {repr(e)[:200]}")
            time.sleep(PAUSE)
    log("dce_sina", "done")


def spot(reverse: bool = False) -> None:
    import akshare as ak
    out = RAW / "spot"
    days = trading_days("20130104", END)
    for d in (days[::-1] if reverse else days):
        f = out / d[:4] / f"{d}.csv"
        if f.exists():
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        try:
            df = ak.futures_spot_price(date=d)
            (df.to_csv(f, index=False, encoding="utf-8") if df is not None and len(df) else f.write_text("", encoding="utf-8"))
        except Exception as e:                                       # noqa: BLE001
            log("spot", f"ERROR {d} {repr(e)[:300]}")
        time.sleep(PAUSE)
    log("spot", "done")


def misc() -> None:
    import akshare as ak
    out = RAW / "misc"
    out.mkdir(parents=True, exist_ok=True)
    for code in ["sh000300", "sh000905", "sh000016", "sh000852"]:
        f = out / f"index_{code}.csv"
        if not f.exists():
            ak.stock_zh_index_daily(symbol=code).to_csv(f, index=False, encoding="utf-8")
    for d in ["20210104", "20220104", "20230104", "20231205", "20240102", "20241031", "20250102", "20260105", "20261127"]:
        f = out / f"rule_{d}.csv"
        if not f.exists():
            try:
                ak.futures_rule(date=d).to_csv(f, index=False, encoding="utf-8")
            except Exception as e:                                   # noqa: BLE001
                log("misc", f"rule {d} {repr(e)[:200]}")
    f = out / f"fees_info_{dt.date.today():%Y%m%d}.csv"
    if not f.exists():
        ak.futures_fees_info().to_csv(f, index=False, encoding="utf-8")
    log("misc", "done")


if __name__ == "__main__":
    RAW.mkdir(parents=True, exist_ok=True)
    cmd = sys.argv[1]
    try:
        {"exchange": lambda: exchange(sys.argv[2], len(sys.argv) > 3 and sys.argv[3] == "reverse"), "dce_sina": dce_sina, "spot": lambda: spot(len(sys.argv) > 2 and sys.argv[2] == "reverse"), "misc": misc}[cmd]()
    except Exception:                                                # noqa: BLE001
        log(cmd, "FATAL " + traceback.format_exc()[-1500:])
        raise
    print(json.dumps({"done": cmd}))
