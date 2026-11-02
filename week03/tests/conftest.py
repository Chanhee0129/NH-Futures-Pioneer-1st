import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import pytest
from week03.src.common import load_config, ROOT
from week03.src.synthetic import fixture
from week03.src.data.align import MarketStore

@pytest.fixture
def config():
    return load_config(ROOT/"config/equity_legacy.yaml")

@pytest.fixture
def records():
    return fixture()

@pytest.fixture
def ready(config,records):
    store=MarketStore(config)
    for e in records:
        store.ingest(e)
        if e["kind"]=="bar" and e.get("symbol")=="MES" and e["close"]==5003:
            return store,e["received_at"]
    raise AssertionError("fixture candidate not found")
