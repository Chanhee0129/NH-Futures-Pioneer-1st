"""Paths, source discovery and the local access token.

The terminal never owns trading state. It only *reads* files written by the
existing Week05 engine processes, so the configuration here is just "where are
those files" plus the token that keeps other local processes / browsers out.
"""
from __future__ import annotations

import os
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

TERMINAL_DIR = Path(__file__).resolve().parents[1]  # week05/terminal
WEEK05_DIR = TERMINAL_DIR.parent
REPO_ROOT = WEEK05_DIR.parent
RUNTIME_DIR = Path(os.environ.get('THESIS_RUNTIME_DIR', TERMINAL_DIR / '.runtime'))

BACKEND_HOST = '127.0.0.1'
BACKEND_PORT = int(os.environ.get('THESIS_BACKEND_PORT', '8710'))
ALLOWED_HOSTS = {f'127.0.0.1:{BACKEND_PORT}', f'localhost:{BACKEND_PORT}', 'testserver'}


def _worktrees() -> list[Path]:
    try:
        out = subprocess.run(['git', 'worktree', 'list', '--porcelain'], cwd=REPO_ROOT,
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    return [Path(line[9:].strip()) for line in out.splitlines() if line.startswith('worktree ')]


@dataclass(frozen=True)
class LiveRoot:
    path: Path
    basis: str  # ENV | GIT_WORKTREE_RUNTIME | REPO_COMMITTED_SNAPSHOT


def discover_live_root() -> LiveRoot:
    """Find the live UK-CPI capture directory written by `week05.live_cpi.run`.

    Preference: explicit env var, then the git worktree whose runtime tick file
    was modified most recently, then the snapshot committed in this branch
    (which has no runtime/ folder and is therefore shown as SNAPSHOT, never LIVE).
    """
    env = os.environ.get('THESIS_LIVE_CPI_ROOT')
    if env:
        return LiveRoot(Path(env), 'ENV')
    best = None
    for wt in _worktrees():
        cand = wt / 'week05' / 'live_cpi'
        ticks = cand / 'runtime' / 'market_ticks.jsonl'
        if ticks.exists():
            mtime = ticks.stat().st_mtime
            if best is None or mtime > best[0]:
                best = (mtime, cand)
    if best:
        return LiveRoot(best[1], 'GIT_WORKTREE_RUNTIME')
    return LiveRoot(WEEK05_DIR / 'live_cpi', 'REPO_COMMITTED_SNAPSHOT')


def load_token() -> str:
    tok = os.environ.get('THESIS_TERMINAL_TOKEN')
    if tok:
        return tok
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNTIME_DIR / 'token'
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding='utf-8')
    return path.read_text(encoding='utf-8').strip()
