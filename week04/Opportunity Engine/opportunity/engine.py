"""관찰·후보 생성·LLM 응답 재검증만 수행. 계좌 접근이나 주문 경로는 없다."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, time
import hashlib
import json
import math

from .models import EngineConfig, MarketLeg, PairSnapshot, parse_time
from .statistics import beta_fit, describe, spread_value
from .sizing import choose_quantities
from .candidate_diagnostics import first_gate


def identity(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()[:20]


class OpportunityEngine:
    def __init__(self, config: EngineConfig):
        self.config = config
        self.history: list[PairSnapshot] = []
        self.model: dict | None = None
        self.latest: PairSnapshot | None = None
        self.pending_candidate: dict | None = None
        self.position_active = False
        self.armed = True
        self.cooldown_until: datetime | None = None
        self.last_seen: datetime | None = None
        self.data_identity: tuple | None = None
        self.session_day = None

    def _event(self, status, reason, **extra):
        gate = first_gate(status, reason)
        if "metrics" not in extra and gate != "preparation":
            gate = None
        return {"status": status, "reason": reason, "execution_mode": "none", "orders_sent": 0,
                "first_failed_gate": gate, **extra}

    @staticmethod
    def _provenance(row):
        # 같은 제공자의 실제 과거 자료로 준비한 뒤 실시간 자료를 이어 받을 수 있다.
        source = row.source
        if source in {"NH_DOMESTIC_DEMO_REST", "NH_DOMESTIC_DEMO_WS"}:
            source = "NH_DOMESTIC_DEMO"
        return ("synthetic" if row.data_kind == "synthetic" else "market", source)

    def seed_history(self, rows: list[PairSnapshot], now: datetime) -> dict:
        """새 엔진에 검증된 과거 봉만 적재한다. 과거 후보·호가·LLM 상태는 만들지 않는다.

        현재 시각을 과거로 바꾸어 update()를 호출하지 않는다. 전체 입력 검증이
        끝난 뒤 한 번에 반영하며, 베타는 다음 실시간 완료 봉에서 과거 자료로 추정한다.
        """
        now = parse_time(now)
        if self.history or self.last_seen is not None or self.model is not None or self.position_active:
            raise ValueError("과거 초기 자료는 아직 시작하지 않은 엔진에만 넣을 수 있습니다.")
        if self.latest is not None or self.pending_candidate is not None:
            raise ValueError("과거 초기 자료를 기존 시세·후보 상태와 섞을 수 없습니다.")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
            raise ValueError("과거 초기 자료는 1~10000개의 분봉 목록이어야 합니다.")
        checked, provenance, previous = [], None, None
        for row in rows:
            if not isinstance(row, PairSnapshot) or row.data_kind not in {"recorded_market", "synthetic"}:
                raise ValueError("과거 초기 자료의 유형이 올바르지 않습니다.")
            stamp = row.naver.bar_end
            if (row.naver.symbol, row.index.symbol) != (self.config.naver.symbol, self.config.index.symbol):
                raise ValueError("과거 초기 자료의 종목이 설정과 다릅니다.")
            if stamp != row.index.bar_end or stamp.second or stamp.microsecond:
                raise ValueError("두 종목의 과거 분봉 종료 시각이 일치해야 합니다.")
            if stamp.weekday() >= 5 or not time(9, 1) <= stamp.time() <= time(15, 45):
                raise ValueError("과거 초기 자료는 국내 주간의 완료 분봉이어야 합니다.")
            if stamp > now - timedelta(seconds=2) or row.observed_at < stamp or row.observed_at > now:
                raise ValueError("미완성·미래 자료는 과거 초기 자료에 넣을 수 없습니다.")
            if stamp.date() < (now - timedelta(days=7)).date():
                raise ValueError("과거 초기 자료의 조회 범위는 최근 7일로 제한합니다.")
            if min(row.naver.volume, row.index.volume) <= 0:
                raise ValueError("과거 초기 자료에는 두 종목 모두 거래량이 필요합니다.")
            if previous is not None and stamp <= previous:
                raise ValueError("과거 초기 자료는 중복 없이 시간순이어야 합니다.")
            current = self._provenance(row)
            if provenance is not None and current != provenance:
                raise ValueError("서로 다른 출처의 과거 초기 자료를 섞을 수 없습니다.")
            provenance, previous = current, stamp
            # 파일에 호가가 있더라도 과거 호가를 현재 주문 검증에 사용하지 않는다.
            legs = [MarketLeg(leg.symbol, leg.bar_end, leg.close, leg.volume)
                    for leg in (row.naver, row.index)]
            checked.append(PairSnapshot(row.observed_at, row.data_kind, row.source, *legs))
        limit = max(self.config.beta_window * 8 + 1, self.config.baseline_window + 1)
        checked = checked[-limit:]
        self.history = checked
        self.data_identity = provenance
        self.last_seen = now
        fit = self._fit_beta(now)
        return self._event("history_seeded", "historical_bars_loaded", bars=len(checked),
                           first_bar_end=checked[0].naver.bar_end.isoformat(),
                           last_bar_end=checked[-1].naver.bar_end.isoformat(),
                           calibration=fit, observed_at=now.isoformat())

    def _bar_problem(self, row: PairSnapshot):
        cfg = self.config
        if (row.naver.symbol, row.index.symbol) != (cfg.naver.symbol, cfg.index.symbol):
            return "symbol_mismatch"
        if row.naver.bar_end != row.index.bar_end:
            return "unaligned_bars"
        if row.naver.bar_end.second or row.naver.bar_end.microsecond:
            return "unaligned_bar_boundary"
        age = (row.observed_at - row.naver.bar_end).total_seconds()
        if age < 0:
            return "unfinished_bar"
        if age > cfg.max_bar_age_seconds:
            return "stale_bar"
        if row.naver.bar_end.date() != row.observed_at.date():
            return "bar_session_mismatch"
        if min(row.naver.volume, row.index.volume) <= 0:
            return "no_trades_in_bar"
        if self.history and row.naver.bar_end <= self.history[-1].naver.bar_end:
            return "duplicate_or_out_of_order_bar"
        if self.data_identity and self.data_identity != self._provenance(row):
            return "mixed_data_provenance"
        return None

    def _quote_problem(self, row: PairSnapshot, now: datetime):
        times = []
        for leg, instrument in ((row.naver, self.config.naver), (row.index, self.config.index)):
            if any(v is None for v in (leg.bid, leg.ask, leg.bid_qty, leg.ask_qty, leg.quote_time)):
                return "missing_quote"
            if leg.bid >= leg.ask:
                return "crossed_or_locked_quote"
            age = (now - leg.quote_time).total_seconds()
            if age < 0 or leg.quote_time > row.observed_at:
                return "future_quote"
            if age > self.config.max_quote_age_seconds:
                return "stale_quote"
            times.append(leg.quote_time)
            if instrument.tick_size or instrument.tick_rule:
                if any(abs(p / instrument.tick_at(p) - round(p / instrument.tick_at(p))) > 1e-6
                       for p in (leg.bid, leg.ask)):
                    return "invalid_tick_price"
        if abs((times[0] - times[1]).total_seconds()) > self.config.max_quote_skew_seconds:
            return "quote_time_skew"
        return None

    def _entry_problem(self, now: datetime):
        cfg = self.config
        if now.weekday() >= 5:
            return "outside_trading_session"
        if not time.fromisoformat(cfg.entry_start) <= now.time() < time.fromisoformat(cfg.entry_cutoff):
            return "outside_entry_window"
        if self.position_active:
            return "position_or_orders_active"
        if self.cooldown_until and now < self.cooldown_until:
            return "cooldown"
        return None

    def _expire(self, now: datetime):
        if self.pending_candidate and now >= parse_time(self.pending_candidate["expires_at"]):
            old_id = self.pending_candidate["candidate_id"]
            self.pending_candidate = None
            self.cooldown_until = now + timedelta(seconds=self.config.cooldown_seconds)
            return old_id
        return None

    def _fit_beta(self, now: datetime):
        cfg = self.config
        if cfg.beta_calibration is not None:
            from .calibration import validate_daily_calibration
            try:
                return validate_daily_calibration(cfg.beta_calibration, cfg, now)
            except (ValueError, TypeError, KeyError, OverflowError):
                return {"ready": False, "reason": "invalid_daily_calibration", "source": "daily_returns"}
        return {**beta_fit(self.history, cfg.beta_window, cfg.bar_seconds),
                "source": "intraday_returns", "return_frequency": "1min"}

    def _prepare_model(self, now: datetime):
        cfg = self.config
        if self.model is not None:
            return None
        fit = self._fit_beta(now)
        if not fit["ready"]:
            return self._event("warming_up", fit["reason"], calibration=fit)
        if fit["beta"] <= 0:
            return self._event("blocked", "nonpositive_beta", calibration=fit)
        if fit["r_squared"] < cfg.min_r_squared:
            return self._event("blocked", "weak_market_relationship", calibration=fit)
        if cfg.baseline_min_coverage is not None:
            window = self._baseline_rows()
            if len(window) < self._baseline_required():
                return self._event("warming_up", "insufficient_baseline_coverage")
            reference = window[0]
        else:
            if len(self.history) < cfg.baseline_window:
                return self._event("warming_up", "insufficient_baseline_samples")
            reference_count = cfg.baseline_window if cfg.beta_calibration is not None else max(cfg.baseline_window, cfg.beta_window + 1)
            reference = self.history[-reference_count]
        model = {**fit, "fitted_at": now.isoformat(), "session_day": now.date().isoformat(),
                 "beta_source": fit.get("source", "intraday_returns"),
                 "reference_time": reference.naver.bar_end.isoformat(),
                 "reference_naver": reference.naver.close, "reference_index": reference.index.close,
                 "data_kind": self.history[-1].data_kind, "source": self.data_identity[1]}
        model["model_id"] = identity(model)
        self.model = model
        return None

    def _baseline_required(self):
        return max(2, math.ceil(self.config.baseline_min_coverage * self.config.baseline_window - 1e-9))

    def _baseline_rows(self):
        """기준선 표본. 시간 창 방식에서는 현재 봉 직전 baseline_window분에 속한 봉만 쓴다."""
        cfg = self.config
        if cfg.baseline_min_coverage is None:
            return self.history[-cfg.baseline_window:]
        if not self.history:
            return []
        step = timedelta(seconds=cfg.bar_seconds)
        anchor = self.latest.naver.bar_end if self.latest is not None else self.history[-1].naver.bar_end + step
        start = anchor - cfg.baseline_window * step
        return [row for row in self.history if start <= row.naver.bar_end < anchor]

    def _stats(self, beta: float):
        history = self._baseline_rows()
        if self.config.baseline_min_coverage is not None and len(history) < self._baseline_required():
            return None
        model = self.model
        values = [spread_value(s.naver.close, s.index.close, beta,
                               model["reference_naver"], model["reference_index"]) for s in history]
        mu, sigma = describe(values)
        return {"mean": mu, "std": sigma, "samples": len(values),
                "first_bar_end": history[0].naver.bar_end.isoformat(),
                "last_bar_end": history[-1].naver.bar_end.isoformat()}

    def update(self, row: PairSnapshot) -> dict:
        if not isinstance(row, PairSnapshot):
            raise TypeError("PairSnapshot 입력이 필요합니다.")
        now = row.observed_at
        if self.last_seen and now < self.last_seen:
            self.latest = None  # 오래된 입력 뒤 이전 정상 호가로 승인하지 않는다.
            return self._event("blocked", "nonmonotonic_observation")
        self.last_seen = now
        expired = self._expire(now)
        self.latest = None
        problem = self._bar_problem(row)
        if problem:
            return self._event("blocked", problem, expired_candidate_id=expired)
        self.data_identity = self._provenance(row)
        if self.session_day != now.date():
            self.session_day = now.date()
            self.model = None
            self.pending_candidate = None
            self.armed = True
        # 최신 시세를 기다리는 동안에도 각 분봉은 한 번만 이력에 추가한다.
        try:
            self.latest = row
            result = self._evaluate(row)
            if expired:
                result["expired_candidate_id"] = expired
            return result
        finally:
            self.history.append(row)
            limit = max(self.config.beta_window * 8 + 1, self.config.baseline_window + 1)
            self.history = self.history[-limit:]

    def _evaluate(self, row: PairSnapshot):
        cfg, now = self.config, row.observed_at
        preparation = self._prepare_model(now)
        if preparation:
            return preparation
        baseline = self._stats(self.model["beta"])
        if baseline is None:
            # 시세 공백으로 최근 창의 봉이 부족하면 신호를 만들지 않는다.
            return self._event("blocked", "insufficient_baseline_coverage", model=deepcopy(self.model))
        if baseline["std"] <= 1e-12:
            return self._event("blocked", "zero_spread_variance", model=deepcopy(self.model))
        spread = spread_value(row.naver.close, row.index.close, self.model["beta"],
                              self.model["reference_naver"], self.model["reference_index"])
        z = (spread - baseline["mean"]) / baseline["std"]
        metrics = {"beta": self.model["beta"], "r_squared": self.model["r_squared"],
                   "beta_source": self.model.get("beta_source"),
                   "beta_return_frequency": self.model.get("return_frequency"),
                   "spread": spread, "z_score": z, "baseline": baseline,
                   "model_id": self.model["model_id"], "return_unit": "decimal"}
        if abs(z) <= cfg.rearm_z and not self.pending_candidate and not self.position_active:
            self.armed = True
        if self.pending_candidate:
            return self._event("waiting", "llm_pending", metrics=metrics,
                               candidate_id=self.pending_candidate["candidate_id"])
        problem = self._entry_problem(now)
        if problem:
            return self._event("blocked", problem, metrics=metrics)
        if abs(z) < cfg.entry_z:
            return self._event("observing", "below_entry_threshold", metrics=metrics)
        if not self.armed:
            return self._event("observing", "excursion_already_reported", metrics=metrics)
        if abs(z) >= cfg.stop_z:
            return self._event("blocked", "beyond_stop_band", metrics=metrics)
        if row.data_kind != "synthetic":
            if any(i.expiry_date is None or i.contract_month is None for i in (cfg.naver, cfg.index)):
                return self._event("blocked", "unverified_contract_expiry", metrics=metrics)
            if any(i.expiry_date <= now.date().isoformat() for i in (cfg.naver, cfg.index)):
                return self._event("blocked", "expiry_day_or_expired_contract", metrics=metrics)
        problem = self._quote_problem(row, now)
        if problem:
            return self._event("blocked", problem, metrics=metrics)
        sizing = choose_quantities(cfg, self.model["beta"], self.model["reference_naver"],
                                   self.model["reference_index"], row.naver.ask, row.index.ask)
        if not sizing["ready"]:
            return self._event("blocked", sizing["reason"], metrics=metrics)
        actual = self._stats(sizing["effective_beta"])
        if actual["std"] <= 1e-12:
            return self._event("blocked", "zero_executable_spread_variance", metrics=metrics)
        direction = "SHORT_SPREAD" if z > 0 else "LONG_SPREAD"
        sign = 1 if z > 0 else -1
        coefficient = sizing["naver_quantity"] * cfg.naver.multiplier * self.model["reference_naver"]
        offset = 1 - sizing["effective_beta"]
        frozen = {**actual, "beta": sizing["effective_beta"],
                  "reference_naver": self.model["reference_naver"], "reference_index": self.model["reference_index"],
                  "cash_scale": coefficient, "cash_offset": offset,
                  "target_cash_spread": coefficient * (actual["mean"] + sign * cfg.exit_z * actual["std"] + offset),
                  "stop_cash_spread": coefficient * (actual["mean"] + sign * cfg.stop_z * actual["std"] + offset)}
        candidate = {"schema_version": "1.0", "created_at": now.isoformat(),
                     "pair_context": {"strategy": "single_stock_vs_market",
                                      "stock_name": cfg.stock.underlying_name or cfg.stock.name,
                                      "stock_symbol": cfg.stock.symbol,
                                      "index_name": cfg.index.name, "index_symbol": cfg.index.symbol,
                                      "legacy_stock_field": "naver",
                                      "legacy_field_is_not_company_identity": True},
                     "expires_at": min(now + timedelta(seconds=cfg.candidate_ttl_seconds),
                         datetime.combine(now.date(), time.fromisoformat(cfg.entry_cutoff), now.tzinfo)).isoformat(),
                     "data_kind": row.data_kind, "source": row.source, "execution_mode": "none",
                     "direction": direction, "model": deepcopy(self.model), "signal": metrics,
                     "sizing": sizing, "frozen_spread": frozen,
                     "legs": [{"symbol": cfg.naver.symbol, "name": cfg.naver.name,
                               "side": "SELL" if sign > 0 else "BUY", "quantity": sizing["naver_quantity"],
                               "multiplier": cfg.naver.multiplier, "contract_month": cfg.naver.contract_month,
                               "expiry_date": cfg.naver.expiry_date},
                              {"symbol": cfg.index.symbol, "name": cfg.index.name,
                               "side": "BUY" if sign > 0 else "SELL", "quantity": sizing["index_quantity"],
                               "multiplier": cfg.index.multiplier, "contract_month": cfg.index.contract_month,
                               "expiry_date": cfg.index.expiry_date}],
                     "risk_plan": {"max_holding_seconds": cfg.max_holding_seconds,
                                   "flatten_at": datetime.combine(now.date(), time.fromisoformat(cfg.flatten_time), now.tzinfo).isoformat(),
                                   "requires_account_margin_and_loss_checks": True,
                                   "requires_two_leg_fill_management": True},
                     "snapshot": row.to_dict(),
                     "limitations": ["가상·관찰 신호이며 주문 지시가 아님", "평균회귀와 수익성 미검증",
                                     "비용 추정이며 체결·증거금 확인은 별도 필요"]}
        evaluation = self._trade_evaluation(candidate, row, now)
        if not evaluation["ready"]:
            return self._event("blocked", evaluation["reason"], metrics=metrics, trade_check=evaluation)
        candidate["trade_estimate"] = evaluation
        candidate["candidate_id"] = identity({"model": self.model["model_id"], "time": now.isoformat(),
                                              "direction": direction, "sizing": sizing,
                                              "config": cfg.to_dict()})
        self.pending_candidate = deepcopy(candidate)
        self.armed = False
        return self._event("candidate", "spread_excursion", metrics=metrics, candidate=candidate)

    def _trade_evaluation(self, candidate, row, now):
        problem = self._quote_problem(row, now)
        if problem:
            return {"ready": False, "reason": problem}
        if (now - row.naver.bar_end).total_seconds() > self.config.max_bar_age_seconds:
            return {"ready": False, "reason": "stale_bar"}
        frozen, cfg = candidate["frozen_spread"], self.config
        na, ni = [leg["quantity"] for leg in candidate["legs"]]
        a, b = row.naver, row.index
        high = candidate["direction"] == "SHORT_SPREAD"
        available = (a.bid_qty, b.ask_qty) if high else (a.ask_qty, b.bid_qty)
        if na > available[0] or ni > available[1]:
            return {"ready": False, "reason": "insufficient_quote_depth"}
        an, bi = na * cfg.naver.multiplier, ni * cfg.index.multiplier
        ma, mb = (a.bid + a.ask) / 2, (b.bid + b.ask) / 2
        gross_notional = an * a.ask + bi * b.ask
        if gross_notional > cfg.max_gross_notional:
            return {"ready": False, "reason": "gross_notional_limit"}
        residual = spread_value(ma, mb, frozen["beta"], frozen["reference_naver"], frozen["reference_index"])
        z = (residual - frozen["mean"]) / frozen["std"]
        signed_z = z if high else -z
        if not cfg.entry_z <= signed_z < cfg.stop_z:
            return {"ready": False, "reason": "executable_signal_not_valid", "z_score": z}
        cash_spread = an * ma - bi * mb
        expected_gross = (cash_spread - frozen["target_cash_spread"]) * (1 if high else -1)
        # 진입·청산 각각 양쪽 호가 간격의 절반 + 각 체결의 슬리피지·수수료.
        spread_cost = an * (a.ask - a.bid) + bi * (b.ask - b.bid)
        stock_tick = max(cfg.stock.tick_at(a.bid), cfg.stock.tick_at(a.ask))
        index_tick = max(cfg.index.tick_at(b.bid), cfg.index.tick_at(b.ask))
        slippage = 2 * cfg.slippage_ticks * (an * stock_tick + bi * index_tick)
        stock_fee, index_fee = cfg.stock.fee_at(a.ask), cfg.index.fee_at(b.ask)
        if stock_fee is None or index_fee is None:
            return {"ready": False, "reason": "unverified_instrument_metadata"}
        # 청산 가격은 아직 모르므로 현재 높은 쪽 호가로 왕복 비용을 추정한다.
        fees = 2 * (na * stock_fee + ni * index_fee)
        cost = spread_cost + slippage + fees
        result = {"ready": True, "z_score": z, "spread": residual,
                  "cash_spread": cash_spread, "gross_notional": gross_notional,
                  "round_trip_cost": cost, "cost_components": {"bid_ask": spread_cost, "slippage": slippage, "fees": fees},
                  "gross_profit_if_target_reached": expected_gross,
                  "net_profit_if_target_reached": expected_gross - cost,
                  "profit_is_conditional_not_prediction": True,
                  "fees_estimated": True,
                  "fee_sources": [cfg.stock.fee_source, cfg.index.fee_source],
                  "checked_at": now.isoformat()}
        if expected_gross <= cost * cfg.cost_buffer:
            result.update(ready=False, reason="cost_exceeds_opportunity")
        return result

    def accept_decision(self, decision: dict, now: datetime) -> dict:
        now = parse_time(now)
        if self.last_seen and now < self.last_seen:
            return self._event("decision_ignored", "decision_before_latest_observation")
        self.last_seen = now
        expired = self._expire(now)
        if expired:
            return self._event("decision_ignored", "candidate_expired", candidate_id=expired)
        candidate = self.pending_candidate
        if not isinstance(decision, dict) or not candidate or decision.get("candidate_id") != candidate["candidate_id"]:
            return self._event("decision_ignored", "unknown_candidate")
        choice = decision.get("decision")
        if not isinstance(choice, str) or choice not in {"ENTER", "WAIT", "REJECT"} or not isinstance(decision.get("reason"), str) or not decision["reason"].strip():
            return self._event("decision_ignored", "invalid_decision_schema")
        evidence = decision.get("evidence", [])
        if not isinstance(evidence, list):
            return self._event("decision_ignored", "invalid_evidence_schema")
        for item in evidence:
            try:
                if not isinstance(item, dict) or not isinstance(item["source"], str) or not item["source"].strip():
                    raise ValueError()
                published = parse_time(item["published_at"])
                collected = parse_time(item["collected_at"])
                if published > collected or collected > now:
                    raise ValueError()
            except (KeyError, ValueError, TypeError):
                return self._event("decision_ignored", "invalid_or_future_evidence")
        if choice == "WAIT":
            return self._event("waiting", "llm_wait", candidate_id=candidate["candidate_id"])
        if choice == "REJECT":
            self.pending_candidate = None
            self.cooldown_until = now + timedelta(seconds=self.config.cooldown_seconds)
            return self._event("rejected", "llm_reject", candidate_id=candidate["candidate_id"])
        # 실제 진입 판단을 하려면 최소 한 개의 검토 근거가 필요하다.
        if not evidence:
            return self._event("decision_ignored", "missing_evidence")
        if now.date().isoformat() != candidate["model"]["session_day"]:
            problem = "candidate_session_changed"
        else:
            problem = self._entry_problem(now)
        if not self.latest:
            problem = problem or "latest_snapshot_unavailable"
        if problem:
            return self._event("decision_blocked", problem, candidate_id=candidate["candidate_id"])
        check = self._trade_evaluation(candidate, self.latest, now)
        if not check["ready"]:
            return self._event("decision_blocked", check["reason"], candidate_id=candidate["candidate_id"], trade_check=check)
        reviewed = deepcopy(candidate)
        reviewed["llm_decision"] = deepcopy(decision)
        reviewed["reviewed_at"] = now.isoformat()
        reviewed["trade_estimate"] = check
        reviewed["snapshot"] = self.latest.to_dict()
        reviewed["requires_independent_risk_check"] = True
        reviewed["execution_allowed"] = False
        self.pending_candidate = None
        self.cooldown_until = now + timedelta(seconds=self.config.cooldown_seconds)
        return self._event("reviewed_candidate", "llm_enter_revalidated", candidate=reviewed)

    def refresh_quotes(self, row: PairSnapshot) -> dict:
        """진행 중인 LLM 판단을 위해 호가만 갱신한다. 통계 표본을 늘리지 않는다."""
        if not isinstance(row, PairSnapshot):
            raise TypeError("PairSnapshot 입력이 필요합니다.")
        now = row.observed_at
        if self.last_seen and now < self.last_seen:
            self.latest = None
            return self._event("blocked", "nonmonotonic_observation")
        self.last_seen = now
        expired = self._expire(now)
        self.latest = None
        if not self.history:
            return self._event("blocked", "no_bar_to_refresh")
        original = self.history[-1]
        if self._provenance(row) != self.data_identity:
            return self._event("blocked", "mixed_data_provenance")
        for before, after in ((original.naver, row.naver), (original.index, row.index)):
            if (before.symbol, before.bar_end, before.close, before.volume) != (after.symbol, after.bar_end, after.close, after.volume):
                return self._event("blocked", "quote_refresh_changed_bar")
        age = (now - row.naver.bar_end).total_seconds()
        if not 0 <= age <= self.config.max_bar_age_seconds:
            return self._event("blocked", "stale_bar")
        problem = self._quote_problem(row, now)
        if problem:
            return self._event("blocked", problem)
        self.latest = row
        return self._event("quote_refreshed", "latest_quotes_updated", expired_candidate_id=expired)

    def advance_time(self, now: datetime) -> dict | None:
        """시세 요청 없이 내부 시계만 진행하여 응답 없는 후보도 만료 처리한다."""
        now = parse_time(now)
        if self.last_seen and now < self.last_seen:
            return self._event("blocked", "nonmonotonic_clock")
        self.last_seen = now
        expired = self._expire(now)
        if expired:
            return self._event("expired", "candidate_expired", candidate_id=expired)
        return None

    def invalidate_feed(self, now: datetime, reason: str) -> dict:
        """단절·손상된 실시간 입력이 이전 호가로 승인되지 않게 무효화한다."""
        now = parse_time(now)
        self.last_seen = max(now, self.last_seen) if self.last_seen else now
        old = self.pending_candidate
        self.pending_candidate = None
        self.latest = None
        if old:
            self.armed = False
        return self._event("blocked", reason, candidate_id=old["candidate_id"] if old else None)

    def set_position_active(self, active: bool, now: datetime) -> None:
        if type(active) is not bool:
            raise ValueError("포지션·미체결 여부는 bool 값이어야 합니다.")
        now = parse_time(now)
        if self.last_seen and now < self.last_seen:
            raise ValueError("이전 시각으로 포지션 상태를 변경할 수 없습니다.")
        self.last_seen = now
        previously_active = self.position_active
        self.position_active = active
        if active:
            self.pending_candidate = None
            self.armed = False
        elif previously_active:
            self.cooldown_until = now + timedelta(seconds=self.config.cooldown_seconds)
