"""기업 식별은 실제 레그 정보에서 읽는다. naver는 이전 자료 형식의 슬롯명이다."""
from __future__ import annotations

ASSETS = {
    'NAVER': {'company_name': 'NAVER', 'aliases': ('NAVER', '네이버')},
    'SAMSUNG_ELECTRONICS': {'company_name': '삼성전자', 'aliases': ('삼성전자', 'Samsung Electronics')},
    'SK_HYNIX': {'company_name': 'SK하이닉스', 'aliases': ('SK하이닉스', 'SK 하이닉스', 'SK hynix')},
}


def asset_profile(asset_id):
    if asset_id not in ASSETS:
        raise ValueError('Unsupported company identity; configure explicit company aliases first')
    return {'asset_id': asset_id, **ASSETS[asset_id]}


def candidate_identity(candidate):
    """No trade direction or price is included: safe for the direction-blind analyst."""
    legs = candidate.get('legs', [])
    if len(legs) != 2:
        raise ValueError('Exactly two identified legs are required')
    # Explicit index-pair identity; these slots do not represent a Korean company.
    # Contract existence/expiry still requires the overseas master/API preflight.
    import re
    stock_code, index_code = legs[0].get('symbol',''), legs[1].get('symbol','')
    if re.fullmatch(r'M2K[HMUZ]\d{2}',stock_code) and index_code=='MYM'+stock_code[3:]:
        if not ('Russell' in legs[0].get('name','') and 'Dow' in legs[1].get('name','')):
            raise ValueError('US small/large index names do not match the contract roots')
        return {'asset_id':'US_RUSSELL_DOW_SPREAD','company_name':'Russell 2000 relative to Dow Jones',
                'analysis_scope':'US_MACRO_INDEX_PAIR','settlement_currency':'USD',
                'stock_contract_code':stock_code,'stock_contract_name':legs[0]['name'],
                'index_contract_code':index_code,'index_contract_name':legs[1]['name']}
    if re.fullmatch(r'MNQ[HMUZ]\d{2}',stock_code) and index_code=='MES'+stock_code[3:]:
        if not ('Nasdaq' in legs[0].get('name','') and 'S&P' in legs[1].get('name','')):
            raise ValueError('US index pair names do not match the contract roots')
        return {'asset_id':'US_INDEX_SPREAD','company_name':'Nasdaq-100 relative to S&P 500',
                'analysis_scope':'US_MACRO_INDEX_PAIR','settlement_currency':'USD',
                'stock_contract_code':stock_code,'stock_contract_name':legs[0]['name'],
                'index_contract_code':index_code,'index_contract_name':legs[1]['name']}
    stock, index = legs
    name, code = stock.get('name', ''), stock.get('symbol', '')
    if not isinstance(name, str) or not name.strip() or not isinstance(code, str) or not code.strip():
        raise ValueError('Stock leg name and symbol are required')
    normalized = ''.join(name.casefold().split())
    matches = [key for key, value in ASSETS.items()
               if any(''.join(alias.casefold().split()) in normalized for alias in value['aliases'])]
    if len(matches) != 1:
        raise ValueError('Stock name does not identify exactly one configured company')
    profile = asset_profile(matches[0])
    return {'asset_id': profile['asset_id'], 'company_name': profile['company_name'],
            'stock_contract_code': code, 'stock_contract_name': name,
            'index_contract_code': index['symbol'], 'index_contract_name': index['name']}


def matches_company(text, asset_id):
    normalized = ''.join(text.casefold().split())
    return any(''.join(alias.casefold().split()) in normalized for alias in asset_profile(asset_id)['aliases'])


def validate_snapshot_company(snapshot, identity):
    """Old unscoped documents are accepted only for the original NAVER format."""
    expected = identity['asset_id']
    if snapshot.asset_id != expected and not (expected == 'NAVER' and snapshot.asset_id is None):
        raise ValueError('Evidence snapshot company does not match the candidate')
    if any(e.asset_id != expected and not (expected == 'NAVER' and e.asset_id is None)
           for e in snapshot.evidence if e.document_type != 'MARKET'):
        raise ValueError('Evidence document company does not match the candidate')
    if any(e.asset_id != expected and not (expected == 'NAVER' and e.asset_id is None)
           for e in snapshot.events):
        raise ValueError('Evidence event company does not match the candidate')
