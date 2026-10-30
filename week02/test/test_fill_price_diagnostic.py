"""체결가격 진단의 오프라인 검증. 실제 설정·서버에 접근하지 않습니다."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import diagnose_fill_prices as d

NOW = datetime(2026, 10, 27, 12, tzinfo=d.api.KST)
SETTINGS = {"NH_ENV": "DEMO", "NH_APP_KEY": "fake-app-key", "NH_APP_SECRET": "fake-app-secret"}
SUMMARY = {"mode": "DEMO", "date": "20261027", "symbol": "A676C000", "legs": [
    {"id": "1", "side": "BUY", "stage": "entry"}, {"id": "2", "side": "SELL", "stage": "exit"}]}


def row(number="1", side="1", **changes):
    value = {"occurs1_ord_no": number, "occurs1_sym": "A676C000", "occurs1_trd_dt": "20261027",
             "occurs1_trd_div": side, "occurs1_avg_exec_pric": "0.000000000",
             "occurs1_exec_pric": "107.250000000", "occurs1_exec_qty": "10",
             "account_no": "PRIVATE-ACCOUNT", "access_token": "PRIVATE-ROW-TOKEN"}
    value.update(changes)
    return value


class Clock:
    def __init__(self): self.seconds = 0
    def now(self): return NOW + timedelta(seconds=self.seconds)
    def monotonic(self): return self.seconds
    def sleep(self, seconds): self.seconds += seconds


class DiagnosticChecks(unittest.TestCase):
    def setUp(self):
        self.block_settings = patch.object(d.api, "read_settings", side_effect=AssertionError("real settings forbidden"))
        self.block_network = patch.object(d.request, "build_opener", side_effect=AssertionError("network forbidden"))
        self.block_settings.start(); self.block_network.start()
        self.addCleanup(self.block_settings.stop); self.addCleanup(self.block_network.stop)

    def make(self, history=None):
        clock, calls = Clock(), []
        def post(path, payload, authorization=None):
            calls.append((path, dict(payload), clock.monotonic()))
            if path == d.api.TOKEN_PATH:
                body = {"access_token": "fake-token", "expires_in": "3600", "token_type": "Bearer"}
            else:
                body = history(payload) if history else {"nrec": "2", "nxt_key": "", "msg_cd": "0",
                                                       "Occurs1": [row(), row("2", "2")]}
            raw = json.dumps(body).encode()
            return 200, raw, {"Content-Type": "application/json", "Date": "Tue, 27 Oct 2026 03:00:00 GMT",
                              "Authorization": "fake-token", "Set-Cookie": "PRIVATE-COOKIE"}
        transport = d.ReadOnlyTransport("20261027", now=clock.now, sleep=clock.sleep,
                                       monotonic=clock.monotonic, post=post)
        client = d.DemoBroker(d.PrivateLog(), transport=transport, settings=SETTINGS, now=clock.now)
        client.connect()
        return client, transport, clock, calls

    def test_six_conditions_spacing_and_filtered_public_rows(self):
        client, transport, clock, calls = self.make()
        queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
        self.assertEqual([call[1] for call in calls[1:]], [{**f, "nxt_key": ""} for f in d.FILTERS])
        self.assertTrue(all(b[2]-a[2] >= 1 for a, b in zip(calls, calls[1:])))
        self.assertEqual([len(q["rows"]) for q in queries], [2, 2, 2, 2, 1, 1])
        self.assertTrue(all(q["status"] == "complete" and not q["missing_order_ids"] for q in queries))
        text = json.dumps(queries)
        for secret in ("PRIVATE-ACCOUNT", "PRIVATE-ROW-TOKEN", "fake-token", "PRIVATE-COOKIE", "Authorization"):
            self.assertNotIn(secret, text)
        first = queries[0]["pages"][0]
        expected = json.dumps({"nrec": "2", "nxt_key": "", "msg_cd": "0", "Occurs1": [row(), row("2", "2")]}).encode()
        self.assertEqual(first["raw_response_sha256"], hashlib.sha256(expected).hexdigest())
        self.assertEqual(first["http_status"], 200)
        self.assertEqual(first["codes"], {"msg_cd": "0"})
        self.assertEqual(client.orders_sent, 0)

    def test_path_and_payload_allowlists_block_before_transport(self):
        _, transport, _, calls = self.make()
        for path in (d.PATHS["order"], d.PATHS["cancel"], d.PATHS["open-interest"], "https://bad.invalid"):
            with self.assertRaises(d.DiagnosticError): transport(path, {})
            with self.assertRaises(d.DiagnosticError): d.raw_post(path, {})
        with self.assertRaises(d.DiagnosticError): transport(d.HISTORY_PATH, {"ord_qty": "1"})
        self.assertEqual(len(calls), 1)

    def test_missing_null_and_zero_remain_distinct(self):
        key = d.PRICE_FIELDS[0]
        self.assertEqual(d.price_field({}, key), {"present": False, "state": "missing"})
        self.assertEqual(d.price_field({key: None}, key), {"present": True, "raw": None, "state": "null"})
        self.assertEqual(d.price_field({key: "0.000"}, key), {"present": True, "raw": "0.000", "state": "zero"})

    def test_identity_requires_all_four_fields(self):
        targets = d.targets_from(SUMMARY, lambda: NOW)
        rows = [row(), row("9"), row(occurs1_sym="A656C000"), row(occurs1_trd_dt="20261026"), row(side="2")]
        selected = d.select_rows(rows, targets)
        self.assertEqual(len(selected), 1)
        self.assertNotIn("account_no", selected[0]["fields"])

    def test_pagination_key_is_never_saved_and_all_pages_are_throttled(self):
        secret = "PRIVATE-CONTINUATION-KEY"
        def history(payload):
            return {"nrec": "1", "nxt_key": "" if payload["nxt_key"] else secret,
                    "Occurs1": [row("2", "2") if payload["nxt_key"] else row()]}
        client, transport, clock, calls = self.make(history)
        queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
        self.assertEqual(len(calls), 13)
        self.assertNotIn(secret, json.dumps(queries))
        self.assertEqual(queries[0]["pages"][1]["request_body"]["nxt_key"], "[present]")
        self.assertTrue(all(b[2]-a[2] >= 1 for a, b in zip(calls, calls[1:])))

    def test_repeated_page_key_stops_each_condition(self):
        client, transport, clock, _ = self.make(lambda _: {"nrec": "0", "nxt_key": "PRIVATE-KEY"})
        queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
        self.assertTrue(all(q["status"] == "repeated_page_key" and len(q["pages"]) == 2 for q in queries))
        self.assertNotIn("PRIVATE-KEY", json.dumps(queries))

    def test_wrong_date_blocks_before_settings_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "summary.json").write_text(json.dumps({**SUMMARY, "date": "20261026"}))
            with patch.object(d, "datetime", wraps=datetime) as dt, contextlib.redirect_stdout(io.StringIO()) as output:
                dt.now.return_value = NOW
                self.assertEqual(d.main(["--result-dir", str(root)]), 1)
            self.assertIn("오늘", output.getvalue())
            self.assertEqual(list(root.glob("fill_price_diagnostic_*.json")), [])

    def test_date_change_during_rate_wait_blocks_next_request(self):
        _, transport, clock, calls = self.make()
        clock.seconds = 12 * 3600 - 0.5
        transport.last_started = clock.monotonic()
        with self.assertRaises(d.DiagnosticError):
            transport(d.HISTORY_PATH, {**d.FILTERS[0], "nxt_key": ""}, "Bearer fake-token")
        self.assertEqual(len(calls), 1)

    def test_owner_verification_only_for_matching_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            active = directory / "active.json"
            state = {"result_directory": str(directory), "day": SUMMARY["date"], "symbol": SUMMARY["symbol"],
                     "owner_fingerprint": hashlib.sha256(SETTINGS["NH_APP_KEY"].encode()).hexdigest()}
            active.write_text(json.dumps(state))
            self.assertEqual(d.owner_check(directory, SUMMARY, SETTINGS, active), {"status": "verified", "matches": True})
            with self.assertRaises(d.DiagnosticError):
                d.owner_check(directory, SUMMARY, {**SETTINGS, "NH_APP_KEY": "different"}, active)
            active.write_text(json.dumps({**state, "result_directory": str(directory / "another")}))
            self.assertEqual(d.owner_check(directory, SUMMARY, SETTINGS, active)["status"], "unverifiable")

    def test_exclusive_report_does_not_modify_original_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            originals = {name: b'original evidence' for name in ("summary.json", "events.jsonl", "active.json")}
            for name, value in originals.items(): (root / name).write_bytes(value)
            with patch.object(d, "uuid4", return_value=SimpleNamespace(hex="a" * 32)):
                saved = d.save_report(root, {"queries": []}, lambda: NOW)
                with self.assertRaises(FileExistsError): d.save_report(root, {"bad": True}, lambda: NOW)
            self.assertEqual(json.loads(saved.read_text()), {"queries": []})
            self.assertTrue(all((root / name).read_bytes() == value for name, value in originals.items()))

    def test_stdout_lists_prices_without_order_ids(self):
        client, transport, clock, _ = self.make()
        queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            d.print_comparison({"queries": queries})
        text = output.getvalue()
        self.assertIn("평균체결가=0.000000000", text)
        self.assertIn("일반체결가=107.250000000", text)
        self.assertNotIn("0000000001", text)
        self.assertNotIn("0000000002", text)


    def test_filter_dependent_average_prices_are_preserved(self):
        def history(payload):
            average = "107.850000000" if payload["exec_div"] == "1" else "0.000000000"
            return {"nrec": "2", "nxt_key": "", "Occurs1": [
                row(occurs1_avg_exec_pric=average), row("2", "2", occurs1_avg_exec_pric=average)]}
        client, transport, clock, calls = self.make(history)
        queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
        self.assertEqual([call[1]["exec_div"] for call in calls[1:]], ["0", "0", "1", "1", "1", "1"])
        for index, query in enumerate(queries):
            expected = "0.000000000" if index < 2 else "107.850000000"
            self.assertTrue(query["rows"])
            self.assertTrue(all(value["prices"][d.PRICE_FIELDS[0]]["raw"] == expected for value in query["rows"]))

    def test_zero_record_formats_accept_omitted_rows(self):
        for value in ("0000", "0.000000000"):
            with self.subTest(nrec=value):
                client, transport, clock, _ = self.make(lambda _: {"nrec": value, "nxt_key": ""})
                queries = d.collect(client, transport, d.targets_from(SUMMARY, clock.now))
                self.assertTrue(all(q["status"] == "complete" and not q["rows"] for q in queries))

    def test_nested_private_fields_are_not_preserved(self):
        target = d.targets_from(SUMMARY, lambda: NOW)
        selected = d.select_rows([row(occurs1_exec_pric={"account_no": "PRIVATE-NESTED"})], target)
        self.assertNotIn("PRIVATE-NESTED", json.dumps(selected))
        self.assertEqual(selected[0]["prices"][d.PRICE_FIELDS[1]]["state"], "unsupported_type")

if __name__ == "__main__":
    unittest.main()