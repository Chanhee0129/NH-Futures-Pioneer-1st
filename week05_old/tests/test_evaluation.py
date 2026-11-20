from dataclasses import replace
from datetime import timedelta
import pytest
from week05_old.tests.fixtures import *
from week05_old.run_backtest import evaluate
from week05_old.llm.engine import validate
from week05_old.data.quality import grouped_split


def test_oos_parameters_do_not_change_when_test_prices_change():
    events=[event(T-timedelta(days=200)+timedelta(days=7*i)) for i in range(15)]
    allbars=[b for e in events for b in bars(t=e.event_time)]
    data={'synthetic':True,'historical_active_contract_verified':False}
    first=evaluate(data,allbars,events,I,.1)
    test_groups={e.group for e in grouped_split(events)['test']}
    test_starts={e.event_time for e in events if e.group in test_groups}
    changed=[replace(b,open=b.open*1.1,high=b.high*1.1,low=b.low*1.1,close=b.close*1.1) if any(t<=b.start<t+timedelta(hours=1) for t in test_starts) else b for b in allbars]
    second=evaluate(data,changed,events,I,.1)
    assert first['frozen_parameters']==second['frozen_parameters']
    assert first['parameter_trials']==second['parameter_trials']
    assert first['deployment_gate']=='BLOCKED' and first['trial_count']==6


def test_future_scheduled_events_excluded_from_oos():
    events=[event(T-timedelta(days=200)+timedelta(days=7*i)) for i in range(6)]
    allbars=[b for e in events for b in bars(t=e.event_time)]
    r=evaluate({'synthetic':True},allbars,events+[event(T+timedelta(days=100))],I,.1)
    assert sum(len(v) for v in r['split'].values())==6


def test_nonfinite_model_response_rejected():
    with pytest.raises(ValueError):validate(decision(confidence=float('nan')),packet(),NOW)


def test_duplicate_json_fields_rejected():
    with pytest.raises(ValueError,match='DUPLICATE'):validate('{"action":"NO_TRADE","action":"ENTER_LONG"}',packet(),NOW)


def test_unvalidated_history_never_becomes_available_in_the_past():
    delayed=[replace(b,received_at=T+timedelta(days=1),available_at=T+timedelta(days=1)) for b in bars()]
    from week05_old.backtest.engine import replay
    from week05_old.backtest.costs import Costs
    r=replay([event()],delayed,I,Costs(.1,1,0),research=True)
    assert not r['trades'] and r['excluded'][0]['reason']=='LOOKAHEAD_DATA'
