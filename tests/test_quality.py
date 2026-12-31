import os, io, sys, json, zipfile, tempfile
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path.insert(0, "PROJECT/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ")+n); res.append(bool(cond))
def Y(n): return "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: "+"MKLVAAGGHK"*n+"\n"
def zb(i):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("m/model_0.cif", "data_x"); z.writestr("m/confidence_a_model_0.json", json.dumps({"iptm": i, "confidence_score": .8}))
    return b.getvalue()
def run(w, v):
    j = c.post("/api/claim", json={"worker": w, "vram_gb": 24}).json()["job"]
    r = c.post("/api/complete", data={"job_id": j["id"], "worker": w}, files={"file": ("r.zip", zb(v))})
    return j["id"], r
def job(name, y): c.post("/api/jobs", json=[{"name": name, "syndrome": "Rett syndrome", "yaml": y}], headers=H)
def get(i): return next(j for j in c.get("/api/jobs?limit=100").json()["jobs"] if j["id"] == i)

# 1. normal verified job gets a quality label and a spread number
job("a", Y(5))
i, _ = run("worker-AAAA", .80); run("worker-BBBB", .80)
g = get(i)
ok("verified label", g["status"] == "done" and g["quality"] == "verified")
ok("spread 0 for identical runs", g["spread"] == 0)

# 2. spread is measured in tolerances (0.075 apart, tolerance 0.15 -> 0.5)
job("b", Y(5))
i2, _ = run("worker-AAAA", .50); run("worker-BBBB", .575)
g = get(i2)
ok("spread in tolerances", g["quality"] == "verified" and abs(g["spread"] - 0.5) < 0.01)

# 3. tie-break label
job("c", Y(5))
i3, _ = run("worker-AAAA", .1); run("worker-BBBB", .9); run("worker-CCCC", .11)
ok("tie-break label", get(i3)["quality"] == "verified-after-tiebreak" and get(i3)["status"] == "done")

# 4. still-disputed job is labelled
job("d", Y(5))
i4, _ = run("worker-AAAA", .1); run("worker-BBBB", .5); run("worker-CCCC", .9)
ok("disputed label", get(i4)["status"] == "disputed" and get(i4)["quality"] == "disputed")

# 5. check jobs need admin and a finished job
ok("check job needs admin token", c.post("/api/admin/controls", json={"job_id": i}).status_code in (401, 403))
ok("cannot check an unfinished job", c.post("/api/admin/controls", json={"job_id": i4}, headers=H).status_code == 404)
r = c.post("/api/admin/controls", json={"job_id": i}, headers=H).json()
cid = r["check_job_id"]
ok("check job created", r["copy_of"] == i and cid != i)

# 6. check job whose result matches the known answer passes
run("worker-AAAA", .80); run("worker-BBBB", .81)
L = c.get("/api/admin/controls", headers=H).json()
ok("check passes", L["total"] == 1 and L["ok"] == 1 and L["failed"] == 0 and get(cid)["status"] == "done")
ok("check lists the workers", sorted(L["jobs"][0]["workers"]) == ["worker-AAAA", "worker-BBBB"])

ok("cannot check a check job", c.post("/api/admin/controls", json={"job_id": cid}, headers=H).status_code == 409)

# 7. check job whose workers agree with each other but not the known answer fails
r = c.post("/api/admin/controls", json={"job_id": i2}, headers=H).json()
cid2 = r["check_job_id"]
run("worker-AAAA", .20); run("worker-BBBB", .21)
L = c.get("/api/admin/controls", headers=H).json()
g = get(cid2)
ok("failed check is not published", g["status"] == "disputed" and g["quality"] == "control-failed" and L["failed"] == 1)
ok("failed check has no result file", c.get(f"/api/jobs/{cid2}/result").status_code == 404)

# 8. old finished jobs are backfilled
import sqlite3
cx = sqlite3.connect(os.environ["DB"]); cx.execute("UPDATE jobs SET quality=NULL WHERE id=?", (i,)); cx.commit(); cx.close()
ok("public list shows quality field", "quality" in c.get("/api/jobs?limit=5").json()["jobs"][0])
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
