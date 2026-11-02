"""공개 응답 파서의 경계 조건을 검사한다. 네트워크 요청은 하지 않는다."""

import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib import error


MODULE_PATH = Path(__file__).with_name("check_polymarket.py")
SPEC = importlib.util.spec_from_file_location("polymarket_access_probe", MODULE_PATH)
probe = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = probe
SPEC.loader.exec_module(probe)


class PolymarketProbeParsingTests(unittest.TestCase):
    def setUp(self):
        self.market_id = "562793"
        self.token_id = "12345678901234567890"
        self.condition_id = "0xcondition"
        self.received_at = datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)
        self.market = {
            "id": self.market_id,
            "question": "Will the Democratic Party control the Senate after the 2026 Midterm elections?",
            "outcomes": json.dumps(["No", "Yes"]),
            "clobTokenIds": json.dumps(["98765432109876543210", self.token_id]),
            "outcomePrices": json.dumps(["0.275", "0.725"]),
            "conditionId": self.condition_id,
            "bestBid": 0.72,
            "bestAsk": 0.73,
            "updatedAt": "2025-01-01T11:58:00Z",
            "active": True,
            "closed": False,
            "acceptingOrders": True,
        }
        self.book = {
            "asset_id": self.token_id,
            "market": self.condition_id,
            "timestamp": str(int((self.received_at - timedelta(seconds=2)).timestamp() * 1000)),
            "bids": [
                {"price": "0.71", "size": "3"},
                {"price": "0.72", "size": "5"},
                {"price": "0.69", "size": "9"},
            ],
            "asks": [
                {"price": "0.75", "size": "4"},
                {"price": "0.73", "size": "5"},
                {"price": "0.74", "size": "6"},
            ],
        }
        self.start_ts = int(self.received_at.timestamp())
        self.end_ts = self.start_ts + 180

    def parse_book(self, raw):
        return probe.parse_book(
            raw,
            self.token_id,
            self.condition_id,
            self.received_at,
            max_age_seconds=30,
        )

    def test_market_maps_yes_outcome_instead_of_assuming_first_position(self):
        result = probe.parse_market(self.market, self.market_id)
        self.assertEqual(result["id"], self.market_id)
        self.assertEqual(result["token_id"], self.token_id)
        self.assertEqual(result["condition_id"], self.condition_id)
        self.assertAlmostEqual(result["display_probability"], 0.725)
        self.assertEqual(result["market_updated_at"], self.market["updatedAt"])

    def test_market_rejects_wrong_identity_mapping_and_probability(self):
        cases = (
            {"id": "different-market"},
            {"outcomes": json.dumps(["No", "No"])},
            {"clobTokenIds": json.dumps(["only-one-token"])},
            {"outcomePrices": json.dumps(["0.1", "1.1"])},
            {"outcomePrices": json.dumps(["0.1", "-0.1"])},
        )
        for fields in cases:
            with self.subTest(fields=fields):
                raw = {**self.market, **fields}
                with self.assertRaises(ValueError):
                    probe.parse_market(raw, self.market_id)

    def test_book_finds_best_prices_without_assuming_order_is_sorted(self):
        result = self.parse_book(self.book)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertAlmostEqual(result["best_bid"], 0.72)
        self.assertAlmostEqual(result["best_ask"], 0.73)
        self.assertAlmostEqual(result["midpoint"], 0.725)
        self.assertAlmostEqual(result["age_seconds"], 2)
        self.assertIsNotNone(result["provider_timestamp_utc"])

    def test_book_rejects_wrong_identity_and_missing_sides(self):
        for fields in (
            {"asset_id": "wrong-token"},
            {"market": "wrong-condition"},
            {"bids": []},
            {"asks": []},
        ):
            with self.subTest(fields=fields):
                result = self.parse_book({**self.book, **fields})
                self.assertFalse(result["valid"])
                self.assertTrue(result["errors"])

    def test_book_rejects_stale_future_missing_timestamp_and_bad_prices(self):
        cases = [
            {"timestamp": str(int((self.received_at - timedelta(seconds=31)).timestamp() * 1000))},
            {"timestamp": str(int((self.received_at + timedelta(seconds=1)).timestamp() * 1000))},
            {"timestamp": None},
            {"bids": [{"price": "1.1", "size": "2"}]},
            {"asks": [{"price": "-0.1", "size": "2"}]},
            {"bids": [{"price": "0.9", "size": "2"}]},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                result = self.parse_book({**self.book, **fields})
                self.assertFalse(result["valid"])
                self.assertTrue(result["errors"])

    def test_history_reports_real_coverage_and_observed_interval(self):
        history = {
            "history": [
                {"t": self.start_ts, "p": 0.70},
                {"t": self.start_ts + 60, "p": 0.71},
                {"t": self.start_ts + 120, "p": 0.72},
            ]
        }
        original = copy.deepcopy(history)
        result = probe.parse_history(history, self.start_ts, self.end_ts)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["points"], 3)
        self.assertEqual(result["unique_points"], 3)
        self.assertEqual(result["median_interval_seconds"], 60)
        first = datetime.fromisoformat(result["first_timestamp_utc"].replace("Z", "+00:00"))
        last = datetime.fromisoformat(result["last_timestamp_utc"].replace("Z", "+00:00"))
        self.assertEqual(first.timestamp(), self.start_ts)
        self.assertEqual(last.timestamp(), self.start_ts + 120)
        self.assertEqual(history, original)

    def test_empty_history_is_not_successful_data_acquisition(self):
        result = probe.parse_history({"history": []}, self.start_ts, self.end_ts)
        self.assertFalse(result["valid"])
        self.assertTrue(result["errors"])
        self.assertEqual(result["points"], 0)

    def test_history_rejects_outside_range_and_invalid_prices(self):
        for point in (
            {"t": self.start_ts - 1, "p": 0.7},
            {"t": self.end_ts + 1, "p": 0.7},
            {"t": self.start_ts, "p": -0.1},
            {"t": self.start_ts, "p": 1.1},
            {"t": self.start_ts, "p": float("nan")},
        ):
            with self.subTest(point=point):
                result = probe.parse_history({"history": [point]}, self.start_ts, self.end_ts)
                self.assertFalse(result["valid"])
                self.assertTrue(result["errors"])


class PolymarketProbeTransportTests(unittest.TestCase):
    def test_http_451_stops_further_requests_to_the_same_host(self):
        book_url = "https://clob.polymarket.com/book?token_id=12345678901234567890"
        history_url = "https://clob.polymarket.com/prices-history?market=12345678901234567890"
        blocked = error.HTTPError(
            book_url,
            451,
            "Unavailable For Legal Reasons",
            {},
            io.BytesIO(b"error code: 1026\n"),
        )
        with TemporaryDirectory() as output:
            client = probe.ProbeHTTP(output, timeout=10)
            with patch.object(client.opener, "open", side_effect=blocked) as opened:
                first, first_payload = client.get("book", book_url)
                second, second_payload = client.get("history", history_url)
            self.assertEqual(first["status"], "HTTP_451")
            self.assertEqual(first["http_status"], 451)
            self.assertEqual(first["provider_error_code"], "1026")
            self.assertEqual(second["status"], "SKIPPED_AFTER_HTTP_451")
            self.assertIsNone(second["http_status"])
            self.assertIsNone(first_payload)
            self.assertIsNone(second_payload)
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(len(client.records), 2)

    def test_dns_failure_is_distinct_from_http_and_stops_same_host(self):
        book_url = "https://clob.polymarket.com/book?token_id=12345678901234567890"
        history_url = "https://clob.polymarket.com/prices-history?market=12345678901234567890"
        failed_lookup = error.URLError(socket.gaierror(11001, "Test name resolution failure"))
        with TemporaryDirectory() as output:
            client = probe.ProbeHTTP(output, timeout=10)
            with patch.object(client.opener, "open", side_effect=failed_lookup) as opened:
                first, first_payload = client.get("book", book_url)
                second, second_payload = client.get("history", history_url)
            self.assertEqual(first["status"], "DNS_FAILURE")
            self.assertIsNone(first["http_status"])
            self.assertEqual(first["error_type"], "gaierror")
            self.assertEqual(first["error_code"], 11001)
            self.assertEqual(second["status"], "SKIPPED_AFTER_DNS_FAILURE")
            self.assertIsNone(second["http_status"])
            self.assertIsNone(first_payload)
            self.assertIsNone(second_payload)
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(len(client.records), 2)


if __name__ == "__main__":
    unittest.main()
