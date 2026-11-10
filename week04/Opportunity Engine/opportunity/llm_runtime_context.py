"""기존 퀀트 설정으로 후보별 LLM 위험 맥락을 구성한다. 외부 조회는 하지 않는다.

설정·계산의 출처와 계좌 검증은 별개다. 현재 시각을 계약/수수료 검증 시각으로
꾸미거나, 임의의 현금 손실 한도·최소 손익비를 추가하지 않는다.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, time, timedelta
import math

from .decision_contract import candidate_fingerprint
from .engine import OpportunityEngine
from .models import PairSnapshot, parse_time


OPTIONAL_LIMITS = {"WEEK04_MAX_POSITION_LOSS_KRW": "max_position_loss_krw",
                   "WEEK04_MIN_REWARD_RISK": "min_reward_risk"}


def _optional_limits(settings):
    values = {}
    for key, field in OPTIONAL_LIMITS.items():
        raw = settings.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            values[field] = None
            continue
        try:
            if isinstance(raw, bool):
                raise ValueError()
            number = float(raw)
            if not math.isfinite(number) or number <= 0:
                raise ValueError()
        except (ValueError, TypeError, OverflowError):
            raise ValueError("invalid_optional_llm_risk_limit:" + key) from None
        values[field] = number
    return values


def _native_candidate_problem(config, candidate, row, now):
    """선행 퀀트 규칙의 입력·시각·비용을 그대로 다시 확인한다."""
    try:
        created, expires = parse_time(candidate["created_at"]), parse_time(candidate["expires_at"])
        if not created <= now < expires or created.date() != now.date():
            return "NATIVE_CANDIDATE_EXPIRED_OR_FUTURE"
        if expires > created + timedelta(seconds=config.candidate_ttl_seconds):
            return "NATIVE_CANDIDATE_TTL_CHANGED"
        if candidate["model"]["session_day"] != now.date().isoformat():
            return "NATIVE_SESSION_MISMATCH"
        instruments, quotes = (config.stock, config.index), (row.stock, row.index)
        legs = candidate["legs"]
        if len(legs) != 2:
            return "NATIVE_CONTRACT_MISMATCH"
        expected_sides = (("SELL", "BUY") if candidate["direction"] == "SHORT_SPREAD" else
                          ("BUY", "SELL") if candidate["direction"] == "LONG_SPREAD" else None)
        if expected_sides is None:
            return "NATIVE_DIRECTION_INVALID"
        for leg, instrument, quote, side in zip(legs, instruments, quotes, expected_sides):
            if (leg["symbol"] != instrument.symbol or quote.symbol != instrument.symbol or
                    leg["multiplier"] != instrument.multiplier or leg["side"] != side or
                    leg.get("contract_month") != instrument.contract_month or
                    leg.get("expiry_date") != instrument.expiry_date):
                return "NATIVE_CONTRACT_MISMATCH"
            quantity = leg["quantity"]
            if type(quantity) is not int or not 1 <= quantity <= instrument.max_contracts:
                return "NATIVE_QUANTITY_LIMIT"
            if candidate.get("data_kind") != "synthetic":
                if (not instrument.expiry_date or not instrument.contract_month or
                        instrument.expiry_date[:7] != instrument.contract_month or
                        instrument.expiry_date <= now.date().isoformat()):
                    return "NATIVE_CONTRACT_EXPIRED_OR_UNSPECIFIED"
        if row.data_kind != candidate["data_kind"] or row.source != candidate["source"]:
            return "NATIVE_DATA_PROVENANCE_CHANGED"
        if row.observed_at > now:
            return "NATIVE_FUTURE_SNAPSHOT"
        plan = candidate["risk_plan"]
        flat = datetime.combine(now.date(), time.fromisoformat(config.flatten_time), now.tzinfo)
        if (plan["max_holding_seconds"] != config.max_holding_seconds or
                parse_time(plan["flatten_at"]) != flat):
            return "NATIVE_EXIT_PLAN_CHANGED"
        engine = OpportunityEngine(config)
        problem = engine._entry_problem(now)
        if problem:
            return "NATIVE_" + problem.upper()
        check = engine._trade_evaluation(candidate, row, now)
        if not check["ready"]:
            return "NATIVE_" + check["reason"].upper()
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, ZeroDivisionError):
        return "NATIVE_INVALID_CANDIDATE"
    return None


def build_runtime_risk(config, candidate, now, settings=None):
    """수동 위험 JSON 없이 원래 엔진 조건과 명시적 선택 한도로 정책을 만든다.

    추가 현금 한도는 WEEK04_MAX_POSITION_LOSS_KRW, 최소 손익비는
    WEEK04_MIN_REWARD_RISK로만 설정한다. 미지정 값은 None을 유지한다.
    """
    from llm_bridge.risk import CashSpreadRiskPolicy

    at = parse_time(now)
    limits = _optional_limits({} if settings is None else settings)
    row = PairSnapshot.from_dict(candidate["snapshot"])
    problem = _native_candidate_problem(config, candidate, row, at)
    if problem:
        raise ValueError(problem)
    instruments = []
    for role, instrument, quote in (("STOCK", config.stock, row.stock), ("INDEX", config.index, row.index)):
        instruments.append({"role": role, "configuration": asdict(instrument),
                            "metadata_source": "engine_configuration",
                            "external_metadata_verified_by_this_builder": False,
                            "quote_observed_at": row.observed_at.isoformat(),
                            "quote_time": quote.quote_time.isoformat(),
                            "effective_tick_size": max(instrument.tick_at(quote.bid), instrument.tick_at(quote.ask)),
                            "fee_per_contract_at_ask": instrument.fee_at(quote.ask),
                            "fee_source": instrument.fee_source,
                            "fees_estimated": True, "account_fee_verified": False})
    calibration = config.beta_calibration or {}
    provenance = {
        "schema_version": 1, "basis": "existing_quant_configuration",
        "candidate_id": candidate["candidate_id"], "candidate_fingerprint": candidate_fingerprint(candidate),
        "config_fingerprint": candidate_fingerprint(config.to_dict()),
        "evaluated_at": at.isoformat(), "session_date": at.date().isoformat(),
        "external_metadata_verified_by_this_builder": False,
        "fees_estimated": True, "account_fee_verified": False,
        "instruments": instruments,
        "calibration_source": {key: calibration.get(key) for key in
                               ("source", "market_source", "source_as_of", "source_completed_at", "session_date")},
        "entry_rules": {key: getattr(config, key) for key in
                        ("entry_z", "exit_z", "stop_z", "max_hedge_error", "max_gross_notional",
                         "cost_filter_enabled", "cost_buffer", "slippage_ticks", "max_holding_seconds", "entry_start",
                         "entry_cutoff", "flatten_time")},
        "optional_limits": limits,
    }
    return CashSpreadRiskPolicy(policy_basis="native_quant", provenance=provenance,
                                **limits, instruments=[], cost_verified_at=None,
                                cost_reference="engine_configuration_estimate;account_fee_unverified")


def runtime_policy_issues(policy, config, candidate, row, now):
    """native 정책이 해당 후보·설정으로 작성됐는지와 현재 퀀트 조건을 확인한다."""
    try:
        at = parse_time(now)
        provenance = policy.provenance
        if (provenance.get("schema_version") != 1 or
                provenance.get("basis") != "existing_quant_configuration" or
                provenance.get("candidate_id") != candidate["candidate_id"] or
                provenance.get("candidate_fingerprint") != candidate_fingerprint(candidate) or
                provenance.get("config_fingerprint") != candidate_fingerprint(config.to_dict())):
            return ["NATIVE_POLICY_PROVENANCE_MISMATCH"]
        if (parse_time(provenance["evaluated_at"]) > at or provenance.get("session_date") != at.date().isoformat()):
            return ["NATIVE_POLICY_TIME_INVALID"]
        limits = provenance["optional_limits"]
        if (limits != {"max_position_loss_krw": policy.max_position_loss_krw,
                       "min_reward_risk": policy.min_reward_risk} or
                provenance.get("account_fee_verified") is not False or
                provenance.get("fees_estimated") is not True or
                provenance.get("external_metadata_verified_by_this_builder") is not False):
            return ["NATIVE_POLICY_PROVENANCE_MISMATCH"]
        problem = _native_candidate_problem(config, candidate, row, at)
        return [problem] if problem else []
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return ["NATIVE_POLICY_INVALID"]
