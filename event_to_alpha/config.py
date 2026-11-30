"""Event-to-Alpha: paths, fixed universe, timing and protocol constants.

Every constant that affects results is also written into RESEARCH_PROTOCOL.json (frozen before results).
Local data (third-party / KOGL type 4 / publisher headlines) lives in data_local/, which is git-ignored.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PKG = Path(__file__).resolve().parent
REPO = PKG.parent
DATA = PKG / "data_local"           # git-ignored raw + derived panels
OUT = PKG / "outputs"               # committed aggregate results (CSV/JSON/MD)
DOCS = PKG / "docs"
CONFIGS = PKG / "configs"
for _d in (DATA, OUT, DOCS, CONFIGS):
    _d.mkdir(parents=True, exist_ok=True)


def _local() -> dict:
    p = CONFIGS / "local.json"      # git-ignored; machine-specific paths only (no secrets)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


LOCAL = _local()
# Existing Futures Alpha Graph artifacts (read-only reuse). Never written to.
FAG_ARTIFACTS = Path(os.environ.get("E2A_FAG_ARTIFACTS", LOCAL.get(
    "fag_artifacts",
    str(REPO.parent / "futures-alpha-graph-beta-940a72" / "futures_alpha_graph" / "artifacts"))))
OLLAMA_URL = os.environ.get("E2A_OLLAMA_URL", LOCAL.get("ollama_url", "http://127.0.0.1:11437"))
OLLAMA_MODEL = LOCAL.get("ollama_model", "qwen3:8b-q4_K_M")

PROTOCOL_VERSION = "e2a-protocol-1.0"
MODEL_VERSION = "ridge-wf-1.0"
LLM_PROMPT_VERSION = "event-intel-1.0"

# ----------------------------------------------------------------------------- universe (fixed)
# key -> KRX product name in data.go.kr panel, NH master code, contract spec.
UNIVERSE = {
    "MINI_KOSPI200": {"krx_product": "미니코스피200", "nh_code": "MKOSPI", "family": "EQUITY_INDEX",
                      "label": "미니코스피200 선물", "multiplier": 50_000, "tick": 0.02, "tick_value": 1_000},
    "KTB3": {"krx_product": "3년국채", "nh_code": "NKTB", "family": "RATES",
             "label": "3년 국채선물", "multiplier": 1_000_000, "tick": 0.01, "tick_value": 10_000},
    "KTB10": {"krx_product": "10년국채", "nh_code": "NLKTB", "family": "RATES",
              "label": "10년 국채선물", "multiplier": 1_000_000, "tick": 0.01, "tick_value": 10_000},
    "USDKRW": {"krx_product": "미국달러", "nh_code": "USD", "family": "FX",
               "label": "미국달러 선물", "multiplier": 10_000, "tick": 0.10, "tick_value": 1_000},
}
ALT_CANDIDATE = {"KOSPI200": {"krx_product": "코스피200", "nh_code": "KOSPI", "family": "EQUITY_INDEX",
                              "label": "코스피200 선물 (미니 대체 후보, 핵심 실험 제외)", "multiplier": 250_000,
                              "tick": 0.05, "tick_value": 12_500}}
ASSETS = list(UNIVERSE)

# ----------------------------------------------------------------------------- timing (KST)
INFO_CUTOFF_KST = "08:30"      # information set closes
SIGNAL_DEADLINE_KST = "08:40"  # analysis must be done before the opening auction closes (08:45)
KRX_OPEN_KST = "08:45"         # KRX derivatives regular session open (opening single-price auction)
KRX_CLOSE_KST = "15:45"        # regular session close (closing auction 15:35-15:45)
PLANNED_NH_ENTRY_KST = "09:05"  # live plan; historical 09:05 prices unavailable -> NOT_RUN in backtest
KRX_NIGHT_MARKET_START = "2025-06-09"  # KRX's own night derivatives market (verify in DATA_SOURCE_AUDIT)
EUREX_LINK_NIGHT_START = "2009-11-16"  # KOSPI200 futures night session via Eurex link (literature context)

# GDELT Global Frontpage Graph snapshot used per Korean trading day (UTC hour on the previous US day).
GFG_SNAPSHOT_HOUR_UTC = 22     # 22:00 UTC = 07:00 KST; file Last-Modified ~22:20 UTC (< 08:30 KST cutoff)
GFG_FALLBACK_HOURS_UTC = [21, 23]
GFG_FRONTPAGES = [  # fixed before collection; US financial / general news frontpages present in GFG
    "https://www.cnbc.com/", "https://www.marketwatch.com/", "https://www.wsj.com/", "https://www.foxbusiness.com/",
    "https://www.investing.com/", "https://seekingalpha.com/", "https://fortune.com/", "https://www.morningstar.com/",
    "https://www.kiplinger.com/", "https://www.ft.com/", "https://www.cnn.com/business", "https://www.nytimes.com/",
    "https://www.washingtonpost.com/", "https://www.businessinsider.com/", "https://finance.yahoo.com/",
    "https://www.reuters.com/", "https://www.bloomberg.com/", "https://apnews.com/", "https://www.barrons.com/",
]

# ----------------------------------------------------------------------------- costs (Track 1 model reused)
COMMISSION_RATE = 0.000098     # NH online futures rate used in Track 1 lowcost (KTB/USD marked ASSUMED there)
COST_MODELS = {"C0": 0.0, "C1": 0.0, "C2": 0.5, "C3": 1.0, "C4": 2.0}  # ticks per side on top of commission (C0 = none)
BASE_COST = "C3"

# ----------------------------------------------------------------------------- portfolio / risk (pre-defined)
CAPITAL_LEVELS = [100_000_000, 1_000_000_000, 10_000_000_000]
BASE_CAPITAL = 1_000_000_000
RISK_BUDGET_PER_TRADE = 0.0025   # target 1-day 1-sigma P&L per position = 0.25% of capital
MAX_GROSS_LEVERAGE = 3.0         # gross notional / capital
MAX_MARGIN_UTIL = 0.5            # margin used / capital
DAILY_LOSS_LIMIT = 0.01          # stop opening new positions after -1% day (virtual)
# Margin rates are filled from configs/margin_rates.json (source + date recorded there). Missing -> margin check UNVERIFIED.
MARGIN_FILE = CONFIGS / "margin_rates.json"


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
