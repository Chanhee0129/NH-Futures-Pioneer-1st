import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_futures_league.settings import KST, league_config  # noqa: E402


@pytest.fixture
def cfg():
    return league_config()


@pytest.fixture
def specs(cfg):
    from ai_futures_league.market_data.specs import specs as s
    return s(cfg)


def make_snapshot(mode="REPLAY", last=3600.0, tradable=True, spread=None, root="MGC", contract="MGCG27"):
    return {"snapshot_id": "MKT-test-0000abcd", "mode": mode, "as_of_kst": "2026-11-25T15:00:00+09:00",
            "products": {root: {"contract": contract, "last": last, "bid": None if spread is None else last - 0.1,
                                "ask": None if spread is None else last - 0.1 + spread * 0.1,
                                "spread_ticks": spread, "tradable": tradable, "tradable_reason": "OK" if tradable else "STALE_BARS",
                                "spec": {"tick_size": 0.1, "tick_value_usd": 1.0, "multiplier": 10}}}}


@pytest.fixture
def snap():
    return make_snapshot()


@pytest.fixture
def t1500():
    return datetime(2026, 11, 25, 15, 0, tzinfo=KST)


@pytest.fixture
def flags(tmp_path, monkeypatch):
    from ai_futures_league.execution import approval
    monkeypatch.setattr(approval, "APPROVAL_DIR", tmp_path / "approvals")
    monkeypatch.setattr(approval, "STOP_FILE", tmp_path / "STOP")
    monkeypatch.setattr(approval, "KILL_FILE", tmp_path / "KILL")
    return tmp_path
