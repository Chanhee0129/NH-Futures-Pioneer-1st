"""Bounded B3 DEMO loop with durable recovery and an unconditional shutdown drain."""
import json
from pathlib import Path
import time
from ..common import ROOT, stamp, iso, digest, code_hash, git_info, write_json, write_csv
from ..data.nh_stream import NHReadFeed
from ..data.nh_master import fetch_master
from ..data.polymarket import Polymarket, selection
from ..data.http import ReadError
from ..research.shadow import account_check
from .nh_demo import NHBrokerDemo, SYMBOL, now, number
from .broker import SingleWriter
from .demo_executor import DemoExecutor
from .b3_demo import B3DemoEngine
from .ledger import ExecutionError
from ..instruments import trade_symbol, trade_spec, feed_symbols

RUN = ROOT/'runtime/b3_demo_mcl'


def freeze_reason(config, frozen):
    if not config.get('_selection'):
        return 'real_market_not_frozen'
    if not frozen or frozen.get('freeze_scope') != 'FULL_EXPERIMENT' or not frozen.get('oos_eligible'):
        return 'full_experiment_freeze_missing'
    if (frozen.get('config_hash') != digest(config) or frozen.get('code_sha256') != code_hash() or
            frozen.get('selection_hash') != config['_selection'].get('selection_hash')):
        return 'experiment_freeze_mismatch'
    if not frozen.get('commit_sha') or not stamp(frozen['frozen_at']) < stamp(config['event']['start']):
        return 'experiment_not_preregistered'
    if stamp(frozen['frozen_at']) > now():
        return 'future_experiment_freeze'
    if git_info()['working_tree_dirty']:
        return 'uncommitted_strategy_changes'
    return None


def verify_master(config):
    spec = trade_spec(config)
    evidence = fetch_master(feed_symbols(config))
    rows = [r for r in evidence['selected_rows'] if r.get('code') == spec['nh_symbol']]
    if (len(rows) != 1 or rows[0]['ExchName'] != 'FCME' or rows[0]['yymm'] != '202612' or
            number(rows[0]['tsiz']) != number(spec['tick']) or number(rows[0]['tval']) != number(spec['tick_value'])):
        raise ExecutionError('trade_contract_master_not_verified')
    return {'symbol': spec['nh_symbol'], 'contract_month': '2026-12', 'tick': spec['tick'], 'tick_value': spec['tick_value'],
            'status': 'VERIFIED_CURRENT_PUBLIC_MASTER'}


def run(config, evidence, output, *, enable_demo_orders=False, frozen=None, seconds=120, interval=5):
    if enable_demo_orders is not True:
        raise ExecutionError('explicit_demo_flag_required')
    if trade_symbol(config) != 'MCL' or config.get('universe', {}).get('asset_class') != 'commodities':
        raise ExecutionError('assignment_requires_MCL_no_equity_orders')
    if not 10 <= seconds <= 18000 or not 2 <= interval <= 30:
        raise ExecutionError('bounded_demo_duration_or_interval_invalid')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    started = now()
    summary = {'mode': 'BROKER_DEMO', 'data_kind': 'REAL', 'symbol': trade_spec(config)['nh_symbol'], 'quantity': 1,
        'started_at': iso(started), **git_info(), 'code_sha256': code_hash(), 'config_hash': digest(config),
        'real_account_orders_sent': 0, 'preflight': {}, 'verification': 'NOT_VERIFIED',
        'empirical_alpha': 'NOT_VERIFIED', 'server_side_protective_orders': 'NOT_VERIFIED'}
    with SingleWriter(ROOT/'runtime/broker_demo.lock'):
        api = NHBrokerDemo(enable_demo_orders=True, contract=trade_spec(config), audit_path=RUN/'broker_audit.jsonl')
        try:
            api.connect()
            executor = DemoExecutor(api, config, RUN)
        except (ExecutionError, OSError, ValueError) as exc:
            summary.update(verification='BLOCKED_AUTH_OR_STATE', failure=str(exc), ended_at=iso(now()),
                order_intents_this_run=0, broker_order_calls_this_run=0,
                execution={'safe_to_stop':False, 'state':'ACCOUNT_STATE_NOT_VERIFIED'})
            write_json(output/'run_manifest.json',summary)
            return summary
        engine = B3DemoEngine(executor)
        events_out = []
        try:
            executor.refresh()
            # A previous active/uncertain trade is recovered before any data preflight/new entry.
            if executor.state['active']:
                engine.stopping = True
                raise ExecutionError('recovery_only_existing_trade')
            if (RUN/'STOP').exists():
                raise ExecutionError('emergency_stop_file_present')
            summary['preflight']['master'] = verify_master(config)
            session = account_check(api, config)
            summary['preflight']['account'] = session
            blockers = []
            why = freeze_reason(config, frozen)
            if why:
                blockers.append(why)
            client = Polymarket()
            selected = config.get('_selection')
            try:
                candidate = selected or selection(client.market('562793'), 'Unfrozen connectivity candidate only')
                probability = client.book(candidate)
                summary['preflight']['probability_book'] = 'OBSERVED'
            except (ReadError, ValueError) as exc:
                probability = None
                blockers.append(str(exc))
                summary['preflight']['probability_book'] = {'status': 'BLOCKED', 'reason': str(exc)}
            summary['preflight']['blocking_reasons'] = blockers
            engine.entry_blockers = blockers
            feed = NHReadFeed(api.reader(), config, evidence, session_verified=lambda at:
                session.get('status') == 'VERIFIED' and 0 <= (stamp(at)-stamp(session['at'])).total_seconds() <= 60)
            initial = feed.sample()
            if selected and probability:
                initial.append(probability)
            engine.entry_blockers = blockers
            events_out.extend(initial)
            engine.step(initial)
            summary['preflight']['blocking_reasons'] = blockers
            if blockers:
                summary['verification'] = 'BLOCKED_PREFLIGHT_NO_ENTRY'
            else:
                deadline = time.monotonic()+seconds
                while time.monotonic() < deadline:
                    begin = time.monotonic()
                    if (RUN/'STOP').exists():
                        summary['verification'] = 'EMERGENCY_STOP_REQUESTED'
                        break
                    errors, events = [], []
                    if (now()-stamp(session['at'])).total_seconds() > 30:
                        try:
                            session = account_check(api, config)
                        except ExecutionError as exc:
                            session = {'status': 'BLOCKED', 'at': iso(now())}
                            errors.append(str(exc))
                    try:
                        events.extend(feed.sample())
                    except (ExecutionError, ValueError, KeyError) as exc:
                        errors.append(str(exc))
                    probability_error = None
                    try:
                        events.append(client.book(selected))
                    except (ReadError, ValueError) as exc:
                        probability_error = str(exc)
                    events_out.extend(events)
                    engine.step(events, feed_errors=errors, probability_error=probability_error)
                    if probability_error and '451' in probability_error:
                        summary['verification'] = 'BLOCKED_451_NO_RETRY'
                        break
                    time.sleep(max(0, interval-(time.monotonic()-begin)))
                else:
                    summary['verification'] = 'BOUNDED_LOOP_COMPLETED'
        except (Exception, KeyboardInterrupt) as exc:
            summary['failure'] = str(exc) if isinstance(exc, (ExecutionError, ReadError, ValueError)) else type(exc).__name__
            summary['verification'] = ('BLOCKED_PREFLIGHT_NO_ENTRY' if summary['verification']=='NOT_VERIFIED'
                                       and not executor.state['active'] else 'UNRESOLVED')
        finally:
            # Even missing Polymarket, malformed feeds or Ctrl+C do not skip recovery exits.
            engine.stopping = True
            engine.candidate = None
            for attempt in range(15):
                try:
                    engine.step()
                except Exception as exc:
                    summary['shutdown_error_type'] = type(exc).__name__
                if executor.state['safe_to_stop']:
                    break
                if attempt < 14:
                    time.sleep(1)
            # A second independent snapshot must agree before claiming a safe stop.
            try:
                executor.refresh()
            except ExecutionError as exc:
                summary['final_query_error'] = str(exc)
            summary.update(ended_at=iso(now()), execution=engine.report())
            if not executor.state['safe_to_stop']:
                summary['verification'] = 'UNRESOLVED_POSITION_OR_ORDER_RISK'
            all_trades = [*executor.state['trades']]
            if executor.state['active']:
                all_trades.append(executor.state['active'])
            current = [t for t in all_trades if any(stamp(v['submitted_at']) >= started for v in t['legs'].values())]
            legs = [{**leg, 'purpose': name, 'signal_id': t['signal']['signal_id']} for t in current
                    for name, leg in t['legs'].items() if stamp(leg['submitted_at']) >= started]
            summary['order_intents_this_run'] = len(legs)
            # Count authenticated calls (including cancel) separately from durable intents/fills.
            calls = [json.loads(line) for line in (RUN/'broker_audit.jsonl').read_text(encoding='utf-8').splitlines()]
            summary['broker_order_calls_this_run'] = sum(r.get('api') == 'order' and
                stamp(r['sent_at']) >= started for r in calls)
            summary['fill_confirmations_this_run'] = sum(bool(l.get('fill')) for l in legs)
            write_json(output/'run_manifest.json', summary)
            write_csv(output/'signals.csv', engine.signals, ['decision_timestamp', 'valid', 'reason'])
            write_csv(output/'orders.csv', legs, ['purpose', 'signal_id', 'broker_id', 'status'])
            write_csv(output/'fills.csv', [l['fill'] for l in legs if l.get('fill')], ['order_id', 'quantity', 'price'])
            write_json(output/'positions.json', executor.state.get('last_snapshot', {}))
            write_json(output/'trades.json', current)
            with (output/'market_events.jsonl').open('w', encoding='utf-8', newline='\n') as f:
                for event in events_out:
                    f.write(json.dumps(event, ensure_ascii=False)+'\n')
    return summary
