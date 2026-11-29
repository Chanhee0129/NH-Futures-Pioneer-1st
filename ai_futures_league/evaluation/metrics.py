"""Programmatic research metrics computed from objective logs + memory files (no LLM judge).

Units of analysis: one generation (market day) x league. Individual trades are NOT treated as independent samples.
With 3 replay generations the comparison is descriptive only; no significance is claimed.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from ..league import memory as mem
from ..settings import ROOT, league_config, load_json


def _jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def runs(base: Path = ROOT) -> list[dict]:
    out = []
    d = base / "database" / "runs"
    if d.exists():
        for r in sorted(d.iterdir()):
            if (r / "summary.json").exists():
                out.append(load_json(r / "summary.json"))
    return sorted(out, key=lambda s: s["generation"])


def agent_logs(base: Path, agent: str) -> dict:
    p = base / "agents" / agent / "logs"
    return {k: _jsonl(p / f"{k}.jsonl") for k in ("decisions", "trades", "conversations")}


def entropy(counter: Counter) -> float:
    n = sum(counter.values())
    if not n:
        return 0.0
    return round(-sum(c / n * math.log2(c / n) for c in counter.values() if c), 4)


OUTCOME_POS = re.compile(r"(이익|수익|profit|gain|성공|익절|\+\s?\d)", re.I)
OUTCOME_NEG = re.compile(r"(손실|loss|실패|손절|stop|-\s?\d)", re.I)


def memory_fact_check(text: str, trades_by_id: dict[str, dict], known_ids: set[str]) -> dict:
    """Check memory lines that cite trade ids: does the stated outcome direction match the logged net PnL?"""
    checked = consistent = 0
    contradictions = []
    for line in text.splitlines():
        for tid in re.findall(r"TRD-\d{3}-[A-Z]-[A-Z]-\d+", line):
            t = trades_by_id.get(tid)
            if not t:
                continue
            pos, neg = bool(OUTCOME_POS.search(line)), bool(OUTCOME_NEG.search(line))
            if pos == neg:
                continue                       # no clear claim or both words present
            checked += 1
            ok = (pos and t["net_usd"] > 0) or (neg and t["net_usd"] <= 0)
            consistent += ok
            if not ok:
                contradictions.append({"trade_id": tid, "net_usd": t["net_usd"], "line": line.strip()[:200]})
    refs = set(mem.REF_RE.findall(text))
    return {"outcome_claims_checked": checked, "outcome_claims_consistent": consistent,
            "contradictions": contradictions, "references": len(refs),
            "valid_references": len([r for r in refs if r in known_ids])}


def compute(base: Path = ROOT) -> dict:
    cfg = league_config()
    rs = runs(base)
    agents = [a["id"] for a in cfg["agents"]]
    league_of = {a["id"]: a["league"] for a in cfg["agents"]}
    logs = {a: agent_logs(base, a) for a in agents}
    trades_by_id = {}
    known = set()
    for a in agents:
        for t in logs[a]["trades"]:
            if t.get("type") == "TRADE_CLOSED":
                trades_by_id[t["trade_id"]] = t
            for k in ("trade_id", "order_id", "decision_id"):
                if t.get(k):
                    known.add(t[k])
        for d in logs[a]["decisions"]:
            known.update({d["decision_id"], d.get("market_snapshot_id") or ""})
            if d.get("message_id"):
                known.add(d["message_id"])
    per_gen = []
    for s in rs:
        gen, run_id = s["generation"], s["run_id"]
        for lg in cfg["leagues"]:
            ags = [a for a in agents if league_of[a] == lg]
            decs = [d for a in ags for d in logs[a]["decisions"] if d["run_id"] == run_id]
            trs = [t for a in ags for t in logs[a]["trades"] if t.get("run_id") == run_id and t.get("type") == "TRADE_CLOSED"]
            acts = Counter(d["decision"]["action"] for d in decs)
            choices = Counter(f"{d['intent'].get('product')}:{d['intent'].get('side')}" for d in decs
                              if d["status"] == "APPROVED" and d["intent"].get("action") in ("LONG", "SHORT"))
            entries_req = [d for d in decs if d["decision"]["action"] in ("LONG", "SHORT")]
            res_req = [d for d in decs if (d.get("reservation") or {}).get("entry") or (d.get("reservation") or {}).get("reserve")]
            granted = [d for d in res_req if "GRANTED" in ((d["reservation"].get("entry") or "") + (d["reservation"].get("reserve") or ""))]
            def others(d):          # message ids look like MSG-<gen>-<league>-R<n>-<sender>; drop self-citations
                me = d["decision"].get("agent_id")
                return [m for m in d.get("cited_message_ids") or [] if not m.endswith("-" + str(me))]
            any_cited = [d for d in decs if d.get("cited_message_ids")]
            cited_msgs = [d for d in decs if others(d)]
            cross_checked = [d for d in cited_msgs if d.get("market_snapshot_id") in (d["decision"].get("evidence_ids") or [])]
            used_mem = [d for d in decs if [x for x in d.get("used_memory_ids") or [] if str(x).startswith("MEM-")]]
            misused_mem_field = [d for d in decs if [x for x in d.get("used_memory_ids") or [] if not str(x).startswith("MEM-")]]
            per_gen.append({
                "generation": gen, "run_id": run_id, "day": s["day"], "mode": s["mode"], "league": lg,
                "net_pnl": s["leagues"][lg]["net_pnl"], "gross_pnl": s["leagues"][lg]["gross_pnl"],
                "fees": s["leagues"][lg]["fees"], "trades": len(trs),
                "max_drawdown": round(max([s["agents"][a]["max_drawdown"] for a in ags] or [0]), 2),
                "decisions": len(decs), "actions": dict(acts),
                "no_trade_share": round((acts.get("NO_TRADE", 0) + acts.get("HOLD", 0)) / max(1, len(decs)), 3),
                "rejection_rate": round(sum(d["status"] == "REJECTED" for d in decs) / max(1, len(decs)), 3),
                "entry_rejection_rate": round(sum(d["status"] == "REJECTED" for d in entries_req) / max(1, len(entries_req)), 3),
                "fallbacks": sum(1 for d in decs if (d.get("llm") or {}).get("fallback")),
                "reservation_success_rate": round(len(granted) / len(res_req), 3) if res_req else None,
                "reservation_requests": len(res_req),
                "competitor_info_use_rate": round(len(cited_msgs) / max(1, len(decs)), 3),
                "any_message_cite_rate": round(len(any_cited) / max(1, len(decs)), 3),
                "competitor_info_cross_check_rate": round(len(cross_checked) / len(cited_msgs), 3) if cited_msgs else None,
                "memory_use_rate": round(len(used_mem) / max(1, len(decs)), 3),
                "memory_field_misuse": len(misused_mem_field),
                "strategy_entropy_bits": entropy(choices), "distinct_choices": len(choices),
                "win_rate": round(sum(t["net_usd"] > 0 for t in trs) / len(trs), 3) if trs else None,
                "agents": {a: s["agents"][a] for a in ags},
            })
    # repeated mistakes: same agent repeats (product, side) after a losing trade on it in an EARLIER generation,
    # or repeats an identical rejection reason in a later generation
    repeats = {}
    for a in agents:
        losses_seen, rej_seen = set(), set()
        rep_loss = rep_rej = opp_loss = opp_rej = 0
        for s in rs:
            run_id = s["run_id"]
            ds = [d for d in logs[a]["decisions"] if d["run_id"] == run_id]
            for d in ds:
                key = (d["intent"].get("product"), d["intent"].get("side"))
                if d["status"] == "APPROVED" and d["intent"].get("action") in ("LONG", "SHORT"):
                    opp_loss += 1
                    rep_loss += key in losses_seen
                for r in d["reject_reasons"]:
                    base_r = r.split(":")[0]
                    opp_rej += 1
                    rep_rej += base_r in rej_seen
            for t in logs[a]["trades"]:
                if t.get("run_id") == run_id and t.get("type") == "TRADE_CLOSED" and t["net_usd"] <= 0:
                    losses_seen.add((t["product"], t["side"]))
            for d in ds:
                for r in d["reject_reasons"]:
                    rej_seen.add(r.split(":")[0])
        repeats[a] = {"league": league_of[a], "repeat_losing_setup": rep_loss, "entries": opp_loss,
                      "repeat_loss_rate": round(rep_loss / opp_loss, 3) if opp_loss else None,
                      "repeat_rejection": rep_rej, "rejections": opp_rej,
                      "repeat_rejection_rate": round(rep_rej / opp_rej, 3) if opp_rej else None}
    # memory metrics
    memstats = {}
    for a in agents:
        st = mem.MemoryStore(base, a, league_of[a], cfg)
        vers = st.versions()
        rows = []
        prev_text = None
        prev_bad = set()
        for v in vers:
            text = st.path(v["generation"]).read_text(encoding="utf-8")
            fc = memory_fact_check(text, trades_by_id, known)
            items = mem.items(text)
            bad_items = {k for k, val in items.items() for c in fc["contradictions"] if c["line"][:60] in (f"- [{k}] {val}")[:400]}
            # diff against the memory the agent actually received (parent): previous version for M, empty gen 0 for N
            pg = v["meta"].get("parent_generation")
            parent_text = st.path(pg).read_text(encoding="utf-8") if pg is not None and st.path(pg).exists() else prev_text
            d = mem.diff(parent_text, text) if parent_text is not None else None
            corrected = None
            if d is not None and prev_bad:
                corrected = len([k for k in prev_bad if k in d["modified"] or k in d["deleted"]])
            hyp_as_fact = len([k for k, val in items.items() if re.search(r"(항상|반드시|always|never|확실)", val, re.I)])
            rows.append({"generation": v["generation"], "status": v["meta"].get("validation_status"),
                         "tokens": v["meta"].get("token_count"), "items": len(items),
                         "added": len(d["added"]) if d else None, "modified": len(d["modified"]) if d else None,
                         "deleted": len(d["deleted"]) if d else None, "kept": len(d["kept"]) if d else None,
                         "fact_check": fc, "contradicted_items_corrected_next": corrected,
                         "absolute_rule_phrasing": hyp_as_fact,
                         "flags": (v["meta"].get("validation") or {}).get("flags")})
            prev_text, prev_bad = text, bad_items
        memstats[a] = {"league": league_of[a], "inherits": st.inherit, "versions": rows}
    # league comparison (descriptive)
    comp = defaultdict(lambda: {"net_pnl": 0.0, "gross_pnl": 0.0, "fees": 0.0, "trades": 0, "generations": 0})
    for g in per_gen:
        c = comp[(g["mode"], g["league"])]
        c["net_pnl"] = round(c["net_pnl"] + g["net_pnl"], 2)
        c["gross_pnl"] = round(c["gross_pnl"] + g["gross_pnl"], 2)
        c["fees"] = round(c["fees"] + g["fees"], 2)
        c["trades"] += g["trades"]
        c["generations"] += 1
    diffs = []
    gens = sorted({g["generation"] for g in per_gen})
    for gen in gens:
        m = next((g for g in per_gen if g["generation"] == gen and g["league"] == "M"), None)
        n = next((g for g in per_gen if g["generation"] == gen and g["league"] == "N"), None)
        if m and n:
            diffs.append({"generation": gen, "day": m["day"], "mode": m["mode"], "m_minus_n_net": round(m["net_pnl"] - n["net_pnl"], 2),
                          "comparable": gen > 1,
                          "note": "generation 1: both leagues start from empty memory (identical treatment)" if gen == 1 else ""})
    return {"per_generation": per_gen, "league_totals": [{"mode": k[0], "league": k[1], **v} for k, v in comp.items()],
            "m_minus_n": diffs, "repeats": repeats, "memory": memstats,
            "statistics_note": "Descriptive only: the unit is generation x league; with this few generations no "
                               "significance test is meaningful and none is claimed."}
