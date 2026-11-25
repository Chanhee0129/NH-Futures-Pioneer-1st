"""PECO Risk Explorer 자동 스크린샷 Worker (거래 엔진과 독립된 프로세스).

python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8060 --mode live
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8062 --mode replay --date 2026-11-25 --once
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8061 --mode fixture --once
python -X utf8 -m week06.explorer.capture --verify week06/screenshots/20261125/screenshot_manifest.json --url ...

* 이벤트마다 URL(event_id + as_of=이벤트 시각)을 고정하고, 화면이 그 이벤트를 렌더링했다고
  표시(body[data-rendered-event])한 뒤에만 촬영한다. 최신 화면을 찍어 과거 이벤트에 붙이지 않는다.
* 발생하지 않은 이벤트는 캡처하지 않는다(서버가 실제 이벤트에서 만든 후보만 사용).
* 실패 시 이 Worker만 재시도한다(최대 3회). 거래 엔진에는 어떤 신호도 보내지 않는다.
* TEST FIXTURE 캡처는 screenshots/test_fixture/ 아래 별도 폴더·별도 manifest에 저장한다.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import urlopen

from .event_schema import CAPTURE_MAPPING, KST, UTC, capture_spec, iso_utc, parse_time

WEEK06 = Path(__file__).resolve().parents[1]
SHOTS = WEEK06 / "screenshots"
REALTIME_LIMIT_S = 180


def get_json(base, path, **params):
    url = base.rstrip("/") + path + ("?" + urlencode({k: v for k, v in params.items() if v is not None}) if params else "")
    with urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # 서버가 읽는 중이면 잠시 후 다시 시도(이 Worker 내부 문제로 한정)
            time.sleep(0.2 * (attempt + 1))
    tmp.unlink(missing_ok=True)
    raise PermissionError(f"manifest 교체 실패: {path}")


class Manifest:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema": 1, "captures": []}
        self.keys = {c["capture_key"] for c in self.data["captures"] if c.get("capture_status") == "OK"
                     or c.get("attempts", 0) >= 3}

    def add(self, entry):
        self.data["captures"] = [c for c in self.data["captures"] if c["capture_key"] != entry["capture_key"]]
        self.data["captures"].append(entry)
        if entry["capture_status"] == "OK" or entry.get("attempts", 0) >= 3:
            self.keys.add(entry["capture_key"])
        self.data["updated_at"] = datetime.now(UTC).isoformat()
        atomic_json(self.path, self.data)


class Worker:
    def __init__(self, args):
        self.args = args
        self.base = args.url.rstrip("/")
        self.fixture = args.mode == "fixture"
        self.out = Path(args.out) if args.out else (SHOTS / "test_fixture" if self.fixture else SHOTS)
        self.ok = self.failed = 0
        self.last_status_bucket = None
        self.last_status_events = None
        self._pw = self._browser = self._page = None
        self.started = datetime.now(UTC)
        self.engine_running = False

    # ---- 브라우저 --------------------------------------------------------------------
    def page(self):
        if self._page is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch()
            self._page = self._browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
            self._errors = []
            self._page.on("pageerror", lambda e: self._errors.append(str(e)))
            self._page.on("console", lambda m: self._errors.append(m.text) if m.type == "error" else None)
        return self._page

    def close(self):
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._pw = self._browser = self._page = None

    def shoot(self, url, expect, path: Path, banner_id=None):
        page = self.page()
        self._errors = []
        page.goto("about:blank")
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_function("(e) => window.__PECO_READY__ === true && document.body.dataset.renderedEvent === e",
                               arg=expect, timeout=30000)
        if banner_id:
            text = page.inner_text("#capBanner")
            if banner_id not in text:
                raise RuntimeError("캡처 배너의 event_id가 요청과 다릅니다")
        error_text = page.inner_text("#main")
        if "데이터 로딩 오류" in error_text or "초기화 실패" in error_text:
            raise RuntimeError("화면 데이터 로딩 오류")
        page.wait_for_timeout(250)
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), full_page=False)
        return list(self._errors)

    # ---- 후보 --------------------------------------------------------------------------
    def plan(self, data):
        items, seen_block = [], set()
        busy_trades = set()
        for c in data["candidates"]:
            if self.args.event and c["event_id"] != self.args.event:
                continue
            key = f"{c['capture']}|{c['event_id']}"
            if c["capture"] == "ENTRY_BLOCKED":
                if c["event_type"] == "SIGNAL_SKIPPED_BUSY":
                    group = ("BUSY", c.get("trade_id") or c["event_time_utc"][:15])
                    if group in busy_trades:
                        continue
                    busy_trades.add(group)
                else:
                    group = (c["event_type"], c.get("decision_id") or c["event_time_utc"][:15])
                    if group in seen_block:
                        continue
                    seen_block.add(group)
            if c["capture"] == "ORDER_STATE_UNKNOWN":
                group = ("UNKNOWN", c["event_type"], c.get("session_id"))
                if group in seen_block:
                    continue
                seen_block.add(group)
            spec = capture_spec(c["capture"])
            items.append({**c, "capture_key": key, "page": spec["page"], "label": spec["label"],
                          "priority": spec["priority"]})
        now = datetime.now(UTC)
        # 주기·보유 상태 캡처는 엔진 프로세스가 실제로 확인될 때만(발생하지 않은 상황을 찍지 않음)
        if self.args.mode == "live" and not self.args.event and self.engine_running:
            for trade in data.get("open_trades", []):
                entry = parse_time(trade["entry_filled_at"])
                if not entry or not trade.get("entry_event_id"):
                    continue
                bucket = int((now - entry).total_seconds() // self.args.holding_interval)
                if bucket >= 1:
                    items.append({"capture": "POSITION_MONITORING", "event_id": trade["entry_event_id"],
                                  "event_type": "HOLDING_STATUS", "event_time_utc": iso_utc(now),
                                  "session_id": trade.get("session_id"), "trade_id": trade["trade_id"],
                                  "decision_id": trade["trade_id"], "evidence_status": "OBSERVATION",
                                  "source_mode": data["source_mode"], "source": "open position",
                                  "capture_key": f"POSITION_MONITORING|{trade['trade_id']}|{bucket}",
                                  "page": "live", "label": "position_monitoring", "priority": 3, "latest": True})
        ended = [s for s in data.get("sessions", []) if s.get("terminal") in ("SESSION_FLAT_CONFIRMED",
                                                                                "UNRESOLVED_ACCOUNT_STATE")]
        if ended and not self.args.event and (self.args.mode != "live" or not data.get("open_trades")):
            items.append({"capture": "FINAL_RISK_ANALYSIS", "event_id": "risk", "event_type": "SESSION_END",
                          "event_time_utc": ended[-1]["end_utc"], "session_id": ended[-1]["session_id"],
                          "trade_id": None, "decision_id": None, "evidence_status": "DERIVED",
                          "source_mode": data["source_mode"], "source": "summary.json/trades.csv",
                          "capture_key": f"FINAL_RISK_ANALYSIS|{data['date']}", "page": "risk",
                          "label": "final_risk_analysis", "priority": 2})
        if self.args.mode == "live" and not self.args.event and self.engine_running:
            bucket = now.astimezone(KST).strftime("%Y%m%d%H") + f"{now.astimezone(KST).minute // 15 * 15:02d}"
            count = len(data["candidates"])
            if bucket != self.last_status_bucket and count != self.last_status_events:
                items.append({"capture": "SESSION_STATUS", "event_id": "live", "event_type": "PERIODIC_STATUS",
                              "event_time_utc": iso_utc(now), "session_id": (data.get("sessions") or [{}])[-1].get("session_id"),
                              "trade_id": None, "decision_id": None, "evidence_status": "OBSERVATION",
                              "source_mode": data["source_mode"], "source": "15분 상태", "capture_key": f"SESSION_STATUS|{bucket}",
                              "page": "live", "label": "session_status", "priority": 4, "latest": True,
                              "_bucket": bucket, "_count": count})
        items.sort(key=lambda i: (i["priority"], i["event_time_utc"] or ""))
        return items

    def classify(self, item, delay_s):
        if self.fixture or item["source_mode"] == "TEST_FIXTURE":
            return "TEST_FIXTURE_CAPTURE", "POST_EVENT_RECONSTRUCTION"
        if item.get("evidence_status") == "REPORT_DERIVED":
            return "REPORT_DERIVED_CAPTURE", "POST_EVENT_RECONSTRUCTION"
        # 실시간 판정: live 서버에서 이벤트 발생 후 180초 이내 촬영(이벤트 자체가 방금 실행된 프로세스의 기록).
        # 주기 상태 캡처는 plan()에서 엔진 프로세스가 확인될 때만 만든다.
        if (self.args.mode == "live" and item["source_mode"] == "LIVE_DEMO"
                and delay_s is not None and 0 <= delay_s <= REALTIME_LIMIT_S):
            return "LIVE_DEMO_CAPTURE", "REALTIME"
        return "HISTORICAL_REPLAY_CAPTURE", "POST_EVENT_RECONSTRUCTION"

    def capture(self, item, data, manifest: Manifest, trade_nos):
        date = data["date"]
        session = item.get("session_id") or "no-session"
        folder = self.out / date.replace("-", "") / session
        folder.mkdir(parents=True, exist_ok=True)
        number = len(list(folder.glob("*.png"))) + 1
        when = parse_time(item["event_time_utc"]) or datetime.now(UTC)
        stamp = when.astimezone(KST).strftime("%Y%m%d_%H%M%S")
        path = folder / f"{number:02d}_{item['label']}_{stamp}.png"
        params = {"dataset": data["dataset"], "date": date}
        if item["page"] != "risk":
            if not item.get("latest"):
                params["as_of"] = item["event_time_utc"]
            if item["event_id"] not in ("live",):
                params["event"] = item["event_id"]
            if item.get("trade_id") and not str(item["trade_id"]).startswith("UNRESOLVED"):
                params["trade"] = item["trade_id"]
        query = urlencode(params)
        url = f"{self.base}/#/{item['page']}?{query}&capture=1"
        expect = params.get("event") or item["page"]
        attempts, errors, status, last_error = 0, [], "FAILED", None
        while attempts < 3:
            attempts += 1
            try:
                errors = self.shoot(url, expect, path, banner_id=params.get("event") if item["page"] != "risk" else None)
                status = "OK"
                break
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                self.close()
                time.sleep(2 * attempts)
        captured = datetime.now(UTC)
        delay = (captured - when).total_seconds() if item["event_time_utc"] else None
        cls, mode = self.classify(item, delay)
        rel = path.relative_to(WEEK06).as_posix() if status == "OK" else None
        entry = {"capture_key": item["capture_key"], "capture": item["capture"], "capture_class": cls,
                 "capture_mode": mode, "capture_status": status, "attempts": attempts, "error": last_error,
                 "screenshot_path": rel, "screenshot_sha256": sha256(path) if status == "OK" else None,
                 "event_id": item["event_id"], "event_type": item["event_type"], "decision_id": item.get("decision_id"),
                 "trade_id": item.get("trade_id"), "trade_no": trade_nos.get(item.get("trade_id")),
                 "session_id": session, "trade_date": date, "event_time": item["event_time_utc"],
                 "captured_at": captured.isoformat(), "capture_delay_ms": round(delay * 1000) if delay is not None else None,
                 "source_mode": item["source_mode"], "evidence_status": item.get("evidence_status"),
                 "original_event_reference": item.get("source"), "reason": item.get("reason"),
                 "real_trade": item["source_mode"] in ("LIVE_DEMO", "HISTORICAL_REPLAY") and not self.fixture
                 and data["dataset"] == "week06",
                 "url": url, "explorer_url": f"/#/decisions?{query}", "browser_errors": errors[:5],
                 "explorer_status_at_capture": getattr(self, "status_label", None),
                 "viewport": "1920x1080"}
        manifest.add(entry)
        if status == "OK":
            self.ok += 1
            if item["capture"] == "SESSION_STATUS":
                self.last_status_bucket, self.last_status_events = item["_bucket"], item["_count"]
        else:
            self.failed += 1
        print(json.dumps({"capture": item["capture"], "status": status, "path": rel, "event": item["event_id"],
                          "class": cls, "delay_s": round(delay, 1) if delay is not None else None},
                         ensure_ascii=False), flush=True)

    def poll(self, date):
        status = get_json(self.base, "/api/status", dataset=self.args.dataset, date=date)
        self.engine_running = bool((status.get("engine") or {}).get("running")) and status.get("mode") == "live"
        self.status_label = status.get("label")
        data = get_json(self.base, "/api/capture-candidates", dataset=self.args.dataset, date=date)
        day = get_json(self.base, "/api/day", dataset=data["dataset"], date=date, noisy="0")
        trade_nos = {t["trade_id"]: t.get("trade_no") for t in day["trades"]}
        manifest = Manifest(self.out / date.replace("-", "") / "screenshot_manifest.json")
        for item in self.plan(data):
            if item["capture_key"] in manifest.keys:
                continue
            self.capture(item, data, manifest, trade_nos)
        self.heartbeat(date)
        return data

    def heartbeat(self, date):
        atomic_json(self.out / "capture_worker_status.json", {
            "pid": os.getpid(), "mode": self.args.mode, "url": self.base, "date": date,
            "started_at": self.started.isoformat(), "last_poll_at": datetime.now(UTC).isoformat(),
            "ok": self.ok, "failed": self.failed, "explorer_status": getattr(self, "status_label", None),
            "engine_running": self.engine_running})

    def run(self):
        date = self.args.date
        try:
            while True:
                current = date or get_json(self.base, "/api/meta")["default_date"]
                try:
                    self.poll(current)
                except Exception as exc:  # 서버 일시 중단 등: Worker만 대기 후 재시도
                    print(json.dumps({"worker_error": f"{type(exc).__name__}: {str(exc)[:200]}"}, ensure_ascii=False),
                          flush=True)
                    self.close()
                if self.args.once:
                    return 0 if self.failed == 0 else 2
                time.sleep(self.args.poll)
        finally:
            self.close()


def verify_manifest(path: Path, base: str | None = None) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    problems, checked = [], 0
    events_by_date = {}
    for c in data["captures"]:
        if c["capture_status"] != "OK":
            continue
        checked += 1
        file = WEEK06 / c["screenshot_path"]
        if not file.exists():
            problems.append({"capture_key": c["capture_key"], "problem": "FILE_MISSING"})
            continue
        if sha256(file) != c["screenshot_sha256"]:
            problems.append({"capture_key": c["capture_key"], "problem": "SHA256_MISMATCH"})
        if c["capture_mode"] == "REALTIME" and (c["capture_delay_ms"] or 0) > REALTIME_LIMIT_S * 1000:
            problems.append({"capture_key": c["capture_key"], "problem": "REALTIME_DELAY_EXCEEDED"})
        if base and c["event_id"] not in ("risk", "live"):
            key = c["trade_date"]
            if key not in events_by_date:
                ds = "fixture" if c["capture_class"] == "TEST_FIXTURE_CAPTURE" else "week06"
                day = get_json(base, "/api/day", dataset=ds, date=key, noisy="1")
                events_by_date[key] = {e["event_id"]: e for e in day["events"]}
            event = events_by_date[key].get(c["event_id"])
            if event is None:
                problems.append({"capture_key": c["capture_key"], "problem": "EVENT_NOT_FOUND"})
            elif c["event_type"] not in ("HOLDING_STATUS",) and event["event_time_utc"] != c["event_time"]:
                problems.append({"capture_key": c["capture_key"], "problem": "EVENT_TIME_MISMATCH"})
    return {"manifest": Path(path).as_posix(), "checked": checked,
            "failed_captures": sum(1 for c in data["captures"] if c["capture_status"] != "OK"),
            "problems": problems, "pass": not problems}


def parser():
    cli = argparse.ArgumentParser(description="PECO Risk Explorer 자동 캡처 Worker")
    cli.add_argument("--url", default="http://127.0.0.1:8060")
    cli.add_argument("--mode", choices=("live", "replay", "fixture"), default="live")
    cli.add_argument("--dataset", default=None, help="기본: 서버의 첫 데이터셋")
    cli.add_argument("--date", help="YYYY-MM-DD (live 기본: 서버 기본 날짜=오늘)")
    cli.add_argument("--event", help="이 event_id 하나만 캡처")
    cli.add_argument("--once", action="store_true", help="현재 후보만 캡처하고 종료")
    cli.add_argument("--poll", type=float, default=5.0)
    cli.add_argument("--holding-interval", type=float, default=600.0, help="보유 중 상태 캡처 간격(초)")
    cli.add_argument("--out", help="기본 week06/screenshots (fixture: week06/screenshots/test_fixture)")
    cli.add_argument("--verify", help="manifest 경로를 검증하고 종료")
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    if args.verify:
        result = verify_manifest(Path(args.verify), args.url)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["pass"] else 2
    return Worker(args).run()


if __name__ == "__main__":
    raise SystemExit(main())
