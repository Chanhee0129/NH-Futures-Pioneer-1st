"""Backward-compatible entry point for the adjacent llm_bridge demo."""
from .opportunity_adapter import import_opportunity
import_opportunity()
from llm_bridge.demo import run, main

if __name__ == '__main__':
    import sys
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
