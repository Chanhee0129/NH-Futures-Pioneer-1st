"""PECO Risk Explorer용 관측 계측(--observe 지정 시에만 사용).

* 거래 판단·주문·청산 로직에 관여하지 않는다. 엔진 상태와 이미 메모리에 있는 시세를 복사만 한다.
* 새로운 NH REST 요청이나 WebSocket 연결을 만들지 않는다(broker.get_quote()는 메모리 복사).
* 거래 스레드는 put_nowait만 수행한다. 큐가 가득 차면 버리고 개수만 센다(주문·청산을 기다리게 하지 않음).
* 파일 쓰기와 JSON 직렬화는 데몬 스레드가 수행하며 fsync하지 않는다. 오류는 삼키고 개수만 남긴다.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import threading
import time

STATE_FIELDS = ("phase", "position", "pending", "halted", "halt_reason", "account_verified", "entry_price",
                "entry_filled_at", "exit_due", "risk_exit", "exit_attempts", "next_signal_after",
                "shutdown_requested", "last_status")
SIGNAL_FIELDS = ("decision_id", "decision_at", "side", "probability_up", "risk_plan")


class ObservationTap:
    def __init__(self, path: Path, *, interval=1.0, maxsize=256, bars_tail=40):
        self.path = Path(path)
        self.interval = float(interval)
        self.bars_tail = int(bars_tail)
        self.queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self.dropped = 0
        self.write_errors = 0
        self.offer_errors = 0
        self._last = -1e18
        self._last_bar = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._writer, name="peco-observation", daemon=True)
        self._thread.start()

    # ---- 거래 스레드에서 호출(비차단) -----------------------------------------------
    def _put(self, record):
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            self.dropped += 1

    def offer_tick(self, broker, engine):
        """1초 간격으로 메모리 시세와 엔진 상태를 복사한다. 실패해도 예외를 밖으로 내보내지 않는다."""
        try:
            now = time.monotonic()
            if now - self._last < self.interval:
                return
            self._last = now
            quote = broker.get_quote() if broker is not None else None
            state = None
            if engine is not None:
                raw = engine.state
                state = {key: copy.deepcopy(raw.get(key)) for key in STATE_FIELDS}
                signal = raw.get("entry_signal") or {}
                state["entry_signal"] = {key: copy.deepcopy(signal.get(key)) for key in SIGNAL_FIELDS} if signal else None
            self._put({"kind": "tick", "time_utc": datetime.now(timezone.utc).isoformat(),
                       "quote": quote, "state": state})
        except Exception:
            self.offer_errors += 1

    def offer_bars(self, bars):
        try:
            if bars is None or len(bars) == 0:
                return
            tail = bars.tail(self.bars_tail)
            latest = str(tail["start_utc"].iloc[-1])
            if latest == self._last_bar:
                return
            self._last_bar = latest
            rows = [{"start_utc": row.start_utc.isoformat(), "open": float(row.open), "high": float(row.high),
                     "low": float(row.low), "close": float(row.close), "volume": float(row.volume)}
                    for row in tail.itertuples(index=False)]
            self._put({"kind": "bars", "time_utc": datetime.now(timezone.utc).isoformat(), "bars": rows})
        except Exception:
            self.offer_errors += 1

    # ---- 기록 스레드 --------------------------------------------------------------------
    def _writer(self):
        while not self._stop.is_set() or not self.queue.empty():
            try:
                record = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue
            batch = [record]
            while len(batch) < 64:
                try:
                    batch.append(self.queue.get_nowait())
                except queue.Empty:
                    break
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    for item in batch:
                        item["dropped"] = self.dropped
                        item["offer_errors"] = self.offer_errors
                        stream.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
            except Exception:
                self.write_errors += len(batch)

    def close(self, timeout=1.0):
        self._stop.set()
        self._thread.join(timeout=timeout)
