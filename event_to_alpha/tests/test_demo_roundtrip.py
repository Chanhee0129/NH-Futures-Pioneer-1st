"""Offline replay of the DEMO round trip against a simulated NH domestic account (no network)."""
from __future__ import annotations

import pytest

from event_to_alpha.nh import demo_roundtrip as D

SYM = "A656C000"


class FakeNH(D.Transport):
    """Simulated account. behaviour per order index: 'fill', 'never', 'fill_after:N' (N history reads),
    'lost' (order created + filled but the response is lost), 'crash' (raise RuntimeError after creating)."""

    def __init__(self, behaviours, positions=None, open_orders=None):
        self.beh = list(behaviours)
        self.orders, self.pos, self.sent, self.cancels, self.reads = [], dict(positions or {}), [], [], 0
        self.extra_open = list(open_orders or [])
        self.n = 1000

    def _hist(self):
        return {"nrec": str(len(self.orders)), "nxt_key": "", "Occurs1": [
            {"occurs1_ord_no": o["id"].zfill(10), "occurs1_sym": o["sym"], "occurs1_trd_div": o["side"], "occurs1_ord_div_cd": "1",
             "occurs1_ord_sts": "6" if o["filled"] else "1", "occurs1_ord_qty": "1", "occurs1_exec_qty": str(o["filled"]),
             "occurs1_rem_ord_qty": str(1 - o["filled"] - o["cxl"]), "occurs1_cxl_qty": str(o["cxl"]), "occurs1_exec_pric": "103.65" if o["filled"] else "0",
             "occurs1_exch_exec_tm": "121501123" if o["filled"] else ""} for o in self.orders] + self.extra_open}

    def _apply_fill(self, o):
        o["filled"] = 1
        sign = 1 if o["side"] == "1" else -1
        self.pos[o["sym"]] = self.pos.get(o["sym"], 0) + sign

    def post(self, api, body):
        if api == "order":
            self.sent.append(dict(body))
            assert body["ord_qty"] == "1"
            b = self.beh.pop(0)
            self.n += 1
            o = {"id": str(self.n), "sym": body["sym"], "side": body["trd_div"], "filled": 0, "cxl": 0, "beh": b, "reads": 0}
            self.orders.append(o)
            if b in ("fill", "lost"):
                self._apply_fill(o)
            if b == "lost":
                raise D.UnknownOutcome("order: ReadTimeout")
            if b == "crash":
                raise RuntimeError("process killed after send")
            return {"ord_no": o["id"].zfill(10)}
        if api == "cancel":
            self.cancels.append(dict(body))
            for o in self.orders:
                if o["id"] == body["org_ord_no"].lstrip("0") and o["filled"] == 0:
                    o["cxl"] = 1
            return {"ord_no": str(self.n + 500)}
        if api == "order-history":
            self.reads += 1
            for o in self.orders:
                if o["filled"] == 0 and o["cxl"] == 0 and str(o["beh"]).startswith("fill_after:"):
                    o["reads"] += 1
                    if o["reads"] >= int(o["beh"].split(":")[1]):
                        self._apply_fill(o)
            return self._hist()
        if api == "open-interest":
            occ = [{"occurs1_sym": s, "occurs1_trd_div": "1" if q > 0 else "2", "occurs1_opint_qty": str(abs(q)), "occurs1_cls_psb_qty": str(abs(q)),
                    "occurs1_avg_pric": "103.65"} for s, q in self.pos.items() if q != 0]
            return {"nrec": str(len(occ)), "nxt_key": "", "Occurs1": occ}
        raise AssertionError(api)


class Mono:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def runner(fake, tmp_path, **kw):
    m = Mono()
    rt = D.RoundTrip(fake, D.Store(tmp_path), D.Params(**kw), sleep=m.sleep, mono=m)
    return rt


@pytest.fixture(autouse=True)
def _lock(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(D.AccountLock.__init__, "__defaults__", (tmp_path / "lock",))


def test_normal_round_trip(tmp_path):
    f = FakeNH(["fill", "fill"])
    st = runner(f, tmp_path).run("RT-1", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "SUCCESS" and len(f.sent) == 2
    assert [s["trd_div"] for s in f.sent] == ["1", "2"] and f.pos[SYM] == 0
    assert st.entry["status"] == "FILLED" and st.exit["status"] == "FILLED"


def test_entry_unfilled_is_cancelled_and_no_exit(tmp_path):
    f = FakeNH(["never"])
    st = runner(f, tmp_path, entry_fill_timeout_s=5).run("RT-2", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "ENTRY_NOT_FILLED_DONE" and len(f.sent) == 1 and len(f.cancels) == 1
    assert not f.pos.get(SYM)


def test_lost_response_identified_from_history(tmp_path):
    f = FakeNH(["lost", "fill"])
    st = runner(f, tmp_path).run("RT-3", "KTB3", SYM, "test", preflight_ok=True)
    assert st.entry["status"] == "FILLED" and st.entry["order_id"] == "1001"
    assert st.phase == "SUCCESS" and len(f.sent) == 2


def test_restart_after_crash_resumes_without_second_entry(tmp_path):
    f = FakeNH(["crash", "fill"])
    r = runner(f, tmp_path)
    with pytest.raises(RuntimeError):
        r.run("RT-4", "KTB3", SYM, "test", preflight_ok=True)
    f.orders[0]["filled"] = 1
    f.pos[SYM] = 1                                   # it filled while the process was down
    st = runner(f, tmp_path).run("RT-4", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "SUCCESS"
    assert [s["trd_div"] for s in f.sent] == ["1", "2"]   # exactly one entry, one exit


def test_duplicate_run_is_noop_and_other_run_same_day_refused(tmp_path):
    f = FakeNH(["fill", "fill"])
    runner(f, tmp_path).run("RT-5", "KTB3", SYM, "test", preflight_ok=True)
    st = runner(f, tmp_path).run("RT-5", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "SUCCESS" and len(f.sent) == 2
    with pytest.raises(D.OrderBlockedError):
        runner(f, tmp_path).run("RT-6", "KTB3", SYM, "test", preflight_ok=True)
    assert len(f.sent) == 2


def test_exit_delay_cancel_and_resend_only_actual_quantity(tmp_path):
    f = FakeNH(["fill", "never", "fill"])
    st = runner(f, tmp_path, exit_fill_timeout_s=5).run("RT-7", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "SUCCESS"
    assert [s["trd_div"] for s in f.sent] == ["1", "2", "2"] and len(f.cancels) == 1 and f.pos[SYM] == 0


def test_slow_exit_fill_within_timeout(tmp_path):
    f = FakeNH(["fill", "fill_after:3"])
    st = runner(f, tmp_path).run("RT-8", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "SUCCESS" and len(f.sent) == 2 and not f.cancels


def test_account_not_clear_aborts_without_orders(tmp_path):
    f = FakeNH([], positions={"A016C000": 1})
    st = runner(f, tmp_path).run("RT-9", "KTB3", SYM, "test", preflight_ok=True)
    assert st.phase == "ABORTED_PREFLIGHT" and not f.sent


def test_preflight_false_aborts(tmp_path):
    f = FakeNH([])
    st = runner(f, tmp_path).run("RT-10", "KTB3", SYM, "test", preflight_ok=False)
    assert st.phase == "ABORTED_PREFLIGHT" and not f.sent


def test_lock_held_by_other_run_blocks(tmp_path):
    (tmp_path / "lock").write_text('{"run_id": "OTHER"}', encoding="utf-8")
    f = FakeNH(["fill", "fill"])
    with pytest.raises(D.OrderBlockedError):
        runner(f, tmp_path).run("RT-11", "KTB3", SYM, "test", preflight_ok=True)
    assert not f.sent


def test_quantity_above_one_refused(tmp_path):
    f = FakeNH(["fill"])
    r = runner(f, tmp_path)
    st = D.RunState(run_id="RT-12")
    with pytest.raises(D.OrderBlockedError):
        r._send(st, "entry", SYM, "BUY", 2)
    assert not f.sent


def test_transport_refuses_disallowed_api():
    class T(D.NHDemoTransport):
        def __init__(self):
            pass
    with pytest.raises(D.OrderBlockedError):
        T().post("modify", {})
