"""PECO Risk Explorer — Week 06 읽기 전용 로컬 웹 서버.

python -m week06.explorer.server --host 127.0.0.1 --port 8060 --mode replay --date 2026-11-25
python -m week06.explorer.server --host 127.0.0.1 --port 8060 --mode live
python -m week06.explorer.server --port 8061 --mode fixture   # TEST FIXTURE 전용

* 127.0.0.1에만 바인딩한다. GET/HEAD 외 메서드는 405.
* 주문·취소·청산 엔드포인트가 없고 거래 모듈(week06.trading)과 NH 클라이언트를 import하지 않는다.
* 서버를 멈추거나 새로고침해도 거래 엔진은 영향을 받지 않는다(엔진은 이 서버를 모른다).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import threading
import time
import traceback
from urllib.parse import parse_qs, unquote, urlparse

from .collector import EngineProbe, ResultsCollector, read_bars_csv
from .event_schema import (CAPTURE_MAPPING, EVIDENCE, KST, STAGES, UTC, capture_class, iso_utc, parse_time)
from .metrics import SESSION_WINDOWS, Backtest, load_calibration
from .replay import build_day, view

WEEK06 = Path(__file__).resolve().parents[1]
REPO = WEEK06.parent
STATIC = Path(__file__).parent / "static"
SCREENSHOTS = WEEK06 / "screenshots"
SERVER_NAME = "PECO-Risk-Explorer-W06"


class Dataset:
    def __init__(self, key, label, root, source_mode, probe=None, extra_bars=None, note=None):
        self.key, self.label, self.root, self.source_mode = key, label, Path(root), source_mode
        self.probe = probe
        self.extra_bars = Path(extra_bars) if extra_bars else None
        self.note = note
        running = (lambda: probe.running) if probe else (lambda: False)
        self.collector = ResultsCollector(self.root, source_mode=source_mode, engine_running=running)
        self._cache = {}

    def day(self, date):
        signature = tuple((k, t.offset, t.replaced) for k, t in sorted(self.collector.tails.items()))
        cached = self._cache.get(date)
        if cached and cached[0] == signature and time.monotonic() - cached[2] < 20:
            return cached[1]
        model = build_day(self.collector, date)
        if self.extra_bars and not model["bars"] and self.extra_bars.exists():
            day = datetime.fromisoformat(date).replace(tzinfo=KST)
            lo, hi = day.astimezone(UTC) - timedelta(hours=3), (day + timedelta(days=1)).astimezone(UTC)
            model["bars"] = [b for b in read_bars_csv(self.extra_bars) if lo <= parse_time(b["start_utc"]) < hi]
            model["bar_source"] = "REFERENCE_CSV:" + self.extra_bars.relative_to(REPO).as_posix()
        # 관측 시세는 화면 전송량을 줄이기 위해 5초 간격으로 줄인다(마지막 행은 보존).
        thinned, last = [], None
        for row in model["observations"]:
            if row.get("kind") == "bars":
                continue
            when = parse_time(row["time_utc"])
            if last is None or (when - last).total_seconds() >= 5:
                thinned.append(row)
                last = when
        if model["observations"] and (not thinned or thinned[-1] is not model["observations"][-1]):
            tick_rows = [r for r in model["observations"] if r.get("kind") != "bars"]
            if tick_rows and (not thinned or thinned[-1] is not tick_rows[-1]):
                thinned.append(tick_rows[-1])
        model["observations"] = thinned
        self._cache[date] = (signature, model, time.monotonic())
        return model


class App:
    def __init__(self, args):
        self.args = args
        self.mode = args.mode
        self.probe = EngineProbe(enabled=not args.no_process_probe)
        self.datasets: dict[str, Dataset] = {}
        if self.mode == "fixture":
            self.datasets["fixture"] = Dataset("fixture", "TEST FIXTURE (실제 거래 아님)", Path(args.fixture_root),
                                               "TEST_FIXTURE", note="TradingEngine 실제 코드 + 가짜 브로커로 생성")
        else:
            source = "LIVE_DEMO" if self.mode == "live" else "HISTORICAL_REPLAY"
            self.datasets["week06"] = Dataset("week06", "Week06 MGCZ26 (NH DEMO)", Path(args.results_root), source,
                                              probe=self.probe)
            if args.reference_week05 and (REPO / "week05/results/trading/MGCZ26").exists():
                self.datasets["week05ref"] = Dataset(
                    "week05ref", "참조: Week05 엔진 로그(ATR 이전)", REPO / "week05/results/trading/MGCZ26",
                    "HISTORICAL_REPLAY", extra_bars=REPO / "week05/data/bars_5min/nh_live/MGCZ26.csv",
                    note="5주차 엔진(ATR 위험관리 없음)의 실제 DEMO 로그. 6주차 위험관리 증빙이 아니다.")
        self.backtest = Backtest(WEEK06 / "results/backtest_through_2026-11-24")
        self.backtest_payload = self.backtest.payload()
        self.calibration = load_calibration(WEEK06 / "results/calibration_through_2026-11-24.json")
        self.model_info = json.loads((WEEK06 / "trading/assets/selected_model.json").read_text(encoding="utf-8"))
        self.started_at = datetime.now(UTC)
        self.last_poll = None
        self.poll_error = None
        self.stop = threading.Event()

    def default_date(self):
        if self.args.date:
            return self.args.date
        if self.mode == "live":
            return datetime.now(KST).date().isoformat()
        dates = self.datasets[next(iter(self.datasets))].collector.dates()
        return dates[-1] if dates else datetime.now(KST).date().isoformat()

    def poll_loop(self):
        while not self.stop.is_set():
            try:
                self.probe.refresh()
                for ds in self.datasets.values():
                    ds.collector.poll()
                self.poll_error = None
            except Exception as exc:
                self.poll_error = type(exc).__name__ + ": " + str(exc)[:200]
            self.last_poll = datetime.now(UTC)
            self.stop.wait(self.args.poll)

    # ---- 상태 헤더 ----------------------------------------------------------------
    def status(self, dataset_key=None, date=None):
        ds = self.datasets.get(dataset_key) or next(iter(self.datasets.values()))
        date = date or self.default_date()
        now = datetime.now(UTC)
        last = None
        for key, tail in ds.collector.tails.items():
            if date.replace("-", "") in key or key.endswith("events.jsonl"):
                for _, _, obj, _ in tail.records[-3:]:
                    if obj:
                        when = parse_time(obj.get("time_utc")) or parse_time(obj.get("time_kst"))
                        if when and (last is None or when > last):
                            last = when
        obs_tail = ds.collector.tails.get(str(ds.root / date.replace("-", "") / "observation.jsonl"))
        has_tap = bool(obs_tail and obs_tail.records)
        threshold = 10 if has_tap else 330
        age = (now - last).total_seconds() if last else None
        processes = self.probe.processes
        engine = {"running": self.probe.running, "processes": processes, "checked_at": iso_utc(self.probe.checked_at),
                  "probe_error": self.probe.error}
        if self.mode == "fixture":
            label, tone = "TEST FIXTURE", "test"
        elif self.mode == "replay":
            label, tone = "HISTORICAL REPLAY", "replay"
        elif self.probe.running is None:
            label, tone = "UNKNOWN", "warn"
        elif not processes:
            label, tone = "DISCONNECTED", "bad"
        else:
            mode = processes[0]["mode"]
            scheduled = None
            try:
                day = ds.day(date)
                sessions = [s for s in day["sessions"] if s.get("scheduled")]
                scheduled = sessions[-1]["scheduled"]["mode"] if sessions else None
            except Exception:
                pass
            if age is None or age > threshold:
                label, tone = "STALE", "warn"
            elif mode == "NH_DEMO" and scheduled == "NH_DEMO":
                label, tone = "LIVE DEMO", "live"
            elif mode == "PROBE":
                label, tone = "PRECHECK", "replay"
            else:
                label, tone = "OBSERVATION ONLY", "replay"
        return {"server": SERVER_NAME, "mode": self.mode, "label": label, "tone": tone, "dataset": ds.key,
                "source_mode": ds.source_mode, "date": date, "now_utc": iso_utc(now),
                "last_data_utc": iso_utc(last), "data_age_s": round(age, 1) if age is not None else None,
                "freshness_threshold_s": threshold, "observation_tap": has_tap, "engine": engine,
                "model": {k: self.model_info.get(k) for k in ("run_id", "model_sha256", "threshold", "symbol",
                                                              "last_trade_date")},
                "last_poll_utc": iso_utc(self.last_poll), "poll_error": self.poll_error}

    def meta(self):
        return {"server": SERVER_NAME, "mode": self.mode, "default_date": self.default_date(),
                "datasets": [{"key": d.key, "label": d.label, "source_mode": d.source_mode, "note": d.note,
                              "dates": d.collector.dates()} for d in self.datasets.values()],
                "stages": STAGES, "evidence": EVIDENCE, "capture_mapping": CAPTURE_MAPPING,
                "session_windows": SESSION_WINDOWS,
                "policy": {"symbol": "MGCZ26", "quantity": 1, "threshold": 0.5, "atr_bars": 12, "tick": 0.1,
                           "tick_value_usd": 1, "hold_minutes": 30, "entry_start_kst": "07:00",
                           "last_entry_kst": "23:30", "session_end_kst": "23:50", "quote_max_age_s": 15,
                           "strategy": "ATR_ONLY", "loss_limits_live": "OFF (백테스트 비교 전략에만 적용)",
                           "stop_percentile": 60, "target_percentile": 70, "rounding": "1틱 단위 올림"},
                "model": self.model_info}

    def day(self, q):
        ds = self.datasets.get(q.get("dataset", [""])[0]) or next(iter(self.datasets.values()))
        date = q.get("date", [self.default_date()])[0]
        as_of = q.get("as_of", [None])[0] or None
        noisy = q.get("noisy", ["1"])[0] == "1"
        result = view(ds.day(date), as_of, include_noisy=noisy)
        result = dict(result)
        result["dataset"] = ds.key
        result["dataset_label"] = ds.label
        result["dataset_note"] = ds.note
        result["observations"] = result["observations"][-720:]
        return result

    def candidates(self, q):
        ds = self.datasets.get(q.get("dataset", [""])[0]) or next(iter(self.datasets.values()))
        date = q.get("date", [self.default_date()])[0]
        model = ds.day(date)
        out = []
        for event in model["events"]:
            name = capture_class(event)
            if name:
                out.append({"capture": name, "event_id": event["event_id"], "event_type": event["event_type"],
                            "event_time_utc": event["event_time_utc"], "session_id": event.get("session_id"),
                            "trade_id": event.get("trade_id"), "decision_id": event.get("decision_id"),
                            "evidence_status": event["evidence_status"], "source_mode": event["source_mode"],
                            "reason": event["event_payload"].get("reason"),
                            "source": f"{event['source_file']}:{event.get('source_line')}"})
        open_trades = [t for t in view(model)["trades"] if t["status"] == "OPEN"]
        sessions = model["sessions"]
        return {"dataset": ds.key, "date": date, "source_mode": ds.source_mode, "candidates": out,
                "open_trades": [{"trade_id": t["trade_id"], "entry_filled_at": t["entry_filled_at"],
                                 "entry_event_id": next((model_e["event_id"] for model_e in model["events"]
                                                         if model_e.get("trade_id") == t["trade_id"]
                                                         and model_e["event_type"] == "ENTRY_FILLED"), None),
                                 "session_id": t.get("session_id")} for t in open_trades],
                "sessions": [{k: s.get(k) for k in ("session_id", "kind", "terminal", "start_utc", "end_utc")}
                             for s in sessions]}

    def gallery(self):
        items = []
        for manifest in sorted(SCREENSHOTS.rglob("screenshot_manifest.json")):
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for entry in data.get("captures", []):
                entry = dict(entry)
                entry["manifest"] = manifest.relative_to(WEEK06).as_posix()
                path = WEEK06 / entry.get("screenshot_path", "")
                entry["exists"] = path.exists()
                items.append(entry)
        recommended = []
        rec = SCREENSHOTS / "presentation_recommended.json"
        if rec.exists():
            try:
                recommended = json.loads(rec.read_text(encoding="utf-8")).get("items", [])
            except ValueError:
                recommended = []
        return {"captures": items, "recommended": recommended}


class Handler(BaseHTTPRequestHandler):
    app: App = None
    server_version = SERVER_NAME

    def log_message(self, fmt, *args):
        if self.app.args.verbose:
            super().log_message(fmt, *args)

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Server", SERVER_NAME)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _json(self, value, head=False):
        self._send(200, json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"), head=head)

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        path = url.path
        try:
            if path == "/api/status":
                return self._json(self.app.status(q.get("dataset", [None])[0], q.get("date", [None])[0]), head)
            if path == "/api/meta":
                return self._json(self.app.meta(), head)
            if path == "/api/day":
                return self._json(self.app.day(q), head)
            if path == "/api/backtest":
                return self._json(self.app.backtest_payload, head)
            if path == "/api/calibration":
                return self._json(self.app.calibration, head)
            if path == "/api/gallery":
                return self._json(self.app.gallery(), head)
            if path == "/api/capture-candidates":
                return self._json(self.app.candidates(q), head)
            if path.startswith("/shots/"):
                return self._file(SCREENSHOTS, unquote(path[len("/shots/"):]), head)
            if path in ("/", "/index.html"):
                return self._file(STATIC, "index.html", head)
            if path.startswith("/static/"):
                return self._file(STATIC, unquote(path[len("/static/"):]), head)
            return self._send(404, b'{"error":"not found"}', head=head)
        except Exception as exc:
            body = json.dumps({"error": type(exc).__name__, "detail": str(exc)[:300],
                               "trace": traceback.format_exc()[-1200:]}, ensure_ascii=False).encode("utf-8")
            return self._send(500, body, head=head)

    def _file(self, base: Path, rel: str, head=False):
        target = (base / rel).resolve()
        if base.resolve() not in target.parents and target != base.resolve() or not target.is_file():
            return self._send(404, b'{"error":"not found"}', head=head)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        return self._send(200, target.read_bytes(), ctype, head)

    def _deny(self):
        self._send(405, b'{"error":"read-only explorer: GET only"}')

    do_POST = do_PUT = do_DELETE = do_PATCH = _deny


def parser():
    cli = argparse.ArgumentParser(description="PECO Risk Explorer — Week 06 (읽기 전용)")
    cli.add_argument("--host", default="127.0.0.1")
    cli.add_argument("--port", type=int, default=8060)
    cli.add_argument("--mode", choices=("live", "replay", "fixture"), default="replay")
    cli.add_argument("--date", help="기본 표시 날짜 YYYY-MM-DD (live 기본: 오늘 KST)")
    cli.add_argument("--results-root", default=str(WEEK06 / "results/trading/MGCZ26"))
    cli.add_argument("--fixture-root", default=str(WEEK06 / "results/explorer/test_fixture/trading/MGCZ26"))
    cli.add_argument("--no-reference-week05", dest="reference_week05", action="store_false",
                     help="Week05 참조 로그(11/19) 데이터셋 제외")
    cli.add_argument("--poll", type=float, default=2.0)
    cli.add_argument("--no-process-probe", action="store_true", help="테스트용: 엔진 프로세스 조회 끔(실행 중 아님으로 간주)")
    cli.add_argument("--verbose", action="store_true")
    return cli


def make_server(args):
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("로컬 주소(127.0.0.1)에만 바인딩합니다.")
    app = App(args)
    for ds in app.datasets.values():
        ds.collector.poll()
    app.probe.refresh(force=True)
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer((args.host, args.port), handler)
    server.daemon_threads = True
    threading.Thread(target=app.poll_loop, name="explorer-poll", daemon=True).start()
    return server, app


def main(argv=None):
    args = parser().parse_args(argv)
    server, app = make_server(args)
    print(json.dumps({"status": "EXPLORER_READY", "url": f"http://{args.host}:{args.port}", "mode": args.mode,
                      "pid": os.getpid(), "datasets": list(app.datasets)}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        app.stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
