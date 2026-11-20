from dataclasses import replace
from datetime import timedelta,datetime,timezone
import pytest
from week05_old.models import london_release,KST,Bar,Event
from week05_old.data.quality import canonical,window,grouped_split
from week05_old.features import reaction
from week05_old.strategies import candidates,resolve,Parameters
from week05_old.backtest.costs import Costs
from week05_old.backtest.engine import simulate,metrics,bootstrap,replay
from week05_old.backtest.study import study,llm_incremental
from week05_old.tests.fixtures import *


def test_01_time_conversion():assert london_release('2026-11-18').astimezone(KST).hour==16

@pytest.mark.parametrize('day,hour',[('2026-03-27',16),('2026-03-30',15),('2026-10-23',15),('2026-10-26',16)])
def test_02_british_dst(day,hour):assert london_release(day).astimezone(KST).hour==hour

def test_03_simultaneous_release_group():
    events=[event(T+timedelta(days=i*7)) for i in range(10)]
    events.append(replace(events[4],event_id='synthetic-PPI',kind='PPI'))
    split=grouped_split(events)
    assert sum(any(e.event_id=='synthetic-PPI' for e in es) for es in split.values())==1
    assert all(not ({e.group for e in a}&{e.group for e in b}) for i,a in enumerate(split.values()) for j,b in enumerate(split.values()) if i!=j)

def test_04_missing_bars():
    with pytest.raises(ValueError,match='MISSING_BARS'):reaction(bars()[1:],event(),I.symbol,NOW)

def test_05_duplicate_and_conflicting_bars():
    b=bars();unique,count=canonical(b+[b[0]])
    assert len(unique)==len(b) and count==1
    with pytest.raises(ValueError,match='CONFLICTING'):canonical(b+[replace(b[0],volume=99)])

def test_06_future_information():
    b=bars();b[30]=replace(b[30],received_at=NOW+timedelta(seconds=1),available_at=NOW+timedelta(seconds=1))
    with pytest.raises(ValueError,match='LOOKAHEAD'):reaction(b,event(),I.symbol,NOW)

def test_07_missing_consensus_does_not_block_price_study():
    e=replace(event(),consensus=None)
    with pytest.raises(ValueError,match='CONSENSUS'):e.surprise(NOW)
    assert reaction(bars(),e,I.symbol,NOW).impulse>0

def test_08_delayed_actual():
    e=replace(event(),received_at=NOW+timedelta(seconds=10),available_at=NOW+timedelta(seconds=10))
    with pytest.raises(ValueError,match='ACTUAL_NOT_AVAILABLE'):e.surprise(NOW)

def test_09_revised_event_not_first_vintage():
    with pytest.raises(ValueError,match='FIRST_VINTAGE'):replace(event(),revised=True).surprise(NOW)

def test_10_continuation_signal():
    cs,status=candidates(reaction(bars(),event(),I.symbol,NOW),event(),I)
    assert status=='CANDIDATE' and cs[0].side=='LONG' and cs[0].strategy=='continuation'

def test_11_reversal_signal():
    cs,status=candidates(reaction(bars('reversal'),event(),I.symbol,NOW),event(),I)
    assert cs[0].side=='SHORT' and cs[0].strategy=='reversal'

def test_12_conflicting_signals():assert resolve([candidate(),candidate('SHORT','reversal')])==([],'SIGNAL_CONFLICT')

def test_13_cost_higher_than_edge():assert not edge().permits(candidate(),20,1,NOW,True)

def test_14_zero_price():
    with pytest.raises(ValueError,match='INVALID_OHLC'):replace(bars()[0],low=0)

def test_28_stop_target_same_bar_stop_first():
    b=bars();i=next(i for i,v in enumerate(b) if v.start>NOW)
    b[i]=replace(b[i],high=1.32,low=1.28)
    result=simulate(candidate(),b,I,Costs(1,2,1))
    assert result['exit_reason']=='STOP_FIRST_AMBIGUOUS' and result['net_usd']<0

def test_fill_strictly_after_signal():
    result=simulate(candidate(),bars(),I,Costs(1,2,1))
    assert datetime.fromisoformat(result['entry_time'])>NOW
    assert result['entry_price']>next(b.open for b in bars() if b.start>NOW)

def test_quote_spread_not_double_counted():
    cost=Costs(1,20,1)
    assert cost.fill(1.3,'LONG',I,quote())==pytest.approx(quote().ask+I.tick)

def test_round_trip_cost_monotone():
    from week05_old.backtest.costs import scenarios
    cs=list(scenarios().values())
    assert [c.round_trip(I) for c in cs]==sorted(c.round_trip(I) for c in cs)

def test_unknown_volume_not_imputed():
    b=[replace(x,volume=None) for x in bars()]
    assert reaction(b,event(),I.symbol,NOW).volume_ratio is None

def test_initial_three_minutes_no_trade():
    with pytest.raises(ValueError,match='INITIAL_OBSERVATION'):reaction(bars(),event(),I.symbol,T+timedelta(minutes=2))

def test_bad_bar_clock_rejected():
    with pytest.raises(ValueError,match='BEFORE_CLOSE'):replace(bars()[0],available_at=T-timedelta(days=1))

def test_surprise_forecast_must_precede_release():
    with pytest.raises(ValueError,match='NOT_PRE_RELEASE'):replace(event(),consensus_available_at=T).surprise(NOW)

def test_future_bars_do_not_change_signal():
    b=bars();f=reaction(b,event(),I.symbol,NOW)
    altered=[replace(x,high=99,close=50) if x.start>NOW else x for x in b]
    assert reaction(altered,event(),I.symbol,NOW)==f

def test_bootstrap_keeps_no_trade_events():
    assert bootstrap([0,0,0])==[0,0]
    assert metrics([],['a','b'])['no_trade_events']==2

def test_llm_comparison_requires_all_events():
    with pytest.raises(ValueError,match='MISSING_EVENTS'):llm_incremental({'a':1},{},['a'],verified_decisions=True)
    r=llm_incremental({'a':1,'b':1},{'a':0,'b':2},['a','b'],verified_decisions=True)
    assert r['mean_incremental_usd']==0 and r['includes_model_no_trade']

def test_study_abc_do_not_invent_consensus():
    r=study([replace(event(),consensus=None)],bars(),I.symbol)
    assert r['A']['status']=='BLOCKED' and r['C']['status']=='BLOCKED' and len(r['observed'])==1

def test_6b_data_is_never_filled_from_m6b():
    with pytest.raises(ValueError,match='MISSING_BARS'):reaction(bars(),event(),'6BZ26',NOW)

def test_real_mode_blocks_synthetic_edge():assert not edge().permits(candidate(),1,1,NOW)

def test_backtest_no_edge_no_trade():
    result=replay([event()],bars(),I,Costs(.1,1,0))
    assert result['metrics']['trades']==0 and result['signal_count']>0

def test_unknown_label_blocks_even_complete_window():
    with pytest.raises(ValueError,match='BAR_LABEL'):reaction([replace(b,label_verified=False) for b in bars()],event(),I.symbol,NOW)
