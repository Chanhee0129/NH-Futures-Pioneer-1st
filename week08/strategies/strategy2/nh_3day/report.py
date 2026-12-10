from .common import *

def generate(final=False):
    s=Store();events=s.events();ledgers=read(RUN/'virtual_ledgers.json',[]);intents=s.intents();unresolved=[i for i in intents if i['state'] in ['PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN']]
    filled=[i for i in intents if i['state']=='FILLED'];common=[]
    for day in ENTRY_DATES:
        for asset in ASSETS:
            z=[x for x in ledgers if x['date']==day and x['asset']==asset];m={x['strategy']:x for x in z}
            if set(m)=={'per_product','global'} and all(x.get('net') is not None for x in z):
                common.append(dict(date=day,asset=asset,product_net=m['per_product']['net'],global_net=m['global']['net'],difference=str(D(m['per_product']['net'])-D(m['global']['net']))))
    all_due=all(any(e.get('date')==d and e['kind'] in ['SIGNAL_FROZEN','SIGNAL_SKIPPED','SIGNAL_FAILED','DAY_MISSED'] for e in events) for d in ENTRY_DATES)
    missing_theory=[x for x in ledgers if x['status'] in ['OPEN_EXIT_UNCONFIRMED','ENTRY_PRICE_UNCONFIRMED']]
    status='COMPLETE' if final and now()>=at(EXIT_DATE,'08:50:00') and not unresolved and not s.positions() and not missing_theory and all_due else 'UNRESOLVED' if final else 'PREPARATION'
    result=dict(at=iso(),status=status,order_requests=len([e for e in events if e['kind']=='ORDER_REQUEST']),confirmed_fills=len(filled),open_owned_positions=len(s.positions()),unresolved_orders=len(unresolved),unresolved_virtual=len(missing_theory),
        signal_days=len(list((RUN/'signals').glob('*.json'))),common_comparisons=len(common),common_difference=str(sum((D(x['difference']) for x in common),D(0))) if common else None,
        waits=sum(e['kind']=='WAIT' for e in events),blocked=sum(e['kind']=='ENTRY_BLOCKED' for e in events),screenshots_saved=sum(e['kind']=='SCREENSHOT' and e.get('status')=='SAVED' for e in events),screenshots_failed=sum(e['kind']=='SCREENSHOT' and e.get('status')=='FAILED' for e in events))
    write(RUN/'REPORT_SUMMARY.json',result);csvout(RUN/'comparison.csv',common);csvout(RUN/'events.csv',events);csvout(RUN/'orders.csv',[{k:v for k,v in i.items() if k!='broker_id'} for i in intents]);write(RUN/'final_state.json',result)
    text=f'''# NH 3일 모의운영 결과 — {status}

생성 {iso()} · 신규 진입 허용 2026-12-07~09 KST · 12-10 최종 청산만.

| 항목 | 확인값 |
|---|---:|
| 신호 기록일 | {result['signal_days']} |
| 실제 주문 요청 | {result['order_requests']} |
| 브로커 체결 확인 | {result['confirmed_fills']} |
| 관망 / 차단 이벤트 | {result['waits']} / {result['blocked']} |
| 미청산 보유 / 주문 미확인 | {result['open_owned_positions']} / {result['unresolved_orders']} |
| 가상 가격 미확인 | {result['unresolved_virtual']} |
| 두 가상 원장 공통 평가 건 | {result['common_comparisons']} |
| 상품별−전체 2쌍 손익 USD | {result['common_difference'] if common else '미확인'} |
| PNG 성공 / 실패 | {result['screenshots_saved']} / {result['screenshots_failed']} |

세 원장(전체 2쌍 모의 실체결·전체 2쌍 이론·상품별 2쌍 참고)을 분리한다. 미확인 수수료·미청산·가격 누락은 NULL이다.
모의 실체결에 슬리피지를 다시 차감하지 않는다. 참고 비교는 동일한 5분봉·비용의 상품별−전체 2쌍이다. NH 주문에는 전체 2쌍만 사용한다.
3일 결과로 우월성을 단정하지 않는다. 실계좌 주문은 금지된다.
'''
    (RUN/'REPORT_KO.md').write_text(text,encoding='utf-8');return result

if __name__=='__main__':print(canonical(generate()))
