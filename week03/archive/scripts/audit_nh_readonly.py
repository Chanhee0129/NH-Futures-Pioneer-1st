"""Explicit NH DEMO read-only audit. Orders/cancels are blocked at transport level."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from urllib import request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('gate_single_run', ROOT / 'run.py')
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


class ReadOnlyNH(run.NHClient):
    def __init__(self, key, secret):
        super().__init__(key, secret)
        self.calls = []

    def _call(self, name, payload):
        if name not in run.NH_READ_NAMES | {'token'}:
            raise RuntimeError('AUDIT_WRITE_FORBIDDEN')
        result = super()._call(name, payload)
        self.calls.append({'api':name, 'sent_at':self.last_sent, 'received_at':self.last_received,
                           'response_fields': sorted(result) if name != 'token' else ['REDACTED']})
        return result

    def send_order(self, *args, **kwargs):
        raise RuntimeError('AUDIT_WRITE_FORBIDDEN')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', required=True)
    p.add_argument('--nh-readonly', action='store_true', help='Explicitly authenticate to fixed DEMO host and read; never orders')
    args = p.parse_args()
    output = Path(args.output)
    if output.exists(): raise ValueError('refuse_overwrite_audit')
    output.mkdir(parents=True)
    result = {'checked_at':datetime.now(timezone.utc).isoformat(), 'orders_sent':0, 'writes_enabled':False,
              'demo_host':run.NH_DEMO_HOST, 'nh_readonly_requested':args.nh_readonly}
    url = 'https://apidev.futures.co.kr/dev-center-api/api/guide/excel-all/getExcel'
    try:
        with request.build_opener(run.NHNoRedirect()).open(url, timeout=20) as response:
            raw = response.read(12000001)
        if len(raw) > 12000000: raise ValueError('spec_response_too_large')
        docs = json.loads(raw)
        names = {'overseas/' + n for n in run.NH_READ_NAMES | {'order'}}
        selected = [r for r in docs['documentSpecsList'] if r['apiUrl'] in names]
        result['official_spec'] = {'status':'READ', 'url':url, 'sha256':hashlib.sha256(raw).hexdigest(),
                                    'endpoint_count':len(selected)}
        (output/'official_specs.json').write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as exc:
        result['official_spec'] = {'status':'BLOCKED','error_type':type(exc).__name__}
    if args.nh_readonly:
        client = None
        try:
            # Existing paper.overseas credential location; never print contents.
            import yaml
            config = yaml.safe_load((Path.home()/'NHFutures/config/config.yaml').read_text(encoding='utf-8-sig'))
            paper = config['paper']
            if str(paper.get('base_url') or run.NH_DEMO_HOST).rstrip('/') != run.NH_DEMO_HOST:
                raise ValueError('demo_host_mismatch')
            client = ReadOnlyNH(paper['overseas']['app_key'], paper['overseas']['app_secret'])
            checks = {}
            for name, check in [('contract',client.preflight),('quote',client.quote),
                                ('buy_orderable',lambda:client.orderable(1)),
                                ('sell_orderable',lambda:client.orderable(-1))]:
                try: checks[name] = {'status':'VERIFIED_READ','value':check()}
                except Exception as exc: checks[name] = {'status':'BLOCKED','error_type':type(exc).__name__, 'code':getattr(exc,'code',None)}
            try:
                snap = client.snapshot()
                checks['snapshot'] = {'status':'VERIFIED_READ', 'orders_count':len(snap['orders']),
                    'pending_count':len(snap['pending']), 'position':snap['position'],
                    'deposit_fields_verified':sorted(snap['deposit']), 'account_details_saved':False}
            except Exception as exc:
                checks['snapshot'] = {'status':'BLOCKED','error_type':type(exc).__name__, 'code':getattr(exc,'code',None)}
            result['nh'] = checks
        except Exception as exc:
            result['nh'] = {'status':'BLOCKED','error_type':type(exc).__name__}
        result['calls'] = client.calls if client else []
    else:
        result['nh'] = {'status':'NOT_REQUESTED'}
    result['completed_at'] = datetime.now(timezone.utc).isoformat()
    (output/'read_only_audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'output':str(output.resolve()), 'orders_sent':0, 'completed':True}))


if __name__ == '__main__': main()
