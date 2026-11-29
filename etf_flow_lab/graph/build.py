"""ETF Flow Graph — nodes and edges grounded in documents and disclosed baskets (never price correlation).

Edge status:
  VERIFIED_DOC      rule read from an official document page (source-verified reference or D2 extraction that
                    matched it)
  MANAGER_PAGE      stated on the manager's product page / FSC notice (not yet read in a document)
  DISCLOSED         observed in a published creation basket (PDF) for a specific date
  PERMITTED         the document allows the instrument (not evidence of an actual position)
  ESTIMATED         model estimate (expected order demand) — drawn dashed in the UI
Every edge carries source, valid_from, valid_to (None = open).
Snapshots: artifacts/graph/snapshots/<YYYYMMDD>.json for every basket date (DISCLOSED edges vary by date).
"""
from __future__ import annotations

import json

import pandas as pd

from etf_flow_lab.data.normalizers.exposure_panel import contract_expiry
from etf_flow_lab.quant.rebalance import reset_adjustment
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, PKG, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "graph"


def _node(nid, kind, label, **attrs):
    return {"id": nid, "kind": kind, "label": label, **attrs}


def _edge(src, dst, kind, status, source, valid_from=None, valid_to=None, **attrs):
    return {"id": f"{kind}:{src}->{dst}", "source": src, "target": dst, "kind": kind, "status": status,
            "evidence": source, "valid_from": valid_from, "valid_to": valid_to, **attrs}


def static_graph() -> dict:
    seed = read_json(CONFIGS / "etf_universe_seed.json")
    labels = read_json(PKG / "disclosures" / "evaluation" / "reference_labels.json")["labels"]
    reg = read_json(ARTIFACTS / "disclosures" / "document_registry.json")
    nodes, edges = {}, []
    for und, u in seed["underlyings"].items():
        nodes[f"STK:{und}"] = _node(f"STK:{und}", "UnderlyingStock", u["name"], code=und)
        nodes[f"FUTP:{und}"] = _node(f"FUTP:{und}", "FuturesProduct", f"{u['name']} 주식선물", multiplier=10,
                                     nh_prefix=u["nh_prefix"])
        edges.append(_edge(f"FUTP:{und}", f"STK:{und}", "REFERENCES", "VERIFIED_DOC", "KRX stock-futures spec (multiplier 10)"))
    for d in reg["documents"]:
        nodes[f"DOC:{d['doc_id']}"] = _node(f"DOC:{d['doc_id']}", "DisclosureDocument",
                                            f"{d['etf_code']} {d['doc_type']}", url=d["url"], pages=d["pages"],
                                            sha256=d["sha256"][:16], dates=d.get("dates_on_cover"))
    nodes["DOC:KRX_METHOD_267"] = _node("DOC:KRX_METHOD_267", "DisclosureDocument", "KRX 단일종목 선물지수 방법론 (2026.04)",
                                        url="index.krx.co.kr methodology seq 267")
    nodes["RULE:INDEX_ROLL_D3"] = _node("RULE:INDEX_ROLL_D3", "RollRule", "Index roll D-3..D, 25%/day",
                                        detail="near weights 0.75/0.50/0.25/0 on D-3..D", status="VERIFIED_DOC")
    edges.append(_edge("RULE:INDEX_ROLL_D3", "DOC:KRX_METHOD_267", "EVIDENCED_BY", "VERIFIED_DOC", "KRX methodology seq 267"))
    for e in seed["etfs"]:
        code, und = e["code"], e["underlying"]
        nodes[f"MGR:{e['brand']}"] = _node(f"MGR:{e['brand']}", "AssetManager", f"{e['brand']} · {e['manager']}")
        lab = labels.get(code)
        nodes[f"ETF:{code}"] = _node(f"ETF:{code}", "ETF", e["name"], code=code, leverage=e["leverage"],
                                     underlying=und, benchmark_type=e["benchmark_type"],
                                     rule_status="VERIFIED_DOC" if lab else "MANAGER_PAGE_ONLY")
        edges.append(_edge(f"MGR:{e['brand']}", f"ETF:{code}", "MANAGES", "MANAGER_PAGE", "manager product page",
                           valid_from=e["listed"]))
        bench_name = (lab["benchmark_index"][0] if lab else e["benchmark"]) or "UNKNOWN"
        bid = f"IDX:{bench_name.replace(' ', '')}"
        btype = (lab["benchmark_type"][0] if lab else e["benchmark_type"])
        nodes.setdefault(bid, _node(bid, "BenchmarkIndex", bench_name, index_type=btype))
        doc_src = f"{lab['doc']} p{lab['benchmark_index'][1]}" if lab else "manager page"
        edges.append(_edge(f"ETF:{code}", bid, "TRACKS", "VERIFIED_DOC" if lab else "MANAGER_PAGE", doc_src,
                           valid_from=e["listed"], multiple=(lab["target_leverage"][0] if lab else e["leverage"])))
        edges.append(_edge(bid, f"STK:{und}", "REFERENCES", "VERIFIED_DOC" if lab else "MANAGER_PAGE",
                           "index definition"))
        rid = f"RULE:RESET:{code}"
        nodes[rid] = _node(rid, "RebalancingRule", f"Daily reset ×{e['leverage']}",
                           formula=f"dE = L(L-1)·A·r = {e['leverage'] * (e['leverage'] - 1)}·A·r",
                           timing=(lab["reset_timing"][0] if lab else None))
        edges.append(_edge(f"ETF:{code}", rid, "RESETS_DAILY", "VERIFIED_DOC" if lab else "MANAGER_PAGE",
                           f"{lab['doc']} p{lab['target_leverage'][1]}" if lab else "manager page"))
        usage = lab["futures_usage_type"][0] if lab else None
        edges.append(_edge(f"ETF:{code}", f"FUTP:{und}", "USES_FUTURES", "PERMITTED" if lab else "MANAGER_PAGE",
                           f"{lab['doc']} p{lab['futures_usage_type'][1]}" if lab else "manager page",
                           usage=usage or "UNKNOWN"))
        if lab:
            doc_node = next((n for n in nodes if n.startswith(f"DOC:{lab['doc']}")), None)
            if doc_node:
                edges.append(_edge(rid, doc_node, "EVIDENCED_BY", "VERIFIED_DOC", f"p{lab['target_leverage'][1]}"))
            if btype == "FUTURES":
                edges.append(_edge(f"ETF:{code}", "RULE:INDEX_ROLL_D3", "GOVERNED_BY", "VERIFIED_DOC",
                                   "benchmark is the KRX single-stock futures index"))
            elif lab["roll_start_offset"][0] is not None:
                fr = f"RULE:FUNDROLL:{code}"
                nodes[fr] = _node(fr, "RollRule", f"Fund roll from D{lab['roll_start_offset'][0]} (split)",
                                  status="VERIFIED_DOC")
                edges.append(_edge(f"ETF:{code}", fr, "GOVERNED_BY", "VERIFIED_DOC", f"{lab['doc']} p{lab['roll_start_offset'][1]}"))
                if doc_node:
                    edges.append(_edge(fr, doc_node, "EVIDENCED_BY", "VERIFIED_DOC", f"p{lab['roll_start_offset'][1]}"))
        elif e["benchmark_type"] == "FUTURES":
            edges.append(_edge(f"ETF:{code}", "RULE:INDEX_ROLL_D3", "GOVERNED_BY", "MANAGER_PAGE",
                               "manager page states the KRX futures-index roll"))
    return {"nodes": nodes, "edges": edges}


def snapshots(base: dict) -> dict:
    exp = pd.read_parquet(ARTIFACTS / "data" / "exposure_panel.parquet")
    h = pd.read_parquet(ARTIFACTS / "data" / "pdf_holdings.parquet")
    fut = h[(h["kind"] == "FUTURES") & h["contract"].notna()]
    index = []
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "snapshots").mkdir(exist_ok=True)
    for d, g in exp.groupby("pdf_date"):
        nodes = dict(base["nodes"])
        edges = list(base["edges"])
        contracts = sorted(fut[fut["pdf_date"] == d]["contract"].unique())
        for c in contracts:
            und = "005930" if c.startswith("A11") else "000660"
            nodes[f"FUTC:{c}"] = _node(f"FUTC:{c}", "FuturesContract", c, expiry=str(contract_expiry(c)), underlying=und)
            edges.append(_edge(f"FUTP:{und}", f"FUTC:{c}", "LISTS", "VERIFIED_DOC", "NH master / KRX"))
        for a, b in zip(contracts, contracts[1:]):
            if a[:3] == b[:3]:
                edges.append(_edge(f"FUTC:{a}", f"FUTC:{b}", "ROLLS_TO", "DISCLOSED", f"both held in baskets on {d}",
                                   valid_from=d, valid_to=str(contract_expiry(a))))
        for _, r in g.iterrows():
            code = r["etf_code"]
            sub = fut[(fut["pdf_date"] == d) & (fut["etf_code"] == code)]
            for _, s in sub.iterrows():
                edges.append(_edge(f"ETF:{code}", f"FUTC:{s['contract']}", "DISCLOSED_EXPOSURE", "DISCLOSED",
                                   f"manager PDF {d}", valid_from=d, valid_to=d,
                                   weight=round(float(s["weight_pct"]) / 100, 4), qty_per_cu=float(s["qty_per_cu"])))
            if pd.notna(r["stock_w"]) and r["stock_w"]:
                edges.append(_edge(f"ETF:{code}", f"STK:{r['underlying']}", "HOLDS", "DISCLOSED", f"manager PDF {d}",
                                   valid_from=d, valid_to=d, weight=round(float(r["stock_w"]), 4)))
            if pd.notna(r["cu_value"]) and r["cu_value"]:
                adj = reset_adjustment(r["leverage"], r["cu_value"], 0.01)
                edges.append(_edge(f"ETF:{code}", f"FUTP:{r['underlying']}", "EXPECTED_DEMAND", "ESTIMATED",
                                   "dE = L(L-1)·A·r per creation unit for r = +1%; fund size unknown",
                                   valid_from=d, valid_to=d, krw_per_cu_per_1pct=round(adj),
                                   contracts_per_cu_if_all_futures=None))
        snap = {"date": d, "nodes": list(nodes.values()), "edges": edges}
        write_json(OUT / "snapshots" / f"{d}.json", snap, indent=None)
        index.append(d)
    return {"dates": index}


def run():
    base = static_graph()
    idx = snapshots(base)
    summary = {"generated_at": now_kst_iso(), "static_nodes": len(base["nodes"]), "static_edges": len(base["edges"]),
               "snapshot_dates": idx["dates"], "latest": idx["dates"][-1] if idx["dates"] else None,
               "edge_status_legend": ["VERIFIED_DOC", "MANAGER_PAGE", "DISCLOSED", "PERMITTED", "ESTIMATED"]}
    write_json(OUT / "graph_index.json", summary)
    write_json(OUT / "graph_static.json", {"nodes": list(base["nodes"].values()), "edges": base["edges"]}, indent=None)
    return summary


if __name__ == "__main__":
    s = run()
    print({k: (v if k != "snapshot_dates" else len(v)) for k, v in s.items()})
