"""Read-only NH master/book integration; reuses repository parsing and DEMO auth."""
from __future__ import annotations

import gzip
import sys
from pathlib import Path
from datetime import datetime
from week04.trading.riskcollector.nh import ReadOnlyNH
from week04.trading.riskcollector.normalize import market_time
from .decision_schema import Quote, Instrument
from .evidence_builder import download
from .decision_logger import digest, instant

ROOT = Path(__file__).resolve().parents[3]


def backend_imports():
    backend_root = str(ROOT / 'nh-futures-open-api-main')
    if backend_root not in sys.path:
        sys.path.insert(0, backend_root)


def discover_contracts(logger, *, fetch=download):
    """Return actual master rows, never synthesize a contract code/month/expiry date."""
    backend_imports()
    from backend.master.master_files import MASTER_FILES_BY_NAME
    from backend.master.master_parser import parse_master_text
    rows = []
    for name in ('stk_fut_opt', 'fut_opt', 'idx_fut_opt'):
        spec = MASTER_FILES_BY_NAME[name]
        raw, _ = fetch(spec.url)
        text = gzip.decompress(raw).decode('utf-8')
        table = parse_master_text(text, spec.fields, name=name, market='domestic')
        ref = logger.write('master', {'source_reference': spec.url, 'received_at': logger.store.clock(),
                                    'content_hash': digest(text), 'row_count': len(table)})
        for row in table.rows_as_dicts():
            label = (row['under_name']+' '+row['name_kor']+' '+row['name_eng']).upper()
            if row['fo_tp'] == 'F' and row['cme_tp'] == 'day' and (
                    'NAVER' in label or '네이버' in label or ('미니' in label and '코스피' in label)):
                rows.append({'master_reference': ref, 'master_url': spec.url, **row})
    logger.write('discovered_contracts', {'rows': rows})
    return rows


class NHMarketAdapter:
    def __init__(self, logger, *, reader=None):
        self.log = logger
        self.reader = reader or ReadOnlyNH(logger.store)

    def connect(self):
        self.reader.connect()

    def inspect(self, rows):
        """Price/product-detail snapshots for operator verification. No order calls."""
        details, reference, received = self.reader.query('product-detail', {}, wait=True)
        instruments = []
        for row in rows:
            body, ref, received = self.reader.query('price', {'sym': row['series']}, wait=True)
            instruments.append({'contract_code': row['series'], 'source_reference': ref,
                'received_at': received, 'values': {k: body.get(k) for k in (
                    'sym_exch', 'sym_nm', 'mltplr', 'lst_trd_dt', 'trd_qty')}})
        return {'product_detail_reference': reference, 'product_detail': details, 'instruments': instruments}

    def quote(self, code, trading_day):
        body, raw_id, received = self.reader.query('price-bid', {'sym': code, 'exch_cd': 'KSP'}, wait=True)
        if body.get('sym') != code:
            raise ValueError('NH quote symbol mismatch')
        # Current-price endpoint supplies volume; never make up volume from book depth.
        price, price_id, _ = self.reader.query('price', {'sym': code}, wait=True)
        if price.get('sym_exch') != code:
            raise ValueError('NH price symbol mismatch')
        levels = body.get('Occurs1', [])
        if not levels:
            raise ValueError('NH empty book')
        level = levels[0]
        observed = market_time(trading_day, body.get('qt_tm', ''))
        if not observed:
            raise ValueError('NH missing exchange time')
        # acct/credentials/raw response data never enter this model.
        return Quote(contract_code=code, bid=level['occurs1_bid_best_pric'], ask=level['occurs1_ask_best_pric'],
            bid_quantity=level['occurs1_bid_qty'], ask_quantity=level['occurs1_ask_qty'],
            volume=price['trd_qty'], observed_at=observed, received_at=received, source_reference=raw_id)


def verified_instrument(row, *, role, price_response, verified_session, verified_at,
                        price_reference, session_reference):
    """Adapter from NH row + verified contract-specific detail/session. Fail on omissions.

    Do not derive final trading day from rem_cnt or a calendar guess. NAVER hours
    are not supplied by the repository's generic product-detail mapping.
    """
    if row['fo_tp'] != 'F' or row['cme_tp'] != 'day' or price_response['sym_exch'] != row['series']:
        raise ValueError('Wrong instrument/session')
    # Actual current master exp_ym contains YYYYMMDD, despite its field name.
    expiry = datetime.strptime(row['exp_ym'], '%Y%m%d').date()
    if str(verified_session['expiry_date']) != expiry.isoformat():
        raise ValueError('Session expiry disagrees with NH master')
    if price_response['lst_trd_dt'] != row['exp_ym']:
        raise ValueError('NH price and master expiry disagree')
    label = (row['name_kor']+' '+row['name_eng']).upper()
    if role == 'NAVER' and 'NAVER' not in label and '네이버' not in label:
        raise ValueError('NAVER role mismatch')
    if role == 'INDEX' and 'MINI KOSPI' not in label and not ('미니' in label and '코스피' in label):
        raise ValueError('Mini KOSPI role mismatch')
    return Instrument(role=role, contract_code=row['series'], product_name=row['name_kor'],
        contract_month=row['exp_ym'][:6], expiry_date=verified_session['expiry_date'],
        multiplier=price_response['mltplr'], tick_size=verified_session['tick_size'],
        verified_at=verified_at, master_reference=row['master_reference']+';'+price_reference,
        session_reference=session_reference, synthetic=False,
        **{k: verified_session[k] for k in ('session_open', 'entry_cutoff', 'force_flat_at', 'session_close')})


def shadow_probe(logger, trade_date):
    """Real read-only collection with no invented quant signal or trading permissions."""
    rows = discover_contracts(logger)
    selections = []
    for label in ('NAVER', 'MINI KOSPI'):
        eligible = [r for r in rows if label in r['name_eng'].upper() and
                    datetime.strptime(r['exp_ym'], '%Y%m%d').date() > trade_date]
        if not eligible:
            raise ValueError('No verified non-expiring contract for '+label)
        selections.append(min(eligible, key=lambda r: r['exp_ym']))
    adapter = NHMarketAdapter(logger)
    adapter.connect()
    report = adapter.inspect(selections)
    books = []
    for row in selections:
        body, ref, received = adapter.reader.query('price-bid', {'sym': row['series'], 'exch_cd': 'KSP'}, wait=True)
        if body.get('sym') != row['series']:
            raise ValueError('Quote mismatch')
        books.append({'contract_code': row['series'], 'source_reference': ref, 'received_at': received,
            'exchange_clock': body.get('qt_tm'), 'top_of_book': body.get('Occurs1', [])[:1],
            'freshness': 'NOT_VERIFIED_OUTSIDE_SESSION'})
    result = {'mode': 'SHADOW', 'status': 'WAITING_FOR_QUANT_AND_VERIFIED_SESSION',
        'trade_date': trade_date.isoformat(), 'selected_master_rows': selections,
        'observations': report, 'books': books, 'order_authority': False, 'orders_sent': 0}
    logger.write('shadow_probe', result)
    return result
