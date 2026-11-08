"""Optional LLM attachment; default Opportunity Engine operation is unchanged."""
from pathlib import Path
import sys


def attach_shadow(stream, recorder, args):
    root = Path(__file__).resolve().parents[3]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from week04.llm_decision.decision_logger import DecisionLogger
    from week04.llm_decision.decision_schema import EvidenceSnapshot
    from week04.llm_decision.providers import ConfiguredProvider
    from week04.llm_decision.opportunity_adapter import (
        OpportunityReviewer, AsyncOpportunityBridge, CashSpreadRiskPolicy)
    log = DecisionLogger(recorder.directory/'llm_audit')
    try:
        policy_path = getattr(args, 'llm_risk_config', None)
        policy = CashSpreadRiskPolicy.model_validate_json(Path(policy_path).read_text(encoding='utf-8-sig')) if policy_path else CashSpreadRiskPolicy()
        reviewer = OpportunityReviewer(ConfiguredProvider(log), log, mode='SHADOW', risk_policy=policy)
        evidence_path = getattr(args, 'llm_evidence', None)
        def load_evidence():
            if not evidence_path:
                return None
            return EvidenceSnapshot.model_validate_json(Path(evidence_path).read_text(encoding='utf-8-sig'))
        def emit(result):
            recorder.emit('events', result)
            if result.get('status') == 'reviewed_candidate':
                recorder.emit('reviewed_candidates', result['candidate'])
        bridge = AsyncOpportunityBridge(stream.engine, reviewer, emit, evidence_loader=load_evidence)
        original_emit = stream.emit
        def on_event(event):
            original_emit(event)
            result = event.get('result', {})
            if result.get('status') == 'candidate':
                try:
                    bridge.submit(result['candidate'])
                except Exception as exc:
                    recorder.emit('events', {'status': 'llm_input_error', 'error_type': type(exc).__name__, 'orders_sent': 0})
        stream.emit = on_event
        return bridge, log
    except Exception:
        log.close()
        raise
