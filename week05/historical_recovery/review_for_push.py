"""Review only recovery Git candidates; never print credential values or hashes."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timezone

from week05.historical_recovery.integrate import ROOT

REPO = ROOT.parents[1]


def git(*args):
    result = subprocess.run(['git', *args], cwd=REPO, capture_output=True, text=True, encoding='utf-8', timeout=30)
    if result.returncode:
        raise RuntimeError('GIT_REVIEW_FAILED')
    return result.stdout


def known_secrets():
    # In-memory comparisons only. No values, lengths or hashes are serialized.
    sensitive = re.compile(r'key|secret|token|password|account|ac_no|acnt|acct', re.I)
    values = set()
    for name, value in os.environ.items():
        if re.search(r'NH|FUTURE|TRADINGECONOMICS|DATABENTO|ECONODAY|^TE_', name, re.I) and sensitive.search(name) and len(value) >= 8:
            values.add(value)
    config = Path(os.environ.get('USERPROFILE', ''))/'NHFutures/config/config.yaml'
    if config.exists():
        import yaml
        content = yaml.safe_load(config.read_text(encoding='utf-8'))
        def walk(obj, key=''):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    walk(v, str(k))
            elif isinstance(obj, list):
                for v in obj:
                    walk(v, key)
            elif sensitive.search(key) and isinstance(obj, (str, int)) and len(str(obj)) >= 8:
                values.add(str(obj))
        walk(content)
    return {v for v in values if v and not v.startswith(('<', 'YOUR_', 'your_'))}


def main():
    paths = sorted(set(git('ls-files', '--cached', '--others', '--exclude-standard', '--', 'week05/historical_recovery').splitlines()))
    secrets = known_secrets()
    findings = []
    total = 0
    inventory = []
    for name in paths:
        path = REPO/name
        if not path.is_file():
            continue
        raw = path.read_bytes()
        total += len(raw)
        inventory.append({'file': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        if '/_private/' in name or path.suffix.lower() in ('.xlsx', '.xls', '.zip', '.parquet'):
            findings.append({'file': name, 'reason': 'PRIVATE_OR_BULK_RAW_DATA_MUST_NOT_BE_STAGED'})
        content = raw.decode('utf-8-sig', errors='replace')
        if any(value in content for value in secrets):
            findings.append({'file': name, 'reason': 'KNOWN_CREDENTIAL_MATCH_REDACTED'})
        if re.search(r'eyJ[A-Za-z0-9_-]{25,}\.[A-Za-z0-9_-]{25,}\.[A-Za-z0-9_-]{20,}', content):
            findings.append({'file': name, 'reason': 'JWT_SHAPED_VALUE'})
    outside = [n for n in git('diff', '--cached', '--name-only').splitlines() if not n.startswith('week05/historical_recovery/')]
    for name in outside:
        findings.append({'file': name, 'reason': 'STAGED_OUTSIDE_AUTHORIZED_DIRECTORY'})
    out = {'reviewed_at': datetime.now(timezone.utc).isoformat(), 'candidate_files': len(inventory),
           'total_bytes': total, 'known_secrets_compared_in_memory': bool(secrets),
           'findings': findings, 'status': 'PASS' if not findings else 'BLOCKED',
           'private_directory_ignored': bool(git('check-ignore', 'week05/historical_recovery/_private/market_dataset.json').strip()),
           'scope': 'Source/config secrets never printed; only filenames and issue kinds on failure.'}
    (ROOT/'push_review.json').write_text(json.dumps(out, indent=2), encoding='utf-8')
    # Inventory is private to avoid a self-referential public checksum artifact.
    (ROOT/'_private/push_candidate_inventory.json').write_text(json.dumps(inventory, indent=2), encoding='utf-8')
    print(json.dumps(out))
    if findings or not out['private_directory_ignored']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
