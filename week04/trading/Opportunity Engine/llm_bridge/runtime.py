"""Optional LLM attachment; default Opportunity Engine operation is unchanged."""
from pathlib import Path
import sys


def attach_shadow(stream, recorder, args):
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from .logging import AuditLogger
    from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
    from week04.trading.llm_decision.providers import ConfiguredProvider
    from week04.trading.llm_decision.environment import llm_settings
    from .reversion_validator import MarketGroundedValidator
    from .async_bridge import AsyncDecisionBridge
    from .risk import CashSpreadRiskPolicy
    log = AuditLogger(recorder.directory/'llm_audit')
    try:
        policy_path = getattr(args, 'llm_risk_config', None)
        policy = CashSpreadRiskPolicy.model_validate_json(Path(policy_path).read_text(encoding='utf-8-sig')) if policy_path else CashSpreadRiskPolicy()
        llm_config = llm_settings(getattr(args, 'env_file', None))
        reviewer = MarketGroundedValidator(ConfiguredProvider(log, config=llm_config), log, mode='SHADOW', risk_policy=policy)
        evidence_path = getattr(args, 'llm_evidence', None)
        def load_evidence():
            if not evidence_path:
                return None
            return EvidenceSnapshot.model_validate_json(Path(evidence_path).read_text(encoding='utf-8-sig'))
        def emit(result):
            recorder.emit('events', result)
            if result.get('status') == 'llm_adapter_payload':
                recorder.emit('llm_decisions', {**result['payload'], 'received_at': result['received_at'],
                    'synthetic_response': result['synthetic_response']})
            if result.get('status') == 'reviewed_candidate':
                recorder.emit('reviewed_candidates', result['candidate'])
        bridge = AsyncDecisionBridge(stream.engine, reviewer, emit, evidence_loader=load_evidence)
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
