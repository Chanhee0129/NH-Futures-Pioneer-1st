"""Shared request accounting; collectors leave capacity for the demo executor."""
import time


class Budget:
    # Conservative ceilings below the locally documented 10/10/5/3 rates.
    LIMITS = {"quote": 8, "account": 8, "order": 4, "auth": 2}

    def __init__(self, store):
        self.store = store
        with store.lock, store.db:
            store.db.execute("CREATE TABLE IF NOT EXISTS request_budget (at REAL, scope TEXT, priority TEXT)")

    def reserve(self, scope, *, priority="collector", wait=False):
        start = time.monotonic()
        while True:
            now = time.time()
            with self.store.lock:
                db = self.store.db
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute("DELETE FROM request_budget WHERE at<? OR at>?", (now-1.05, now+2))
                    count = db.execute("SELECT COUNT(*) FROM request_budget WHERE scope=?", (scope,)).fetchone()[0]
                    collectors = db.execute("SELECT COUNT(*) FROM request_budget WHERE priority='collector'").fetchone()[0]
                    limit = self.LIMITS[scope] if priority == "execution" else min(2, self.LIMITS[scope])
                    allowed = count < limit and (priority == "execution" or collectors < 1)
                    if allowed:
                        db.execute("INSERT INTO request_budget VALUES (?,?,?)", (now, scope, priority))
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if allowed:
                return True
            if not wait or time.monotonic()-start > 2:
                return False
            time.sleep(.025)


def scope_for(path):
    name = path.rsplit("/", 1)[-1]
    if name == "token":
        return "auth"
    if name in {"order", "cancel"}:
        return "order"
    if name in {"open-interest", "order-history", "orderable-quantity", "product-detail"}:
        return "account"
    return "quote"
