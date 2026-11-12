"""Repository-root entry point for the separate native llm_bridge package."""
from .opportunity_adapter import import_opportunity
import_opportunity()
from llm_bridge.rehearsal import main

if __name__ == '__main__':
    raise SystemExit(main())
