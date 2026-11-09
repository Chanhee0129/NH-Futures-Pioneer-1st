"""Compatibility imports. Native bridge implementation lives beside Opportunity Engine."""
from pathlib import Path
import sys

def import_opportunity():
    folder = str(Path(__file__).resolve().parents[1] / 'Opportunity Engine')
    if folder not in sys.path:
        sys.path.insert(0, folder)

import_opportunity()
from llm_bridge import (MarketContextBuilder, EventEvidenceBuilder, SpreadReversionValidator,
    DecisionAdapter, AsyncBridge, CashSpreadRiskPolicy)
from llm_bridge.market_context import market_context, review_context
from llm_bridge.risk import cash_spread_guard
from llm_bridge.validator import suitability, rank_suitability

OpportunityReviewer = SpreadReversionValidator
AsyncOpportunityBridge = AsyncBridge
