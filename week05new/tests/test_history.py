"""합성 자료와 가짜 API로만 과거 자료 재사용과 수집 품질을 검사한다."""
from contextlib import redirect_stdout
import csv
from datetime import date, datetime, time, timedelta
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data" / "code"))

import history
from collect import CollectionError, FIELDS, KST, UTC, nanoseconds, normalize


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, document):
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


class SyntheticHistory:
    """240개 평일의 날짜별 한 봉으로 20일→120일 중첩 원본을 만든다."""

    def __init__(self, root):
        self.root = root
        self.bars_dir = root / "data" / "bars_5min"
        self.reference_dir = root / "data" / "reference"
        self.bars_dir.mkdir(parents=True)
        self.reference_dir.mkdir(parents=True)
        code = root / "data" / "code"
        code.mkdir()
        (code / "history.py").write_text("# synthetic collector placeholder\n", encoding="utf-8")
        self.days = history.weekdays(date(2026, 11, 17), 240)
        self.raw_rows = []
        self.slots = {}
        self.volumes = {"MGCZ6": {}}
        self.plan = {}
        for index, day in enumerate(self.days):
            moment = datetime.combine(day, time(9), KST).astimezone(UTC)
            self.raw_rows.append({"ticker": "MGCZ6", "window_start": int(nanoseconds(moment)),
                                  "open": 4000.0 + index, "high": 4001.0 + index,
                                  "low": 3999.0 + index, "close": 4000.5 + index,
                                  "volume": 10, "transactions": 1,
                                  "session_end_date": str(day)})
            self.slots[moment] = (str(day), "MGCZ6")
            self.volumes["MGCZ6"][str(day)] = 10
            self.plan[str(day)] = {"ticker": "MGCZ6", "first_open_utc": moment.isoformat(),
                                   "last_close_utc": (moment + timedelta(minutes=5)).isoformat()}
        self.leaf = self.make_source(20)
        self.bundle = self.make_source(120, reused=self.leaf)

    def make_source(self, count, reused=None, state="VERIFIED"):
        days = self.days[-count:]
        start = datetime.combine(days[0], time(), KST).astimezone(UTC)
        end = datetime.combine(days[-1] + timedelta(days=1), time(), KST).astimezone(UTC)
        prefix = "MGCZ6" if reused is None else "MGC"
        stem = f"{prefix}_{days[0]}_{days[-1]}_{count}days"
        raw_path = self.bars_dir / (stem + "_5min.json")
        csv_path = raw_path.with_suffix(".csv")
        reference_path = self.reference_dir / (stem + ".json")
        raw_rows = self.raw_rows[-count:]
        rows = normalize([{"results": raw_rows}], "MGCZ6", start, end, 5)
        for row, raw in zip(rows, raw_rows):
            row["cme_session_date"] = raw["session_end_date"]
            row["roll_boundary"] = False
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=(*FIELDS, "cme_session_date", "roll_boundary"))
        writer.writeheader()
        writer.writerows(rows)
        csv_path.write_bytes(stream.getvalue().encode("utf-8-sig"))
        metadata = {"state": "COLLECTED", "provider": "Massive Futures REST API", "product": "MGC",
                    "interval": "5min", "trading_days": count,
                    "all_pages_received": True,
                    "target_dates_kst": [str(day) for day in days], "bars": len(rows),
                    "start_utc_inclusive": start.isoformat(), "end_utc_exclusive": end.isoformat(),
                    "first_bar_kst": rows[0]["start_kst"], "last_bar_kst": rows[-1]["start_kst"],
                    "csv_sha256": digest(csv_path),
                    "calendar_reference": str(reference_path.relative_to(self.root))}
        document = {"metadata": metadata}
        if reused is None:
            metadata["ticker"] = "MGCZ6"
            document["aggregate_pages"] = [{"results": raw_rows}]
        else:
            reused_json, reused_csv, reused_document = reused
            reused_start = datetime.fromisoformat(reused_document["metadata"]["start_utc_inclusive"])
            earlier = [row for row in raw_rows if row["window_start"] < int(nanoseconds(reused_start))]
            key = f"MGCZ6|{start.isoformat()}|{reused_start.isoformat()}"
            document["segments"] = {
                key: {"ticker": "MGCZ6", "start_utc": start.isoformat(),
                      "end_utc": reused_start.isoformat(), "pages": [{"results": earlier}]}}
            document["reused_sources"] = [{"json": str(reused_json.relative_to(self.root)),
                                            "json_sha256": digest(reused_json),
                                            "csv": str(reused_csv.relative_to(self.root)),
                                            "csv_sha256": digest(reused_csv)}]
        write_json(raw_path, document)
        reference = {"state": state, "target_dates_kst": metadata["target_dates_kst"],
                     "csv": str(csv_path.relative_to(self.root)),
                     "raw_json": str(raw_path.relative_to(self.root)),
                     "quality": {"dates": count, "bars": len(rows), "csv_sha256": digest(csv_path),
                                 "all_api_pages_received": True, "duplicate_timestamps": 0,
                                 "invalid_ohlcv": 0, "scheduled_slots_without_bars": [],
                                 "bars_outside_provider_schedule": [], "session_volume_mismatch_count": 0}}
        write_json(reference_path, reference)
        return raw_path, csv_path, document

    def new_reference(self):
        return {"state": "REFERENCE_READY", "responses": {}, "requests": [],
                "target_dates_kst": [str(day) for day in self.days],
                "session_contract_plan": self.plan,
                "price_basis": "ACTUAL_CONTRACT_PRICES_UNADJUSTED"}


class SyntheticClient:
    def __init__(self, rows):
        self.rows = rows
        self.requests = []

    def pages(self, path, params):
        self.requests.append({"path": path, "params": dict(params)})
        lower, upper = int(params["window_start.gte"]), int(params["window_start.lt"])
        return [{"results": [row.copy() for row in self.rows if lower <= row["window_start"] < upper]}]


class CalendarPlanTests(unittest.TestCase):
    chicago = ZoneInfo("America/Chicago")

    def local(self, text):
        return datetime.fromisoformat(text).replace(tzinfo=self.chicago).astimezone(UTC)

    def reference(self, previous_session, session, events):
        prior_day = date.fromisoformat(previous_session)
        prior_open = datetime.combine(prior_day - timedelta(days=1), time(17), self.chicago)
        prior_close = datetime.combine(prior_day, time(16), self.chicago)
        schedules = [{"session_end_date": previous_session, "event": "open", "timestamp": prior_open.isoformat()},
                     {"session_end_date": previous_session, "event": "close", "timestamp": prior_close.isoformat()}]
        schedules.extend({"session_end_date": session, "event": event, "timestamp": moment.isoformat()}
                         for event, moment in events)
        return {"responses": {"schedules": [{"results": schedules}],
                              "daily_MGCG6": [{"results": [{"session_end_date": previous_session, "volume": 100},
                                                           {"session_end_date": session, "volume": 150}]}]},
                "candidate_contracts": [{"ticker": "MGCG6", "first_trade_date": "2025-01-01",
                                         "last_trade_date": "2026-02-26"}]}

    def test_intraday_pre_open_excludes_non_matching_interval_and_next_open_resumes(self):
        opening = self.local("2026-01-18T17:00:00")
        pre_open = self.local("2026-01-19T13:30:00")
        resumption = self.local("2026-01-19T17:00:00")
        closing = self.local("2026-01-20T16:00:00")
        reference = self.reference("2026-01-16", "2026-01-20",
                                   [("open", opening), ("pre_open", pre_open),
                                    ("open", resumption), ("close", closing)])
        original_events = json.dumps(reference["responses"], sort_keys=True)
        slots, _ = history.make_plan(reference, [date(2026, 1, 19), date(2026, 1, 20)])
        self.assertIn(opening, slots)
        self.assertIn(pre_open - timedelta(minutes=5), slots)
        self.assertNotIn(pre_open, slots)
        self.assertNotIn(resumption - timedelta(minutes=5), slots)
        self.assertIn(resumption, slots)
        self.assertFalse(any(pre_open <= moment < resumption for moment in slots))
        changes = [item for item in reference["calendar_adjustments"] if item.get("event") == "pre_open"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["session_end_date"], "2026-01-20")
        self.assertEqual(changes[0]["event_timestamp_utc"], pre_open.isoformat())
        self.assertEqual(changes[0]["corrected_close_utc"], pre_open.isoformat())
        self.assertEqual(changes[0]["from_close_utc"], self.local("2026-01-19T16:00:00").isoformat())
        self.assertEqual(json.dumps(reference["responses"], sort_keys=True), original_events)

    def test_normal_pre_open_before_open_does_not_shorten_regular_session(self):
        pre_open = self.local("2026-01-12T16:45:00")
        opening = self.local("2026-01-12T17:00:00")
        closing = self.local("2026-01-13T16:00:00")
        reference = self.reference("2026-01-09", "2026-01-13",
                                   [("pre_open", pre_open), ("open", opening), ("close", closing)])
        slots, _ = history.make_plan(reference, [date(2026, 1, 13), date(2026, 1, 14)])
        self.assertNotIn(pre_open, slots)
        self.assertIn(opening, slots)
        self.assertIn(closing - timedelta(minutes=5), slots)
        self.assertNotIn(closing, slots)
        self.assertEqual(reference["calendar_adjustments"], [])
        self.assertEqual(reference["session_contract_plan"]["2026-01-13"]["last_close_utc"], closing.isoformat())


class HistoryReuseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="week05_history_check_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.assertTrue(self.root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.fixture = SyntheticHistory(self.root)
        self.root_patch = patch("history.ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.client_guard = patch("history.Client", side_effect=AssertionError("실제 API 클라이언트는 사용할 수 없습니다."))
        self.client_guard.start()
        self.addCleanup(self.client_guard.stop)
        self.key_guard = patch("history.api_key", side_effect=AssertionError("API 키는 읽지 않습니다."))
        self.key_guard.start()
        self.addCleanup(self.key_guard.stop)

    def collect(self, rows=None):
        reference = self.fixture.new_reference()
        destination = self.fixture.reference_dir / "synthetic_240days.json"
        client = SyntheticClient(self.fixture.raw_rows if rows is None else rows)
        returned = history.collect_bars(client, reference, destination, self.fixture.days, self.fixture.slots)
        return client, reference, destination, returned

    def materialize(self, reference, destination, returned):
        raw_path, bundle, reused_source, start, end = returned
        with redirect_stdout(io.StringIO()):
            history.materialize(reference, destination, self.fixture.days, self.fixture.slots,
                                self.fixture.volumes, raw_path, bundle, reused_source, start, end)

    def test_largest_verified_bundle_wins_and_nested_sources_are_preserved(self):
        source_json, source_csv, document = history.load_reused(self.fixture.days)
        self.assertEqual(source_json, self.fixture.bundle[0])
        self.assertEqual(source_csv, self.fixture.bundle[1])
        self.assertEqual(document["metadata"]["trading_days"], 120)
        self.assertEqual(document["reused_sources"][0]["json"],
                         str(self.fixture.leaf[0].relative_to(self.root)))
        parts = history.load_raw_sources(source_json, document)
        self.assertEqual(sum(len(history.records(pages)) for _, _, _, pages in parts), 120)
        self.assertEqual(sorted(len(history.records(pages)) for _, _, _, pages in parts), [20, 100])
        client, reference, destination, returned = self.collect()
        self.materialize(reference, destination, returned)
        self.assertEqual(reference["state"], "VERIFIED")
        self.assertEqual(reference["quality"]["reused_days"], 120)
        self.assertEqual(reference["quality"]["reused_bars"], 120)
        self.assertEqual(reference["quality"]["bars"], 240)
        with (self.root / reference["csv"]).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        with self.fixture.bundle[1].open(encoding="utf-8-sig", newline="") as handle:
            old_rows = list(csv.DictReader(handle))
        self.assertEqual(rows[-120:], old_rows)
        self.assertTrue(client.requests)

    def test_nested_raw_json_hash_damage_is_detected(self):
        leaf_json = self.fixture.leaf[0]
        leaf_json.write_bytes(leaf_json.read_bytes() + b"\n")
        with self.assertRaises(CollectionError):
            history.load_reused(self.fixture.days)

    def test_unverified_larger_bundle_is_excluded_from_reuse(self):
        reference_path = self.root / self.fixture.bundle[2]["metadata"]["calendar_reference"]
        reference = json.loads(reference_path.read_text(encoding="utf-8"))
        reference["state"] = "COLLECTED_PENDING_REVIEW"
        write_json(reference_path, reference)
        source_json, _, document = history.load_reused(self.fixture.days)
        self.assertEqual(source_json, self.fixture.leaf[0])
        self.assertEqual(document["metadata"]["trading_days"], 20)

    def test_nested_csv_hash_damage_is_detected(self):
        leaf_csv = self.fixture.leaf[1]
        leaf_csv.write_bytes(leaf_csv.read_bytes() + b"\n")
        with self.assertRaises(CollectionError):
            history.load_reused(self.fixture.days)

    def test_reused_bundle_csv_hash_damage_is_detected(self):
        bundle_csv = self.fixture.bundle[1]
        bundle_csv.write_bytes(bundle_csv.read_bytes() + b"\n")
        with self.assertRaises(CollectionError):
            history.load_reused(self.fixture.days)

    def test_existing_120_day_bars_are_not_requested_again_and_completed_ranges_resume(self):
        client, reference, destination, returned = self.collect()
        reused_start = int(nanoseconds(datetime.fromisoformat(
            self.fixture.bundle[2]["metadata"]["start_utc_inclusive"])))
        self.assertTrue(client.requests)
        for request in client.requests:
            self.assertLess(int(request["params"]["window_start.gte"]), reused_start)
            self.assertLessEqual(int(request["params"]["window_start.lt"]), reused_start)
        resumed_client = SyntheticClient(self.fixture.raw_rows)
        history.collect_bars(resumed_client, reference, destination, self.fixture.days, self.fixture.slots)
        self.assertEqual(resumed_client.requests, [])
        self.materialize(reference, destination, returned)
        self.assertEqual(reference["quality"]["new_days"], 120)
        self.assertEqual(reference["quality"]["new_bars"], 120)

    def test_missing_new_bar_cannot_be_verified(self):
        day = self.fixture.days[0]
        missing = datetime.combine(day, time(9, 5), KST).astimezone(UTC)
        self.fixture.slots[missing] = (str(day), "MGCZ6")
        self.fixture.plan[str(day)]["last_close_utc"] = (missing + timedelta(minutes=5)).isoformat()
        self.fixture.volumes["MGCZ6"][str(day)] = 20
        _, reference, destination, returned = self.collect()
        try:
            self.materialize(reference, destination, returned)
        except CollectionError:
            self.assertNotEqual(reference["state"], "VERIFIED")
        else:
            self.assertNotEqual(reference["state"], "VERIFIED")
            self.assertIn(missing.astimezone(KST).isoformat(),
                          reference["quality"]["scheduled_slots_without_bars"])

    def test_duplicate_api_bar_is_rejected(self):
        rows = [self.fixture.raw_rows[0], *self.fixture.raw_rows]
        with self.assertRaises(CollectionError):
            self.collect(rows)

    def test_overlap_between_new_and_reused_sources_is_rejected(self):
        _, reference, destination, returned = self.collect()
        _, bundle, _, _, _ = returned
        first_reused = self.fixture.raw_rows[-120]
        moment = datetime.fromisoformat(self.fixture.bundle[2]["metadata"]["start_utc_inclusive"])
        end = moment + timedelta(days=1)
        key = f"MGCZ6|{moment.isoformat()}|{end.isoformat()}"
        bundle["segments"][key] = {
            "ticker": "MGCZ6", "start_utc": moment.isoformat(),
            "end_utc": end.isoformat(),
            "pages": [{"results": [first_reused]}]}
        with self.assertRaises(CollectionError):
            self.materialize(reference, destination, returned)

    def test_materialize_reverification_preserves_raw_hash_and_collection_timestamp(self):
        _, reference, destination, returned = self.collect()
        self.materialize(reference, destination, returned)
        raw_path = returned[0]
        first_hash = digest(raw_path)
        first_collected_at = json.loads(raw_path.read_text(encoding="utf-8"))["metadata"]["collected_at_utc"]
        csv_hash = digest(raw_path.with_suffix(".csv"))
        self.materialize(reference, destination, returned)
        self.assertEqual(digest(raw_path), first_hash)
        self.assertEqual(digest(raw_path.with_suffix(".csv")), csv_hash)
        self.assertEqual(json.loads(raw_path.read_text(encoding="utf-8"))["metadata"]["collected_at_utc"],
                         first_collected_at)

    def test_gap_review_reuses_both_resolutions_and_preserves_sources_quality_and_state(self):
        _, reference, destination, returned = self.collect()
        self.materialize(reference, destination, returned)
        raw_path = returned[0]
        csv_path = raw_path.with_suffix(".csv")
        day = self.fixture.days[0]
        missing = datetime.combine(day, time(9, 5), KST).astimezone(UTC)
        reference["session_contract_plan"][str(day)]["last_close_utc"] = (missing + timedelta(minutes=5)).isoformat()
        reference["quality"]["scheduled_slots_without_bars"] = [missing.astimezone(KST).isoformat()]
        reference["state"] = "COLLECTED_PENDING_REVIEW"
        quality_before = json.dumps(reference["quality"], sort_keys=True)
        source_hashes = {"csv": digest(csv_path), "raw_json": digest(raw_path)}
        client = SyntheticClient(self.fixture.raw_rows)
        with redirect_stdout(io.StringIO()):
            history.review_gaps(client, reference, destination)
        self.assertEqual(len(client.requests), 2)
        self.assertEqual({request["params"]["resolution"] for request in client.requests}, {"5min", "1min"})
        self.assertEqual(len(reference["gap_review"]["responses"]), 2)
        self.assertEqual(reference["gap_review"]["source_hashes"], source_hashes)
        self.assertEqual(reference["gap_review"]["state_before_review"], "COLLECTED_PENDING_REVIEW")
        diagnosis = reference["gap_review"]["diagnoses"][0]
        self.assertEqual(diagnosis["missing_5min_count"], 1)
        self.assertEqual(diagnosis["one_minute_coverage"][0]["observed_minutes"], 0)
        second_client = SyntheticClient([])
        with patch.object(second_client, "pages", side_effect=AssertionError("완료된 조회가 다시 호출됐습니다.")), \
                redirect_stdout(io.StringIO()):
            history.review_gaps(second_client, reference, destination)
        self.assertEqual(second_client.requests, [])
        self.assertEqual(len(reference["gap_review"]["requests"]), 2)
        self.assertEqual(reference["state"], "COLLECTED_PENDING_REVIEW")
        self.assertEqual(json.dumps(reference["quality"], sort_keys=True), quality_before)
        self.assertEqual({"csv": digest(csv_path), "raw_json": digest(raw_path)}, source_hashes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
