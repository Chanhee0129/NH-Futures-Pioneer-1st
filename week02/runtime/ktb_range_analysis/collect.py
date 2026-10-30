"""국채선물 변동폭 비교용 시세 수집: 공개 시세만 조회."""
import json, sys, time
from datetime import datetime
from pathlib import Path
ROOT = Path(r'D:\Projects\NH-Futures-Pioneer-1st')
sys.path.insert(0, str(ROOT / 'week02/test'))
import test_api as api
OUT = ROOT / 'week02/test/results/ktb_range_comparison_20261027'
TODAY, END, START = '20261027', '20261026', '20260901'
ALLOWED = {'price-all-futures', 'product-detail', 'chart-daily', 'chart-minute'}
def save(name, value):
    with (OUT / name).open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
def main():
    settings = api.read_settings()
    if api.settings_problem(settings):
        raise RuntimeError('모의 인증 설정 확인 필요')
    status, body = api.post(api.TOKEN_PATH, {'grant_type':'client_credentials', 'appkey':settings['NH_APP_KEY'], 'appsecret':settings['NH_APP_SECRET']})
    if api.response_state(status, body, token=True) != '응답 수신' or not body.get('access_token'):
        raise RuntimeError('인증 실패')
    authorization = 'Bearer ' + body['access_token']
    secrets = (settings['NH_APP_KEY'], settings['NH_APP_SECRET'], body['access_token'])
    count = 1
    def query(name, payload, filename):
        nonlocal count
        if name not in ALLOWED:
            raise RuntimeError('시세 전용 경로 제한')
        time.sleep(1)
        response = api.query_check(name, payload, authorization, secrets)
        count += 1
        save(filename, response)
        if response['status'] != '응답 수신':
            raise RuntimeError('시세 응답 실패')
        return response['market_response']
    query('product-detail', {}, 'product_detail.json')
    selected, daily = {}, {}
    for label, prd, name in [('3y','65','3년국채'), ('10y','67','10년국채')]:
        quotes = query('price-all-futures', {'prd':prd}, label+'_contracts.json')
        matches = [r for r in quotes.get('Occurs1',[]) if r.get('occurs1_exp_mon')=='26/12' and name in r.get('occurs1_sym_nm','') and r.get('occurs1_prd')==prd]
        if len(matches)!=1:
            raise RuntimeError('상품과 월물 확인 실패')
        selected[label]=matches[0]['occurs1_sym_exch']
        common={'sym':selected[label], 'nght_tp':'1', 'req_qty':'9999', 'cidx_yn':'0', 'fut_cidx_exp_mod':'0', 'nxt_key':'99999999'}
        response=query('chart-daily', {**common,'inq_strt_dt':START,'inq_ed_dt':END}, label+'_daily.json')
        if response.get('sym')!=selected[label]:
            raise RuntimeError('일봉 종목 불일치')
        daily[label]={r['occurs1_ref_dt']:r for r in response.get('Occurs1',[]) if START<=r.get('occurs1_ref_dt','')<=END and float(r.get('occurs1_cum_trd_qty','0'))>0}
        print(json.dumps({'상품':label,'종목코드':selected[label],'일봉수':len(daily[label])},ensure_ascii=False),flush=True)
    dates=sorted(set(daily['3y']) & set(daily['10y']))[-20:]
    if not dates:
        raise RuntimeError('공통 거래일 없음')
    save('metadata.json', {'source':api.BASE_URL,'collected_at':datetime.now(api.KST).isoformat(),'symbols':selected,'contract_month':'202612','dates':dates,'orders_sent':0,'tick_size':'0.01','tick_value_krw':10000,'note':'주간 개별 월물 시세. 20261027은 완결된 오전 구간 비교에만 사용.'})
    for index, day in enumerate(dates+[TODAY]):
        for label,symbol in selected.items():
            query('chart-minute',{'sym':symbol,'nght_tp':'1','dcnt':'1','inq_strt_dt':day,'inq_ed_dt':day,'strt_tm':'000000','ed_tm':'235959','req_qty':'9999','cidx_yn':'0','fut_cidx_exp_mod':'0','nxt_key':'99999999'}, label+'_minute_'+day+'.json')
        if (index+1)%5==0 or day==TODAY:
            print(json.dumps({'수집완료일수':index+1,'마지막날짜':day},ensure_ascii=False),flush=True)
    save('collection_status.json',{'status':'complete','requests':count,'orders_sent':0,'finished_at':datetime.now(api.KST).isoformat()})
    print('수집 완료: '+str(OUT),flush=True)
if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('수집 중단: '+type(exc).__name__,flush=True)
        sys.exit(1)
