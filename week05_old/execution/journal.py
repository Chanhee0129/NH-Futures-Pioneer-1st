import json
from pathlib import Path
import sqlite3
from threading import RLock


class Journal:
    """One process owns the file; threads serialize access to its connection."""

    def __init__(self,path):
        self._mutex=RLock()
        path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=path.with_suffix('.lock').open('a+b'); self.lock.seek(0)
        if self.lock.read(1)==b'':self.lock.write(b'0'); self.lock.flush()
        self.lock.seek(0)
        try:
            import msvcrt
            msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
        except ImportError:
            import fcntl
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.lock.close(); raise RuntimeError('ANOTHER_ENGINE_OWNS_JOURNAL') from None
        # The runner creates this journal before delegating decisions to a worker.
        # Sharing is permitted only because every connection operation is locked.
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, kind TEXT, payload TEXT)')
        self.db.commit()

    def load(self):
        with self._mutex:
            row=self.db.execute('SELECT payload FROM state WHERE id=1').fetchone()
        return json.loads(row[0]) if row else {'position':0,'pending':None,'blocked':False,'reconciled':False,
                     'ownership_ok':False,'day_pnl':0.,'unrealized':0.,'entries_today':0,'day':None,'owner':'week05_old'}

    def save(self,state,kind,payload=None):
        with self._mutex,self.db:
            self.db.execute('INSERT OR REPLACE INTO state VALUES (1,?)',(json.dumps(state,allow_nan=False),))
            self.db.execute('INSERT INTO audit(kind,payload) VALUES (?,?)',(kind,json.dumps(payload or {},allow_nan=False)))

    def claim(self,decision_id):
        with self._mutex:
            try:
                with self.db:self.db.execute('INSERT INTO decisions VALUES (?)',(decision_id,))
                return True
            except sqlite3.IntegrityError:return False

    def close(self):
        with self._mutex:
            self.db.close(); self.lock.close()
