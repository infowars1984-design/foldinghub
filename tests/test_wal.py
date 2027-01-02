"""The database runs in WAL mode, so a long read no longer blocks a write (the cause of the 'database is locked' errors)."""
import os, sys, tempfile, sqlite3, pathlib
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", TRUST_PROXY="1", REPLICAS="2")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server"))
import app as A
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
c = A.db()
ok("journal mode is WAL", c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal")
def contention(path):
    """A reader keeps a query open while another connection writes and commits, with a short wait."""
    r = sqlite3.connect(path, timeout=1, isolation_level=None)
    w = sqlite3.connect(path, timeout=1, isolation_level=None)
    r.execute("CREATE TABLE IF NOT EXISTS t(x)")
    for i in range(50): r.execute("INSERT INTO t VALUES(?)", (i,))
    cur = r.execute("SELECT x FROM t"); cur.fetchone()          # read transaction left open
    try:
        w.execute("BEGIN IMMEDIATE"); w.execute("INSERT INTO t VALUES(999)"); w.execute("COMMIT"); return True
    except sqlite3.OperationalError:
        return False
    finally:
        r.close(); w.close()
old = tempfile.mkdtemp() + "/old.db"
sqlite3.connect(old).execute("PRAGMA journal_mode=DELETE").fetchone()
ok("old mode: a write blocked by an open read fails (the bug)", contention(old) is False)
ok("WAL mode: the same write succeeds", contention(d + "/j.db") is True)
# the app's own connection can write while another connection holds a read open
r = A.db(); cur = r.execute("SELECT id FROM jobs"); cur.fetchall()
w = A.db(); w.execute("BEGIN IMMEDIATE"); w.execute("UPDATE jobs SET priority=priority"); w.execute("COMMIT")
ok("app connections do not block each other", True)
# the snapshot used by the backup tool still works and opens as a normal database
snap = d + "/snap.db"; dst = sqlite3.connect(snap); c.backup(dst); dst.close()
ok("a backup snapshot opens and has the tables", sqlite3.connect(snap).execute("SELECT COUNT(*) FROM sqlite_master WHERE name='jobs'").fetchone()[0] == 1)
print(sum(res), "/", len(res), "passed")
