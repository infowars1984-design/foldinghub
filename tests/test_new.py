import os, io, sys, json, zipfile, tempfile, pathlib
d = pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d/"j.db"), RESULTS=str(d/"res"), ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path[:0] = ["PROJECT/server"]
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
calm = A.HITS.clear
key = c.post("/api/keys", json={"name": "Dr Test"}, headers=H).json()["key"]; RK = {"X-Researcher-Key": key}
syn = c.get("/api/syndromes").json()[0]["name"]
def bz(score):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x/m_model_0.cif", "data_x\n"); z.writestr("x/confidence_m_model_0.json", json.dumps({"confidence_score": .8, "iptm": score, "ptm": .5}))
    return b.getvalue()
def run_batch(names_scores, kind="control", ligands=None, partner=None):
    """submit a control batch, then let two workers finish every job"""
    calm()
    fasta = "\n".join(f">{n}\nMKLVAAGGHKMKLVAAGGHK" for n in names_scores)
    body = {"syndrome": syn, "kind": kind, "fasta": fasta}
    if ligands: body["ligands"] = ligands
    r = c.post("/api/submit", json=body, headers=RK); assert r.status_code == 200, r.text
    got = 0
    for w in ("ctl-worker-1", "ctl-worker-2"):
        for _ in range(len(names_scores) * 3):
            calm(); jb = c.post("/api/claim", json={"worker": w, "vram_gb": 24, "syndrome": syn, "engines": ["boltz"]}).json()["job"]
            if not jb: break
            base = jb["name"].split("+")[0]
            if base in names_scores or jb["name"] in names_scores:
                sc = names_scores.get(base, names_scores.get(jb["name"]))
                calm(); c.post("/api/complete", data={"job_id": jb["id"], "worker": w}, files={"file": ("r.zip", bz(sc))}); got += 1
    return r.json()
sep = {f"pos_{i}": .8 + i * .01 for i in range(4)} | {f"neg_{i}": .3 + i * .01 for i in range(4)}
b1 = run_batch(sep)
ok("control batch is chained to a trust check", b1["batch"].startswith("controls-"))
an = [a for a in c.get("/api/analyses").json() if a["analyzer"] == "check_controls"]
ok("controls check ran by itself", len(an) == 1 and an[0]["status"] == "ok")
f = c.get(f"/api/analyses/{an[0]['id']}").json()
ok("perfect separation: AUC 1.0 and a trusting verdict", f["summary"]["auc"] == 1.0 and "separates" in f["summary"]["verdict"] and f["summary"]["score_used"] == "iptm")
ok("rows ranked, positives on top", [r["label"] for r in f["rows"]][:4] == ["positive"] * 4 and f["rows"][0]["rank"] == 1)
# a screen that cannot tell them apart
bad = {f"pos_{i}": .5 + (i % 2) * .1 for i in range(4)} | {f"neg_{i}": .5 + (i % 2) * .1 for i in range(4)}
b2 = run_batch(bad)
an2 = [a for a in c.get("/api/analyses").json() if a["batch"] == b2["batch"]][0]
f2 = c.get(f"/api/analyses/{an2['id']}").json()
ok("no separation is flagged: do not trust", abs(f2["summary"]["auc"] - .5) < .2 and ("NOT" in f2["summary"]["verdict"] or "weak" in f2["summary"]["verdict"]))
few = run_batch({"pos_a": .9, "neg_a": .1})
an3 = [a for a in c.get("/api/analyses").json() if a["batch"] == few["batch"]][0]
ok("too few controls says so rather than claiming success", "too few" in c.get(f"/api/analyses/{an3['id']}").json()["summary"]["verdict"])
cmp = run_batch({"MAGEL2_wildtype": .9, "MAGEL2_K10W": .8, "pos_x": .5}, kind="fold")
ok("plain fold batches do not trigger analyses", cmp["batch"] is None)
lig = c.post("/api/submit", json={"syndrome": syn, "kind": "docking", "fasta": ">T\nMKLVAAGGHKMKLVAAGGHK", "ligands": "pos_a,CC(=O)O\npos_b,CCO\nneg_a,CCN\nneg_b,CCC", "dry_run": True}, headers=RK).json()
ok("compound controls (+pos_/+neg_) are recognised", lig["jobs"] == 4)
calm(); real = c.post("/api/submit", json={"syndrome": syn, "kind": "docking", "fasta": ">T\nMKLVAAGGHKMKLVAAGGHK", "ligands": "pos_a,CC(=O)O\nneg_a,CCN"}, headers=RK).json()
ok("docking batch with +pos_/+neg_ is chained", (real["batch"] or "").startswith("controls-"))

# ---- reports
rp = c.get(f"/api/report/{syn}").json()
ok("report has counts, volunteers and analyses", rp["jobs"]["boltz"]["done"] >= 10 and rp["volunteers"] >= 2 and len(rp["analyses"]) >= 3)
ok("report rows are capped at 10 with the total", all(len(a["top_rows"]) <= 10 for a in rp["analyses"]) and any(a["total_rows"] == 8 for a in rp["analyses"]))
ok("report 404 for unknown condition", c.get("/api/report/Nothing%20here").status_code == 404)
ok("report for a listed condition with no jobs works", c.get("/api/report/" + c.get("/api/syndromes").json()[5]["name"].replace(" ", "%20")).status_code == 200)
for pg in ("reports.html", "privacy.html"): ok(pg + " served", c.get("/" + pg).status_code == 200)
ok("privacy page says what is true", b"No patient data" in c.get("/privacy.html").content and b"ColabFold" in c.get("/privacy.html").content)
ok("nav links present", b"reports.html" in c.get("/").content and b"privacy.html" in c.get("/downloads.html").content)
print(f"{sum(res)}/{len(res)} passed")
