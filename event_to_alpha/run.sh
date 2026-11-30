#!/usr/bin/env bash
# Runs a module with the project interpreter (reuses the Futures Alpha Graph venv read-only; see REPRODUCTION_COMMANDS.md)
PY="${E2A_PY:-D:/PycharmProjects/nhrestapipionner/.claude/worktrees/futures-alpha-graph-beta-940a72/futures_alpha_graph/.venv/Scripts/python.exe}"
cd "$(dirname "$0")/.." && PYTHONIOENCODING=utf-8 "$PY" "$@"
