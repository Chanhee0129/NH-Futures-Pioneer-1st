"""시작·신호 관측·진입 준비 단계의 토큰 유효시간 회귀. 외부 통신 금지."""
import contextlib
import io
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_average_prices as support

run = support.run


class TokenLifetimeTests(support.OfflineCase):
    def scenario(self, renewed_expiry, *, cutoff_price="107.05"):
        moment = [datetime(2026, 10, 30, 14, 8, 53, tzinfo=run.KST)]
        initial_expiry = moment[0].replace(hour=14, minute=22, second=7)
        plan = run.make_schedule("20261030", "14:59", "15:00", "15:30")
        calls, history_reads, sessions = [], [], []
        log = Mock(directory=self.directory, secrets=())

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment[0] if tz else moment[0].replace(tzinfo=None)

        def wait(target):
            moment[0] = max(moment[0], target)
            return moment[0]

        def transport(path, payload, authorization=None):
            calls.append((moment[0], path, authorization))
            if path == run.TOKEN_PATH:
                expiry = initial_expiry if moment[0] < plan.cutoff else renewed_expiry
                return 200, {"access_token": "OFFLINE_INITIAL" if moment[0] < plan.cutoff else "OFFLINE_RENEWED",
                             "token_type": "Bearer", "expires_at": expiry.isoformat()}
            if path in (run.PATHS["order-history"], run.PATHS["open-interest"]):
                return 200, {"nrec": "0", "nxt_key": "", "Occurs1": []}
            if path == run.PATHS["price"]:
                return 200, {"sym_exch": support.SYMBOL, "lst_trd_dt": "20261215",
                             "mltplr": "1000000", "last_pric": cutoff_price}
            if path == run.PATHS["orderable-quantity"]:
                return 200, {"ord_psb_qty": "10"}
            if path == run.READ_PATHS["chart-minute"]:
                return 200, {"sym": support.SYMBOL, "Occurs1": [
                    {"occurs1_ref_dt": "20261030", "occurs1_exch_tm": "145800",
                     "occurs1_close_pric": cutoff_price}]}
            raise AssertionError("예상하지 못한 API 또는 주문 호출: " + path)

        def history(report, symbol, day, authorization, secrets):
            history_reads.append((moment[0], authorization))
            report["checks"].append({"name": "previous-close-check", "status": "통과",
                                     "daily_close": "107.05"})

        broker = run.DemoBroker(log, transport=transport, now=lambda: moment[0],
                                settings={"NH_ENV": "DEMO", "NH_APP_KEY": "OFFLINE_KEY",
                                          "NH_APP_SECRET": "OFFLINE_SECRET"}, max_order_quantity=10)
        original_session = run.DemoSession
        guard = Mock(state=None, directory=self.directory)
        guard.__enter__ = Mock(return_value=guard)
        guard.__exit__ = Mock(return_value=False)

        def session_factory(*args, **kwargs):
            kwargs.update(now=lambda: moment[0], wait=wait, monotonic=lambda: moment[0].timestamp())
            session = original_session(*args, **kwargs)
            sessions.append(session)
            return session

        args = SimpleNamespace(resume=False, quantity=10, strategy_run=True, symbol=support.SYMBOL,
                               recovery_policy=run.RecoveryPolicy())
        with patch.object(run, "datetime", Clock), \
             patch.object(run, "RuntimeGuard", return_value=guard), \
             patch.object(run, "DemoBroker", return_value=broker), \
             patch.object(run, "DemoSession", side_effect=session_factory), \
             patch.object(run, "wait_until", side_effect=wait), \
             patch.object(run, "history_check", side_effect=history), \
             patch.object(run, "post", side_effect=transport), \
             patch.object(run, "read_settings", side_effect=AssertionError("실제 인증정보 읽기 금지")), \
             contextlib.redirect_stdout(io.StringIO()):
            success = run.execute_demo(args, log, plan)
        self.assertEqual(broker.orders_sent, 0)
        self.assertFalse(any(path in (run.PATHS["order"], run.PATHS["cancel"]) for _, path, _ in calls))
        self.assertTrue(sessions, log.emit.call_args_list)
        return SimpleNamespace(success=success, state=sessions[0].state, broker=broker,
                               calls=calls, history_reads=history_reads, log=log, plan=plan)

    def test_live_short_token_survives_early_start_and_refreshes_at_cutoff(self):
        result = self.scenario(datetime(2026, 10, 31, 14, 59, tzinfo=run.KST))
        self.assertTrue(result.success, result.state.get("last_error"))
        self.assertEqual(result.state["phase"], "no_trade")
        self.assertEqual(result.history_reads, [
            (datetime(2026, 10, 30, 14, 8, 53, tzinfo=run.KST), "Bearer OFFLINE_INITIAL")])
        authentications = [at for at, path, _ in result.calls if path == run.TOKEN_PATH]
        self.assertEqual(authentications, [result.history_reads[0][0], result.plan.cutoff])
        minute_reads = [(at, auth) for at, path, auth in result.calls if path == run.READ_PATHS["chart-minute"]]
        self.assertEqual(minute_reads, [(result.plan.cutoff, "Bearer OFFLINE_RENEWED")])
        self.assertGreater(result.broker.expires_at, result.plan.exit)
        self.assertTrue(result.state["flat_verified"])

    def test_preflight_still_blocks_buy_when_token_expires_before_close(self):
        result = self.scenario(datetime(2026, 10, 30, 15, 10, tzinfo=run.KST), cutoff_price="107.31")
        self.assertFalse(result.success)
        self.assertEqual(result.state["phase"], "not_entered")
        self.assertEqual(result.state["legs"], [])
        self.assertIn("token_expired_or_insufficient_lifetime", result.state["last_error"])
        self.assertEqual(len(result.history_reads), 1)
        self.assertTrue(any(path == run.PATHS["orderable-quantity"] for _, path, _ in result.calls))

    def test_expired_refresh_response_stops_before_cutoff_market_read(self):
        result = self.scenario(datetime(2026, 10, 30, 14, 22, 7, tzinfo=run.KST), cutoff_price="107.31")
        self.assertFalse(result.success)
        self.assertEqual(result.state["phase"], "not_entered")
        self.assertIn("token_expired_or_insufficient_lifetime", result.state["last_error"])
        self.assertEqual(len(result.history_reads), 1)
        self.assertFalse(any(path == run.READ_PATHS["chart-minute"] for _, path, _ in result.calls))


if __name__ == "__main__":
    import unittest
    unittest.main()
