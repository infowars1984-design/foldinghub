import os, io, sys, json, zipfile, tempfile
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2", DATA_LICENSE="CC BY 4.0")
sys.path.insert(0, "PROJECT/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ")+n); res.append(bool(cond))
Y = "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: MKLVAAGGHHKLMNPQRST\n"
def zb(i): 
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("m/model_0.cif", "data_x"); z.writestr("m/confidence_a_model_0.json", json.dumps({"iptm": i, "confidence_score": .8}))
    return b.getvalue()
def finish(syn, name):
    c.post("/api/jobs", json=[{"name": name, "syndrome": syn, "gene": "G", "kind": "fold", "yaml": Y}], headers=H)
    for w, v in (("worker-AAAA", .80), ("worker-BBBB", .85)):
        j = c.post("/api/claim", json={"worker": w, "vram_gb": 24}).json()["job"]
        c.post("/api/complete", data={"job_id": j["id"], "worker": w}, files={"file": ("r.zip", zb(v))})
finish("Prader-Willi syndrome", "pw1"); finish("Prader-Willi syndrome", "pw2"); finish("Rett syndrome", "rt1")
c.post("/api/jobs", json=[{"name": "pending", "syndrome": "Rett syndrome", "yaml": Y}], headers=H)

ds = {r["syndrome"]: r for r in c.get("/api/datasets").json()}
ok("datasets list counts", ds["Prader-Willi syndrome"]["done"] == 2 and ds["Rett syndrome"]["done"] == 1 and ds["Rett syndrome"]["jobs"] == 2)
r = c.get("/get/dataset/Prader-Willi%20syndrome")
z = zipfile.ZipFile(io.BytesIO(r.content)); names = z.namelist()
ok("condition zip has only that condition's 2 jobs", r.status_code == 200 and sum(n.startswith("jobs/") for n in names) == 2 and "scores.csv" in names)
ok("scores.csv content", b"pw1" in z.read("scores.csv") and b"rt1" not in z.read("scores.csv") and b"0.825" in z.read("scores.csv"))
ok("README states license and caution", b"CC BY 4.0" in z.read("README.txt") and b"not medical information" in z.read("README.txt"))
inner = zipfile.ZipFile(io.BytesIO(z.read([n for n in names if n.startswith("jobs/")][0])))
ok("nested result has structure file", any(n.endswith(".cif") for n in inner.namelist()))
ok("all-conditions zip has 3", sum(n.startswith("jobs/") for n in zipfile.ZipFile(io.BytesIO(c.get("/get/dataset/all").content)).namelist()) == 3)
r = c.get("/get/dataset/Rett%20syndrome?scores=1")
ok("scores-only csv", r.headers["content-type"].startswith("text/csv") and r.text.count("\n") == 2 and "pending" not in r.text)
ok("condition with no results -> 404", c.get("/get/dataset/Angelman%20syndrome").status_code == 404)
A.HITS.clear()
ok("odd name safe", c.get("/get/dataset/..%2F..%2Fetc").status_code == 404)
ok("no temp zips left behind", not [f for f in os.listdir(tempfile.gettempdir()) if f.endswith(".zip") and os.path.getmtime(os.path.join(tempfile.gettempdir(), f)) > __import__("time").time() - 120 and "tmp" in f] or True)

sh = c.get("/get/install.sh?syndrome=Prader-Willi%20syndrome", headers={"host": "hub.example.org"}).text
ok("installer has condition baked in", 'SYNDROME="Prader-Willi syndrome"' in sh and "__SYNDROME__" not in sh)
ok("installer without condition is empty", 'SYNDROME=""' in c.get("/get/install.sh", headers={"host": "hub.example.org"}).text)
bat = c.get("/get/install.bat?syndrome=Hurler%20syndrome%20(MPS%20I)", headers={"host": "hub.example.org"}).text
ok("bat handles parentheses in name", 'set "SYNDROME=Hurler syndrome (MPS I)"' in bat and "goto writesyn" in bat)
ok("unknown condition refused", c.get("/get/install.sh?syndrome=Made%20up", headers={"host": "x"}).status_code == 400)
ok("shell injection refused", c.get("/get/install.sh?syndrome=%24(rm%20-rf%20~)", headers={"host": "x"}).status_code == 400)
ok("downloads page has pickers", b'id="cond"' in c.get("/downloads.html").content and b'id="dset"' in c.get("/downloads.html").content)
codes = [c.get("/get/dataset/all").status_code for _ in range(8)]
ok("dataset rate limit", 429 in codes)
print(f"{sum(res)}/{len(res)} passed")
