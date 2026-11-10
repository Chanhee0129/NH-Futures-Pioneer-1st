"""Read-only account and contract verification. Persist only allowlisted fields."""
from datetime import datetime, timezone
from week03.archive.src.data.nh_master import fetch_master
from week03.archive.src.execution.nh_demo import number, quantity
from .market import session_date, KST


def unique(rows, key, value):
    found=[r for r in rows if r.get(key)==value]
    if len(found)!=1:raise ValueError('product_metadata_not_unique')
    return found[0]


def inspect(client, *, master_fetch=fetch_master, clock=None):
    now=(clock or (lambda:datetime.now(timezone.utc)))()
    day=session_date(now)
    master=master_fetch();client.connect()
    if not client.authentication.get('demo_scope_confirmed'):
        raise ValueError('overseas_demo_scope_not_confirmed')
    positions=client.rows('open-interest',{'nxt_key':''})
    orders=client.rows('order-history',{'nxt_key':'','inq_div':'0','trd_div_cd':'0','prd_cd':''})
    pending=client.rows('order-history',{'nxt_key':'','inq_div':'3','trd_div_cd':'0','prd_cd':''})
    deposit=client.read('deposit',{'cur_cd':'USD','cvs_div':'1'})
    if deposit.get('cur_cd')!='USD' or deposit.get('biz_dt')!=day.strftime('%Y%m%d'):
        raise ValueError('account_currency_or_session_unverified')
    fx=float(number(deposit['ref_exrt']))
    # Broker reference conversion, not a tradable FX quote.
    if not 100<=fx<=10000:raise ValueError('account_fx_unverified')
    params={'nxt_key':'','fut_opt_div_cd':'F','prd_grp_cd':'FG3','exch_cd':'CME','cur_cd':'USD','prd_cd':'','prd_nm':''}
    details=client.rows('product-detail',{**params,'sett_cd':''})
    sessions=client.rows('market-operations',params)
    report={'environment':'DEMO','authentication':client.authentication,'verified_at':now.isoformat(),
        'exchange_session':day.isoformat(),'usdkrw':fx,'fx_source':'NH_DEMO_deposit.ref_exrt',
        'account':{'positions':len(positions),'orders_today':len(orders),'pending_orders':len(pending),
                   'flat':len(positions)==0 and len(pending)==0},
        'master_source':master['source'],'master_sha256':master['sha256'],
        'contracts':{},'orders_sent':0,'pair_order_adapter_verified':False}
    for root,expected_multiplier,expected_value,name in (
            ('MES',5,1.25,'Micro E-mini S&P 500'),('MNQ',2,.5,'Micro E-mini Nasdaq-100')):
        row=unique(master['selected_rows'],'comd',root);code=row['code']
        detail=unique(details,'occurs1_prd_cd',root);session=unique(sessions,'occurs1_prd_cd',root)
        vals=[float(number(detail[k])) for k in ('occurs1_ctr_unt','occurs1_tick_unt','occurs1_tick_val')]
        if vals!=[expected_multiplier,.25,expected_value] or detail['occurs1_cur_cd']!='USD' or detail['occurs1_apl_dt']!=day.strftime('%Y%m%d'):
            raise ValueError('product_specification_mismatch')
        # Regular CME 17:00-16:00 CT converted for this trade date; no fixed nine-hour correction.
        from datetime import timedelta,time
        from .market import CT
        start=datetime.combine(day-timedelta(days=1),time(17),CT).astimezone(KST)
        end=datetime.combine(day,time(16),CT).astimezone(KST)
        expected_hours=start.strftime('%H:%M')+' ~ '+end.strftime('%H:%M')
        if session['occurs1_trd_tm_inf']!=expected_hours:
            raise ValueError('broker_session_hours_mismatch')
        expiry=unique(client.rows('product-expiry',{'nxt_key':'','fut_opt_div_cd':'F','rem_dy':'999','sym':code}),'occurs1_sym',code)
        expiry_day=datetime.strptime(expiry['occurs1_exp_dt'],'%Y%m%d').date()
        if expiry_day<=day or row['yymm']!=expiry_day.strftime('%Y%m'):
            raise ValueError('expired_or_inconsistent_contract')
        quote=client.read('bid-price',{'exch_cd':'FCME','sym':code})
        if quote.get('sym')!=code:raise ValueError('quote_symbol_mismatch')
        price=client.read('price',{'Iccurs1':[{'iccurs1_exch_cd':'FCME','iccurs1_sym':code}]})
        orderable=client.read('orderable-quantity',{'sym':code,'glb_ord_tp_cd':'1','ord_pric':'0','stop_pric':''})
        if orderable.get('cur_cd')!='USD':raise ValueError('orderable_currency_mismatch')
        report['contracts'][root]={'code':code,'name':name,'multiplier':vals[0],'tick':vals[1],
            'tick_value_usd':vals[2],'currency':'USD','expiry':expiry_day.isoformat(),
            'hours_kst':expected_hours,'session_open':start.isoformat(),'session_close':end.isoformat(),
            'bid':float(number(quote['bid_pric_1'])),'ask':float(number(quote['ask_pric_1'])),
            'last':float(number(quote['last_pric'])),'quote_time_raw':quote['qt_rcv_tm'],
            'price_api_rows':quantity(price['nrec']),
            'orderable_buy':quantity(orderable['new_buy_ord_psb_qty']),
            'orderable_sell':quantity(orderable['new_sel_ord_psb_qty']),
            'margin_fields':{k:v for k,v in orderable.items() if 'mrgn' in k},
            'account_commission_status':'NOT_VERIFIED','account_margin_per_contract_status':'NOT_VERIFIED'}
    return report
