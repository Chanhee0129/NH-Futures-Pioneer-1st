"""Export a single self-contained HTML snapshot of the running THESIS TERMINAL.

    python week05/terminal/scripts/export_snapshot.py [--out PATH]

Reads the local backend (127.0.0.1:8710) once, embeds the JSON and the Lightweight
Charts library into one HTML file. The file needs no server and no network: anyone can
open it by double-click. It is a frozen snapshot, labelled with its capture time; it is
not live and has no write or order capability. No token, account number or local path is
written into the file.
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TERMINAL = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8710'
TEMPLATE = TERMINAL / 'scripts' / 'snapshot_template.html'
CHART_JS = TERMINAL / 'frontend' / 'node_modules' / 'lightweight-charts' / 'dist' / 'lightweight-charts.standalone.production.js'


def get(token: str, path: str):
    req = urllib.request.Request(BASE + path, headers={'x-terminal-token': token})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def scrub(obj):
    """Drop machine-local details before the data leaves this PC."""
    text = json.dumps(obj, ensure_ascii=False)
    # absolute Windows paths -> basename. The look-behind keeps URLs intact ('https://' has a letter before 's:').
    text = re.sub(r'(?<![A-Za-z])[A-Za-z]:(?:\\\\|/)(?!/)(?:[^"\\/]+(?:\\\\|/))*', '', text)
    return json.loads(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(TERMINAL / 'snapshot' / 'thesis_terminal_snapshot.html'))
    ap.add_argument('--lang', choices=('ko', 'en'), default='ko')
    args = ap.parse_args()
    template = TEMPLATE.with_name('snapshot_template_ko.html') if args.lang == 'ko' else TEMPLATE
    token = (TERMINAL / '.runtime' / 'token').read_text(encoding='utf-8').strip()

    data = {'captured_at': datetime.now(timezone.utc).isoformat()}
    data['status'] = get(token, '/api/status')
    data['health'] = get(token, '/api/system/health')
    data['events'] = get(token, '/api/events')
    data['strategies'] = get(token, '/api/strategies')
    data['signals'] = get(token, '/api/signals')
    data['theses'] = get(token, '/api/theses')
    data['decisions'] = get(token, '/api/decisions')
    data['traces'] = {d['decision_id']: get(token, f"/api/decisions/{d['decision_id']}")['data'] for d in data['decisions']['data']}
    data['orders'] = get(token, '/api/orders')
    data['fills'] = get(token, '/api/fills')
    data['positions'] = get(token, '/api/positions')
    data['pnl'] = get(token, '/api/pnl')
    data['risk_events'] = get(token, '/api/risk/events')
    data['research'] = get(token, '/api/research/summary')
    data['evidence'] = get(token, '/api/evidence?limit=1000')
    data['graph'] = get(token, '/api/evidence?thesis_id=TH-UKCPI-2026-10')['data']['graph']
    data['timeline'] = get(token, '/api/replay')['data']['timeline']
    data['candles'] = {}
    for sym in ('6BZ26', 'M6BZ26'):
        for iv in ('1m', '5m', '15m'):
            c = get(token, f'/api/market/candles?instrument={sym}&interval={iv}')
            data['candles'][f'{sym}:{iv}'] = {'status': c['status'], 'rows': c['data'], 'quote_line': c.get('quote_line', [])}
    # replay states at each real decision, computed by the backend's as-of filter
    data['replays'] = {}
    for did in data['traces']:
        r = get(token, f'/api/replay?decision_id={did}&instrument=6BZ26')['data']
        data['replays'][did] = {'at': r['at'], 'integrity': r['integrity'],
                                'decision': r['known_at_t']['decision'],
                                'decisions_so_far': len(r['known_at_t']['decisions_so_far']),
                                'event': r['known_at_t']['event'], 'theses': r['known_at_t']['theses'],
                                'later_decisions': len(r['post_hoc']['later_decisions']),
                                'outcome': r['post_hoc']['selected_decision_outcome']}

    data = scrub(data)
    data['status']['data']['collector'].pop('pid', None)
    data['status']['data']['collector'].pop('supervisor_pid', None)
    data['health']['data'].pop('source_root', None)
    data['health']['data']['collector'].pop('pid', None)
    data['health']['data']['collector'].pop('supervisor_pid', None)
    blob = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    assert token not in blob, 'token leaked into snapshot'
    blob = blob.replace('</', '<\\/')  # keep the JSON inert inside <script>

    html = template.read_text(encoding='utf-8')
    html = html.replace('/*__CHART_LIB__*/', CHART_JS.read_text(encoding='utf-8').replace('</script', '<\\/script'))
    html = html.replace('"__SNAPSHOT_DATA__"', blob)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding='utf-8')
    print(f'{out} {out.stat().st_size / 1024:.0f} KB, captured {data["captured_at"]}')


if __name__ == '__main__':
    main()
