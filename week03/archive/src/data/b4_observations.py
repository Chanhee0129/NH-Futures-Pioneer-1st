"""Prospective research observations. Gamma prices never substitute for CLOB books."""
from datetime import datetime, timezone
from ..common import KST, digest, iso, stamp
from .polymarket import Polymarket, array
from .http import ReadError
from .nh_stream import normalize_bars, normalize_quote, OHLC
from ..execution.ledger import ExecutionError


def utcnow():
    return datetime.now(timezone.utc)


def candidate_metadata(market, *, received_at, event_id=None):
    labels, tokens = array(market.get('outcomes', [])), array(market.get('clobTokenIds', []))
    if (market.get('version') == 'v2' or not isinstance(labels, list) or not isinstance(tokens, list)
            or len(labels) != 2 or set(labels) != {'Yes', 'No'} or len(tokens) != 2
            or len(set(tokens)) != 2):
        raise ValueError('metadata_requires_binary_yes_no_ctf')
    events = market.get('events') or []
    event_id = str(event_id or (events[0].get('id') if events else '') or '')
    result = {
        'event_id': event_id, 'market_id': str(market.get('id') or ''),
        'question': market.get('question'), 'outcome': 'Yes',
        'token_id': str(tokens[labels.index('Yes')]), 'condition_id': market.get('conditionId'),
        'resolution_criteria': market.get('description'), 'resolution_source': market.get('resolutionSource'),
        'active': market.get('active'), 'closed': market.get('closed'),
        'accepting_orders': market.get('acceptingOrders'), 'received_at': iso(received_at),
        'source': 'Polymarket Gamma API', 'data_kind': 'REAL',
        'market_selection_rationale': 'Observation candidate only; no automatic strategy selection',
        'liquidity': market.get('liquidity'), 'volume': market.get('volume'),
    }
    if any(not result[k] for k in ('market_id', 'event_id', 'question', 'resolution_criteria', 'token_id')):
        raise ValueError('metadata_definition_incomplete')
    if any(type(result[k]) is not bool for k in ('active', 'closed', 'accepting_orders')):
        raise ValueError('metadata_status_incomplete')
    return result


class ProbabilityObservations:
    def __init__(self, client=None, clock=utcnow):
        self.client, self.clock = client or Polymarket(), clock
        self.clob_block = None

    def metadata(self, market_id):
        result = candidate_metadata(self.client.market(market_id), received_at=self.clock())
        if result['market_id'] != str(market_id):
            raise ReadError('metadata_identity_mismatch')
        return result

    def discover(self, query):
        raw = self.client.search(query)
        at = self.clock()
        candidates, excluded = [], 0
        for event in raw.get('events', []):
            for market in event.get('markets', []):
                try:
                    item = candidate_metadata(market, received_at=at, event_id=event.get('id'))
                    if item['active'] and not item['closed'] and item['accepting_orders']:
                        candidates.append(item)
                except (ValueError, TypeError, KeyError):
                    excluded += 1
        # Fixed rule recorded before LLM responses or future returns; no cherry-picking.
        candidates.sort(key=lambda x: x['market_id'])
        unique = {c['market_id']: c for c in candidates}
        return {'query': query, 'received_at': iso(at), 'source': 'Polymarket Gamma /public-search',
                'data_kind': 'REAL', 'selection_rule': 'lexicographic_market_id_first_active_binary',
                'candidates': list(unique.values()), 'excluded_metadata_count': excluded,
                'pagination': raw.get('pagination')}

    def probability(self, candidate):
        if self.clob_block:
            return None, {'status': 'BLOCKED_CIRCUIT_OPEN', 'reason': self.clob_block,
                          'received_at': iso(self.clock()), 'request_sent': False}
        try:
            event = self.client.book(candidate)
            return event, {'status': 'OBSERVED', 'received_at': event['received_at'],
                           'request_sent': True, 'market_id': event['market_id']}
        except (ReadError, ValueError) as exc:
            reason = str(exc)
            if reason.startswith(('public_http_451:', 'public_http_403:')):
                self.clob_block = reason
            return None, {'status': 'BLOCKED', 'reason': reason, 'received_at': iso(self.clock()),
                          'request_sent': True, 'market_id': candidate['market_id']}


class MCLReadOnlySource:
    """Restricted read port; raw observations survive failed bar-clock validation."""
    def __init__(self, port, config, evidence=None, clock=utcnow):
        if port.enabled:
            raise ExecutionError('b4_requires_orders_disabled')
        if config['universe']['trade'] != 'MCL':
            raise ExecutionError('b4_requires_MCL')
        self.port, self.config, self.evidence, self.clock = port, config, evidence, clock
        self.session_at, self.session_ok, self.seen = None, False, {}

    def sample(self):
        records, events, errors = [], [], []
        at = self.clock()
        if self.session_at is None or (stamp(at) - stamp(self.session_at)).total_seconds() > 30:
            try:
                raw = self.port.read('market-operations', {'nxt_key': '', 'fut_opt_div_cd': 'F',
                    'prd_grp_cd': 'FG6', 'exch_cd': 'CME', 'cur_cd': 'USD', 'prd_cd': '', 'prd_nm': ''})
                rows = raw.get('Occurs1', [])
                self.session_ok = any(r.get('occurs1_prd_cd') == 'MCL' and
                                      r.get('occurs1_trd_tm_inf') == '08:00 ~ 07:00' for r in rows)
                self.session_at = self.port.last_received
                records.append({'api': 'market-operations', 'received_at': iso(self.session_at),
                                'symbol': 'MCLZ26', 'session_hours_confirmed': self.session_ok,
                                'source': 'NH_DEMO_MARKET_READ', 'data_kind': 'REAL',
                                'raw': {'nrec': raw.get('nrec'), 'nxt_key': raw.get('nxt_key'),
                                        'Occurs1': [{k: r.get(k) for k in
                                            ('occurs1_prd_cd', 'occurs1_trd_tm_inf')} for r in rows]}})
            except (ExecutionError, ValueError, KeyError):
                self.session_ok = False
                errors.append('NH_session_read_failed')
        if not self.session_ok:
            errors.append('NH_session_not_verified')
        day = at.astimezone(KST).strftime('%Y%m%d')
        requests = [
            ('chart-minute', {'exch_cd': 'FCME', 'sym': 'MCLZ26', 'inq_strt_dt': day,
             'inq_ed_dt': day, 'strt_tm': '000000', 'ed_tm': '235959', 'req_qty': '25',
             'dcnt': '1', 'cidx_yn': '0', 'nxt_key': '99999999'}),
            ('bid-price', {'exch_cd': 'FCME', 'sym': 'MCLZ26'})]
        for name, payload in requests:
            try:
                raw = self.port.read(name, payload)
                received = self.port.last_received
                if name == 'chart-minute':
                    saved = {k: raw.get(k) for k in ('sym', 'exch_cd', 'nrec')}
                    saved['Occurs1'] = [{k: r.get(k) for k in
                        (*OHLC.values(), 'occurs1_cum_trd_qty', 'occurs1_ref_dt', 'occurs1_exch_tm')}
                        for r in raw.get('Occurs1', [])]
                else:
                    saved = {k: raw.get(k) for k in ('sym', 'exch_cd', 'biz_dt', 'qt_rcv_tm',
                        'bid_pric_1', 'ask_pric_1', 'bid_qty_1', 'ask_qty_1')}
                record = {'api': name, 'symbol': 'MCLZ26', 'received_at': iso(received),
                          'source': 'NH_DEMO_MARKET_READ', 'data_kind': 'REAL', 'raw': saved}
                records.append(record)
                if name == 'chart-minute':
                    if not self.evidence:
                        raise ExecutionError('bar_clock_not_verified')
                    bars, _ = normalize_bars(raw, 'MCL', received, self.evidence)
                    for bar in bars:
                        if bar['end'] in self.seen and self.seen[bar['end']] != bar['id']:
                            raise ExecutionError('closed_bar_revision')
                    for bar in bars:
                        if bar['end'] not in self.seen:
                            events.append(bar)
                            self.seen[bar['end']] = bar['id']
                else:
                    events.append(normalize_quote(raw, 'MCL', received, self.config,
                                                  broker_session_verified=self.session_ok))
                record['normalization'] = 'PASSED'
            except (ExecutionError, ValueError, KeyError, TypeError) as exc:
                # Only fixed local error codes, never credentials or raw transport exceptions.
                reason = str(exc) if isinstance(exc, ExecutionError) else 'NH_market_schema_error'
                errors.append(reason)
                if records and records[-1].get('api') == name:
                    records[-1]['normalization'] = 'BLOCKED:' + reason
        return records, events, list(dict.fromkeys(errors))
