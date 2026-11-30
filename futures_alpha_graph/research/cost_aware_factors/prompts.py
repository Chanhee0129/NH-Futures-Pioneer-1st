"""Cost-aware factors — prompt templates for the B2 / B3 / B4 arms (frozen with the protocol).

The three arms receive the same system prompt, the same variable dictionary, the same rules and the same output
schema. Only these blocks differ (the experimental manipulation):
  B2 Vanilla        nothing extra
  B3 Finance-aware  + KNOWLEDGE block (reports/cost_aware_factors/KNOWLEDGE_PROMPT_PACKS.json, one per asset class)
  B4 Cost-aware     + KNOWLEDGE block + COST block (measured KRX costs, tick sizes, liquidity, data timing, NH DEMO
                      contract-count constraints) + COST INSTRUCTION (brief section 9.5)
No arm sees any return, backtest or evaluation-period result.
"""
from __future__ import annotations

import json
import re

from futures_alpha_graph.settings import PKG

KB_FILE = PKG / "reports" / "cost_aware_factors" / "KNOWLEDGE_PROMPT_PACKS.json"
CLASSES = {"A": "EQUITY_INDEX", "B": "TREASURY_BOND", "C": "CURRENCY", "D": "SINGLE_STOCK"}
CLASS_TEXT = {
    "A": "Korean equity index futures listed on KRX (KOSPI200, KOSDAQ150, KRX300 and sector index futures). Each instrument is "
         "a separate time series; usually 3 to 8 are liquid on a given day, so the signal is used mainly as a time-series "
         "long/short signal on each instrument.",
    "B": "Korean Treasury Bond (KTB) futures listed on KRX (3-year, 10-year and, since 2024, 30-year). Usually 2 or 3 are "
         "liquid, so the signal is used as a time-series long/short signal on each instrument.",
    "C": "Korean currency futures listed on KRX (USD/KRW, JPY/KRW per 100 yen, EUR/KRW). Usually 2 or 3 are liquid, so the "
         "signal is used as a time-series long/short signal on each instrument. A long position profits when KRW weakens.",
    "D": "Korean single-stock futures listed on KRX (about 100 to 250 liquid underlyings per day). The signal is used to rank "
         "the stocks cross-sectionally every day (long the highest scores, short the lowest).",
}

SYSTEM = ("You are an AI quant researcher. You design new, economically motivated, mathematically computable price factors "
          "for futures. A deterministic Python engine computes your formulas later; you never trade and never see results. "
          "You answer with one JSON object only.")

VARIABLES = """DATA AVAILABLE (daily, one row per KRX session, main contract of each instrument; X is the instrument placeholder, written without quotes)
Per-instrument series:
  cl(X) op(X) hi(X) lo(X)  close/open/high/low on a continuous same-contract return index (comparable across days)
  ret(X)   daily log return of the futures (close to close, same contract)
  vol(X)   contracts traded            amt(X)  traded value in KRW (exchange reported)
  oi(X)    open interest (contracts)   cl2(X)  close of the second (next) contract, raw price
  spot(X)  underlying spot price/level of the same day (index level, KTB basket price, FX spot rate, stock price)
  basis(X) spot - futures (raw prices)    prem(X)  (futures - spot) / spot
  dte(X)   calendar days to the main contract's last trading day
  term(X)  cl2 / raw futures close - 1 (calendar spread between second and main contract)
  carry(X) prem * 365 / dte (annualised premium of futures over spot)
  yld(X)   implied yield in percent of a KTB futures contract (NaN for non-bond instruments)
Market-wide series (same value for every instrument; the argument X is still written):
  kospi(X) KOSPI200 index close      vkospi(X) VKOSPI implied volatility index
  usdkrw(X) USD/KRW spot              ktb3y(X) / ktb10y(X)  3y / 10y KTB futures implied yields in %
  us3m(X) us2y(X) us10y(X)  US Treasury yields in %     vix(X)  CBOE VIX
  dxy(X)  broad US dollar index      bok(X)  Bank of Korea base rate in %
  krwrate(X)  market-implied KRW short rate in % (from USD/KRW futures basis plus the US 3-month rate)
  cumret(X, n)  sum of the last n daily log returns
FORMULA LANGUAGE (formula_dsl): one expression using only the series above, numbers and these functions:
  lag(x,n) diff(x,n) ts_mean(x,n) ts_std(x,n) ts_sum(x,n) zscore(x,n) ts_max(x,n) ts_min(x,n) ewm(x,n) ts_rank(x,n)
  ts_corr(x,y,n) ts_beta(y,x,n) resid(y,x,n) log(x) abs(x) sign(x) sqrt(x) tanh(x) clip(x,lo,hi) where(c,a,b) gt(x,y)
  lt(x,y) max2(x,y) min2(x,y) and + - * /. Windows n are integers 1..250. All windows end at the current day; lag
  n >= 1 looks back n days. No other functions, no Python, no future values. At most 40 terms.
  Write X without quotes inside formulas, e.g. cl(X), cumret(X, 20).
  Example of valid syntax only (not a suggestion): zscore(cl(X) / ts_mean(cl(X), 20) - 1, 120)
The value is computed after the close of day t from data of day t and earlier; a higher value means a higher
expected future return for factor_direction "positive" (use "negative" if a higher value predicts lower returns)."""

RULES = """RULES
- Start from an economic hypothesis; then write a computable formula that measures it.
- Use only the data listed above. Never use future information.
- Keep formulas simple; avoid needless nonlinear transforms and many window combinations.
- Make the factors different from each other and from plain textbook one-liners where possible.
- State the future return horizon (in trading days) the factor is meant to predict, why it should predict it, in which
  market conditions it may fail, and the failure conditions.
- Do not claim or invent any accuracy, Sharpe ratio or return; you have no results."""

SCHEMA = """OUTPUT: a JSON object {"factors": [ ... ]} with exactly N_FACTORS items, each with these keys:
{"factor_name": "", "economic_hypothesis": "", "economic_mechanism": "", "required_features": [],
 "formula_dsl": "", "factor_direction": "positive|negative", "lookback_days": 0, "prediction_horizon_days": 0,
 "suggested_holding_days": 0, "normalization_method": "", "expected_signal_persistence": "",
 "turnover_rationale": "", "transaction_cost_considerations": "", "data_availability_requirements": [],
 "failure_conditions": [], "related_research": []}
Write "NOT_PROVIDED" in transaction_cost_considerations if no measured trading costs were given above. related_research
may list only works you are sure exist (or stay empty)."""

COST_INSTRUCTION = """COST-AWARE INSTRUCTION
Transaction costs are real and differ by asset class. To overcome them, care about profit after trading, not only
short-term predictability. In particular consider: signals that persist for 5 to 20 days rather than 1 day; formulas
that are not sensitive to noise and do not overreact to small price changes; stable signals that let an existing
position be kept; signals that respond to price moves large relative to the expected trading cost; and the different
costs and liquidity of each instrument. Do not make every signal long-horizon just because costs exist: combine the
economic hypothesis of the instrument with signal persistence. You do not have to put cost into the formula itself;
predictive power, signal stability and the intended holding period can overcome costs indirectly."""

COST_PACK = {
    "A": """MEASURED TRADING CONDITIONS (KRX equity index futures; Aug-Nov 2026 medians, per side)
- Commission about 0.98 bp of notional. One tick: KOSPI200 0.49 bp, mini KOSPI200 0.20 bp, KOSDAQ150 0.72 bp, KRX300 0.45 bp.
  Commission + 1 tick per side: KOSPI200 1.5 bp, KOSDAQ150 1.7 bp; sector index futures are thin (often < 400 contracts a day).
- Liquidity: KOSPI200 ~120k and KOSDAQ150 ~200k contracts a day; KRX300 ~5k; many sector futures trade only tens to hundreds.
- Contract notional: KOSPI200 ~250M KRW, mini KOSPI200 ~50M, KOSDAQ150 ~14M. The NH DEMO account has about 100M KRW,
  so only whole contracts are possible: at most a few mini/KOSDAQ150 contracts, standard KOSPI200 barely one.
- Data timing: KRX day session closes 15:45 KST; open, high, low, close, volume and open interest are available after the
  close (trade next morning at the open); traded value amt() comes from a public feed at 13:00 the next day, so
  factors using amt() can only be traded at the next day's close. US series are lagged by two days.
- Every position change pays commission plus spread; rolling to the next contract every quarter pays it twice.""",
    "B": """MEASURED TRADING CONDITIONS (KRX KTB futures; Aug-Nov 2026 medians, per side)
- Commission about 0.98 bp of notional. One tick (0.01 point): 3Y 0.97 bp, 10Y 0.95 bp, 30Y 1.86 bp.
  Commission + 1 tick per side: 3Y 1.95 bp, 10Y 1.92 bp, 30Y 2.8 bp.
- Liquidity: 3Y ~160k and 10Y ~85k contracts a day; 30Y only ~130 contracts a day.
- Contract notional ~100M KRW face value (about 103-108M KRW). The NH DEMO account has about 100M KRW, so only one or two
  whole contracts are possible; positions cannot be scaled smoothly. The 10Y contract moves about 3x more per
  basis point of yield than the 3Y contract.
- Data timing: close 15:45 KST, OHLCV and open interest after the close (trade next open); amt() only next day 13:00
  (trade next close). US yields lagged two days; the BOK base rate is known on its decision date.
- Each position change pays commission plus spread; quarterly roll pays twice.""",
    "C": """MEASURED TRADING CONDITIONS (KRX currency futures; Aug-Nov 2026 medians, per side)
- Commission about 0.98 bp. One tick: USD 0.74 bp, JPY 1.16 bp, EUR 0.65 bp. Commission + 1 tick: USD 1.7 bp, JPY 2.1 bp, EUR 1.6 bp.
- Liquidity: USD ~790k contracts a day (very liquid); JPY ~380 and EUR ~200 contracts a day (thin, wider real spreads).
- Contract notional: USD ~13.5M KRW, JPY ~8.6M, EUR ~15.4M. The NH DEMO account has about 100M KRW: up to a handful of
  whole contracts per instrument.
- Data timing: close 15:45 KST, OHLCV and open interest after the close (trade next open); amt() next day 13:00 (trade
  next close). US series lagged two days; the broad dollar index is published weekly (lagged ten days).
- Each position change pays commission plus spread; monthly roll of the front contract pays twice.""",
    "D": """MEASURED TRADING CONDITIONS (KRX single-stock futures; Aug-Nov 2026, per side)
- Commission about 0.95 bp, but the tick is large relative to price: one tick is ~11.5 bp at the median stock.
  Commission + 1 tick per side: median 12.4 bp (25th percentile 8.8 bp, 75th percentile 15.9 bp). A full daily turnover of
  the portfolio therefore costs ~25 bp of capital per day, far more than typical daily predictable returns.
- Liquidity: about 100 underlyings pass a 1bn KRW median daily traded-value filter; many others are thin.
- Contract notional: 10 shares, median ~0.7M KRW, so whole-contract sizing is easy even with ~100M KRW.
- Data timing: close 15:45 KST, OHLCV and open interest after the close (trade next open); amt() next day 13:00 (trade
  next close).
- Each position change pays commission plus spread; the quarterly roll pays twice; positions held for many days pay
  far less per day than positions changed every day.""",
}


def to_dsl(formula: str) -> str:
    """Deterministic placeholder conversion (pre-registered): accessor(X ...) -> accessor("X" ...). Accepts an
    already quoted "X" unchanged. No other edit is made to an LLM formula."""
    return re.sub(r'\(\s*X\s*(?=[,)])', '("X"', str(formula or ""))


def knowledge() -> dict:
    return json.loads(KB_FILE.read_text(encoding="utf-8"))


def build(arm: str, g: str, n_factors: int, previous: list[dict]) -> list[dict]:
    """Messages for one generation call. previous = factors already produced by the same arm and class (names and
    formulas only), shown so the second batch does not duplicate the first. Identical rule for every arm."""
    parts = [f"ASSET CLASS: {CLASSES[g]}\n{CLASS_TEXT[g]}", VARIABLES]
    if arm in ("B3", "B4"):
        parts.append("FINANCIAL KNOWLEDGE (market structure and economic mechanisms)\n" + knowledge()[CLASSES[g]])
    if arm == "B4":
        parts.append(COST_PACK[g])
        parts.append(COST_INSTRUCTION)
    parts.append(RULES)
    if previous:
        parts.append("ALREADY PROPOSED (do not repeat or trivially modify these):\n" +
                     "\n".join(f"- {p['factor_name']}: {p['formula_dsl']}" for p in previous))
    parts.append(SCHEMA.replace("N_FACTORS", str(n_factors)))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]
