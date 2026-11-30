"""Cost-aware factors — pre-registered research protocol (caf-1.0).

  python -m futures_alpha_graph.research.cost_aware_factors.protocol write    (draft, may be rewritten before freeze)
  python -m futures_alpha_graph.research.cost_aware_factors.protocol freeze   (once, before the main LLM generation)

The frozen file configs/cost_aware_factors.json and its SHA-256 (configs/cost_aware_factors.sha256) fix: data,
features, universes, the B0 traditional factors, the R0 random-control generator, the generation settings and the
hashes of the prompt sources, validation rules V1-V6, timings E0-E4, costs C0-C5, policies P0-P4, folds, hypothesis
tests, selection rule and verdict mapping. Every evaluation module calls load(require_frozen=True).
"""
from __future__ import annotations

import hashlib
import json
import sys

from futures_alpha_graph.settings import PKG, now_kst_iso

CFG = PKG / "configs" / "cost_aware_factors.json"
SHA = PKG / "configs" / "cost_aware_factors.sha256"
SRC = PKG / "research" / "cost_aware_factors"

X = '"X"'
B0 = [  # (id, expr, declared direction, horizon, classes, rationale)
    ("B0-MOM20", f'cumret({X}, 20)', "positive", 20, "ABCD", "time-series / cross-sectional momentum, 1 month"),
    ("B0-MOM60", f'cumret({X}, 60)', "positive", 20, "ABCD", "momentum, 3 months"),
    ("B0-MOM120", f'cumret({X}, 120) - cumret({X}, 20)', "positive", 20, "ABCD", "momentum 6-1 months"),
    ("B0-REV5", f'cumret({X}, 5)', "negative", 5, "ABCD", "short-term reversal"),
    ("B0-CARRY", f'carry({X})', "negative", 20, "ABCD", "carry: futures premium over spot predicts lower futures return"),
    ("B0-ROLL", f'term({X})', "negative", 20, "ABCD", "roll yield: second contract above main = contango"),
    ("B0-VOL", f'ts_std(ret({X}), 20)', "negative", 20, "ABCD", "low volatility"),
    ("B0-VOLSURP", f'vol({X}) / ts_mean(vol({X}), 60) - 1', "positive", 5, "ABCD", "volume surprise / attention"),
    ("B0-OICHG", f'diff(log(oi({X})), 5)', "positive", 5, "ABCD", "open-interest change"),
    ("B0-BASIS", f'zscore(basis({X}) / spot({X}), 60)', "positive", 5, "ABCD", "basis (spot - futures) relative to its history"),
    ("B0-A-PREMZ", f'zscore(prem({X}), 20)', "negative", 5, "A", "index futures mispricing reverts"),
    ("B0-A-VKOSPI", f'zscore(vkospi({X}), 60)', "positive", 20, "A", "high implied volatility carries a risk premium"),
    ("B0-B-YLDMOM", f'diff(yld({X}), 20)', "negative", 20, "B", "yield momentum: falling yields -> rising bond futures"),
    ("B0-B-SLOPE", f'ktb10y({X}) - ktb3y({X})', "positive", 20, "B", "steep curve -> term premium / roll-down"),
    ("B0-B-USSPILL", f'diff(us10y({X}), 5)', "negative", 5, "B", "US yield moves spill over to KTB"),
    ("B0-C-DXYMOM", f'diff(log(dxy({X})), 20)', "positive", 20, "C", "dollar cycle momentum (KRW weakens with a strong dollar)"),
    ("B0-C-RDIFF", f'diff(krwrate({X}) - us3m({X}), 20)', "negative", 20, "C", "rising KRW-USD rate differential strengthens KRW"),
    ("B0-D-MKTREL", f'cumret({X}, 20) - log(kospi({X}) / lag(kospi({X}), 20))', "positive", 20, "D", "relative strength vs market"),
    ("B0-D-IVOL", f'ts_std(resid(ret({X}), diff(log(kospi({X})), 1), 60), 20)', "negative", 20, "D", "idiosyncratic volatility"),
]

FOLDS = [  # train (fit), validation (select), test (historical evaluation)
    {"fold": "F1", "train": ["2020-07-01", "2022-06-30"], "val": ["2022-07-01", "2022-12-31"], "test": ["2023-01-01", "2023-12-31"]},
    {"fold": "F2", "train": ["2020-07-01", "2023-06-30"], "val": ["2023-07-01", "2023-12-31"], "test": ["2024-01-01", "2024-12-31"]},
    {"fold": "F3", "train": ["2020-07-01", "2024-06-30"], "val": ["2024-07-01", "2024-12-31"], "test": ["2025-01-01", "2025-12-31"]},
    {"fold": "F4", "train": ["2020-07-01", "2025-06-30"], "val": ["2025-07-01", "2025-12-31"], "test": ["2026-01-01", "2026-11-26"]},
]


def sha_file(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def config() -> dict:
    kb = PKG / "reports" / "cost_aware_factors" / "KNOWLEDGE_PROMPT_PACKS.json"
    return {
        "version": "caf-1.0",
        "written_at": now_kst_iso(),
        "title": "Cost-aware LLM factor discovery for Korean futures",
        "data": {"panel": "Track 1 KRX panel (data.go.kr FSC derivative API) 2020-01-03..2026-11-26, raw git-ignored (KOGL 4)",
                 "extra": "FRED DGS3MO/DGS2/DGS10/VIXCLS (lag 2 calendar days), DTWEXBGS (lag 10), BOK base rate (decision date)",
                 "costs": "artifacts/track1_dataset/lowcost/cost_daily.parquet (corrected ticks, NH online commission)",
                 "not_available": ["investor flows", "dividends / expected dividends", "program trading", "stock-level OHLCV and market cap "
                                   "(data.go.kr stock API key not registered)", "historical bid/ask spreads", "historical margins",
                                   "industry classification", "KTB deliverable basket details", "economic-release vintages (only policy rate used)"]},
        "groups": {"A": "EQUITY_INDEX (time series)", "B": "RATES / KTB (time series)", "C": "FX (time series)", "D": "SINGLE_STOCK (cross section)"},
        "universe": {"liquidity": "trailing 60-session median volume >= 100 contracts and median traded value >= 1bn KRW, >= 60 obs, traded today",
                     "dedup": "mini KOSPI200 excluded from research (same underlying as KOSPI200); may be used for execution",
                     "survivorship": "all listed and delisted products/contracts of the panel; eligibility from past data only"},
        "factor_sets": {
            "B0": [dict(zip(("factor_id", "expr", "direction", "horizon", "classes", "rationale"), b)) for b in B0],
            "B1": {"source": "configs/track1_paper40.json (paper40-1.0, 39 with expressions), unchanged, applied to every class",
                   "sha256": sha_file(PKG / "configs" / "track1_paper40.json"), "direction": "estimated on train", "horizon": 1},
            "B2_B3_B4": "LLM, 10 per class per arm (2 calls x 5), see generation",
            "R0": {"description": "random-formula control for H5: 10 per class, seeded grammar sampler (random_control.py)", "seed": 7}},
        "generation": {"model": "qwen3:8b-q4_K_M", "model_digest": "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41",
                       "base_url": "http://127.0.0.1:11435", "provider": "local Ollama (no API cost)", "arms": ["B2", "B3", "B4"],
                       "temperature": 0.7, "top_p": 0.9, "think": False, "num_predict": 3500, "num_ctx": 8192, "format": "json",
                       "factors_per_call": 5, "calls_per_arm_class": 2, "pilot_factors_per_arm": 2, "seed_base": 20261130,
                       "retries_on_unparsable": 1, "order": "class -> batch -> arm (interleaved)",
                       "prompt_sources_sha256": {"prompts.py": sha_file(SRC / "prompts.py"), "random_control.py": sha_file(SRC / "random_control.py"),
                                                 "KNOWLEDGE_PROMPT_PACKS.json": sha_file(kb) if kb.exists() else None},
                       "repairs_allowed": "none beyond JSON-mode decoding and the deterministic placeholder conversion prompts.to_dsl (X -> \"X\"); a changed formula is a new candidate",
                       "pilot": {"v1": "formulas written with quoted \"X\" broke JSON escaping (B2 2/2, B3 0/2, B4 1/2 parsed; repeat-limit aborts)",
                                 "v2": "placeholder written unquoted (X) and converted in code: B2 2/2, B3 2/2, B4 2/2 parse; pilot factors are never evaluated"},
                       "no_extra_generation": "no arm gets extra factors because its factors failed"},
        "validation": {
            "V1_syntax": "cdsl.parse (<=80 nodes, depth<=10, <=600 chars), only product \"X\", windows 1..250, evaluates without error",
            "V2_financial": "dimensional analysis: + or - between non-constant terms of different units (price, return/ratio, count, money, days, percent-rate) "
                            "outside a normalising function = UNIT_MISMATCH (fail); accessor undefined for the class (e.g. yld outside KTB) = fail via coverage; "
                            "direction must be positive/negative; horizon 1..60",
            "V3_temporal": "prefix-truncation test at 3 cut dates (values before the cut must not change); amt() -> next-close execution",
            "V4_redundancy": "exact canonical duplicate within arm-class = fail; |Spearman| >= 0.95 with an earlier factor of the same arm-class on train = REDUNDANT warning; "
                             "max |corr| with B1 reported",
            "V5_complexity": "hard limits as V1; > 6 distinct windows = warning",
            "V6_coverage": "historical-evaluation median instruments with a value per day >= 1 (A,B,C) or >= 20 (D) and finite share >= 50%; NH computability recorded",
            "valid": "passes V1, V2, V3, V4 (not exact duplicate), V5, V6"},
        "signal": {"ts_normalisation": "per instrument rolling z-score over 250 sessions (min 120), clipped +-3 (A,B,C)",
                   "cs_normalisation": "daily cross-sectional z-score among eligible stocks, clipped +-3 (D)",
                   "direction": "sign of mean train IC at the factor's horizon (declared direction recorded; agreement reported)",
                   "horizon": "declared prediction_horizon_days snapped to {1,3,5,10,20}; B1 uses 1",
                   "horizons_reported": [1, 3, 5, 10, 20]},
        "timing": {"E0": "same-day relation (diagnostic only)", "E1": "same close D (overstates; not executable)",
                   "E2": "next open D+1 -> open D+2", "E3": "next close D+1 -> close D+2",
                   "E4": "primary: E2 when every input is known at the D close (OHLCV, OI, spot, second contract, lagged macro); E3 when amt() is used "
                         "(data.go.kr publishes D+1 13:00)"},
        "costs_per_side": {"C0": "0", "C1": "commission", "C2": "C1 + 0.5 tick", "C3": "C1 + 1 tick (primary)", "C4": "C1 + 2 ticks",
                           "C5": "C1 + half the measured NH snapshot spread: one session only (2026-11-27) -> UNVERIFIED for history",
                           "trade_cost": "sum |w_t - w_t-1| x cost; held positions pay nothing", "roll": "2 x |w| x cost on the main-contract roll day"},
        "policies": {"P0": "daily: TS sign(s) full position / CS top-bottom 10%", "P1": "periodic rebalancing every 5, 10, 20 sessions",
                     "P2": "entry-hold buffer: TS enter |s|>1 exit |s|<0.25 or sign change / CS enter top-bottom 10% keep within 25%",
                     "P3": "cost-aware: expected h-day return beta*s (beta = train pooled OLS); enter when |E| > 2 x C3 cost, exit when |E| < C3 cost "
                           "or sign change (CS also within top-bottom 25%)",
                     "P4": "time-series positioning: long s>1, short s<-1, flat otherwise (D: own-history z)",
                     "sizing": "TS: w = pos x min(0.10 / vol60, 4) / N_eligible(class); CS: equal weight, gross 1 (0.5 per side), >= 20 names"},
        "folds": FOLDS, "embargo_sessions": 20,
        "historical_evaluation": "concatenated test segments 2023-01-01..2026-11-26 (data already used in earlier Track 1 studies: not a clean holdout)",
        "forward_test": "new KRX sessions after the freeze commit; NOT RUN in this study",
        "primary_configuration": {"timing": "E4", "cost": "C3", "policy": "P0 (factor effect) and P2 (low-turnover effect)",
                                  "period": "historical evaluation", "unit": "factor x class"},
        "hypotheses": {
            "H1": "B3 > B2: gross Sharpe (E4, C0, P0), intention-to-treat (invalid factor = 0); secondary validity rate, direction agreement, |rank IC|",
            "H2": "PRIMARY. B4 > B3: net Sharpe (E4, C3, P0) intention-to-treat; co-primary lower turnover and higher break-even cost; secondary P2 and valid-only",
            "H3": "class-specific (B3+B4 and B0 class factors) > generic B1 on the same class: net Sharpe (E4, C3, P2)",
            "H4": "single stocks: signal autocorrelation vs net Sharpe (Spearman); P1_20 and P2 vs P0 paired (Wilcoxon)",
            "H5": "economic (B0, B2-B4) vs random R0: share of factors whose test-fold Sharpe has the same sign in >= 3 of 4 folds",
            "test": "one-sided permutation test of the median difference, stratified by class, 10,000 permutations, alpha 0.05; "
                    "BH-FDR q = 0.10 over factor-level HAC t (Newey-West, 10 lags) of net returns; White reality check (stationary bootstrap, "
                    "mean block 10, 2,000 reps) over all factor x class P0 net series; deflated Sharpe for selected portfolios"},
        "selection": {
            "pool": "valid factors of B0-B4 (R0 excluded), per class",
            "walk_forward": "for test fold k use only validation segments 1..k: factor-policy eligible if mean validation net Sharpe (E4, C3) >= 0.5 "
                            "and NH-computable; per class pick up to 3 by validation net Sharpe with pairwise train |corr| < 0.5; equal weight within class; "
                            "classes combined with weights inverse to their train-period volatility",
            "candidate_criteria": "historical-evaluation net Sharpe >= 0.5 (E4, C3); positive net return in >= 2 of the 3 complete test folds F1-F3; "
                                  "no instrument > 50% of PnL; net Sharpe > 0 at C4; prefix test pass",
            "no_candidate": "no DEMO trading; virtual / read-only operation only"},
        "verdict": {"GO — DEMO APPROVAL REQUIRED": "candidate criteria met, deflated Sharpe > 0.95 or reality-check p < 0.05, NH integer-contract feasible",
                    "CONDITIONAL GO — FORWARD VALIDATION REQUIRED": "candidate criteria met but the multiple-testing test not passed",
                    "RESEARCH ONLY": "no candidate, but at least one hypothesis test significant",
                    "NO-GO": "no candidate and no hypothesis supported",
                    "DATA LIMITED": "core data missing so that the evaluation cannot be run"},
        "llm_api_cost_usd": 0, "nh_orders": 0, "paid_data_usd": 0,
    }


def write():
    CFG.write_text(json.dumps(config(), ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", CFG)


def freeze():
    if SHA.exists():
        raise SystemExit("already frozen; do not re-freeze")
    write()
    SHA.write_text(sha_file(CFG) + "\n", encoding="utf-8")
    print("frozen", SHA.read_text().strip())


def load(require_frozen: bool = True) -> dict:
    if require_frozen:
        if not SHA.exists() or sha_file(CFG) != SHA.read_text().strip():
            raise SystemExit("protocol not frozen or changed after freeze")
        cfg = json.loads(CFG.read_text(encoding="utf-8"))
        ps = cfg["generation"]["prompt_sources_sha256"]
        if sha_file(SRC / "prompts.py") != ps["prompts.py"]:
            raise SystemExit("prompts.py changed after freeze")
        return cfg
    return config() if not CFG.exists() else json.loads(CFG.read_text(encoding="utf-8"))


if __name__ == "__main__":
    {"write": write, "freeze": freeze}[sys.argv[1]]()
