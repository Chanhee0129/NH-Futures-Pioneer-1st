"""Fixed public read probes. Never change routes, proxies, location or credentials."""
from datetime import datetime, timezone
import json
import re
from urllib import request, error
from .http import NoRedirect

PROBES = {
    'gamma': 'https://gamma-api.polymarket.com/markets?id=562793',
    'clob_book': 'https://clob.polymarket.com/book?token_id=113287701564209339913693347405685749986285999146352375265161592243948562084773',
    'geoblock': 'https://polymarket.com/api/geoblock',
}


def diagnose(opener=None):
    opener = opener or request.build_opener(NoRedirect())
    rows = []
    for name, url in PROBES.items():
        row = {'endpoint': name, 'url': url, 'method': 'GET'}
        try:
            try:
                response = opener.open(request.Request(url, headers={
                    'User-Agent': 'EIST-research-readonly/1.0'}), timeout=12)
            except error.HTTPError as exc:
                response = exc
            with response:
                raw = response.read(20000).decode('utf-8', errors='replace')
                row.update(http_status=response.status, received_at=datetime.now(timezone.utc).isoformat(),
                    headers={k.lower(): v for k, v in response.headers.items() if k.lower() in
                             ('server', 'content-type', 'cf-ray', 'retry-after')})
                if response.status != 200:
                    # Record a numeric error code, never arbitrary HTML, cookies or IPs.
                    match = re.search(r'error code:\s*(\d+)', raw, re.I)
                    row['provider_error_code'] = match.group(1) if match else None
                elif name == 'geoblock':
                    body = json.loads(raw)
                    row['geoblock'] = {k: body.get(k) for k in ('blocked', 'country', 'region')}
        except Exception as exc:
            row['error_type'] = type(exc).__name__
        rows.append(row)
    book = next(r for r in rows if r['endpoint'] == 'clob_book')
    legal = book.get('http_status') == 451 and book.get('provider_error_code') == '1026'
    return {'checked_at': datetime.now(timezone.utc).isoformat(), 'probes': rows,
        'classification': 'CLOUDFLARE_LEGAL_RESTRICTION' if legal else 'NOT_DETERMINED',
        'specific_jurisdiction_and_legal_basis': 'NOT_VERIFIED',
        'automatic_retry_451': False, 'route_or_location_changed': False,
        'sources': ['https://developers.cloudflare.com/fundamentals/reference/error-responses/',
                    'https://docs.polymarket.com/api-reference/geoblock']}
