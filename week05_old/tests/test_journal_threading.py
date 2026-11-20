"""Offline regressions for the runner's main-thread/worker-thread journal use."""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from threading import Barrier

import pytest

from week05_old.execution.journal import Journal


def test_worker_records_state_and_restart_keeps_decision(tmp_path):
    path=tmp_path/'orders.sqlite'
    journal=Journal(path)
    state={'position':1,'pending':None,'entries_today':1}

    def record_from_worker():
        assert journal.claim('worker-decision')
        journal.save(state,'FILL_RECONCILED',{'quantity':1})
        return journal.load()

    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            assert worker.submit(record_from_worker).result(timeout=10)==state
        assert journal.load()==state
    finally:
        journal.close()

    restarted=Journal(path)
    try:
        assert restarted.load()==state
        assert not restarted.claim('worker-decision')
    finally:
        restarted.close()


def test_concurrent_duplicate_decisions_have_one_owner(tmp_path):
    journal=Journal(tmp_path/'orders.sqlite')
    count=12
    ready=Barrier(count)

    def claim_same_decision(_):
        ready.wait(timeout=10)
        return journal.claim('same-decision')

    try:
        with ThreadPoolExecutor(max_workers=count) as workers:
            claims=list(workers.map(claim_same_decision,range(count)))
        assert sum(claims)==1
        assert not journal.claim('same-decision')
    finally:
        journal.close()


def test_concurrent_state_and_audit_writes_remain_committed(tmp_path):
    path=tmp_path/'orders.sqlite'
    journal=Journal(path)
    count=24

    def record_one(index):
        assert journal.claim('decision-'+str(index))
        journal.save({'worker':index},'WORKER_RECORD',{'worker':index})
        assert journal.load()['worker'] in range(count)

    try:
        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(record_one,range(count)))
        with sqlite3.connect(path) as reader:
            rows=reader.execute('SELECT payload FROM audit WHERE kind=?',('WORKER_RECORD',)).fetchall()
            assert {json.loads(row[0])['worker'] for row in rows}==set(range(count))
            assert reader.execute('SELECT COUNT(*) FROM decisions').fetchone()[0]==count
    finally:
        journal.close()


def test_thread_sharing_preserves_exclusive_file_owner(tmp_path):
    path=tmp_path/'orders.sqlite'
    journal=Journal(path)
    try:
        with pytest.raises((RuntimeError,OSError)):
            Journal(path)
    finally:
        journal.close()

    restarted=Journal(path)
    restarted.close()
