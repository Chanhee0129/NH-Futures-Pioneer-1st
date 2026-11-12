"""CME session and NH data adapter. The original Quant arithmetic is unchanged."""
from datetime import datetime, timedelta, time, timezone
from decimal import Decimal
from pathlib import Path
import sys
from zoneinfo import ZoneInfo
import json

ENGINE_PATH = Path(__file__).resolve().parents[1]/'trading'/'Opportunity Engine'
if str(ENGINE_PATH) not in sys.path:
    sys.path.insert(0,str(ENGINE_PATH))
from opportunity.models import EngineConfig, Instrument, PairSnapshot, MarketLeg, KST
from week03.archive.src.data.nh_stream import normalize_bars
from week03.archive.src.execution.nh_demo import number, quantity

CT = ZoneInfo('America/Chicago')
SOURCE = 'NH_OVERSEAS_DEMO_REST'
MAX_GROSS_KRW = 100_000_000


def verified_fees(path, now):
    """Explicit account-confirmed fee manifest; absent metadata never means zero."""
    if path is None:return None
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    stamp=datetime.fromisoformat(data['verified_at'])
    if (data.get('scope')!='paper.overseas' or data.get('currency')!='USD'
            or data.get('account_verified') is not True or stamp.tzinfo is None
            or not 0<=(now-stamp).total_seconds()<=86400
            or session_date(stamp)!=session_date(now)
            or not isinstance(data.get('evidence_reference'),str) or not data['evidence_reference'].strip()
            or set(data.get('fees',{}))!={'MES','MNQ'}):
        raise ValueError('account_fee_manifest_unverified')
    result={}
    for root in ('MES','MNQ'):
        fee=data['fees'][root]
        if type(fee) not in (int,float) or not 0<float(number(fee))<=100:
            raise ValueError('account_fee_manifest_invalid_value')
        result[root]={'usd_per_side':fee,'source':data['evidence_reference']}
    return result


def session_date(at):
    if at.tzinfo is None:
        raise ValueError('aware_timestamp_required')
    local = at.astimezone(CT)
    day = local.date() + (timedelta(days=1) if local.time() >= time(17) else timedelta())
    if day.weekday() >= 5 or time(16) <= local.time() < time(17) or time(15,15) <= local.time() < time(15,30):
        raise ValueError('outside_cme_regular_session')
    return day


def operational_window(at, verified_day):
    # This release intentionally supports a bounded evening, not unattended overnight.
    if session_date(at).isoformat() != verified_day or at.astimezone(KST).date().isoformat() != verified_day:
        raise ValueError('session_not_verified_for_evening')
    if not time(15,45) <= at.astimezone(KST).time() < time(23):
        raise ValueError('outside_evening_operation')


def make_config(metadata, *, fees=None):
    """Account FX converts the unchanged KRW cap, never the exchange multiplier.

    Unknown commissions remain None and the original sizing guard blocks entry.
    No daily beta from the domestic market is carried over.
    """
    fx = float(number(metadata['usdkrw']))
    if fx <= 0:
        raise ValueError('invalid_account_fx')
    instruments = {}
    for root in ('MNQ','MES'):
        item = metadata['contracts'][root]
        fee = (fees or {}).get(root)
        instruments[root] = Instrument(symbol=item['code'],name=item['name'],
            multiplier=item['multiplier'],tick_size=item['tick'],
            fee_per_contract=fee['usd_per_side'] if fee else None,
            fee_source=fee['source'] if fee else None,max_contracts=30 if root=='MNQ' else 1,
            contract_month=item['expiry'][:7],expiry_date=item['expiry'])
    return EngineConfig(naver=instruments['MNQ'],index=instruments['MES'],
        max_gross_notional=MAX_GROSS_KRW/fx,entry_start='15:45',entry_cutoff='22:30',flatten_time='23:00',
        max_holding_seconds=1800)


def parse_book(body, code, received, verified_day):
    if body.get('sym') != code or body.get('exch_cd') not in ('CME','FCME'):
        raise ValueError('quote_identity_mismatch')
    # NH quote time is a KST wall clock; biz_dt is exchange trade date, NOT its calendar date.
    local = received.astimezone(KST)
    wall = datetime.strptime(str(body['qt_rcv_tm']),'%H%M%S').time()
    choices = [datetime.combine(local.date()+timedelta(days=d),wall,KST) for d in (-1,0,1)]
    stamp = min(choices,key=lambda t:abs((received-t).total_seconds()))
    if not 0 <= (received-stamp).total_seconds() <= 5:
        raise ValueError('stale_or_future_quote')
    day = session_date(stamp)
    if day.isoformat() != verified_day or str(body['biz_dt']) != day.strftime('%Y%m%d'):
        raise ValueError('quote_exchange_session_mismatch')
    bid,ask = (float(number(body[k])) for k in ('bid_pric_1','ask_pric_1'))
    if not 0 < bid < ask or any(number(p)%Decimal('.25') for p in (bid,ask)):
        raise ValueError('invalid_quote_prices')
    return dict(bid=bid,ask=ask,bid_qty=quantity(body['bid_qty_1']),ask_qty=quantity(body['ask_qty_1']),quote_time=stamp)


def closed_bars(body, root, received, clock_evidence, verified_day):
    if session_date(received).isoformat() != verified_day:
        raise ValueError('bar_collection_session_changed')
    events,_ = normalize_bars(body,root,received,clock_evidence)
    raw = {datetime.strptime(r['occurs1_ref_dt']+r['occurs1_exch_tm'],'%Y%m%d%H%M%S').replace(tzinfo=KST):r for r in body['Occurs1']}
    if len(raw) != len(body['Occurs1']):
        raise ValueError('duplicate_bar')
    result={}
    for e in events:
        start = datetime.fromisoformat(e['start'])
        try:
            day = session_date(start)
        except ValueError:
            continue
        if day.isoformat() != verified_day:
            continue
        if raw[start]['occurs1_glb_biz_dt'] != day.strftime('%Y%m%d'):
            raise ValueError('bar_exchange_session_mismatch')
        end = datetime.fromisoformat(e['end'])
        result[end] = MarketLeg(e['nh_symbol'],end,e['close'],e['volume'])
    return result


def pair_rows(bars, observed, *, books=None):
    rows=[]
    for stamp in sorted(bars['MNQ'].keys() & bars['MES'].keys()):
        legs=[]
        for root in ('MNQ','MES'):
            leg=bars[root][stamp]
            legs.append(MarketLeg(leg.symbol,leg.bar_end,leg.close,leg.volume,**((books or {}).get(root) or {})))
        rows.append(PairSnapshot(observed,'live_market' if books else 'recorded_market',SOURCE,*legs))
    return rows


def seed(engine, rows, now, verified_day):
    """Validated bootstrap for CME; domestic seed_history restricts KRX daytime.

    Only the history/provenance bookkeeping is adapted. Beta, residual, sizing,
    candidate creation and accept_decision remain the original engine methods.
    """
    if engine.history or engine.last_seen or engine.pending_candidate or engine.position_active or engine.model:
        raise ValueError('engine_not_empty')
    if not 61 <= len(rows) <= 10000:
        raise ValueError('insufficient_overseas_history')
    previous=None
    for row in rows:
        if row.data_kind != 'recorded_market' or row.source != SOURCE:
            raise ValueError('history_provenance_invalid')
        if (row.stock.symbol,row.index.symbol) != (engine.config.stock.symbol,engine.config.index.symbol):
            raise ValueError('history_symbols_invalid')
        stamp=row.stock.bar_end
        if stamp!=row.index.bar_end or stamp.second or stamp.microsecond or (previous and stamp<=previous):
            raise ValueError('history_alignment_invalid')
        if session_date(stamp-timedelta(seconds=1)).isoformat()!=verified_day:
            raise ValueError('history_session_invalid')
        if stamp>now-timedelta(seconds=2) or not stamp<=row.observed_at<=now or min(row.stock.volume,row.index.volume)<=0:
            raise ValueError('history_time_or_volume_invalid')
        if any(x is not None for leg in (row.stock,row.index) for x in (leg.bid,leg.ask,leg.quote_time)):
            raise ValueError('historical_quotes_not_allowed')
        previous=stamp
    from opportunity.statistics import beta_fit
    fit=beta_fit(rows,engine.config.beta_window,engine.config.bar_seconds)
    if not fit['ready']:
        raise ValueError('insufficient_independent_minute_returns')
    engine.history=list(rows[-max(engine.config.beta_window*8+1,engine.config.baseline_window+1):])
    engine.data_identity=engine._provenance(rows[-1]);engine.last_seen=now
    return {'status':'history_seeded','bars':len(engine.history),'calibration':fit,'exchange_session':verified_day}


def gate_diagnostics(config, row, usdkrw):
    minimum = config.stock.multiplier*row.stock.ask + config.index.multiplier*row.index.ask
    reasons=[]
    if minimum>config.max_gross_notional:reasons.append('MINIMUM_PAIR_EXCEEDS_UNCHANGED_KRW_CAP')
    if any(i.fee_at(p) is None for i,p in ((config.stock,row.stock.ask),(config.index,row.index.ask))):
        reasons.append('ACCOUNT_COMMISSIONS_UNVERIFIED')
    return {'currency':'USD','usdkrw':usdkrw,'max_gross_krw':MAX_GROSS_KRW,
        'max_gross_usd':config.max_gross_notional,'minimum_two_leg_notional_usd':minimum,
        'minimum_two_leg_notional_krw':minimum*usdkrw,'minimum_is_lower_bound_not_a_hedge':True,'reasons':reasons}
