import os, io, sys, json, zipfile, tempfile, time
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
    return c.post("/api/complete", data={"job_id": j["id"], "worker": w}, files={"file": ("r.zip", zb(v))})
def job(name, y, syn="Rett syndrome"): c.post("/api/jobs", json=[{"name": name, "syndrome": syn, "yaml": y}], headers=H)

job("small", Y(5))                          # 50 residues -> 10 points
run("worker-AAAA", .80); ok("no points before verification", c.post("/api/me", json={"worker": "worker-AAAA"}).json()["points"] == 0)
run("worker-BBBB", .82)
ok("both agreeing workers get 10", c.post("/api/me", json={"worker": "worker-AAAA"}).json()["points"] == 10 and c.post("/api/me", json={"worker": "worker-BBBB"}).json()["points"] == 10)
job("big", Y(60), "Prader-Willi syndrome")        # 600 residues -> 16
run("worker-AAAA", .5); run("worker-BBBB", .52)
me = c.post("/api/me", json={"worker": "worker-AAAA"}).json()
ok("size bonus", me["points"] == 26 and me["results"] == 2)
job("aff", Y(5)+"properties:\n- affinity:\n    binder: B\n"); 
# disagreeing pair gets nothing, tie-break pair earns
job("dis", Y(5), "Angelman syndrome")
run("worker-AAAA", .1); run("worker-BBBB", .9)
ok("disagreeing runs earn nothing yet", c.post("/api/me", json={"worker": "worker-AAAA"}).json()["points"] == 26)
run("worker-CCCC", .11)
me = {w: c.post("/api/me", json={"worker": w}).json()["points"] for w in ("worker-AAAA", "worker-BBBB", "worker-CCCC")}
ok("tie-break: only the two that agreed earn", me == {"worker-AAAA": 46, "worker-BBBB": 26, "worker-CCCC": 20})

lb = c.get("/api/leaderboard").json()
ok("board sorted, ranks", [r["rank"] for r in lb] == [1, 2, 3] and lb[0]["points"] == 46 and lb[0]["points"] >= lb[1]["points"] >= lb[2]["points"])
ok("anonymous label, no worker id leaked", all(r["name"].startswith("Anonymous ") for r in lb) and "worker-" not in json.dumps(lb))
ok("filter by condition", [r["points"] for r in c.get("/api/leaderboard?syndrome=Prader-Willi%20syndrome").json()] == [16, 16])
ok("week filter works", len(c.get("/api/leaderboard?period=week").json()) == 3)

# names
ok("name needs a run first", c.post("/api/profile", json={"worker": "worker-ZZZZZ", "name": "Ghost"}).status_code == 400)
ok("set name", c.post("/api/profile", json={"worker": "worker-AAAA", "name": "  Maple   Mom "}).json()["name"] == "Maple Mom")
ok("name taken (case-insensitive)", c.post("/api/profile", json={"worker": "worker-BBBB", "name": "maple mom"}).status_code == 409)
ok("bad names refused", all(c.post("/api/profile", json={"worker": "worker-BBBB", "name": n}).status_code == 400 for n in ("<script>", "x", "a"*40, "ab\u202e")))
ok("name shown on board", c.get("/api/leaderboard").json()[0]["name"] == "Maple Mom")
ok("admin hide refused via tunnel", c.post("/api/admin/hide-name", json={"name": "Maple Mom"}, headers={**H, "cf-connecting-ip": "1.2.3.4"}).status_code == 403)
ok("admin hide", c.post("/api/admin/hide-name", json={"name": "Maple Mom"}, headers=H).status_code == 200 and all(r["name"] != "Maple Mom" for r in c.get("/api/leaderboard").json()) and len(c.get("/api/leaderboard").json()) == 2)
ok("hidden user cannot rename back", c.post("/api/profile", json={"worker": "worker-AAAA", "name": "Again"}).status_code == 403)
anon = c.get("/api/leaderboard").json()[0]["name"]
ok("hide anonymous by label", c.post("/api/admin/hide-name", json={"name": anon}, headers=H).status_code == 200 and len(c.get("/api/leaderboard").json()) == 1)
ok("unhide", c.post("/api/admin/hide-name", json={"name": "Maple Mom", "hidden": False}, headers=H).status_code == 200 and len(c.get("/api/leaderboard").json()) == 2)

# deleting a job removes its points
jid = c.get("/api/jobs?q=big").json()
jid = (jid["jobs"] if isinstance(jid, dict) else jid)[0]["id"]
before = c.post("/api/me", json={"worker": "worker-AAAA"}).json()["points"]
c.post("/api/admin/delete", json={"ids": [jid]}, headers=H)
ok("deleted job removes its points", c.post("/api/me", json={"worker": "worker-AAAA"}).json()["points"] == before - 16)

# daily cap
for i in range(30): job(f"cap{i}", Y(300))   # 3000 residues -> 50 points each
A.HITS.clear()
for i in range(30):
    if i % 8 == 0: A.HITS.clear()
    run("worker-DDDD", .5); run("worker-EEEE", .5)
dd = c.post("/api/me", json={"worker": "worker-DDDD"}).json()["points"]
ok("daily cap holds at 1000", dd == 1000)
ok("page and nav", b"Top 100" in c.get("/leaderboard.html").content and b"leaderboard.html" in c.get("/").content)
print(f"{sum(res)}/{len(res)} passed")
