"""Quant/executor boundary. No concrete live or unverified two-leg order route."""
import os
from typing import Protocol
from .decision_schema import QuantCandidate, EvidenceSnapshot, Recheck, wire
from .decision_guard import forced_position_action
from .decision_logger import instant
from .thesis_validator import validate_decision


class QuantAdapter(Protocol):
    def recheck(self, candidate: QuantCandidate) -> Recheck:
        """Refresh signal, BOTH books, account/margin/orderability. No cached approval."""
        ...


class DemoPairExecutor(Protocol):
    environment: str
    base_url: str
    paired_recovery_verified: bool

    def submit_pair(self, candidate, *, idempotency_key, final_guard):
        """Under existing execution lock: final_guard() then original guarded order path.

        Preserve fills/reconciliation, one-leg recovery, kill switch and intraday exits.
        Reject duplicate keys durably; recheck again immediately before each mutation.
        """
        ...


class DecisionBridge:
    def __init__(self, engine, quant, executor=None):
        self.engine, self.quant, self.executor = engine, quant, executor

    def on_candidate(self, candidate, snapshot):
        c, s = QuantCandidate.model_validate(candidate), EvidenceSnapshot.model_validate(snapshot)
        result = self.engine.evaluate(c, s)
        refreshable = result.status == 'BLOCKED' and result.error_code is None and set(result.guard.reasons) <= {
            'STALE_MARKET', 'STALE_OR_FUTURE_QUOTE'}
        if (result.status != 'EVALUATED' and not refreshable) or result.decision is None or result.decision.action != 'FOLLOW_QUANT':
            return {'evaluation': wire(result), 'dispatch': 'BLOCKED'}
        # Even SHADOW reports an up-to-date recheck, but never dispatches.
        def final_guard():
            recheck = Recheck.model_validate(self.quant.recheck(c))
            now = self.engine.now()
            if now >= result.decision.valid_until:
                raise ValueError('Decision expired before order dispatch')
            check = self.engine.guard.check(c, now, self.engine.mode, recheck)
            self.engine.log.write('pre_order_check', {'candidate_id': c.candidate_id, 'guard': wire(check)})
            if not check.allowed:
                raise ValueError('Latest quant/quotes/account guard failed')
            return check
        try:
            check = final_guard()
        except Exception as exc:
            return {'evaluation': wire(result), 'dispatch': 'BLOCKED_RECHECK', 'error_type': type(exc).__name__}
        if self.engine.mode != 'MOCK_TRADE':
            return {'evaluation': wire(result), 'dispatch': 'SHADOW_ONLY', 'recheck': wire(check)}
        executor = self.executor
        if (os.getenv('WEEK04_ENABLE_MOCK_TRADE') != 'YES' or executor is None or
                executor.environment != 'DEMO' or executor.base_url != 'https://apidemo.futures.co.kr' or
                executor.paired_recovery_verified is not True):
            return {'evaluation': wire(result), 'dispatch': 'MOCK_TRADE_NOT_CONFIGURED'}
        # Explicit user activation + verified paired executor is required. The repository
        # currently has a single-instrument runner, so no default executor is supplied.
        response = executor.submit_pair(c, idempotency_key=result.decision.decision_id, final_guard=final_guard)
        self.engine.log.write('demo_dispatch', {'decision_id': result.decision.decision_id, 'result': response})
        return {'evaluation': wire(result), 'dispatch': 'DEMO_EXECUTOR', 'result': response}

    def on_position(self, position, snapshot, risk_controller):
        # Controller is the existing quant/execution lifecycle owner, never an LLM tool.
        result = self.engine.review_position(position, snapshot)
        latest = risk_controller.latest_position(position.position_id)
        control, reason = forced_position_action(latest, self.engine.now())
        control = control if control != 'NONE' else result.control_action
        if control == 'RECOVER_LEGS':
            risk_controller.recover_legs(latest, reason or result.reason_code)
        elif control == 'FORCE_EXIT':
            risk_controller.force_exit(latest, reason or result.reason_code)
        elif result.action == 'EXIT_RECOMMEND':
            risk_controller.record_exit_recommendation(latest, result)
        return result
