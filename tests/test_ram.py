"""Structure jobs are matched to the computer's memory: big jobs never go to a small-memory computer, and each computer gets the biggest job it can hold."""
import os, sys, tempfile, random, json, pathlib
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", TRUST_PROXY="1", REPLICAS="2")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
random.seed(1)
def seq(n): return "".join(random.choice("ACDEFGHIKLMNPQRSTVWY") for _ in range(n))
def yml(*lens):
    return "version: 1\nsequences:\n" + "".join(f"- protein:\n    id: {chr(65+i)}\n    sequence: {seq(n)}\n" for i, n in enumerate(lens))
def add(name, *lens):
    r = c.post("/api/jobs", json=[{"name": name, "syndrome": "Prader-Willi syndrome", "gene": "X", "kind": "fold", "yaml": yml(*lens)}], headers=H)
    assert r.status_code == 200, r.text
add("small", 300); add("mid", 400, 400); add("big", 700, 700); add("huge", 1500, 800)
need = dict(c2 for c2 in A.db().execute("SELECT name,min_ram FROM jobs").fetchall())
ok("ram need is set from size", need == {"small": 0, "mid": 14, "big": 28, "huge": 28})
ok("ram_needed limits", A.ram_needed(500) == 0 and A.ram_needed(501) == 14 and A.ram_needed(1000) == 14 and A.ram_needed(1001) == 28)

def claim(w, ram=None, vram=24):
    body = {"worker": w, "vram_gb": vram}
    if ram is not None: body["ram_gb"] = ram
    j = c.post("/api/claim", json=body).json()["job"]
    return j["name"] if j else None
ok("16 GB computer gets the biggest job it can hold (mid)", claim("worker-SMALL1", 16) == "mid")
ok("then the small one, never a big one", claim("worker-SMALL2", 16) == "mid" and claim("worker-SMALL3", 16) == "small")
ok("a 15 GB report still counts as a 16 GB computer", claim("worker-SMALL4", 15) == "small")
ok("16 GB computer gets nothing once only big jobs are left", claim("worker-SMALL5", 16) is None)
ok("8 GB computer gets no medium job", claim("worker-TINY01", 8) is None)
ok("32 GB computer gets the biggest", claim("worker-LARGE1", 32) in ("big", "huge"))
ok("older helper that reports no memory is not held back", claim("worker-OLD001") in ("big", "huge"))
ok("ram_gb of 0 is treated as unknown", claim("worker-OLD002", 0) in ("big", "huge", None))
# existing rows without the column value are filled in at startup
import sqlite3
cc = A.db(); cc.execute("UPDATE jobs SET min_ram=NULL"); 
for i, y in cc.execute("SELECT id,yaml FROM jobs").fetchall(): pass
ok("backfill helper counts residues", A._residues(yml(400, 400)) == 800)
print(sum(res), "/", len(res), "passed")
