"""작은 합성 자료로 시간 경계와 미래 정보 유입을 검사한다. 모델은 학습하지 않는다."""
from pathlib import Path
from contextlib import redirect_stdout
import io
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "models" / "code"))

import numpy as np
import pandas as pd

from dataset import DatasetError, FEATURES, build_dataset, compute_features, label_and_split
import dataset as model_dataset
from evaluation import evaluate_predictions
import pipeline
from pipeline import PipelineError, exclusive_run, prepare_dataset
from test_history import SyntheticHistory, digest, write_json


def synthetic_bars(days=10):
    dates = pd.bdate_range("2026-06-01", periods=days)
    rows = []
    for day_index, day in enumerate(dates):
        opening = pd.Timestamp(str(day.date()) + " 09:00", tz="Asia/Seoul")
        for slot in range(36):
            price = round(4000 + day_index * 0.8 + 2 * np.sin(slot / 2), 1)
            closing = round(price + (0.1 if slot % 2 else -0.1), 1)
            rows.append({"start_utc": (opening + pd.Timedelta(minutes=5 * slot)).tz_convert("UTC"),
                         "ticker": "MGCQ6", "open": price,
                         "high": round(max(price, closing) + 0.2, 1),
                         "low": round(min(price, closing) - 0.2, 1),
                         "close": closing, "volume": 100 + 10 * day_index + slot})
    return pd.DataFrame(rows), [str(day.date()) for day in dates]


def partition(dates):
    return {"train": dates[:8], "test": dates[8:]}


def build_synthetic_labels(bars, dates):
    features = compute_features(bars)
    return label_and_split(features, bars["start_utc"], partition(dates))


def synthetic_full_day_bars(days=20):
    weekdays = pd.bdate_range("2026-06-01", periods=days)
    first = pd.Timestamp(str(weekdays[0].date()), tz="Asia/Seoul")
    end = pd.Timestamp(str((weekdays[-1] + pd.Timedelta(days=1)).date()) + " 07:00", tz="Asia/Seoul")
    timeline = pd.date_range(first, end, freq="5min", inclusive="left")
    timeline = timeline[(timeline.dayofweek < 5) | ((timeline.dayofweek == 5) & (timeline.hour < 7))]
    rows = []
    for index, moment in enumerate(timeline):
        price = round(4000 + index * 0.001 + 2 * np.sin(index / 11), 1)
        closing = round(price + (0.1 if index % 2 else -0.1), 1)
        day_index = (moment.date() - first.date()).days
        slot = moment.hour * 12 + moment.minute // 5
        rows.append({"start_utc": moment.tz_convert("UTC"), "ticker": "MGCQ6", "open": price,
                     "high": round(max(price, closing) + 0.2, 1),
                     "low": round(min(price, closing) - 0.2, 1), "close": closing,
                     "volume": 100 + day_index * 2 + slot % 20})
    return pd.DataFrame(rows), [str(day.date()) for day in weekdays]


class ModelDataBoundaryTests(unittest.TestCase):
    def test_future_changes_do_not_change_past_features(self):
        bars, _ = synthetic_bars()
        cutoff = bars["start_utc"].iloc[7 * 36 + 18]
        expected = compute_features(bars)
        changed = bars.copy()
        future = changed["start_utc"] > cutoff
        changed.loc[future, ["open", "high", "low", "close"]] += 1000
        changed.loc[future, "volume"] *= 100
        actual = compute_features(changed)
        past = bars["start_utc"] <= cutoff
        pd.testing.assert_frame_equal(expected.loc[past, list(FEATURES)],
                                      actual.loc[past, list(FEATURES)])
        prefix = compute_features(bars.loc[past].copy())
        pd.testing.assert_frame_equal(expected.loc[past, list(FEATURES)].reset_index(drop=True),
                                      prefix.loc[:, list(FEATURES)])

    def test_relative_volume_excludes_current_day_and_future_days(self):
        bars, dates = synthetic_bars()
        index = 7 * 36 + 15
        expected_baseline = np.mean([100 + 10 * day + 15 for day in range(7)])
        features = compute_features(bars)
        self.assertAlmostEqual(features.loc[index, "relative_volume"],
                               bars.loc[index, "volume"] / expected_baseline)
        changed = bars.copy()
        local_days = changed["start_utc"].dt.tz_convert("Asia/Seoul").dt.strftime("%Y-%m-%d")
        changed.loc[local_days >= dates[7], "volume"] *= 50
        actual = compute_features(changed)
        inferred_baseline = changed.loc[index, "volume"] / actual.loc[index, "relative_volume"]
        self.assertAlmostEqual(inferred_baseline, expected_baseline)
        self.assertEqual(actual.loc[index, "_relative_volume_history_count"], 7)
        current_midnight = pd.Timestamp(dates[7], tz="Asia/Seoul").tz_convert("UTC")
        self.assertLess(actual.loc[index, "_relative_volume_history_end"], current_midnight)
        self.assertTrue(features.loc[:5 * 36 - 1, "relative_volume"].isna().all())

    def test_contract_change_resets_history_and_indicator_warmup(self):
        bars, _ = synthetic_bars(days=14)
        boundary = 7 * 36
        bars.loc[boundary:, "ticker"] = "MGCZ6"
        bars.loc[boundary:, ["open", "high", "low", "close"]] += 60
        features = compute_features(bars)
        self.assertEqual(features.loc[boundary, "_observed_count"], 1)
        self.assertNotEqual(features.loc[boundary - 1, "_segment_id"], features.loc[boundary, "_segment_id"])
        self.assertAlmostEqual(features.loc[boundary, "ema20_distance"], 0)
        self.assertTrue(np.isnan(features.loc[boundary, "return_5m"]))
        self.assertTrue(features.loc[boundary:boundary + 5 * 36 - 1, "relative_volume"].isna().all())
        self.assertEqual(features.loc[boundary + 99, "_observed_count"], 100)

    def test_label_prices_are_next_open_and_exactly_30_minutes_later(self):
        bars, dates = synthetic_bars()
        result, audit = build_synthetic_labels(bars, dates)
        source = bars.set_index("start_utc")
        for row in result.itertuples(index=False):
            start = pd.Timestamp(row.bar_start_kst).tz_convert("UTC")
            entry = pd.Timestamp(row.entry_kst).tz_convert("UTC")
            exit_time = pd.Timestamp(row.exit_kst).tz_convert("UTC")
            self.assertEqual(entry - start, pd.Timedelta(minutes=5))
            self.assertEqual(exit_time - entry, pd.Timedelta(minutes=30))
            self.assertEqual(row.entry_price, source.loc[entry, "open"])
            self.assertEqual(row.exit_price, source.loc[exit_time, "open"])
            self.assertEqual(row.target, int(row.exit_price > row.entry_price))
        self.assertEqual(audit["label"]["entry_offset_bars"], 1)
        self.assertEqual(audit["label"]["exit_offset_bars"], 7)

    def test_gap_and_intermediate_contract_change_cannot_enter_labels(self):
        bars, dates = synthetic_bars()
        anchor = 9 * 36 + 15
        moment = bars.loc[anchor, "start_utc"]
        expected, _ = build_synthetic_labels(bars, dates)
        self.assertIn(moment, pd.to_datetime(expected["bar_start_kst"], utc=True).tolist())
        gapped = bars.drop(index=anchor + 3).reset_index(drop=True)
        actual, _ = build_synthetic_labels(gapped, dates)
        self.assertNotIn(moment, pd.to_datetime(actual["bar_start_kst"], utc=True).tolist())
        # 시작·종료 월물은 같지만 중간에 다른 월물이 끼는 경우도 차단한다.
        changed = bars.copy()
        changed.loc[anchor + 3, "ticker"] = "MGCZ6"
        actual, _ = build_synthetic_labels(changed, dates)
        self.assertNotIn(moment, pd.to_datetime(actual["bar_start_kst"], utc=True).tolist())

    def test_every_label_and_volume_reference_stays_on_its_allowed_side(self):
        bars, dates = synthetic_bars()
        result, _ = build_synthetic_labels(bars, dates)
        split_days = partition(dates)
        for row in result.itertuples(index=False):
            for field in ("bar_start_kst", "decision_kst", "entry_kst", "exit_kst"):
                self.assertIn(str(pd.Timestamp(getattr(row, field)).date()), split_days[row.split])
            midnight = pd.Timestamp(str(pd.Timestamp(row.bar_start_kst).date()), tz="Asia/Seoul")
            self.assertLess(pd.Timestamp(row.volume_history_end_kst), midnight)
        with self.assertRaises(DatasetError):
            label_and_split(compute_features(bars), bars["start_utc"],
                            {"train": dates[:9], "test": dates[8:]})

    def test_build_dataset_uses_exact_110_day_train_and_10_day_test_boundary(self):
        bars, dates = synthetic_bars(days=120)
        root = Path(__file__).resolve().parents[1]
        provenance = {"synthetic_only": True}
        with patch("dataset._load_inputs", return_value=(bars.copy(), bars.copy(), dates, provenance)) as loader:
            result, audit = build_dataset(root, root / "unused.csv", root / "unused.json", lambda _: None)
        loader.assert_called_once()
        expected = {"train": dates[:110], "test": dates[110:]}
        self.assertEqual(audit["split_dates"], expected)
        self.assertEqual(len(audit["split_dates"]["train"]), 110)
        self.assertEqual(len(audit["split_dates"]["test"]), 10)
        self.assertEqual(set(result["split"]), {"train", "test"})
        self.assertEqual(set(audit["splits"]), {"train", "test"})
        self.assertTrue(audit["synthetic_only"])
        for row in result.itertuples(index=False):
            for field in ("bar_start_kst", "decision_kst", "entry_kst", "exit_kst"):
                self.assertIn(str(pd.Timestamp(getattr(row, field)).date()), expected[row.split])
        train = result.loc[result["split"] == "train"]
        test = result.loc[result["split"] == "test"]
        self.assertLess(pd.to_datetime(train["exit_kst"], utc=True).max(),
                        pd.to_datetime(test["decision_kst"], utc=True).min())
        self.assertEqual(str(pd.Timestamp(train["decision_kst"].iloc[-1]).date()), dates[109])
        self.assertEqual(str(pd.Timestamp(test["decision_kst"].iloc[0]).date()), dates[110])
        self.assertEqual(test["decision_kst"].map(lambda value: str(pd.Timestamp(value).date())).nunique(), 10)

    def test_build_dataset_uses_exact_230_day_train_and_10_day_test_boundary(self):
        bars, dates = synthetic_bars(days=240)
        root = Path(__file__).resolve().parents[1]
        with patch("dataset._load_inputs", return_value=(bars.copy(), bars.copy(), dates, {"accepted_gaps": []})):
            result, audit = build_dataset(root, root / "unused.csv", root / "unused.json", lambda _: None)
        expected = {"train": dates[:230], "test": dates[230:]}
        self.assertEqual(audit["split_dates"], expected)
        self.assertEqual(len(expected["train"]), 230)
        self.assertEqual(len(expected["test"]), 10)
        for row in result.itertuples(index=False):
            for field in ("bar_start_kst", "decision_kst", "entry_kst", "exit_kst"):
                self.assertIn(str(pd.Timestamp(getattr(row, field)).date()), expected[row.split])
        train = result.loc[result["split"] == "train"]
        test = result.loc[result["split"] == "test"]
        self.assertLess(pd.to_datetime(train["exit_kst"], utc=True).max(),
                        pd.to_datetime(test["decision_kst"], utc=True).min())
        self.assertEqual(str(pd.Timestamp(train["decision_kst"].iloc[-1]).date()), dates[229])
        self.assertEqual(str(pd.Timestamp(test["decision_kst"].iloc[0]).date()), dates[230])
        self.assertEqual(test["decision_kst"].map(lambda value: str(pd.Timestamp(value).date())).nunique(), 10)

    def test_reviewed_gap_resets_ema_and_excludes_first_100_observed_bars(self):
        bars, dates = synthetic_bars(days=14)
        removed = list(range(7 * 36 + 10, 7 * 36 + 28))
        missing = bars.loc[removed, "start_utc"].tolist()
        gapped = bars.drop(index=removed).reset_index(drop=True)
        after = gapped.index[gapped["start_utc"] > missing[-1]][0]
        features = compute_features(gapped, reviewed_gaps=missing)
        self.assertNotEqual(features.loc[after - 1, "_segment_id"], features.loc[after, "_segment_id"])
        self.assertEqual(features.loc[after, "_observed_count"], 1)
        self.assertEqual(features.loc[after + 99, "_observed_count"], 100)
        self.assertEqual(features.loc[after + 100, "_observed_count"], 101)
        self.assertAlmostEqual(features.loc[after, "ema20_distance"], 0)
        self.assertAlmostEqual(features.loc[after, "ema_gap"], 0)
        self.assertTrue(np.isnan(features.loc[after, "return_5m"]))
        result, _ = label_and_split(features, gapped["start_utc"], partition(dates))
        starts = set(pd.to_datetime(result["bar_start_kst"], utc=True))
        self.assertNotIn(features.loc[after + 99, "start_utc"], starts)
        self.assertIn(features.loc[after + 100, "start_utc"], starts)

    def test_regular_maintenance_gap_preserves_ema_and_observed_count(self):
        bars, _ = synthetic_bars()
        features = compute_features(bars, reviewed_gaps=())
        boundary = 6 * 36
        self.assertEqual(features.loc[boundary - 1, "_segment_id"], features.loc[boundary, "_segment_id"])
        self.assertEqual(features.loc[boundary, "_observed_count"], boundary + 1)
        self.assertNotEqual(features.loc[boundary - 1, "_continuous_run"], features.loc[boundary, "_continuous_run"])
        expected_ema = bars["close"].ewm(span=20, adjust=False).mean().iloc[boundary]
        expected_distance = (bars.loc[boundary, "close"] - expected_ema) / bars.loc[boundary, "close"]
        self.assertAlmostEqual(features.loc[boundary, "ema20_distance"], expected_distance)
        self.assertTrue(np.isnan(features.loc[boundary, "return_5m"]))

    def test_rejects_duplicate_bar_timestamps(self):
        bars, _ = synthetic_bars()
        duplicated = pd.concat([bars.iloc[:20], bars.iloc[[19]], bars.iloc[20:]], ignore_index=True)
        with self.assertRaises(DatasetError):
            compute_features(duplicated)


class AllDayTrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars, cls.dates = synthetic_full_day_bars()
        cls.features = compute_features(cls.bars)
        local = cls.bars["start_utc"].dt.tz_convert("Asia/Seoul")
        cls.targets = cls.bars.loc[local.dt.dayofweek < 5, "start_utc"]
        cls.split_dates = {"train": cls.dates[:14], "test": cls.dates[14:]}
        cls.operating, cls.operating_audit = label_and_split(cls.features, cls.targets, cls.split_dates)
        cls.all_day, cls.all_day_audit = label_and_split(cls.features, cls.targets, cls.split_dates,
                                                       train_hours="all-day")

    def entries(self, frame=None, split="train"):
        selected = self.all_day if frame is None else frame
        return set(pd.to_datetime(selected.loc[selected["split"] == split, "entry_kst"], utc=True))

    def moment(self, text):
        return pd.Timestamp(text, tz="Asia/Seoul").tz_convert("UTC")

    def test_explicit_operating_mode_matches_existing_default_exactly(self):
        explicit, audit = label_and_split(self.features, self.targets, self.split_dates,
                                          train_hours="operating")
        pd.testing.assert_frame_equal(explicit, self.operating)
        self.assertEqual(audit, self.operating_audit)

    def test_all_day_adds_only_training_hours_and_keeps_test_rows_identical(self):
        expected_test = self.operating.loc[self.operating["split"] == "test"].reset_index(drop=True)
        actual_test = self.all_day.loc[self.all_day["split"] == "test"].reset_index(drop=True)
        pd.testing.assert_frame_equal(actual_test, expected_test)
        for text in ("2026-06-10 02:00", "2026-06-10 23:30"):
            self.assertIn(self.moment(text), self.entries())
            self.assertNotIn(self.moment(text), self.entries(self.operating))
        self.assertGreater(len(self.all_day[self.all_day["split"] == "train"]),
                           len(self.operating[self.operating["split"] == "train"]))
        training = self.all_day[self.all_day["split"] == "train"]
        self.assertTrue((pd.to_datetime(training["decision_kst"]).dt.dayofweek < 5).all())

    def test_training_labels_can_cross_midnight_and_friday_into_saturday_raw(self):
        for entry_text, exit_text in (("2026-06-10 23:55", "2026-06-11 00:25"),
                                      ("2026-06-12 23:55", "2026-06-13 00:25")):
            entry = self.moment(entry_text)
            matching = self.all_day.loc[pd.to_datetime(self.all_day["entry_kst"], utc=True) == entry]
            self.assertEqual(len(matching), 1)
            self.assertEqual(matching["split"].iloc[0], "train")
            self.assertEqual(pd.Timestamp(matching["exit_kst"].iloc[0]).tz_convert("UTC"), self.moment(exit_text))
            self.assertEqual(self.moment(exit_text) - entry, pd.Timedelta(minutes=30))

    def test_training_label_cannot_reach_first_test_midnight(self):
        self.assertIn(self.moment("2026-06-18 23:25"), self.entries())
        for text in ("2026-06-18 23:30", "2026-06-18 23:55"):
            self.assertNotIn(self.moment(text), self.entries())
        training = self.all_day.loc[self.all_day["split"] == "train"]
        self.assertLess(pd.to_datetime(training["exit_kst"], utc=True).max(),
                        self.moment(self.dates[14] + " 00:00"))

    def test_all_day_still_rejects_labels_crossing_an_actual_missing_bar(self):
        missing = self.moment("2026-06-11 00:10")
        gapped = self.bars.loc[self.bars["start_utc"] != missing].reset_index(drop=True)
        actual, _ = label_and_split(compute_features(gapped), self.targets, self.split_dates,
                                    train_hours="all-day")
        self.assertIn(self.moment("2026-06-10 23:55"), self.entries())
        self.assertNotIn(self.moment("2026-06-10 23:55"), self.entries(actual))

    def test_full_day_relative_volume_and_past_features_remain_causal(self):
        cutoff = self.moment("2026-06-15 02:00")
        index = self.bars.index[self.bars["start_utc"] == cutoff][0]
        local = self.bars["start_utc"].dt.tz_convert("Asia/Seoul")
        historical = ((local.dt.dayofweek < 5) & (local.dt.date < cutoff.tz_convert("Asia/Seoul").date())
                      & local.dt.hour.eq(2) & local.dt.minute.eq(0))
        baseline = self.bars.loc[historical, "volume"].tail(20).mean()
        self.assertAlmostEqual(self.features.loc[index, "relative_volume"], self.bars.loc[index, "volume"] / baseline)
        changed = self.bars.copy()
        future = changed["start_utc"] > cutoff
        changed.loc[future, ["open", "high", "low", "close"]] += 500
        changed.loc[future, "volume"] *= 50
        actual = compute_features(changed)
        past = changed["start_utc"] <= cutoff
        pd.testing.assert_frame_equal(actual.loc[past, list(FEATURES)], self.features.loc[past, list(FEATURES)])
        changed = self.bars.copy()
        changed.loc[local.dt.date >= cutoff.tz_convert("Asia/Seoul").date(), "volume"] *= 50
        actual = compute_features(changed)
        self.assertAlmostEqual(changed.loc[index, "volume"] / actual.loc[index, "relative_volume"], baseline)


class SourceQualityTests(unittest.TestCase):
    def reviewed_reference(self):
        gaps = list(model_dataset.REVIEWED_GAP_STARTS)
        expected = [moment.isoformat() for moment in gaps]
        lower = gaps[0].tz_convert("UTC") - pd.Timedelta(minutes=15)
        upper = gaps[-1].tz_convert("UTC") + pd.Timedelta(minutes=20)
        diagnosis = {"ticker": "MGCJ6", "start_utc_inclusive": lower.isoformat(),
                     "end_utc_exclusive": upper.isoformat(), "missing_5min_count": 18,
                     "reappeared_5min_starts_kst": [], "still_missing_5min_starts_kst": expected,
                     "received_5min_bars": 0, "received_1min_bars": 0,
                     "one_minute_coverage": [
                         {"bar_start_kst": moment.isoformat(), "expected_minutes": 5, "observed_minutes": 0,
                          "missing_minute_starts_kst": [(moment + pd.Timedelta(minutes=index)).isoformat()
                                                       for index in range(5)]}
                         for moment in gaps]}
        return {"state": "COLLECTED_PENDING_REVIEW",
                "quality": {"all_api_pages_received": True, "duplicate_timestamps": 0,
                            "invalid_ohlcv": 0, "bars_outside_provider_schedule": [],
                            "session_volume_mismatch_count": 0, "zero_fill_applied": False,
                            "session_volume_checks": [{"equal": True}], "bars": 240,
                            "observed_scheduled_slots": 240, "expected_scheduled_slots": 258,
                            "scheduled_slots_without_bars": expected},
                "gap_review": {"source_hashes": {"csv": "synthetic-csv-hash", "raw_json": "synthetic-raw-hash"},
                               "diagnoses": [diagnosis],
                               "responses": {f"MGCJ6|{resolution}|{lower.isoformat()}|{upper.isoformat()}":
                                             [{"status": "OK", "results": []}]
                                             for resolution in ("5min", "1min")}}}

    def test_exact_reviewed_gap_is_allowed_but_unreviewed_or_inconsistent_gap_is_rejected(self):
        dates = [str(day.date()) for day in pd.bdate_range("2025-12-17", periods=240)]
        reference = self.reviewed_reference()
        accepted = model_dataset._accepted_gaps(reference, "synthetic-csv-hash", "synthetic-raw-hash", dates)
        self.assertEqual(accepted, [moment.isoformat() for moment in model_dataset.REVIEWED_GAP_STARTS])
        extra_gap = json.loads(json.dumps(reference))
        extra_gap["quality"]["scheduled_slots_without_bars"].append(
            (model_dataset.REVIEWED_GAP_STARTS[-1] + pd.Timedelta(minutes=5)).isoformat())
        inconsistent = json.loads(json.dumps(reference))
        inconsistent["gap_review"]["diagnoses"][0]["one_minute_coverage"][0]["observed_minutes"] = 1
        stale_hash = json.loads(json.dumps(reference))
        stale_hash["gap_review"]["source_hashes"]["csv"] = "other-source-hash"
        for name, changed in (("extra_unreviewed_gap", extra_gap), ("minute_data_reappeared", inconsistent),
                              ("stale_source_hash", stale_hash)):
            with self.subTest(name=name), self.assertRaises(DatasetError):
                model_dataset._accepted_gaps(changed, "synthetic-csv-hash", "synthetic-raw-hash", dates)

    def test_verified_source_without_gaps_needs_no_exception(self):
        reference = self.reviewed_reference()
        reference["state"] = "VERIFIED"
        reference["quality"]["scheduled_slots_without_bars"] = []
        reference.pop("gap_review")
        dates = [str(day.date()) for day in pd.bdate_range("2026-06-01", periods=120)]
        self.assertEqual(model_dataset._accepted_gaps(reference, "unused-csv", "unused-raw", dates), [])
        reference["quality"]["session_volume_checks"] = []
        with self.assertRaises(DatasetError):
            model_dataset._accepted_gaps(reference, "unused-csv", "unused-raw", dates)

    def test_nested_240_120_20_sources_are_loaded_and_nested_hash_damage_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="week05_ml_sources_") as location:
            root = Path(location).resolve()
            self.assertTrue(root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            fixture = SyntheticHistory(root)
            for reference_path in fixture.reference_dir.glob("*.json"):
                reference = json.loads(reference_path.read_text(encoding="utf-8"))
                reference["quality"].update({"zero_fill_applied": False, "session_volume_checks": [{"equal": True}],
                                              "observed_scheduled_slots": reference["quality"]["bars"],
                                              "expected_scheduled_slots": reference["quality"]["bars"]})
                write_json(reference_path, reference)
            raw_path, csv_path, document = fixture.make_source(240, reused=fixture.bundle)
            child_reference = root / fixture.bundle[2]["metadata"]["calendar_reference"]
            document["reused_sources"][0].update({"reference": str(child_reference.relative_to(root)),
                                                  "reference_sha256": digest(child_reference)})
            write_json(raw_path, document)
            reference_path = root / document["metadata"]["calendar_reference"]
            reference = json.loads(reference_path.read_text(encoding="utf-8"))
            reference["quality"].update({"zero_fill_applied": False, "session_volume_checks": [{"equal": True}],
                                          "observed_scheduled_slots": 240, "expected_scheduled_slots": 240})
            write_json(reference_path, reference)
            source, raw, dates, provenance = model_dataset._load_inputs(root, csv_path, reference_path, lambda _: None)
            self.assertEqual((len(source), len(raw), len(dates)), (240, 240, 240))
            self.assertEqual(provenance["accepted_gaps"], [])
            recorded = {item["path"] for item in provenance["source_hashes"]}
            for path in (raw_path, csv_path, reference_path, fixture.bundle[0], fixture.bundle[1],
                         child_reference, fixture.leaf[0], fixture.leaf[1]):
                self.assertIn(str(path.relative_to(root)), recorded)
            for path in (fixture.bundle[0], fixture.leaf[0], fixture.leaf[1], child_reference):
                with self.subTest(damaged=path.name):
                    original = path.read_bytes()
                    try:
                        path.write_bytes(original + b"\n")
                        with self.assertRaises(DatasetError):
                            model_dataset._load_inputs(root, csv_path, reference_path, lambda _: None)
                    finally:
                        path.write_bytes(original)


class EvaluationComparisonTests(unittest.TestCase):
    def test_test_targets_and_probabilities_cannot_change_training_metrics_or_baseline(self):
        rows = []
        for day, split in zip(("2026-06-01", "2026-06-02"), ("train", "test")):
            for index, target in enumerate((1, 0, 1, 0)):
                decision = pd.Timestamp(day + " 10:00", tz="Asia/Seoul") + pd.Timedelta(minutes=35 * index)
                forward_return = 0.001 if target else -0.001
                rows.append({"bar_start_kst": (decision - pd.Timedelta(minutes=5)).isoformat(),
                             "decision_kst": decision.isoformat(), "entry_kst": decision.isoformat(),
                             "exit_kst": (decision + pd.Timedelta(minutes=30)).isoformat(),
                             "ticker": "MGCQ6", "split": split,
                             "entry_price": 4000., "exit_price": 4000 * (1 + forward_return),
                             "forward_return": forward_return, "target": target})
        frame = pd.DataFrame(rows)
        good = np.array([0.9, 0.1, 0.9, 0.1] * 2)
        predictions = {"random_forest": good.copy(), "xgboost": 1 - good}
        first = evaluate_predictions(frame, predictions, lambda _: None)
        self.assertNotIn("selected_model", first)
        self.assertNotIn("selection", first)
        self.assertFalse(first["comparison_protocol"]["validation_used"])
        self.assertFalse(first["comparison_protocol"]["automatic_model_selection"])
        self.assertEqual({row["split"] for row in first["comparison"]}, {"train", "test"})
        self.assertEqual({row["model"] for row in first["comparison"]},
                         {"random_forest", "xgboost", "majority_baseline"})
        self.assertEqual(first["baseline"]["training_up_share"], 0.5)
        self.assertEqual(first["baseline"]["predicted_class"], 0)
        train_metrics = [row for row in first["comparison"] if row["split"] == "train"]
        train_daily = [row for row in first["daily_metrics"] if row["split"] == "train"]
        test_metrics = [row for row in first["comparison"] if row["split"] == "test"]
        test = frame["split"] == "test"
        changed = frame.copy()
        changed.loc[test, "target"] = 1 - changed.loc[test, "target"]
        changed.loc[test, "forward_return"] *= -1
        changed.loc[test, "exit_price"] = changed.loc[test, "entry_price"] * (1 + changed.loc[test, "forward_return"])
        second = evaluate_predictions(changed, predictions, lambda _: None)
        altered = {name: values.copy() for name, values in predictions.items()}
        altered["random_forest"][test] = 1 - good[test]
        altered["xgboost"][test] = good[test]
        third = evaluate_predictions(frame, altered, lambda _: None)
        for report in (second, third):
            self.assertNotIn("selected_model", report)
            self.assertNotIn("selection", report)
            self.assertEqual(report["comparison_protocol"], first["comparison_protocol"])
            self.assertEqual(report["baseline"], first["baseline"])
            self.assertEqual([row for row in report["comparison"] if row["split"] == "train"], train_metrics)
            self.assertEqual([row for row in report["daily_metrics"] if row["split"] == "train"], train_daily)
            self.assertNotEqual([row for row in report["comparison"] if row["split"] == "test"], test_metrics)


class PipelineRecoveryTests(unittest.TestCase):
    def test_two_split_pipeline_completes_with_synthetic_data_and_without_model_fitting(self):
        bars, dates = synthetic_bars(days=240)
        frame, audit = label_and_split(compute_features(bars), bars["start_utc"],
                                      {"train": dates[:-10], "test": dates[-10:]})
        train_mask = frame["split"] == "train"

        class SyntheticModel:
            classes_ = np.array([0, 1])

            def __init__(self, probability):
                self.probability = probability

            def predict_proba(self, values):
                up = np.full(len(values), self.probability)
                return np.column_stack((1 - up, up))

        def fake_train(name, X_train, y_train, artifact_dir, jobs, log, heartbeat):
            pd.testing.assert_frame_equal(X_train, frame.loc[train_mask, list(FEATURES)])
            pd.testing.assert_series_equal(y_train, frame.loc[train_mask, "target"].astype(int))
            self.assertEqual(jobs, 1)
            self.assertTrue(callable(log))
            self.assertTrue(callable(heartbeat))
            filename = "random_forest.joblib" if name == "random_forest" else "xgboost.json"
            (artifact_dir / filename).write_bytes(b"synthetic model placeholder; no fit performed")
            return SyntheticModel(0.6 if name == "random_forest" else 0.4)

        with tempfile.TemporaryDirectory(prefix="week05_ml_integration_") as location:
            directory = Path(location).resolve()
            self.assertTrue(directory.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            source, reference = directory / "unused.csv", directory / "unused.json"
            source.write_text("synthetic input placeholder", encoding="utf-8")
            reference.write_text("{}", encoding="utf-8")
            args = SimpleNamespace(source=str(source), reference=str(reference), jobs=1,
                                   run_name="synthetic_comparison", heartbeat_seconds=60,
                                   trading_days=240, prepare_only=False, train_hours="operating")
            with patch("pipeline.ROOT", directory), \
                    patch("pipeline.package_versions", return_value={"synthetic": "1"}), \
                    patch("pipeline.input_manifest", return_value={}), \
                    patch("dataset.build_dataset", return_value=(frame, audit)) as builder, \
                    patch("training.train_model", side_effect=fake_train) as trainer, \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(pipeline.run(args), 0)
            builder.assert_called_once()
            self.assertEqual(trainer.call_count, 2)
            latest = json.loads((directory / "results" / "models" / "latest.json").read_text(encoding="utf-8"))
            result_dir = directory / latest["results"]
            artifact_dir = directory / latest["artifacts"]
            state = json.loads((result_dir / "state.json").read_text(encoding="utf-8"))
            manifest = json.loads((artifact_dir / "model_manifest.json").read_text(encoding="utf-8"))
            report = json.loads((result_dir / "summary.json").read_text(encoding="utf-8"))
            metadata = json.loads((artifact_dir / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "COMPLETE")
            self.assertFalse(state["automatic_model_selection"])
            self.assertEqual(set(state["split_rows"]), {"train", "test"})
            self.assertEqual(set(manifest["models"]), {"random_forest", "xgboost"})
            self.assertEqual(metadata["configuration"]["split_days"], [230, 10])
            self.assertEqual(metadata["configuration"]["split_names"], ["train", "test"])
            for document in (manifest, report):
                self.assertNotIn("selected_model", document)
                self.assertNotIn("selection", document)
                self.assertFalse(document["comparison_protocol"]["validation_used"])
                self.assertFalse(document["comparison_protocol"]["automatic_model_selection"])
            self.assertTrue((result_dir / "summary.md").is_file())
            self.assertFalse((artifact_dir / "selected_model.json").exists())

    def test_prepared_data_is_reused_and_corrupted_cache_is_rejected(self):
        bars, dates = synthetic_bars()
        frame, audit = build_synthetic_labels(bars, dates)
        with tempfile.TemporaryDirectory(prefix="week05_ml_check_") as location:
            directory = Path(location).resolve()
            self.assertTrue(directory.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            with patch("dataset.build_dataset", return_value=(frame, audit)) as builder:
                first, _ = prepare_dataset(directory, directory / "unused.csv", directory / "unused.json",
                                            directory, "synthetic-fingerprint", lambda _: None, FEATURES)
                builder.assert_called_once()
            with patch("dataset.build_dataset", side_effect=AssertionError("캐시를 다시 계산했습니다.")):
                second, _ = prepare_dataset(directory, directory / "unused.csv", directory / "unused.json",
                                             directory, "synthetic-fingerprint", lambda _: None, FEATURES)
            pd.testing.assert_frame_equal(first, second, check_dtype=False)
            cached = directory / "dataset.csv"
            cached.write_bytes(cached.read_bytes() + b"\n")
            with self.assertRaises(PipelineError):
                prepare_dataset(directory, directory / "unused.csv", directory / "unused.json",
                                directory, "synthetic-fingerprint", lambda _: None, FEATURES)

    def test_prepared_data_forwards_all_day_training_mode_to_builder(self):
        bars, dates = synthetic_bars()
        frame, audit = build_synthetic_labels(bars, dates)
        with tempfile.TemporaryDirectory(prefix="week05_ml_hours_") as location:
            directory = Path(location).resolve()
            source, reference = directory / "unused.csv", directory / "unused.json"
            log = lambda _: None
            with patch("dataset.build_dataset", return_value=(frame, audit)) as builder:
                prepare_dataset(directory, source, reference, directory, "synthetic-hours", log, FEATURES,
                                train_hours="all-day")
            builder.assert_called_once_with(directory, source, reference, log, train_hours="all-day")

    def test_duplicate_run_is_blocked_and_exception_releases_lock(self):
        with tempfile.TemporaryDirectory(prefix="week05_ml_lock_") as location:
            directory = Path(location).resolve()
            self.assertTrue(directory.is_relative_to(Path(tempfile.gettempdir()).resolve()))
            lock = directory / "run.lock"
            with exclusive_run(lock):
                with self.assertRaises(PipelineError):
                    with exclusive_run(lock):
                        self.fail("중복 실행 잠금이 허용됐습니다.")
            with self.assertRaisesRegex(RuntimeError, "synthetic interruption"):
                with exclusive_run(lock):
                    raise RuntimeError("synthetic interruption")
            with exclusive_run(lock):
                self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
