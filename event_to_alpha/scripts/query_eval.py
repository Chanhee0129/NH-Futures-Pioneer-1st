"""Query Engine parsing check (LLM+constraints vs rule parser) -> outputs/QUERY_ENGINE_EVAL.json"""
from __future__ import annotations

import json

from event_to_alpha import config as C
from event_to_alpha.query import engine as Q

CASES = [
    ("미국 고용시장 둔화 이벤트 이후 국내 국채선물의 수익률을 분석해 줘.", {"event_filter": "NFP_WEAKER", "shock_type": "GROWTH", "universe": {"KTB3", "KTB10"}}),
    ("미국 인플레이션 충격 이후 달러선물과 국채선물로 바스켓을 구성해 줘.", {"shock_type": "INFLATION", "universe": {"USDKRW", "KTB3", "KTB10"}, "direction_rule": "GRAPH_SIGN"}),
    ("미국 기술주 하락이 국내 지수선물에 미치는 영향을 거래비용까지 포함해 검증해 줘.", {"event_filter": "US_TECH_SELLOFF", "universe": {"MINI_KOSPI200"}, "cost_model": "C3"}),
    ("FOMC 이후 10년 국채선물 5일 수익률은?", {"event_filter": "FOMC_STATEMENT", "shock_type": "MONETARY_POLICY", "universe": {"KTB10"}, "holding_policy": "FIVE_DAY_SENSITIVITY"}),
    ("삼성전자 주식선물로 CPI 전략을 만들어 줘", {"universe_not_contains": "SAMSUNG"}),
    ("2019년 CPI 발표 후 달러선물", {"universe": {"USDKRW"}, "status": "DATA_UNAVAILABLE"}),
]


def check(spec, res, exp):
    ok = {}
    for k, v in exp.items():
        if k == "universe":
            ok[k] = set(spec["universe"]) == v
        elif k == "universe_not_contains":
            ok[k] = all(v not in a for a in spec["universe"])
        elif k == "status":
            ok[k] = res["status"] == v
        else:
            ok[k] = spec.get(k) == v
    return ok


def main():
    out = []
    for q, exp in CASES:
        for use in (True, False):
            p = Q.parse(q, use_llm=use)
            r = Q.run(p["spec"])
            ok = check(p["spec"], r, exp)
            out.append({"question": q, "parser": p["parser"], "overrides": p.get("overrides", []), "spec": p["spec"], "checks": ok,
                        "all_ok": all(ok.values()), "result_status": r["status"]})
    summ = {"llm_plus_constraints_ok": sum(o["all_ok"] for o in out[0::2]), "rule_parser_ok": sum(o["all_ok"] for o in out[1::2]),
            "n_cases": len(CASES), "cases": out}
    C.write_json(C.OUT / "QUERY_ENGINE_EVAL.json", summ)
    return summ


if __name__ == "__main__":
    s = main()
    for o in s["cases"]:
        print(o["all_ok"], o["result_status"], o["parser"][:45], {k: v for k, v in o["checks"].items() if not v})
    print("LLM+constraints", s["llm_plus_constraints_ok"], "/", s["n_cases"], " rule", s["rule_parser_ok"], "/", s["n_cases"])
