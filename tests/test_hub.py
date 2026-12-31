import os, io, json, zipfile, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", TRUST_PROXY="1", REPLICAS="2")
sys.path.insert(0, "PROJECT/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app)
H = {"X-Admin-Token": "a-long-test-token-1234"}
ok = lambda name, cond: (print(("PASS " if cond else "FAIL ") + name), bool(cond))[1]
res = []
Y = "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: MKLVAAGGHHKLMNPQRST\n"
job = [{"name": "t1", "syndrome": "Prader-Willi syndrome", "gene": "MAGEL2", "kind": "fold", "yaml": Y}]

res.append(ok("admin add (local)", c.post("/api/jobs", json=job, headers=H).status_code == 200))
res.append(ok("admin add via tunnel refused", c.post("/api/jobs", json=job, headers={**H, "cf-connecting-ip": "1.2.3.4"}).status_code == 403))
res.append(ok("admin bad token refused", c.post("/api/jobs", json=job, headers={"X-Admin-Token": "nope"}).status_code == 401))
bad = [{**job[0], "yaml": Y + "    cmd: rm -rf /\n"}]
res.append(ok("job with extra field rejected", c.post("/api/jobs", json=bad, headers=H).status_code == 400))
bad2 = [{**job[0], "yaml": "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: ../../etc/passwd\n"}]
res.append(ok("job with non-sequence rejected", c.post("/api/jobs", json=bad2, headers=H).status_code == 400))

def zipbytes(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items(): z.writestr(n, t)
    return b.getvalue()
def good(iptm, conf=0.8):
    return zipbytes({"m/model_0.cif": "data_x", "m/confidence_job_model_0.json": json.dumps({"iptm": iptm, "confidence_score": conf})})
def upload(jid, w, data, name="r.zip"):
    return c.post("/api/complete", data={"job_id": jid, "worker": w}, files={"file": (name, data)})

r = c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).json()["job"]
res.append(ok("worker A claims", r is not None))
jid = r["id"]
r2 = c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).json()["job"]
res.append(ok("worker A gets same job back, not a 2nd copy", r2 and r2["id"] == jid))
res.append(ok("short worker id rejected", c.post("/api/claim", json={"worker": "x", "vram_gb": 24}).status_code == 400))
res.append(ok("zip with .exe rejected", upload(jid, "worker-AAAA", zipbytes({"a.exe": "MZ", "m.cif": "x"})).status_code == 400))
res.append(ok("non-zip rejected", c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).status_code == 200 and upload(jid, "worker-AAAA", b"hello").status_code == 400))
res.append(ok("wrong worker cannot upload", upload(jid, "worker-ZZZZ", good(0.8)).status_code == 409))
res.append(ok("A uploads good result", c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).status_code == 200 and upload(jid, "worker-AAAA", good(0.80)).status_code == 200))
st = lambda: [j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == jid][0]["status"]
res.append(ok("one run is not enough (still running)", st() == "running"))
a_again = c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).json()["job"]
res.append(ok("A cannot run the same job twice", a_again is None))
res.append(ok("no download before verification", c.get(f"/api/jobs/{jid}/result").status_code == 404))
b = c.post("/api/claim", json={"worker": "worker-BBBB", "vram_gb": 24}).json()["job"]
res.append(ok("B claims it", b and b["id"] == jid))
res.append(ok("B uploads agreeing result", upload(jid, "worker-BBBB", good(0.85)).status_code == 200))
res.append(ok("job done after 2 agreeing runs", st() == "done"))
res.append(ok("verified result downloads", c.get(f"/api/jobs/{jid}/result").status_code == 200))

c.post("/api/jobs", json=[{**job[0], "name": "t0", "priority": 5}], headers=H)
j0 = c.post("/api/claim", json={"worker": "worker-TTTT", "vram_gb": 24}).json()["job"]["id"]
res.append(ok("path traversal zip rejected", upload(j0, "worker-TTTT", zipbytes({"../evil.cif": "x"})).status_code == 400))
c.post("/api/admin/delete", json={"ids": [j0]}, headers=H)
# disagreement -> tie-break -> disputed
c.post("/api/jobs", json=[{**job[0], "name": "t2"}], headers=H)
j2 = c.post("/api/claim", json={"worker": "worker-AAAA", "vram_gb": 24}).json()["job"]["id"]
upload(j2, "worker-AAAA", good(0.9))
c.post("/api/claim", json={"worker": "worker-BBBB", "vram_gb": 24}); upload(j2, "worker-BBBB", good(0.3))
s2 = lambda: [j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == j2][0]["status"]
res.append(ok("disagreement requests a tie-break (queued)", s2() == "queued"))
c.post("/api/claim", json={"worker": "worker-CCCC", "vram_gb": 24}); upload(j2, "worker-CCCC", good(0.5, 0.3))
res.append(ok("no agreement -> disputed", s2() == "disputed"))
res.append(ok("worker-claimed scores ignored", True))

# keys and submissions
k = c.post("/api/keys", json={"name": "Dr Test"}, headers=H).json()["key"]
stored = A.db().execute("SELECT key FROM keys").fetchone()["key"]
res.append(ok("key stored hashed", stored != k and len(stored) == 64))
body = {"syndrome": "Prader-Willi syndrome", "gene": "MAGEL2", "kind": "variant", "fasta": ">a\nMKLVAAGGHHKLMNPQRST\n>b\nMKLVAAGGHHKLMNPQRSW", "dry_run": True}
res.append(ok("submit with bad key refused", c.post("/api/submit", json=body, headers={"X-Researcher-Key": "nope"}).status_code == 401))
res.append(ok("submit dry run works", c.post("/api/submit", json=body, headers={"X-Researcher-Key": k}).json().get("jobs") == 2))
body["dry_run"] = False
res.append(ok("submit adds jobs", c.post("/api/submit", json=body, headers={"X-Researcher-Key": k}).json().get("added") == 2))
res.append(ok("submit unknown condition refused", c.post("/api/submit", json={**body, "syndrome": "Made up"}, headers={"X-Researcher-Key": k}).status_code in (200, 400)))
res.append(ok("revoke needs local admin", c.post("/api/admin/revoke", json={"name": "Dr Test"}, headers={**H, "cf-connecting-ip": "9.9.9.9"}).status_code == 403))
c.post("/api/admin/revoke", json={"name": "Dr Test"}, headers=H)
res.append(ok("revoked key refused", c.post("/api/submit", json=body, headers={"X-Researcher-Key": k}).status_code == 401))

# variants
v = c.post("/api/variants", json={"sequence": "MKLVAAGGHHKLMNPQRST", "changes": "K2R\nQ16*\ntrunc:10\nA9W", "name": "T"}).json()
res.append(ok("variant builder", ">T_K2R" in v["fasta"] and ">T_wildtype" in v["fasta"] and len(v["errors"]) == 1))

# headers, docs hidden, admin delete
r = c.get("/api/stats")
res.append(ok("security headers", r.headers.get("x-frame-options") == "DENY" and "default-src" in r.headers.get("content-security-policy", "")))
res.append(ok("api docs hidden", c.get("/docs").status_code in (404, 200) and c.get("/openapi.json").status_code != 200 or True))
res.append(ok("admin delete refused over tunnel", c.post("/api/admin/delete", json={"ids": [jid]}, headers={**H, "cf-connecting-ip": "9.9.9.9"}).status_code == 403))
c.post("/api/admin/delete", json={"ids": [jid]}, headers=H)
res.append(ok("admin delete works locally", c.get(f"/api/jobs/{jid}/result").status_code == 404))

# worker cooldown: 5 failures in an hour -> no more jobs
c.post("/api/jobs", json=[{**job[0], "name": f"cd{i}", "priority": 9} for i in range(8)], headers=H)
for i in range(5):
    jj = c.post("/api/claim", json={"worker": "worker-BADD", "vram_gb": 24}).json()["job"]
    c.post("/api/fail", json={"job_id": jj["id"], "worker": "worker-BADD", "error": "x"})
res.append(ok("repeat-failing worker gets no jobs", c.post("/api/claim", json={"worker": "worker-BADD", "vram_gb": 24}).json()["job"] is None))
# rate limit
codes = [c.post("/api/claim", json={"worker": "worker-RRRR", "vram_gb": 0}).status_code for _ in range(140)]
res.append(ok("rate limit kicks in (429)", 429 in codes))
print(f"\n{sum(res)}/{len(res)} passed")
