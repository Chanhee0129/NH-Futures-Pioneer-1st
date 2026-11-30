"""China replication — DATA_MANIFEST.json and RESEARCH_PROTOCOL.json (hashes and provenance only; no raw data).

  python -m futures_alpha_graph.research.china_replication.manifest
"""
from __future__ import annotations

import glob
import hashlib
import json

from futures_alpha_graph.research.china_replication import protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json

REP = PKG / "reports" / "china_replication"
OUT = ARTIFACTS / "china_replication"
RAW = OUT / "raw"

COMMANDS = [
    "futures_alpha_graph/.venv_ak/Scripts/python futures_alpha_graph/research/china_replication/collect.py misc",
    "futures_alpha_graph/.venv_ak/Scripts/python futures_alpha_graph/research/china_replication/collect.py exchange SHFE   (also CZCE, CFFEX, INE; optional 3rd arg 'reverse')",
    "futures_alpha_graph/.venv_ak/Scripts/python futures_alpha_graph/research/china_replication/collect.py dce_sina",
    "futures_alpha_graph/.venv_ak/Scripts/python futures_alpha_graph/research/china_replication/collect.py spot",
    "python -m futures_alpha_graph.research.china_replication.paper_tables",
    "python -m futures_alpha_graph.research.china_replication.panel",
    "python -m futures_alpha_graph.research.china_replication.dataset_report",
    "python -m futures_alpha_graph.research.china_replication.protocol freeze   (done once, 2026-11-30, commit 72d09fc; do not re-freeze)",
    "python -m futures_alpha_graph.research.china_replication.evaluate",
    "python -m futures_alpha_graph.research.china_replication.cn_ipca",
    "python -m futures_alpha_graph.research.china_replication.robustness",
    "python -m futures_alpha_graph.research.china_replication.report_tables",
    "python -m futures_alpha_graph.research.china_replication.gates",
    "python -m futures_alpha_graph.research.china_replication.us_mapping",
    "python -m futures_alpha_graph.research.china_replication.manifest",
    "python -m pytest futures_alpha_graph/tests/test_china_replication.py",
]


def sha(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def main():
    cfg = protocol.check()
    counts = {}
    for name, pat in {"exchange_SHFE_days": "exchange/SHFE/*/*.csv", "exchange_CZCE_days": "exchange/CZCE/*/*.csv", "exchange_CFFEX_days": "exchange/CFFEX/*/*.csv",
                      "exchange_INE_days": "exchange/INE/*/*.csv", "dce_sina_contract_files": "dce_sina/*.csv", "spot_days": "spot/*/*.csv", "misc_files": "misc/*.csv"}.items():
        counts[name] = len(glob.glob(str(RAW / pat)))
    build = read_json(OUT / "cn_build.json", {})
    ds = read_json(OUT / "dataset_summary.json", {})
    man = {"generated_at": now_kst_iso(), "study": cfg["version"],
           "sources": [
               {"name": "SHFE / CZCE / CFFEX / INE daily statistics", "access": "akshare 1.18.88 get_futures_daily (public exchange pages)", "license": "exchange data; not redistributed (raw git-ignored)",
                "range": "SHFE 2010-01-04, CZCE 2010-08-25, CFFEX 2010-04-16, INE 2018-03-26 -> 2026-11-27"},
               {"name": "DCE per-contract daily (Sina)", "access": "akshare futures_zh_daily_sina", "license": "third-party quotes; not redistributed", "range": "contracts listed from ~2018 (first rows 2017-11 / 2018-05)",
                "note": "DCE official site blocks scripted access (HTTP 412 JS challenge); not circumvented"},
               {"name": "100ppi spot", "access": "akshare futures_spot_price", "license": "third-party; not redistributed", "range": "2013-01-04 -> 2026-11-25"},
               {"name": "CSI index closes (Sina)", "access": "akshare stock_zh_index_daily", "license": "not redistributed", "range": "2002 ->"},
               {"name": "contract rules / fees", "access": "akshare futures_rule (2021+ snapshots), futures_fees_info (2026-11-30 snapshot)", "license": "not redistributed"},
               {"name": "paper", "access": "arXiv 2509.23609v1 HTML (cached, git-ignored)", "license": "arXiv non-exclusive; only extracted numbers committed"}],
           "raw_file_counts": counts, "panel": {k: build.get(k) for k in ("contract_rows", "panel_rows", "date_range", "products_with_data", "series_with_data", "halved_pre2020_bilateral")},
           "dataset": {k: ds.get(k) for k in ("products_with_data", "series_with_data", "observations_ok", "missing_rates", "daily_series_median_by_window")},
           "committed_outputs": {f.replace("\\", "/").split("futures_alpha_graph/", 1)[1]: sha(f) for f in sorted(glob.glob(str(REP / "*"))) if not f.endswith(("DATA_MANIFEST.json", "RESEARCH_PROTOCOL.json"))},
           "not_committed": ["artifacts/china_replication/raw/", "artifacts/china_replication/*.parquet", "artifacts/china_replication/scores/", "artifacts/china_replication/*.pkl", ".venv_ak/"],
           "llm_calls": 0, "nh_orders": 0, "paid_data_usd": 0}
    (REP / "DATA_MANIFEST.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    proto = {"generated_at": now_kst_iso(), "config_file": "configs/china_replication.json", "config_sha256": sha(PKG / "configs" / "china_replication.json"),
             "frozen_commit": "72d09fc", "factor_config": cfg["factors"], "gates": cfg["gates"], "primary": cfg["primary"], "periods": cfg["periods"],
             "timing": cfg["timing"], "costs_per_side": cfg["costs_per_side"], "post_freeze_changes": [
                 "gates.py verdict mapping tightened after the first gate run: DIAGNOSTIC REPLICATION ONLY now requires Gate R to pass (the first draft accepted merely positive T1 Sharpes). Gate criteria unchanged."],
             "results": read_json(OUT / "gates.json", {}), "reproduce": COMMANDS}
    (REP / "RESEARCH_PROTOCOL.json").write_text(json.dumps(proto, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(counts)


if __name__ == "__main__":
    main()
