import os, sys, tempfile, pathlib
SRC = os.environ.get("PROJECT", "/home/claude/foldinghub"); d = pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d / "j.db"), RESULTS=str(d / "res"), ADMIN_TOKEN="test-token-abcdefghij-1234", REPLICAS="2", REQUESTS_META=str(d / "req.json"), CAMPAIGN_META=str(d / "none.json"), DATA_LICENSE="CC-BY-4.0")
sys.path.insert(0, SRC + "/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); res = []
def ok(n, v): print(("PASS " if v else "FAIL ") + n); res.append(bool(v))
def post(**k):
    A.HITS.clear(); return c.post("/api/helper-log", **k)
H = {"X-Admin-Token": "test-token-abcdefghij-1234"}
r = post(json={"text": "line one\nline two", "worker": "0123456789ab", "version": "1.1.11", "note": "a\nb"})
ok("a log can be sent and gets a reference", r.status_code == 200 and "-0123456789ab-" in r.json()["id"])
name = r.json()["id"]
ok("empty log is refused", post(json={"text": "  "}).status_code == 400)
r2 = post(json={"text": "x", "worker": "../../etc/passwd", "version": "<b>"})
ok("a bad worker id or version cannot steer the file name", r2.status_code == 200 and "-unknown-" in r2.json()["id"])
big = post(json={"text": "A" * 400_000, "worker": "0123456789ab"})
stored = (pathlib.Path(A.LOG_DIR) / big.json()["id"]).read_text()
ok("only the last 150 KB is kept", big.status_code == 200 and len(stored) < 151_000)
ok("reading logs needs the admin token", c.get("/api/admin/helper-logs").status_code == 401 and c.get("/api/admin/helper-logs/" + name).status_code == 401)
lst = c.get("/api/admin/helper-logs", headers=H)
ok("admin can list logs", lst.status_code == 200 and name in lst.json())
got = c.get("/api/admin/helper-logs/" + name, headers=H)
ok("admin can read a log, with the note flattened to one line", got.status_code == 200 and "line two" in got.text and "note: a b" in got.text)
ok("path tricks are refused", c.get("/api/admin/helper-logs/..%2Fj.db", headers=H).status_code == 404 and c.get("/api/admin/helper-logs/x.log", headers=H).status_code == 404)
for i in range(205): post(json={"text": "x%d" % i})
ok("old logs are removed so the folder cannot grow without limit", len(os.listdir(A.LOG_DIR)) <= 200)
A.HITS.clear()
codes = [c.post("/api/helper-log", json={"text": "y"}).status_code for _ in range(5)]
ok("one address can only send a few logs a minute", 429 in codes)
print(sum(res), "/", len(res), "passed")
