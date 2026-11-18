"""Decision chain (signal -> LLM -> risk -> order -> fill) and order/fill/position views."""
import json
import re

from fastapi.testclient import TestClient

from week05.terminal.backend.app import create_app
from week05.terminal.backend.config import WEEK05_DIR, LiveRoot
from week05.terminal.tests.conftest import AT, TOKEN, get
from week05.terminal.tests.fixtures import IDS, build_fixture

TRACE_FIELDS = ('decision_id', 'market_snapshot_id', 'event_id', 'thesis_links', 'signal_ids', 'llm', 'risk_check_id',
                'order_ids', 'fill_ids', 'position_id', 'timestamp', 'final_status')


def by_id(client):
    return {d['decision_id']: d for d in get(client, '/api/decisions')['data']}


def rewrite_broker(scene, client, mutate):
    path = scene['root'] / 'runtime' / 'fake_broker.json'
    data = json.loads(path.read_text())
    mutate(data)
    path.write_text(json.dumps(data, indent=3))
    client.app.state.src.poll()


# ---------------------------------------------------------------- decisions
def test_quant_signals_are_exposed_exactly_as_the_engine_recorded_them(client):
    signals = get(client, '/api/signals')['data']
    assert {s['decision_id'] for s in signals} == {IDS['long'], IDS['blocked'], IDS['open']}
    assert all(s['strategy'] == 'continuation' and s['side'] == 'LONG' and s['stop_ticks'] == 6 for s in signals)
    strategies = {s['strategy_id']: s for s in get(client, '/api/strategies')['data']['strategies']}
    assert strategies['continuation']['signal'] == 'LONG'
    assert strategies['reversal']['signal'] == 'NO_SIGNAL'      # features present, no reversal candidate
    assert strategies['quant_baseline']['signal'] == 'UNAVAILABLE' and strategies['quant_baseline']['runs_live'] is False


def test_llm_decisions_are_listed_with_their_real_outcome(client):
    d = by_id(client)
    assert len(d) == 6
    assert d[IDS['long']]['action'] == 'LONG' and d[IDS['long']]['engine_action'] == 'ENTER_LONG'
    assert d[IDS['long']]['risk_result'] == 'PASSED' and d[IDS['long']]['final_status'] == 'FILLED'
    assert d[IDS['long']]['latency_ms'] == 7500.0


def test_llm_not_connected_shows_no_invented_decision(tmp_path):
    scene = build_fixture(tmp_path / 'live_cpi', at=AT, with_decisions=False)
    app = create_app(live_root=LiveRoot(scene['root'], 'SAMPLE_FIXTURE'), token=TOKEN, db_path=tmp_path / 'e.sqlite',
                     start_poller=False, sample_mode=True)
    with TestClient(app, headers={'x-terminal-token': TOKEN}) as c:
        body = get(c, '/api/decisions')
        assert body['data'] == [] and body['status'] == 'LLM_NOT_CONNECTED'
        assert get(c, '/api/status')['data']['llm']['status'] == 'LLM_NOT_CONNECTED'
        assert get(c, '/api/orders')['status'] == 'ORDER_NOT_SUBMITTED'
        assert all(s['signal'] == 'UNAVAILABLE' for s in get(c, '/api/strategies')['data']['strategies'])


def test_no_trade_is_a_complete_decision_record_without_order_ids(client):
    t = get(client, f"/api/decisions/{IDS['wait']}")['data']
    for field in TRACE_FIELDS:
        assert field in t, field
    assert t['llm']['action'] == 'WAIT' and t['engine_decision']['action'] == 'NO_TRADE'
    assert t['order_ids'] == [] and t['fill_ids'] == [] and t['order_state'] == 'NOT_SUBMITTED'
    assert t['final_status'] == 'NO_TRADE' and t['market_snapshot_id'].startswith('mkt:')
    assert t['llm']['llm_request_id'] and t['llm']['llm_response_id'] and t['risk_check_id']


def test_failed_model_call_never_becomes_an_order(client):
    t = get(client, f"/api/decisions/{IDS['failed']}")['data']
    assert t['llm']['status'] == 'LLM_FAILED_NO_ENTRY' and t['llm']['action'] is None
    assert t['risk']['result'] == 'NOT_REACHED' and t['orders'] == [] and t['engine_decision'] is None


def test_risk_rejection_is_shown_as_llm_enter_risk_rejected_order_not_submitted(client):
    t = get(client, f"/api/decisions/{IDS['blocked']}")['data']
    assert t['llm']['action'] == 'SHORT' and t['engine_decision']['action'] == 'ENTER_SHORT'
    assert t['risk']['result'] == 'REJECTED' and t['risk']['engine_outcome'] == 'MODEL_DIRECTION_POLICY_BLOCKED'
    assert t['order_state'] == 'NOT_SUBMITTED' and t['order_ids'] == []
    assert t['signals'][0]['side'] == 'LONG'  # quant said LONG; no fallback to the quant direction happened


def test_model_decision_is_linked_to_its_order_and_fill(client):
    t = get(client, f"/api/decisions/{IDS['long']}")['data']
    assert t['order_ids'] == [IDS['long']] and t['fill_ids'] == [f"fill:{IDS['long']}"]
    orders = {o['order_id']: o for o in get(client, '/api/orders')['data']['orders']}
    assert orders[IDS['long']]['decision_id'] == IDS['long'] and orders[IDS['long']]['nh_submitted'] is False
    assert t['thesis_links'] and all(l['link_type'] == 'INFERRED_BY_EVENT_ID' for l in t['thesis_links'])


def test_every_order_comes_from_a_valid_model_decision_no_shadow_path(client):
    """LLM SHADOW absence: in the monitored engine an order exists only for a VALID model action of the
    same direction; and the real engine entry point runs exactly one engine in LLM_DECISION mode."""
    decisions = by_id(client)
    for o in get(client, '/api/orders')['data']['orders']:
        d = decisions[o['order_id']]
        assert d['llm_status'] == 'VALID'
        assert (d['action'], o['side']) in {('LONG', 'LONG'), ('SHORT', 'SHORT'), ('EXIT', 'SHORT'), ('EXIT', 'LONG')}
    assert get(client, '/api/strategies')['data']['shadow_llm_process'] is False
    run_py = (WEEK05_DIR / 'live_cpi' / 'run.py').read_text(encoding='utf-8')
    assert len(re.findall(r'TradingEngine\(', run_py)) == 1 and "mode='LLM_DECISION'" in run_py
    assert 'QUANT_BASELINE' not in run_py and 'NHBroker' not in run_py
    engine_py = (WEEK05_DIR / 'execution' / 'engine.py').read_text(encoding='utf-8')
    assert "'LLM_UNAVAILABLE_NO_ENTRY'" in engine_py  # model missing -> no entry, not a quant order


def test_unknown_decision_is_404_not_a_fake_record(client):
    assert client.get('/api/decisions/doesnotexist').status_code == 404


# ---------------------------------------------------------------- orders / fills / positions
def test_accepted_order_is_not_a_fill(client):
    orders = get(client, '/api/orders')['data']
    fills = get(client, '/api/fills')['data']['fills']
    assert [o['order_id'] for o in orders['open_orders']] == [IDS['open']]
    assert {f['order_id'] for f in fills} == {IDS['long'], IDS['exit']}
    assert IDS['open'] not in {f['order_id'] for f in fills}
    assert all(f['nh_fill'] is False and f['scope'] == 'FAKE_BROKER_ONLY' and f['filled_at'] is None for f in fills)
    assert orders['nh_orders_submitted'] == 0


def test_partial_fill_shows_filled_and_remaining(client, scene):
    rewrite_broker(scene, client, lambda d: d['orders'][IDS['open']].update(quantity=2, filled=1, remaining=1, average_price=1.3221))
    orders = {o['order_id']: o for o in get(client, '/api/orders')['data']['orders']}
    assert orders[IDS['open']]['status'] == 'ACCEPTED' and orders[IDS['open']]['filled'] == 1 and orders[IDS['open']]['remaining'] == 1
    fill = next(f for f in get(client, '/api/fills')['data']['fills'] if f['order_id'] == IDS['open'])
    assert fill['quantity'] == 1 and fill['price'] == 1.3221
    assert IDS['open'] in [o['order_id'] for o in get(client, '/api/orders')['data']['open_orders']]
    events = [e for e in client.app.state.bus.ring if e['channel'] == 'order_update' and e['payload']['order_id'] == IDS['open']]
    assert [e['payload']['filled'] for e in events] == [0, 1]  # one event per real state change


def test_cancelled_and_rejected_orders_are_not_open_and_not_filled(client, scene):
    rewrite_broker(scene, client, lambda d: d['orders'][IDS['open']].update(status='CANCELLED', remaining=0))
    orders = get(client, '/api/orders')['data']
    assert orders['open_orders'] == []
    assert {o['order_id']: o['status'] for o in orders['orders']}[IDS['open']] == 'CANCELLED'
    assert IDS['open'] not in {f['order_id'] for f in get(client, '/api/fills')['data']['fills']}
    assert get(client, f"/api/decisions/{IDS['open']}")['data']['order_state'] == 'CANCELLED'


def test_position_view_matches_engine_and_broker(client):
    body = get(client, '/api/positions')
    assert body['status'] == 'RECONCILED'
    row = body['data']['positions'][0]
    assert row['position'] == 0 and row['pending_order']['order_id'] == IDS['open'] and row['entries_today'] == 2
    assert body['data']['reconciliation']['nh_account'] == 'NOT_QUERIED'
    pnl = get(client, '/api/pnl')['data']
    assert pnl['engine']['day_pnl'] == 1.125 and pnl['nh_realized_pnl'] is None


def test_reconciliation_mismatch_is_flagged(client, scene):
    rewrite_broker(scene, client, lambda d: d.update(position=1))
    body = get(client, '/api/positions')
    assert body['status'] == 'MISMATCH'
    assert body['data']['reconciliation']['engine_position'] == 0 and body['data']['reconciliation']['broker_position'] == 1


def test_event_actual_only_after_capture(client, scene):
    ev = get(client, '/api/events')['data']['live'][0]
    assert ev['state'] == 'RELEASED' and ev['metrics'][0]['actual'] == 3.9 and ev['metrics'][0]['surprise_pp'] == 0.2
    src = client.app.state.src
    before = src.cpi_event(scene['release'] - __import__('datetime').timedelta(minutes=1))
    assert before['state'] == 'SCHEDULED' and before['metrics'][0]['actual'] is None
    waiting = src.cpi_event(scene['release'] + __import__('datetime').timedelta(seconds=2))
    assert waiting['state'] == 'AWAITING_DATA' and waiting['metrics'][0]['actual'] is None


def test_evidence_graph_is_a_small_deduplicated_subgraph(client):
    g = get(client, '/api/evidence?thesis_id=TH-UKCPI-2026-10')['data']['graph']
    theses = [n for n in g['nodes'] if n['type'] == 'Thesis']
    assert [n['id'] for n in theses] == ['TH-UKCPI-2026-10']           # other theses are not pulled in
    keys = [(e['source'], e['target'], e['relation']) for e in g['edges']]
    assert len(keys) == len(set(keys)) and len(g['nodes']) < 25
    relations = {e['relation'] for e in g['edges']}
    assert {'SUPPORTS', 'CONTRADICTS', 'TRIGGERED', 'REFERENCED_BY', 'PRODUCED', 'EXECUTED_AS'} <= relations
    inferred = [e for e in g['edges'] if e['source'] == 'TH-UKCPI-2026-10' and e['relation'] == 'REFERENCED_BY' and e['target'] in IDS.values()]
    assert inferred and all(e['basis'] == 'INFERRED_BY_EVENT_ID' for e in inferred)
    d = get(client, f"/api/evidence?decision_id={IDS['long']}")['data']['graph']
    types = {n['type'] for n in d['nodes']}
    assert {'Event', 'LLM Decision', 'Order', 'Fill', 'Thesis'} <= types
