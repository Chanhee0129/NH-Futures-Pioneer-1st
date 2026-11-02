"""Reproducible, offline integration evidence. No NH credentials/network are used.

python -m week03.tests.replay_b3_integration --output NEW_DIRECTORY
"""
import argparse
from itertools import groupby
from pathlib import Path
from week03.src.common import load_config, stamp, iso, write_json, write_csv, ROOT, git_info, code_hash, digest
from week03.src.synthetic import fixture
from week03.src.execution.demo_executor import DemoExecutor
from week03.src.execution.b3_demo import B3DemoEngine
from week03.tests.test_b3_demo import B3FakeBroker, Clock


def replay(output):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    config=load_config(ROOT/"config/equity_legacy.yaml")
    clock=Clock()
    broker=B3FakeBroker(clock)
    executor=DemoExecutor(broker,config,output/'mock_state',clock=clock)
    engine=B3DemoEngine(executor)
    events=fixture()
    for at, rows in groupby(events,key=lambda e:e['received_at']):
        clock.value=stamp(at)
        rows=list(rows)
        quotes=[r for r in rows if r['kind']=='quote' and r['symbol']=='MES']
        if quotes:
            q=quotes[-1]
            # Quote side of the candidate/held position; never use the signal bar close.
            side=engine.candidate['direction'] if engine.candidate else 1
            broker.price=q['ask'] if side==1 else q['bid']
            broker.exit_price=q['bid'] if broker.net==1 else q['ask']
        engine.step(rows)
    engine.stop()
    engine.step()
    trades=executor.state['trades']
    legs=[{**leg,'purpose':name,'signal_id':t['signal']['signal_id']} for t in trades for name,leg in t['legs'].items()]
    summary={**engine.report(),**git_info(),'code_sha256':code_hash(),'config_hash':digest(config),
        'data_source':'DETERMINISTIC_SYNTHETIC_FIXTURE','broker':'B3FakeBroker_NO_NETWORK',
        'actual_NH_orders':0,'actual_fills':0,'mock_order_sends':len(broker.sent),
        'unique_entry_signals':len({t['signal']['signal_id'] for t in trades}),
        'confirmed_mock_fills':sum(bool(l.get('fill')) for l in legs),
        'gross_pnl_usd':sum(t.get('gross_pnl_usd') or 0 for t in trades),
        'net_pnl_usd':sum(t.get('net_pnl_usd') or 0 for t in trades),
        'commission_assumption_usd_per_side':2,'extra_slippage_ticks':0,
        'empirical_performance':'NOT_VERIFIED','evaluation_start':events[0]['received_at'],
        'evaluation_end':events[-1]['received_at']}
    write_json(output/'synthetic_run_manifest.json',summary)
    write_csv(output/'synthetic_signals.csv',engine.signals,[])
    write_csv(output/'synthetic_orders.csv',legs,[])
    write_csv(output/'synthetic_fills.csv',[l['fill'] for l in legs if l.get('fill')],[])
    write_json(output/'synthetic_trades.json',trades)
    # State is mock evidence; prefix directory is explicitly synthetic as well.
    (output/'mock_state').rename(output/'synthetic_mock_state')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    import json
    print(json.dumps(replay(args.output),ensure_ascii=True))
