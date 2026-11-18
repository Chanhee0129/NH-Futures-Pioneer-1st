"""Run the offline safety suite and record which committed code it passed on.

The record (git-ignored, week05/runtime/safety_suite_record.json) is required by the
LLM research-exploration DEMO gate: it must be passed, for the running commit, with a clean
week05 tree, and less than 12 hours old. No NH calls, no LLM calls, no orders.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WEEK = Path(__file__).resolve().parents[1]
ROOT = WEEK.parent
SUITE = ['week05/tests']


def main():
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(['git', 'status', '--porcelain', '--', 'week05'], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *SUITE],
                          cwd=ROOT, capture_output=True, text=True)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''
    failed = 0 if proc.returncode == 0 else max(1, sum(int(w) for w, n in zip(tail.split(), tail.split()[1:]) if n.startswith(('failed', 'error')) and w.isdigit()))
    record = {'generated_at': datetime.now(timezone.utc).isoformat(), 'commit': head, 'tree_dirty': bool(dirty),
              'suite': SUITE, 'summary': tail, 'failed': failed,
              'passed': proc.returncode == 0 and not dirty}
    out = WEEK / 'runtime' / 'safety_suite_record.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(record, indent=1))
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
