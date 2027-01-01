import os, io, sys, json, zipfile, tempfile, random
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path.insert(0, "PROJECT/server"); sys.path.insert(0, "PROJECT/server/static")
from fastapi.testclient import TestClient
import app as A, worker as W
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
random.seed(2)
hp = "GGGAAACCCUUUGGGAAACCC".replace("U", "T")
seqs = [{"id": "hp", "seq": hp}, {"id": "r1", "seq": "".join(random.choice("ACGT") for _ in range(120))}]
good = {"task": "rna_fold", "seqs": seqs, "temperature": 37, "vienna": 2}
ok("server accepts a fold job", A.validate_crispr(json.dumps(good)) == 2)
ok("worker accepts it", W.check_rnafold(json.dumps(good))["temperature"] == 37)
bads = {"extra key": {**good, "x": 1}, "temp 100": {**good, "temperature": 100}, "float temp": {**good, "temperature": 37.5}, "vienna 3": {**good, "vienna": 3},
        "too short": {**good, "seqs": [{"id": "a", "seq": "ACG"}]}, "N": {**good, "seqs": [{"id": "a", "seq": "ACGTNACGT"}]}, "U not allowed": {**good, "seqs": [{"id": "a", "seq": "ACGUACGUACGU"}]},
        "no seqs": {**good, "seqs": []}, "repeat id": {**good, "seqs": [seqs[0], seqs[0]]}, "too long in total": {**good, "seqs": [{"id": f"s{i}", "seq": "A" * 1500} for i in range(5)]},
        "bad id": {**good, "seqs": [{"id": "a;b", "seq": hp}]}}
for why, b in bads.items():
    try: A.validate_crispr(json.dumps(b)); sv = True
    except ValueError: sv = False
    try: W.check_rnafold(json.dumps(b)); wv = True
    except ValueError: wv = False
    ok("both refuse: " + why, not sv and not wv)
ok("this machine has ViennaRNA", W.have_vienna())
rows = W.fold_rows(good)
ok("hairpin folds as expected", rows[0][3] == "(((...(((...)))...)))" and rows[0][2] == "-5.80")
ok("folding is deterministic", rows == W.fold_rows(good))
def zipped(rs, extra=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("fold.tsv", "\n".join(["\t".join(A.FOLD_COLS)] + ["\t".join(map(str, r)) for r in rs]) + "\n")
        if extra: z.writestr(extra, "x")
    return b.getvalue()
def insp(data, sp=good):
    p = d + "/x.zip"; open(p, "wb").write(data); return A.inspect_crispr_zip(p, sp)
def refused(data):
    try: insp(data); return False
    except ValueError: return True
m = insp(zipped(rows)); ok("real result accepted", m["n_seq"] == 2 and A.agree(m, insp(zipped(rows))))
r2 = [list(r) for r in rows]; r2[1][3] = "." * 120
ok("a different structure disagrees", not A.agree(m, insp(zipped(r2))))
r3 = [list(r) for r in rows]; r3[1][2] = "-999.00"
ok("a different energy disagrees", not A.agree(m, insp(zipped(r3))))
r4 = [list(r) for r in rows]; r4[0][3] = "(" * 21
ok("unbalanced structure refused", refused(zipped(r4)))
r5 = [list(r) for r in rows]; r5[0][3] = "(((...(((...)))...))"
ok("wrong-length structure refused", refused(zipped(r5)))
ok("missing sequence refused", refused(zipped(rows[:1])))
ok("extra file refused", refused(zipped(rows, "evil.sh")))
r6 = [list(r) for r in rows]; r6[0][2] = "+5.00"
ok("positive energy refused", refused(zipped(r6)))
ok("unknown id refused", refused(zipped([("zz",) + tuple(rows[0][1:])] + rows[1:])))
# ---- routing
r = c.post("/api/jobs", json=[{"name": "fold x", "syndrome": "S", "gene": "SNORD116", "yaml": json.dumps(good), "engine": "crispr", "batch": "fb", "on_done": "summarize_folds"}], headers=H)
ok("admin can queue it", r.status_code == 200 and r.json()["added"] == 1)
ok("old helper not given it", c.post("/api/claim", json={"worker": "worker-OLD1", "engines": ["crispr"]}).json()["job"] is None)
ok("a helper with oligo cap only is not", c.post("/api/claim", json={"worker": "worker-OL1", "engines": ["crispr"], "caps": ["altpam", "oligo"]}).json()["job"] is None)
j1 = c.post("/api/claim", json={"worker": "worker-NEW1", "engines": ["crispr"], "caps": ["rnafold"]}).json()["job"]
ok("a helper with ViennaRNA is", j1 is not None)
def done(j, w): return c.post("/api/complete", data={"job_id": j["id"], "worker": w, "metrics": "{}"}, files={"file": ("r.zip", zipped(rows))})
ok("first upload", done(j1, "worker-NEW1").status_code == 200)
j2 = c.post("/api/claim", json={"worker": "worker-NEW2", "engines": ["crispr"], "caps": ["rnafold"]}).json()["job"]
ok("second upload", done(j2, "worker-NEW2").status_code == 200)
an = [x for x in c.get("/api/analyses").json() if x["batch"] == "fb"]
ok("summary ran by itself", an and an[0]["analyzer"] == "summarize_folds" and an[0]["status"] == "ok")
full = c.get(f"/api/analyses/{an[0]['id']}").json()
ok("table has both sequences with energy and structure", len(full["rows"]) == 2 and any(r["structure"] == "(((...(((...)))...)))" for r in full["rows"]))
ok("note says prediction", "prediction" in full["summary"]["note"])
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
