"""과거 초기 자료와 실시간 평가 사이의 시간·출처·상태 경계를 검증한다."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.engine import OpportunityEngine
from opportunity.bootstrap import read_reference, find_reference, warmup_live
from opportunity.io import RunRecorder
from opportunity.streaming import StreamOpportunity
from tests.helpers import config, history, shock


class HistorySeedTests(unittest.TestCase):
    def setUp(self):
        self.config = config()
        self.original = history()
        self.now = self.original[-1].observed_at + timedelta(seconds=10)
        self.rows = [replace(row, data_kind="recorded_market", source="NH_DOMESTIC_DEMO_REST",
                             observed_at=self.now) for row in self.original]

    def test_seeding_never_creates_candidates_or_reuses_historical_quotes(self):
        engine = OpportunityEngine(self.config)
        result = engine.seed_history(self.rows, self.now)
        self.assertEqual(result["status"], "history_seeded")
        self.assertTrue(result["calibration"]["ready"])
        self.assertEqual(len(engine.history), len(self.rows))
        self.assertIsNone(engine.model)
        self.assertIsNone(engine.latest)
        self.assertIsNone(engine.pending_candidate)
        self.assertTrue(all(row.naver.quote_time is None and row.index.bid is None for row in engine.history))

    def test_live_fit_uses_prior_bars_and_accepts_only_explicit_same_provider(self):
        engine = OpportunityEngine(self.config)
        engine.seed_history(self.rows, self.now)
        live = replace(shock(self.original), source="NH_DOMESTIC_DEMO_WS", data_kind="live_market")
        result = engine.update(live)
        self.assertNotEqual(result["status"], "warming_up")
        self.assertEqual(engine.model["last_return_end"], self.rows[-1].naver.bar_end.isoformat())
        self.assertEqual(engine.history[-1], live)
        self.assertEqual(engine.data_identity, ("market", "NH_DOMESTIC_DEMO"))
        other = replace(live, source="OTHER_PROVIDER", observed_at=live.observed_at + timedelta(minutes=1),
                        naver=replace(live.naver, bar_end=live.naver.bar_end + timedelta(minutes=1)),
                        index=replace(live.index, bar_end=live.index.bar_end + timedelta(minutes=1)))
        self.assertEqual(engine.update(other)["reason"], "mixed_data_provenance")

    def test_invalid_input_is_atomic(self):
        last = self.rows[-1]
        variants = [
            self.rows + [last],
            self.rows[:-1] + [replace(last, data_kind="live_market")],
            self.rows[:-1] + [replace(last, source="OTHER_PROVIDER")],
            self.rows[:-1] + [replace(last, naver=replace(last.naver, volume=0))],
            self.rows[:-1] + [replace(last, naver=replace(last.naver, symbol="OTHER"))],
            self.rows[:-1] + [replace(last, observed_at=self.now + timedelta(seconds=1))],
            self.rows[:-1] + [replace(last, naver=replace(last.naver, bar_end=self.now.replace(second=0) + timedelta(minutes=1)),
                                     index=replace(last.index, bar_end=self.now.replace(second=0) + timedelta(minutes=1)),
                                     observed_at=self.now)],
        ]
        for rows in variants:
            with self.subTest(last=rows[-1]), self.assertRaises(ValueError):
                engine = OpportunityEngine(self.config)
                engine.seed_history(rows, self.now)
            self.assertEqual(engine.history, [])
            self.assertIsNone(engine.data_identity)
            self.assertIsNone(engine.last_seen)

    def test_reseeding_a_running_engine_is_rejected(self):
        engine = OpportunityEngine(self.config)
        engine.seed_history(self.rows, self.now)
        with self.assertRaises(ValueError):
            engine.seed_history(self.rows, self.now)

    def test_no_overnight_return_is_included(self):
        friday = [replace(row, naver=replace(row.naver, bar_end=row.naver.bar_end - timedelta(days=3)),
                          index=replace(row.index, bar_end=row.index.bar_end - timedelta(days=3)))
                  for row in self.rows[:10]]
        engine = OpportunityEngine(config(beta_window=40))
        result = engine.seed_history(friday + self.rows[:10], self.now)
        self.assertEqual(result["calibration"]["samples"], 18)


class BootstrapFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.config = config()
        self.original = history()
        self.now = self.original[-1].observed_at + timedelta(seconds=10)
        self.references = [replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
                           for row in self.original]
        self.reference_path = self.base / 'results/domestic_demo_websocket_20261109_001/observations.jsonl'
        self.write_rows(self.reference_path, self.references)

    def write_rows(self, path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(row.to_dict()) + '\n' for row in rows), encoding='utf-8')

    def test_reference_deduplicates_quote_refreshes_but_rejects_conflicting_bars(self):
        self.write_rows(self.reference_path, self.references + self.references[-2:])
        self.assertEqual(len(read_reference(self.reference_path, self.config, self.now)), 35)
        last = self.references[-1]
        self.write_rows(self.reference_path, self.references + [replace(last, naver=replace(last.naver, close=1))])
        with self.assertRaisesRegex(ValueError, 'conflicting_reference_bar'):
            read_reference(self.reference_path, self.config, self.now)

    def test_auto_reference_skips_empty_latest_and_never_uses_synthetic(self):
        latest = self.base / 'results/domestic_demo_websocket_20261109_999/observations.jsonl'
        self.write_rows(latest, self.original)
        paths, rows = find_reference(self.base, self.config, self.now)
        self.assertEqual(paths, [self.reference_path])
        self.assertEqual(len(rows), 35)
        with self.assertRaises(ValueError):
            read_reference(latest, self.config, self.now)

    def test_reference_rejects_future_and_other_symbol_data(self):
        self.write_rows(self.reference_path, [replace(row, observed_at=self.now + timedelta(minutes=1))
                                              for row in self.references])
        with self.assertRaises(ValueError):
            read_reference(self.reference_path, self.config, self.now)
        self.write_rows(self.reference_path, [replace(row, naver=replace(row.naver, symbol='OTHER'))
                                              for row in self.references])
        with self.assertRaises(ValueError):
            read_reference(self.reference_path, self.config, self.now)

    def test_auto_reference_keeps_older_overlap_when_rest_lags_recent_stream(self):
        self.write_rows(self.reference_path, self.references[:4])
        recent = self.base / 'results/domestic_demo_websocket_20261109_999/observations.jsonl'
        self.write_rows(recent, self.references[-4:])
        paths, rows = find_reference(self.base, self.config, self.now)
        self.assertEqual(paths, [recent, self.reference_path])
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0].naver.bar_end, self.references[0].naver.bar_end)
        self.assertEqual(rows[-1].naver.bar_end, self.references[-1].naver.bar_end)
        # 직접 고른 파일을 다른 자료로 조용히 바꾸지 않는다.
        explicit_paths, explicit_rows = find_reference(self.base, self.config, self.now, str(recent))
        self.assertEqual(explicit_paths, [recent])
        self.assertEqual(len(explicit_rows), 4)

    def test_short_runs_can_supply_three_distinct_verified_reference_bars_together(self):
        self.write_rows(self.reference_path, self.references[:2])
        recent = self.base / 'results/domestic_demo_websocket_20261109_999/observations.jsonl'
        self.write_rows(recent, self.references[2:4])
        paths, rows = find_reference(self.base, self.config, self.now)
        self.assertEqual(len(paths), 2)
        self.assertEqual(len(rows), 4)
        with self.assertRaisesRegex(ValueError, 'insufficient_reference_bars'):
            find_reference(self.base, self.config, self.now, str(recent))
        self.write_rows(recent, self.references[:2])
        with self.assertRaisesRegex(ValueError, 'no_verified_websocket_reference'):
            find_reference(self.base, self.config, self.now)

    def test_conflicting_bars_across_runs_are_rejected(self):
        recent = self.base / 'results/domestic_demo_websocket_20261109_999/observations.jsonl'
        bad = [replace(row, naver=replace(row.naver, volume=row.naver.volume + 1))
               for row in self.references[-4:]]
        self.write_rows(recent, bad)
        with self.assertRaisesRegex(ValueError, 'conflicting_reference_bar'):
            find_reference(self.base, self.config, self.now)

    def test_pooled_reference_initializes_from_lagging_day_responses_only(self):
        from opportunity.history import prepare_history
        from tests.test_history import fixture, FakeHTTP, response, SYMBOLS
        raw, older = fixture(count=35, reference_start=2)
        _, recent = fixture(count=35, reference_start=31)
        self.write_rows(self.reference_path, older)
        latest = self.base / 'results/domestic_demo_websocket_20261109_999/observations.jsonl'
        self.write_rows(latest, recent)
        # 두 번째 레그는 최신 참조 구간이 없지만 베타용 과거 표본은 충분하다.
        raw[SYMBOLS[1]] = raw[SYMBOLS[1]][:25]
        def respond(body):
            self.assertEqual(body['strt_tm'], '090000')
            self.assertEqual(body['ed_tm'], '154500')
            return response(body['sym'], raw[body['sym']])
        http = FakeHTTP(handler=respond)
        recorder = RunRecorder(None, self.base, 'domestic_demo_history_check', self.config.to_dict())
        stream = StreamOpportunity(self.config, lambda event: None)
        def prepare(cfg, token, refs, **kwargs):
            return prepare_history(cfg, token, refs, http=http, **kwargs)
        report = warmup_live(self.config, SimpleNamespace(get_access_token=lambda: 'test-token'),
                             stream, recorder, self.base, clock=lambda: self.now, prepare=prepare)
        recorder.finish()
        self.assertTrue(report['history_loaded'])
        self.assertEqual(report['reference_bars'], 8)
        self.assertEqual(len(report['reference_files']), 2)
        self.assertEqual(report['history']['time_label'], 'start')
        self.assertEqual(report['history']['loaded_bars'], 25)
        self.assertTrue(report['seed']['calibration']['ready'])
        self.assertEqual(len(http.requests), 2)
        self.assertEqual(report['history']['time_window_queries'], 0)
        self.assertIsNone(stream.engine.latest)
        self.assertIsNone(stream.engine.pending_candidate)

    def test_warmup_records_history_separately_and_replays_without_network(self):
        from run import execute_ws_replay, _stream_emit
        from tests.test_streaming import trade, quote
        recorder = RunRecorder(None, self.base, 'domestic_demo_websocket', self.config.to_dict())
        stream = StreamOpportunity(self.config, _stream_emit(recorder))
        provider = SimpleNamespace(get_access_token=lambda: 'private-test-token')
        rows = [replace(row, data_kind='recorded_market', source='NH_DOMESTIC_DEMO_REST',
                        observed_at=self.now) for row in self.original]
        seen = []
        def prepare(cfg, token, refs, *, now, clock):
            seen.append((token, len(refs), now))
            return rows, {'success': True, 'bars': len(rows)}
        report = warmup_live(self.config, provider, stream, recorder, self.base,
                             clock=lambda: self.now, prepare=prepare)
        # REST 종료 직후의 부분 봉은 버린다. 이어지는 첫 완료 봉은 이미 준비된
        # 과거 이력으로 평가하며, 이 전환 공백을 1분 수익률로 만들지 않는다.
        last_end = self.original[-1].naver.bar_end
        symbols = (self.config.naver.symbol, self.config.index.symbol)
        for stamp, cumulative in ((last_end + timedelta(seconds=20), 1),
                                  (last_end + timedelta(minutes=1, seconds=10), 2),
                                  (last_end + timedelta(minutes=2), 3)):
            for symbol in symbols:
                stream.feed(trade(symbol, stamp, cumulative=cumulative), stamp)
        for symbol in symbols:
            stamp = last_end + timedelta(minutes=2, seconds=3)
            stream.feed(quote(symbol, stamp), stamp)
        summary = recorder.finish()
        self.assertTrue(report['history_loaded'])
        self.assertEqual(seen, [('private-test-token', 35, self.now)])
        self.assertEqual(summary['counts']['candidates'], 0)
        self.assertGreater(summary['counts']['observations'], 0)
        self.assertNotIn('warming_up', summary['statuses'])
        self.assertIsNotNone(stream.engine.model)
        self.assertEqual(stream.engine.model['last_return_end'], last_end.isoformat())
        self.assertEqual(summary['statuses']['history_seeded'], 1)
        for path in recorder.directory.iterdir():
            self.assertNotIn('private-test-token', path.read_text(encoding='utf-8'))
        directory, replay = execute_ws_replay(SimpleNamespace(
            input=str(recorder.directory/'ws_messages.jsonl'),
            config=str(recorder.directory/'settings_used.json'), output=str(self.base/'replayed'), synthetic=False))
        self.assertEqual(replay['statuses'], summary['statuses'])
        self.assertEqual((directory/'warmup_history.jsonl').read_text(encoding='utf-8'),
                         (recorder.directory/'warmup_history.jsonl').read_text(encoding='utf-8'))

    def test_unverified_history_keeps_websocket_warmup_available(self):
        recorder = RunRecorder(None, self.base, 'domestic_demo_websocket', self.config.to_dict())
        stream = StreamOpportunity(self.config, lambda event: None)
        report = warmup_live(self.config, SimpleNamespace(get_access_token=lambda: 'token'), stream,
                             recorder, self.base, clock=lambda: self.now,
                             prepare=lambda *args, **kwargs: ([], {'reason': 'ambiguous_chart_timestamp'}))
        result = recorder.finish()
        self.assertFalse(report['history_loaded'])
        self.assertEqual(stream.engine.history, [])
        self.assertIsNone(stream.engine.last_seen)
        self.assertEqual(result['statuses']['history_unavailable'], 1)
        self.assertFalse((recorder.directory/'warmup_history.jsonl').exists())

    def test_authentication_exception_never_exposes_credentials(self):
        def bad_token():
            raise RuntimeError('Bearer private-test-token')
        recorder = RunRecorder(None, self.base, 'domestic_demo_websocket', self.config.to_dict())
        stream = StreamOpportunity(self.config, lambda event: None)
        report = warmup_live(self.config, SimpleNamespace(get_access_token=bad_token), stream,
                             recorder, self.base, clock=lambda: self.now)
        recorder.finish()
        self.assertEqual(report['reason'], 'history_authentication_failed')
        self.assertNotIn('private-test-token', json.dumps(report))


class LiveResumeTests(unittest.TestCase):
    """REST 과거 분봉을 검증하지 못한 재시작에서 당일 실시간 분봉을 이어받는다."""

    def setUp(self):
        from opportunity.bootstrap import resume_rows
        self.resume_rows = resume_rows
        self.config = config()
        self.live = [replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS",
                             observed_at=row.naver.bar_end + timedelta(seconds=5)) for row in history()]
        self.now = self.live[-1].naver.bar_end + timedelta(seconds=40)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "live_bars.jsonl"

    def write(self, rows):
        self.path.write_text("".join(json.dumps(row.to_dict()) + chr(10) for row in rows), encoding="utf-8")

    def test_resumed_bars_keep_time_and_close_but_drop_quotes(self):
        self.write(self.live + [self.live[-1]])           # repeated quote refresh of the same bar
        rows = self.resume_rows(self.path, self.config, self.now)
        self.assertEqual(len(rows), len(self.live))
        self.assertTrue(all(row.data_kind == "recorded_market" and row.naver.bid is None for row in rows))
        self.assertEqual([row.naver.close for row in rows], [row.naver.close for row in self.live])
        engine = OpportunityEngine(self.config)
        self.assertEqual(engine.seed_history(rows, self.now)["status"], "history_seeded")
        self.assertIsNone(engine.pending_candidate)

    def test_unfinished_future_other_day_and_foreign_bars_are_not_resumed(self):
        last = self.live[-1]
        later = self.now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        unfinished = replace(last, naver=replace(last.naver, bar_end=later),
                             index=replace(last.index, bar_end=later), observed_at=later + timedelta(seconds=5))
        other = replace(last, naver=replace(last.naver, symbol="OTHER"))
        synthetic = replace(last, data_kind="synthetic", source="SYNTHETIC")
        self.write(self.live + [unfinished, other, synthetic])
        rows = self.resume_rows(self.path, self.config, self.now)
        self.assertEqual(rows[-1].naver.bar_end, last.naver.bar_end)
        self.assertEqual(len(rows), len(self.live))
        with self.assertRaises(ValueError):                  # yesterday's bars are never carried over
            self.resume_rows(self.path, self.config, self.now + timedelta(days=1))

    def test_stale_conflicting_or_too_few_bars_are_rejected(self):
        self.write(self.live)
        with self.assertRaisesRegex(ValueError, "stale_resume_bars"):
            self.resume_rows(self.path, self.config, self.now + timedelta(minutes=20))
        conflict = replace(self.live[-1], naver=replace(self.live[-1].naver, close=self.live[-1].naver.close * 1.01))
        self.write(self.live + [conflict])
        with self.assertRaisesRegex(ValueError, "conflicting_reference_bar"):
            self.resume_rows(self.path, self.config, self.now)
        self.write(self.live[-2:])
        with self.assertRaisesRegex(ValueError, "insufficient_reference_bars"):
            self.resume_rows(self.path, self.config, self.now)

    def test_warmup_falls_back_to_live_bars_when_rest_history_fails(self):
        self.write(self.live)
        base = Path(self.directory.name)
        recorder = RunRecorder(str(base / "run"), base, "test", self.config.to_dict())
        stream = StreamOpportunity(self.config, lambda event: None)

        def broken_rest(*args, **kwargs):
            raise ValueError("chart_count_mismatch")

        report = warmup_live(self.config, SimpleNamespace(get_access_token=lambda: "token"), stream, recorder,
                             base, reference_path=str(self.path), clock=lambda: self.now, prepare=broken_rest)
        recorder.finish()
        self.assertTrue(report["history_loaded"])
        self.assertEqual(report["seed_source"], "live_websocket_resume")
        self.assertEqual(report["rest_history_reason"], "history_preparation_failed")
        self.assertGreaterEqual(len(stream.engine.history), 3)
        self.assertIsNone(stream.engine.pending_candidate)

    def test_without_an_explicit_reference_nothing_is_resumed(self):
        base = Path(self.directory.name)
        recorder = RunRecorder(str(base / "run2"), base, "test", self.config.to_dict())
        stream = StreamOpportunity(self.config, lambda event: None)
        report = warmup_live(self.config, SimpleNamespace(get_access_token=lambda: "token"), stream, recorder,
                             base, clock=lambda: self.now)
        recorder.finish()
        self.assertFalse(report["history_loaded"])
        self.assertEqual(stream.engine.history, [])


if __name__ == "__main__":
    unittest.main()
