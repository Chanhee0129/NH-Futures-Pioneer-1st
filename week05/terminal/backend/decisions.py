"""Decision trace: Event -> Market snapshot -> Quant signals -> Thesis -> LLM -> Risk -> Order -> Fill -> P&L.

Built only from records the engine actually wrote:
  * results/model_calls/<call_id>.json  (real model request/response, written by LiveModel)
  * decision_log.jsonl                  (engine outcome per model call)
  * runtime/engine.sqlite audit         (TradingEngine journal, read from a copy)
  * runtime/fake_broker.json            (FakeBroker orders keyed by decision_id)
Links the engine does not record (e.g. thesis id) are marked INFERRED, never presented as recorded.
"""
from __future__ import annotations

from datetime import datetime

from .util import iso, parse_ts

# engine outcome -> (risk gate result, order state, plain explanation)
OUTCOME_MAP = {
    'NO_TRADE': ('NOT_EVALUATED', 'NOT_SUBMITTED', 'Model chose no trade; risk gate not needed'),
    'HOLD': ('NOT_EVALUATED', 'NOT_SUBMITTED', 'Model chose to keep the current position'),
    'LLM_FAILED_WAIT_NO_ENTRY': ('NOT_REACHED', 'NOT_SUBMITTED', 'Model call failed; engine waits, no Quant fallback order'),
    'LLM_FAILED_NO_ENTRY': ('NOT_REACHED', 'NOT_SUBMITTED', 'Model call failed; no entry'),
    'LLM_UNAVAILABLE_NO_ENTRY': ('NOT_REACHED', 'NOT_SUBMITTED', 'Model unavailable; no entry'),
    'LLM_EXPIRED': ('NOT_REACHED', 'NOT_SUBMITTED', 'Model answer older than 40 s; no order authority'),
    'MODEL_PACKET_MISMATCH': ('NOT_REACHED', 'NOT_SUBMITTED', 'Answer did not match the frozen input packet'),
    'WAIT_NO_FRESH_MARKET_QUOTE': ('BLOCKED', 'NOT_SUBMITTED', 'Engine guard: no fresh executable quote'),
    'WAIT_OFFICIAL_ACTUAL_REQUIRED': ('BLOCKED', 'NOT_SUBMITTED', 'Engine guard: official Actual not yet captured'),
    'WAIT_REVISION_REQUIRES_REVIEW': ('BLOCKED', 'NOT_SUBMITTED', 'Engine guard: ONS revision detected'),
    'WS_DISCONNECTED_ENTRIES_HALTED': ('BLOCKED', 'NOT_SUBMITTED', 'Engine guard: market stream disconnected'),
    'DATA_UNAVAILABLE_ENTRIES_HALTED': ('BLOCKED', 'NOT_SUBMITTED', 'Engine guard: data unavailable'),
    'MODEL_DIRECTION_POLICY_BLOCKED': ('REJECTED', 'NOT_SUBMITTED', 'Model direction has no validated policy'),
    'SIGNAL_CONFLICT': ('REJECTED', 'NOT_SUBMITTED', 'Conflicting candidates'),
    'DUPLICATE_DECISION': ('REJECTED', 'NOT_SUBMITTED', 'Decision id already used'),
    'ORDER_STATE_UNKNOWN': ('BLOCKED', 'UNKNOWN', 'Order state unknown; entries halted'),
    'ORDER_REQUEST_DURABLE': ('PASSED', 'REQUESTED', 'Order request written before submission'),
    'ORDER_ACKNOWLEDGED_NOT_FILLED': ('PASSED', 'ACKNOWLEDGED', 'Order acknowledged, not filled'),
    'ORDER_REJECTED': ('PASSED', 'REJECTED_BY_BROKER', 'Broker rejected the order'),
    'FILL_RECONCILED': ('PASSED', 'FILLED', 'Fill reconciled'),
}
RISK_REASON_PREFIXES = ('UNVALIDATED_', 'EXPIRY_', 'CONTRACT_LIMIT', 'LOSS_', 'DAILY_', 'ENTRY_', 'SPREAD_',
                        'NOTIONAL', 'EDGE_', 'COST_', 'QUOTE_', 'MAX_', 'TIME_')


def classify(outcome: str | None, order: dict | None) -> tuple[str, str, str]:
    if order is not None:
        return 'PASSED', order.get('status', 'UNKNOWN'), 'Order reached the broker adapter'
    if outcome in OUTCOME_MAP:
        return OUTCOME_MAP[outcome]
    if outcome and outcome.startswith(RISK_REASON_PREFIXES):
        return 'REJECTED', 'NOT_SUBMITTED', f'Risk engine rejected: {outcome}'
    if outcome is None:
        return 'NOT_RECORDED', 'NOT_SUBMITTED', 'Engine wrote no outcome for this model call'
    return 'UNCLASSIFIED', 'NOT_SUBMITTED', outcome


def _ms(a: datetime | None, b: datetime | None):
    return round((b - a).total_seconds() * 1000, 1) if a and b else None


def build_trace(call: dict | None, log: dict | None, engine_decision: dict | None, order: dict | None,
                theses_by_event: dict, broker_scope: str) -> dict:
    call = call or {}
    log = log or {}
    did = call.get('call_id') or log.get('call_id')
    inp = call.get('input') or {}
    analysis = call.get('analysis') or {}
    started, received = parse_ts(call.get('started_at')), parse_ts(call.get('received_at'))
    logged = parse_ts(log.get('at'))
    candidates = inp.get('candidates') if inp else log.get('quant_candidates')
    candidates = candidates or []
    signals = []
    for i, c in enumerate(candidates):
        signals.append({'signal_id': f'sig:{did}:{i}', 'strategy': c.get('strategy'), 'side': c.get('side'),
                        'signal_time': c.get('signal_time'), 'stop_ticks': c.get('stop_ticks'),
                        'target_ticks': c.get('target_ticks'), 'holding_minutes': c.get('holding_minutes'),
                        'structure_price': c.get('structure_price'), 'source': 'model input packet (engine)'})
    outcome = log.get('risk_and_execution_result')
    risk, order_state, why = classify(outcome, order)
    event_id = inp.get('event_id') or (engine_decision or {}).get('event_id')
    theses = theses_by_event.get(event_id, [])
    model_status = call.get('status') or log.get('llm_status') or 'UNKNOWN'
    # The engine log writes model_action='WAIT' as its own default when a call fails.
    # A failed call produced no model action, so none is shown.
    if call:
        action = analysis.get('action') if model_status == 'VALID' else None
    else:
        action = log.get('model_action') if log.get('llm_status') == 'VALID' else None
    fills = []
    if order and order.get('status') == 'FILLED':
        fills.append({'fill_id': f'fill:{did}', 'order_id': did, 'price': order.get('average_price'),
                      'quantity': order.get('filled'), 'side': order.get('side'), 'scope': broker_scope})
    final = ('FILLED' if fills else
             'ORDER_' + order_state if order else
             'LLM_FAILED_NO_ORDER' if action is None and risk == 'NOT_REACHED' else
             'NO_TRADE' if action in ('WAIT', None) and risk in ('NOT_EVALUATED', 'NOT_REACHED', 'BLOCKED') else
             f'{risk}_{order_state}')
    if not log and call:
        final = 'ENGINE_OUTCOME_NOT_RECORDED'
    market = inp.get('market') or {}
    return {
        'decision_id': did,
        'timestamp': iso(received or logged),
        'event_id': event_id,
        'execution_mode': log.get('mode') or 'LLM_DECISION',
        'market_snapshot_id': f"mkt:{call['input_sha256'][:16]}" if call.get('input_sha256') else None,
        'market_snapshot': {'as_of': inp.get('as_of'), 'instruments': market,
                            'descriptive_quote_reactions': inp.get('descriptive_quote_reactions'),
                            'limitations': ((inp.get('evidence') or {}).get('market') or {}).get('limitations')},
        'event_snapshot': inp.get('event'),
        'portfolio_snapshot': inp.get('portfolio'),
        'signal_ids': [s['signal_id'] for s in signals],
        'signals': signals,
        'thesis_links': [{'thesis_id': t['thesis_id'], 'thesis_version': t['version'],
                          'link_type': 'INFERRED_BY_EVENT_ID'} for t in theses],
        'llm': {
            'llm_request_id': f"{did}:req:{(call.get('input_sha256') or '')[:12]}" if call else None,
            'llm_response_id': f'{did}:resp' if call.get('received_at') else None,
            'provider': call.get('provider'), 'model_name': call.get('model_requested'),
            'model_version': None, 'model_identity_basis': call.get('model_identity_basis'),
            'prompt_version': None, 'output_schema': 'week05/live_cpi decision schema (codex_cli JSON)',
            'real_model_call': call.get('real_model_call'), 'status': model_status,
            'error_type': call.get('error_type'),
            'action': action, 'confidence': analysis.get('confidence'),
            'reason_code': analysis.get('reason_code'), 'economic_channel': analysis.get('economic_channel'),
            'strategy_type': analysis.get('strategy_type'),
            'supporting_evidence': analysis.get('evidence_refs') or [],
            'counter_evidence': analysis.get('counterevidence') or [],
            'allowed_reasons': inp.get('allowed_reasons'),
            'available_evidence': sorted((inp.get('evidence') or {}).keys()),
            'started_at': iso(started), 'received_at': iso(received), 'latency_ms': _ms(started, received),
            'usage': call.get('usage'),
            'input_sha256': call.get('input_sha256'),
        },
        'engine_decision': engine_decision,
        'risk_check_id': f'risk:{did}' if outcome else None,
        'risk': {'result': risk, 'engine_outcome': outcome, 'explanation': why, 'recorded_at': iso(logged)},
        'order_ids': [did] if order else [],
        'orders': [dict(order, order_id=did, scope=broker_scope)] if order else [],
        'order_state': order_state,
        'fill_ids': [f['fill_id'] for f in fills],
        'fills': fills,
        'position_id': f'pos:{event_id}' if order else None,
        'position_after': log.get('fake_position'),
        'nh_orders': log.get('nh_orders'),
        'final_status': final,
        'pnl': None,
    }
