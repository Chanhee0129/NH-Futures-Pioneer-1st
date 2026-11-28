"""Immutable run snapshots: copy artifacts + configs + code into runs/<run_id>/, write a SHA-256 manifest and mark
every file read-only. `verify(run_id)` re-hashes and reports any change.

  python -m futures_alpha_graph.research.freeze --run-id v1_20261129_0250 --from-artifacts <dir> --note "..."
  python -m futures_alpha_graph.research.freeze --verify v1_20261129_0250
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import tarfile
from pathlib import Path

from futures_alpha_graph.settings import PKG, now_kst_iso

RUNS = PKG / "runs"
CODE_DIRS = ["backtest", "connectors", "data", "factors", "graph", "research", "risk", "trading", "universe",
             "validation", "backend", "frontend", "configs", "tests", "reports"]


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def freeze(run_id: str, artifact_dirs: dict[str, Path], note: str, extra_files: dict[str, Path] | None = None) -> Path:
    out = RUNS / run_id
    if out.exists():
        raise SystemExit(f"{out} already exists; snapshots are never overwritten")
    (out / "artifacts").mkdir(parents=True)
    for name, src in artifact_dirs.items():
        shutil.copytree(src, out / "artifacts" / name) if Path(src).is_dir() else shutil.copy2(src, out / "artifacts" / name)
    for name, src in (extra_files or {}).items():
        shutil.copy2(src, out / name)
    with tarfile.open(out / "code.tar.gz", "w:gz") as tar:
        for d in CODE_DIRS:
            p = PKG / d
            if p.exists():
                tar.add(p, arcname=d, filter=lambda ti: None if "__pycache__" in ti.name or ti.name.endswith(".pyc")
                        or "/vendor" in ti.name else ti)
        for f in ("settings.py", "__init__.py", "README.md", "requirements.txt"):
            tar.add(PKG / f, arcname=f)
    files = sorted(p for p in out.rglob("*") if p.is_file())
    manifest = {"run_id": run_id, "frozen_at": now_kst_iso(), "note": note,
                "files": {str(p.relative_to(out)).replace("\\", "/"): {"sha256": _sha(p), "bytes": p.stat().st_size}
                          for p in files}}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    for p in list(out.rglob("*")) + [out]:
        if p.is_file():
            os.chmod(p, stat.S_IREAD)
    return out


def verify(run_id: str) -> dict:
    out = RUNS / run_id
    m = json.loads((out / "MANIFEST.json").read_text(encoding="utf-8"))
    bad = [k for k, v in m["files"].items() if not (out / k).exists() or _sha(out / k) != v["sha256"]]
    extra = [str(p.relative_to(out)).replace("\\", "/") for p in out.rglob("*") if p.is_file()
             and str(p.relative_to(out)).replace("\\", "/") not in m["files"] and p.name != "MANIFEST.json"]
    return {"run_id": run_id, "n_files": len(m["files"]), "changed_or_missing": bad, "unexpected": extra,
            "ok": not bad and not extra}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id")
    ap.add_argument("--from-artifacts")
    ap.add_argument("--note", default="")
    ap.add_argument("--verify")
    a = ap.parse_args(argv)
    if a.verify:
        print(json.dumps(verify(a.verify), indent=1))
        return
    src = Path(a.from_artifacts)
    dirs = {d.name: d for d in src.iterdir() if d.is_dir() and d.name not in ("raw",)}
    print(freeze(a.run_id, dirs, a.note))


if __name__ == "__main__":
    main()
