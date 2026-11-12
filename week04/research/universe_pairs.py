"""Candidate pair universe for the cost-aware study. Fixed before any backtest was run.

How the list was drawn up (2026-11-12 11:11 KST board scan, results/cost_aware/futures_board.csv):
- the three pairs already studied;
- the index pairs named in the brief (KOSDAQ150-mini, KOSPI200-mini, KOSPI200 calendar);
- stock futures whose December contract had traded value >= 30 bn KRW at scan time and a
  quoted spread of one tick <= 8 bp (cost is what killed the earlier pairs): SK Hynix, NAVER,
  Hanmi Semiconductor, KB Financial. Each is paired with the mini KOSPI200 hedge, plus the
  one same-sector stock pair (Hanmi-Hynix).
No pair is added or dropped after seeing results; a pair that fails a gate stays in the
tables with the reason.

Roll: monthly products (stock futures, mini) use the November contract through 2026-11-11
and December afterwards; quarterly index products use December throughout. Research and
order contracts are reported side by side.
"""
from __future__ import annotations

from . import backtest as bt
from .panel import LegSpec
from .pipeline import INDEX_FEE, STOCK_FEE

ROLL = "2026-11-11"


def _monthly(name, code):
    return LegSpec(name, ((f"A{code}6B000", ROLL), (f"A{code}6C000", None)), f"A{code}6C000")


def _quarterly(name, code):
    return LegSpec(name, ((f"A{code}6C000", None),), f"A{code}6C000")


def _stock(name, max_contracts=30):
    return bt.Leg(name, 10.0, STOCK_FEE, max_contracts, tick_rule="krx_stock_futures", spread_ticks=1.0)


SAMSUNG, HYNIX = _monthly("삼성전자 주식선물", "11"), _monthly("SK하이닉스 주식선물", "50")
NAVER, HANMI, KBFIN = _monthly("NAVER 주식선물", "56"), _monthly("한미반도체 주식선물", "0Z"), _monthly("KB금융 주식선물", "46")
MINI, KQ150, K200 = _monthly("미니코스피200 선물", "05"), _quarterly("코스닥150 선물", "06"), _quarterly("코스피200 선물", "01")

MINI_LEG = bt.Leg("미니코스피200 선물", 50_000.0, INDEX_FEE, 1, tick_size=0.02, spread_ticks=4.0)
KQ150_LEG = bt.Leg("코스닥150 선물", 10_000.0, INDEX_FEE, 30, tick_size=0.1, spread_ticks=2.0)
K200_LEG = bt.Leg("코스피200 선물", 250_000.0, INDEX_FEE, 1, tick_size=0.05, spread_ticks=2.0)

# key -> definition. leg A is the leg sized in many contracts, leg B the coarse one.
PAIRS = {
    "samsung_mini": {"label": "삼성전자 – 미니코스피200", "a": SAMSUNG, "b": MINI, "leg_a": _stock("삼성전자"),
                     "leg_b": MINI_LEG, "source": "existing"},
    "samsung_hynix": {"label": "삼성전자 – SK하이닉스", "a": SAMSUNG, "b": HYNIX, "leg_a": _stock("삼성전자"),
                      "leg_b": _stock("SK하이닉스", 3), "source": "existing"},
    "hynix_mini": {"label": "SK하이닉스 – 미니코스피200", "a": HYNIX, "b": MINI, "leg_a": _stock("SK하이닉스"),
                   "leg_b": MINI_LEG, "source": "existing"},
    "kq150_mini": {"label": "코스닥150 – 미니코스피200", "a": KQ150, "b": MINI, "leg_a": KQ150_LEG,
                   "leg_b": MINI_LEG, "source": "brief: index pair"},
    "mini_k200": {"label": "미니코스피200 – 코스피200", "a": MINI,
                  "b": K200, "leg_a": bt.Leg("미니코스피200 선물", 50_000.0, INDEX_FEE, 30, tick_size=0.02, spread_ticks=4.0),
                  "leg_b": K200_LEG, "source": "brief: same index"},
    "naver_mini": {"label": "NAVER – 미니코스피200", "a": NAVER, "b": MINI, "leg_a": _stock("NAVER"),
                   "leg_b": MINI_LEG, "source": "board rule"},
    "hanmi_mini": {"label": "한미반도체 – 미니코스피200", "a": HANMI, "b": MINI, "leg_a": _stock("한미반도체"),
                   "leg_b": MINI_LEG, "source": "board rule"},
    "kbfin_mini": {"label": "KB금융 – 미니코스피200", "a": KBFIN, "b": MINI, "leg_a": _stock("KB금융"),
                   "leg_b": MINI_LEG, "source": "board rule"},
    "hanmi_hynix": {"label": "한미반도체 – SK하이닉스", "a": HANMI, "b": HYNIX, "leg_a": _stock("한미반도체"),
                    "leg_b": _stock("SK하이닉스", 3), "source": "board rule: same sector"},
}

# Named in the brief but rejected at the board, before any bar was collected.
BOARD_REJECTS = {
    "k200_calendar": {"label": "코스피200 근월물 – 차월물", "legs": ["A016C000", "A0173000"],
                      "reason": "차월물(2027-03) 당일 거래량 12계약, 호가폭 0.65pt(13틱): 유동성 미달"},
}
