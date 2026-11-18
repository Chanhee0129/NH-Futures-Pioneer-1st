"""Decision Replay: only what was knowable at t; later outcomes are separated as post-hoc."""
import json
from datetime import datetime, timedelta, timezone

from week05.terminal.backend.util import parse_ts
from week05.terminal.tests.conftest import get
from week05.terminal.tests.fixtures import IDS

UTC = timezone.utc


def replay_at(client, t, extra=''):
    return get(client, f"/api/replay?at={t.isoformat().replace('+', '%2B')}{extra}")['data']


def test_point_in_time_filter(client, scene):
    t = scene['release'] + timedelta(minutes=2)
    d = replay_at(client, t)
    known = d['known_at_t']
    assert [x['decision_id'] for x in known['decisions_so_far']] == [IDS['wait'], IDS['failed']]
    assert known['decision']['decision_id'] == IDS['failed']
    assert known['orders'] == []
    assert all(parse_ts(i['t']) <= t or i['type'] == 'EVENT_SCHEDULED' for i in known['timeline'])
    assert {x['decision_id'] for x in d['post_hoc']['later_decisions']} == {IDS['long'], IDS['blocked'], IDS['exit'], IDS['open']}


def test_no_future_market_or_event_data(client, scene):
    t = scene['release'] - timedelta(minutes=1, seconds=30)
    d = replay_at(client, t)
    known = d['known_at_t']
    assert known['candles'] and all(c['time'] + 60 <= t.timestamp() for c in known['candles'])
    assert all(q['time'] + 60 <= t.timestamp() for q in known['quote_line'])
    assert known['event']['state'] == 'SCHEDULED'
    assert all(m['actual'] is None and m['surprise_pp'] is None for m in known['event']['metrics'])
    assert known['event']['actual_received_at'] is None
    # the outcome exists, but only in the clearly separated post-hoc block
    assert d['post_hoc']['event_final']['metrics'][0]['actual'] == 3.9
    assert '3.9' not in json.dumps(known['event'])
    assert d['integrity'] == {**d['integrity'], 'future_data_in_model_input': False, 'violations': []}


def test_model_input_newer_than_t_is_flagged(client, scene):
    src = client.app.state.src
    call = src.model_calls[IDS['wait']]
    call['input']['evidence']['consensus']['available_at'] = (scene['at'] + timedelta(hours=1)).isoformat()
    d = replay_at(client, scene['release'] - timedelta(minutes=9))
    assert d['integrity']['future_data_in_model_input'] is True
    assert d['integrity']['violations'] == ['EVIDENCE_AVAILABLE_AFTER_INPUT:consensus']


def test_thesis_version_valid_at_t(client):
    during = get(client, '/api/replay?at=2026-11-18T07:10:00%2B00:00')['data']['known_at_t']['theses']
    by = {t['thesis_id']: t for t in during}
    assert by['TH-UKCPI-2026-10']['version_valid_at_t'] == 1 and by['TH-UKCPI-2026-10']['status'] == 'VALID_AT_T'
    early = get(client, '/api/replay?at=2026-11-17T00:00:00%2B00:00')['data']['known_at_t']['theses']
    assert all(t['status'] == 'NO_VERSION_VALID_AT_T' and t['version_valid_at_t'] is None for t in early)
    late = get(client, '/api/replay?at=2026-11-18T10:00:00%2B00:00')['data']['known_at_t']['theses']
    assert {t['thesis_id']: t for t in late}['TH-UKCPI-2026-10']['status'] == 'NO_VERSION_VALID_AT_T'  # expired 09:00Z


def test_replay_by_decision_id_links_the_whole_chain(client):
    d = get(client, f"/api/replay?decision_id={IDS['long']}")['data']
    cur = d['known_at_t']['decision']
    assert cur['decision_id'] == IDS['long'] and cur['event_id'] and cur['market_snapshot_id']
    assert cur['signal_ids'] and cur['llm']['llm_request_id'] and cur['risk_check_id'] and cur['order_ids'] == [IDS['long']]
    assert client.get('/api/replay?decision_id=nope').status_code == 404


def test_past_order_state_is_restored_without_later_fill(client, scene):
    d = get(client, f"/api/replay?decision_id={IDS['long']}")['data']
    cur = d['known_at_t']['decision']
    assert cur['orders'][0]['status'] == 'SUBMITTED' and cur['orders'][0]['average_price'] is None
    assert cur['fills'] == [] and cur['fill_ids'] == [] and cur['final_status'] == 'AS_OF_T'
    assert [o['order_id'] for o in d['known_at_t']['orders']] == [IDS['long']]
    assert d['known_at_t']['orders'][0]['filled'] is None
    out = d['post_hoc']['selected_decision_outcome']
    assert out['final_status'] == 'FILLED' and out['fills'][0]['price'] == 1.3214
    # 50 ms before the engine wrote its outcome: the model answer is known, risk/order are not yet
    answered = parse_ts(cur['llm']['received_at']) + timedelta(milliseconds=50)
    early = replay_at(client, answered)['known_at_t']['decision']
    assert early['decision_id'] == IDS['long'] and early['risk']['result'] == 'NOT_YET_RECORDED_AT_T'
    assert early['orders'] == [] and early['order_state'] == 'NOT_SUBMITTED_AT_T'


def test_latest_state_is_never_mixed_into_known_at_t(client, scene):
    d = get(client, f"/api/replay?decision_id={IDS['wait']}")['data']
    text = json.dumps(d['known_at_t'])
    for later in ('long', 'blocked', 'exit', 'open'):
        assert IDS[later] not in text
    assert d['known_at_t']['decision']['final_status'] == 'NO_TRADE'  # complete at t: nothing came later


def test_historical_release_replay_has_no_decision_and_marks_bars_post_hoc(client):
    body = get(client, '/api/replay?event_id=consumerpriceinflationukseptember2026&instrument=6BZ26')
    d = body['data']
    assert body['status'] == 'HISTORICAL_SNAPSHOT'
    assert d['known_at_t']['decision'] is None and d['known_at_t']['decision_status'] == 'NO_DECISION_RECORDED'
    assert d['known_at_t']['candles'] == [] and len(d['post_hoc']['candles']) > 0
    t0 = datetime(2026, 10, 21, 6, 0, tzinfo=UTC).timestamp()
    assert all(abs(c['time'] - t0) <= 3600 and c['synthetic'] is False for c in d['post_hoc']['candles'])
    assert all(parse_ts(c['available_at']).timestamp() > c['time'] + 86400 for c in d['post_hoc']['candles'])
    assert client.get('/api/replay?event_id=unknown').status_code == 404


def test_replay_requires_timezone_aware_time(client):
    assert client.get('/api/replay?at=2026-11-18T07:00:00').status_code == 400
