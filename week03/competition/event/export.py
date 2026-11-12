"""Copy H3 executor runs from runtime/ (git-ignored) to results/ with order/fill/account identifiers masked.

    python -m week03.competition.event.export --out results/h3_e2e_20261112 [--run RUN ...]
"""
from pathlib import Path
import argparse
import json

from ..common import REPO, RESULTS, RUNTIME, mask, read_jsonl

LEDGERS = ('signals', 'h3_decisions', 'conflicts', 'transmission', 'events', 'orders', 'fills', 'positions', 'risk')
DOCUMENTS = ('summary.json', 'run.json')


def export(out, runs=None):
    out = Path(out).resolve()
    runs = runs or sorted(p.name for p in RUNTIME.glob('h3*') if p.is_dir())
    done = []
    for name in runs:
        source = RUNTIME / name
        if not (source / 'summary.json').is_file():
            continue
        target = out / name
        target.mkdir(parents=True, exist_ok=True)
        for ledger in LEDGERS:
            rows = [mask(r) for r in read_jsonl(source / (ledger + '.jsonl'))]
            if rows:
                with (target / (ledger + '.jsonl')).open('w', encoding='utf-8', newline='\n') as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False, default=str) + '\n')
        for doc in DOCUMENTS:
            if (source / doc).is_file():
                (target / doc).write_text(json.dumps(mask(json.loads((source / doc).read_text(encoding='utf-8'))), indent=1,
                                                     ensure_ascii=False, default=str), encoding='utf-8')
        done.append(str(target.relative_to(REPO)))
    return done


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', default=str(RESULTS / 'h3_e2e'))
    p.add_argument('--run', action='append')
    args = p.parse_args(argv)
    print(json.dumps({'exported': export(args.out, args.run)}, indent=1))


if __name__ == '__main__':
    main()
