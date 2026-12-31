import os, io, sys, json, zipfile, tempfile, pathlib, hashlib
d = pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d/"j.db"), RESULTS=str(d/"res"), ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path[:0] = ["PROJECT/server", "PROJECT/server/static"]
from fastapi.testclient import TestClient
import app as A, worker as W
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
def calm(): A.HITS.clear()
raw = open(os.environ['TESTPACK']+"/vdata/1iep_receptorH.pdb").read()
key = c.post("/api/keys", json={"name": "Dr Test"}, headers=H).json()["key"]; RK = {"X-Researcher-Key": key}
syn = c.get("/api/syndromes").json()[0]["name"]

# ---------- receptor cleaning
atoms = [l for l in raw.splitlines() if l.startswith("ATOM")]
messy = "\n".join(["MODEL        1"] + atoms[:300] +
    ["HETATM 9001  O   HOH A 900      10.000  10.000  10.000  1.00 20.00           O",
     "HETATM 9002  C1  STI A 901      15.000  53.000  15.000  1.00 20.00           C",
     "HETATM 9003  C2  STI A 901      16.000  54.000  16.000  1.00 20.00           C",
     "ATOM   9004  N   MSE A 902      11.000  11.000  11.000  1.00 20.00           N",
     "ENDMDL", "MODEL        2"] + atoms[300:600] + ["ENDMDL"])
cl, het, rs = A.sanitize_receptor(messy)
n_heavy = sum(1 for l in atoms[:300] if (l[76:78].strip() or "X") not in ("H", "D"))
ok("cleaning keeps first-model heavy protein atoms only (no hydrogens, water, ligand, odd residue, model 2)", cl.count("ATOM") == n_heavy and n_heavy > 100 and "HOH" not in cl and "STI" not in cl and "MSE" not in cl)
ok("cleaned text passes the worker's own receptor check", W.check_pdb_text(cl) is None)
ok("ligand atoms are remembered for centring before they are dropped", "STI" in het and "HOH" not in het)
ctr, how = A.find_site("STI", het, rs)
ok("site by ligand code finds its centre", ctr == [15.5, 53.5, 15.5] and "STI" in how)
res_id = next(iter(rs))
ctr2, _ = A.find_site(f"{res_id[0]}:{res_id[1]}", het, rs)
ok("site by chain:residue works", len(ctr2) == 3)
for bad, what in (("A:99999", "unknown residue"),):
    try: A.find_site(bad, het, rs); ok(what + " refused", False)
    except ValueError: ok(what + " refused", True)
for txt, what in (("ATOM      1  N   ALA A   1      1.0 2.0 3.0\n", "tiny file"), ("x" * 1_600_000, "oversized file")):
    try: A.sanitize_receptor(txt); ok(what + " refused", False)
    except ValueError: ok(what + " refused", True)
try: A.sanitize_receptor(raw.replace("   8.", "   x.", 5) if False else "\n".join(atoms[:200]).replace(atoms[0][30:38], "  abcd ", 1)); ok("bad coordinate refused", False)
except ValueError: ok("bad coordinate refused", True)
try: W.check_pdb_text(cl + "HETATM    1  C   LIG A   1       0.0 0.0 0.0\n"); ok("worker refuses a ligand line in a receptor", False)
except ValueError: ok("worker refuses a ligand line in a receptor", True)

# ---------- submit
LIG = "\n".join(["pos_a,CCCCCCCC", "pos_b,CCCCCCCO", "pos_c,CCCCCCNC", "neg_a,CC", "neg_b,CO", "neg_c,CN", "x1,CCO", "x2,CCN", "x3,CCCO", "x4,CCCN", "x5,CCCC", "x6,CCCCO"])
body = {"syndrome": syn, "gene": "TESTG", "receptor": "\n".join(atoms), "center": [15.6, 53.4, 15.5], "size": 22, "exhaustiveness": 8, "ligands": LIG}
ok("submission needs a researcher key", c.post("/api/submit-vina", json=body).status_code == 401)
dr = c.post("/api/submit-vina", json={**body, "dry_run": True}, headers=RK).json()
ok("dry run counts jobs, compounds, controls", dr["jobs"] == 2 and dr["compounds"] == 12 and dr["controls"] == {"positive": 3, "negative": 3})
for patch, what in (({"center": [], "site": ""}, "no site or centre"), ({"size": 5}, "box too small"), ({"size": 80}, "box too big"), ({"exhaustiveness": 99}, "exhaustiveness out of range"),
                    ({"ligands": "x,C;rm -rf /"}, "hostile SMILES"), ({"ligands": ""}, "no compounds"), ({"syndrome": "Nope"}, "unknown condition"), ({"receptor": "ATOM"}, "tiny receptor"), ({"site": "ZZZ", "center": []}, "site not in file")):
    ok(what + " refused", c.post("/api/submit-vina", json={**body, **patch}, headers=RK).status_code == 400)
calm(); r = c.post("/api/submit-vina", json=body, headers=RK).json()
batch = r["batch"]
ok("two jobs added in a docking batch", r["added"] == 2 and batch.startswith("dock-"))
jobs = c.get("/api/jobs?engine=vina").json()["jobs"]
ok("jobs listed as the vina engine", len(jobs) == 2 and all(j["engine"] == "vina" for j in jobs))
spec = json.loads(A.db().execute("SELECT yaml FROM jobs ORDER BY id LIMIT 1").fetchone()[0])
b = c.get(f"/api/blob/{spec['receptor']}")
ok("receptor served by hash and the hash matches its text", b.status_code == 200 and hashlib.sha256(b.text.encode()).hexdigest() == spec["receptor"])
ok("bad or unknown blob hash refused", c.get("/api/blob/zz").status_code == 400 and c.get("/api/blob/" + "0" * 64).status_code == 404)
ok("worker accepts the spec the server wrote", W.check_vina(json.dumps(spec))["task"] == "dock")
# hostile specs, both sides
def bad(**kw):
    s = json.loads(json.dumps(spec)); s.update(kw); return json.dumps(s)
for what, t in (("extra key", bad(cmd="rm")), ("huge box", bad(box={"center": [0, 0, 0], "size": [40, 40, 41]})), ("bad seed", bad(seed=-1)),
                ("11 ligands", bad(ligands=[{"id": f"l{i}", "smiles": "CC"} for i in range(11)])), ("shell in smiles", bad(ligands=[{"id": "a", "smiles": "C;ls"}])),
                ("bad id", bad(ligands=[{"id": "../x", "smiles": "CC"}])), ("repeat id", bad(ligands=[{"id": "a", "smiles": "C"}, {"id": "a", "smiles": "C"}])), ("bool exhaustiveness", bad(exhaustiveness=True)),
                ("wrong task", bad(task="run"))):
    try: A.validate_vina(t); s1 = False
    except ValueError: s1 = True
    try: W.check_vina(t); s2 = False
    except ValueError: s2 = True
    ok(f"hostile spec refused by server and worker: {what}", s1 and s2)
try: A.validate_vina(bad(receptor="a" * 64), A.db()); ok("unknown receptor refused", False)
except ValueError: ok("unknown receptor refused", True)
ok("admin can add a docking job through /api/jobs", c.post("/api/jobs", json=[{"name": "adm", "syndrome": syn, "engine": "vina", "yaml": json.dumps(spec)}], headers=H).status_code == 200)
c.post("/api/jobs/delete", json={"ids": [3]}, headers=H) if False else None
A.db().execute("DELETE FROM jobs WHERE name='adm'")

# ---------- claim
def claim(w, **kw):
    calm(); return c.post("/api/claim", json={"worker": w, "vram_gb": 0, "syndrome": "", **kw}).json()["job"]
ok("an old worker (no engine list) is not given docking", claim("oldwork01") is None)
ok("a boltz-only worker is not given docking", claim("boltzonly1", engines=["boltz"]) is None)
j1 = claim("vinaworker1", engines=["vina"])
ok("a docking worker gets a docking job", j1 and j1["engine"] == "vina")
ids = [x["id"] for x in spec["ligands"]]
def zipfor(spec_, scores, pose_override=None, extra=None, header="id\tscore", drop_pose=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("scores.tsv", header + "\n" + "\n".join(f"{k}\t{v}" for k, v in scores.items()) + "\n")
        for k, v in scores.items():
            if v != "NA" and k != drop_pose:
                sc = (pose_override or {}).get(k, v)
                z.writestr(f"poses/{k}.pdbqt", f"MODEL 1\nREMARK VINA RESULT:    {float(sc):.3f}      0.000      0.000\nROOT\nATOM      1  C   LIG A   1       0.000   0.000   0.000  0.00  0.00    +0.000 C\nENDROOT\nTORSDOF 0\nENDMDL\n")
        for k, v in (extra or {}).items(): z.writestr(k, v)
    return b.getvalue()
def up(job, w, data):
    calm(); return c.post("/api/complete", data={"job_id": job["id"], "worker": w}, files={"file": ("r.zip", data)})
spec1 = json.loads(j1["yaml"]); ids1 = [x["id"] for x in spec1["ligands"]]
good = {i: -5.0 - n for n, i in enumerate(ids1)}
for what, data in (("wrong header", zipfor(spec1, good, header="a\tb")), 
                   ("pose that does not match the claimed score", zipfor(spec1, good, pose_override={ids1[0]: -9.9})),
                   ("unknown compound id", zipfor(spec1, {**good, "ghost": -5.0})), ("missing compound row", zipfor(spec1, {k: v for k, v in list(good.items())[:-1]})),
                   ("extra file in the zip", zipfor(spec1, good, extra={"evil.sh": "x"})), ("scored compound without a pose", zipfor(spec1, good, drop_pose=ids1[0])),
                   ("all compounds not docked", zipfor(spec1, {i: "NA" for i in ids1})), ("pose with unexpected lines", zipfor(spec1, good, extra={f"poses/{ids1[0]}.pdbqt": "REMARK VINA RESULT: -5.000 0 0\nrm -rf /\n"})),
                   ("not a zip", b"hello")):
    r = up(j1, "vinaworker1", data)
    ok("tampered upload refused: " + what, r.status_code == 400)
    # a refused upload uses up one try; hand the job back by re-claiming through a fresh job id is not possible, so reopen it for the next case
    A.db().execute("UPDATE runs SET status='running',error=NULL WHERE job_id=? AND worker='vinaworker1'", (j1["id"],)); A.db().execute("UPDATE jobs SET status='running' WHERE id=?", (j1["id"],))
r = up(j1, "vinaworker1", zipfor(spec1, {**good, ids1[0]: -99.0})); mm = json.loads(A.db().execute("SELECT metrics FROM runs WHERE job_id=? AND worker='vinaworker1'", (j1["id"],)).fetchone()[0] or "{}")
ok("an impossible score counts as not docked, the rest is kept", r.status_code == 200 and mm.get("n_ok") == len(ids1) - 1)
A.db().execute("UPDATE runs SET status='running',metrics=NULL,points=0,finished=NULL WHERE job_id=? AND worker='vinaworker1'", (j1["id"],)); A.db().execute("UPDATE jobs SET status='running',metrics=NULL WHERE id=?", (j1["id"],))
r = up(j1, "vinaworker1", zipfor(spec1, good)); ok("an honest upload is accepted", r.status_code == 200)
m = json.loads(A.db().execute("SELECT metrics FROM runs WHERE job_id=? AND status='done'", (j1["id"],)).fetchone()[0])
ok("server computed scores from the pose files", m["s0"] == good[ids1[0]] and m["n_ok"] == len(ids1))
j1b = claim("vinaworker2", engines=["vina"]); ok("second volunteer gets the same job", j1b["id"] == j1["id"])
up(j1b, "vinaworker2", zipfor(spec1, {k: v + 0.2 for k, v in good.items()}))
row = A.db().execute("SELECT status, metrics FROM jobs WHERE id=?", (j1["id"],)).fetchone()
ok("scores within 0.5 kcal/mol agree: job done with averaged scores", row["status"] == "done" and abs(json.loads(row["metrics"])["s0"] - (good[ids1[0]] + 0.1)) < 1e-6)
pts = [r[0] for r in A.db().execute("SELECT points FROM runs WHERE job_id=?", (j1["id"],))]
ok("both agreeing runs earned 10 + 2 per compound points", pts == [10 + 2 * len(ids1)] * 2)
# job 2: disagree, then tie-break
j2 = claim("vinaworker1", engines=["vina"]); spec2 = json.loads(j2["yaml"]); ids2 = [x["id"] for x in spec2["ligands"]]
s2 = {i: -6.0 for i in ids2}
up(j2, "vinaworker1", zipfor(spec2, s2))
j2b = claim("vinaworker2", engines=["vina"]); up(j2b, "vinaworker2", zipfor(spec2, {i: -9.0 for i in ids2}))
st = A.db().execute("SELECT status, need FROM jobs WHERE id=?", (j2["id"],)).fetchone()
ok("scores 3 kcal/mol apart disagree and ask for a tie-break", st["status"] == "queued" and st["need"] == 3)
j2c = claim("vinaworker3", engines=["vina"]); up(j2c, "vinaworker3", zipfor(spec2, {i: -6.1 for i in ids2}))
st = A.db().execute("SELECT status FROM jobs WHERE id=?", (j2["id"],)).fetchone()
ok("the tie-break picks the two that agree", st["status"] == "done")
pw = dict(A.db().execute("SELECT worker, points FROM runs WHERE job_id=?", (j2["id"],)).fetchall())
ok("the outlier earned no points", pw["vinaworker2"] == 0 and pw["vinaworker1"] > 0 and pw["vinaworker3"] > 0)

# ---------- analysis: chained automatically
an = [a for a in c.get("/api/analyses").json() if a["batch"] == batch]
ok("when the batch ended, rank_compounds ran by itself", len(an) == 1 and an[0]["analyzer"] == "rank_compounds" and an[0]["status"] == "ok")
f = c.get(f"/api/analyses/{an[0]['id']}").json(); s = f["summary"]
ok("12 compounds, all docked, 3+3 controls", s["compounds"] == 12 and s["docked"] == 12 and s["positives"] == 3 and s["negatives"] == 3)
sc = {r["compound"]: r["score_kcal_mol"] for r in f["rows"]}
ok("ranking is by score, lowest (best) first", [r["rank"] for r in f["rows"]] == list(range(1, 13)) and f["rows"][0]["score_kcal_mol"] <= f["rows"][-1]["score_kcal_mol"])
ok("score_per_heavy_atom and atom counts are present", all(isinstance(r["approx_heavy_atoms"], int) and r["approx_heavy_atoms"] > 0 for r in f["rows"]))
print("   verdict:", s["verdict"], "| auc", s["auc"], "| size-only auc", s["auc_size_only"])
ok("controls: AUC and size-only AUC reported", s["auc"] is not None and s["auc_size_only"] is not None)

# unit tests of the analyser with chosen numbers
def fake(scores, sizes_same=True):
    cdb = A.db(); fake.n = getattr(fake, "n", 0) + 1; b = f"dock-unit-{fake.n}"
    names = list(scores); 
    for k in range(0, len(names), 10):
        grp = names[k:k + 10]
        sp = {"task": "dock", "receptor": spec["receptor"], "box": spec["box"], "exhaustiveness": 8, "seed": 1,
              "ligands": [{"id": n, "smiles": ("C" * (12 if sizes_same else (3 if n.startswith("neg_") else 20)))} for n in grp]}
        mt = {f"s{i}": scores[n] for i, n in enumerate(grp) if scores[n] is not None}
        cdb.execute("INSERT INTO jobs(name,syndrome,kind,yaml,min_vram,created,need,engine,batch,on_done,status,metrics) VALUES('u',?,'docking',?,0,0,2,'vina',?,'rank_compounds','done',?)", (syn, json.dumps(sp), b, json.dumps(mt)))
    return A.analysis.rank_compounds(cdb, b)
sep = {**{f"pos_{i}": -9 - i * .1 for i in range(4)}, **{f"neg_{i}": -5 - i * .1 for i in range(4)}}
S1, _, R1 = fake(sep); ok("perfect separation at equal size: trusted, no size warning", S1["auc"] == 1.0 and "separates" in S1["verdict"] and "Warning" not in S1["note"] and S1["auc_size_only"] == 0.5)
S2, _, _ = fake(sep, sizes_same=False); ok("separation that size alone explains carries a warning", "Warning" in S2["note"])
mix = {f"pos_{i}": -6 - (i % 2) * .1 for i in range(4)} | {f"neg_{i}": -6 - (i % 2) * .1 for i in range(4)}
S3, _, _ = fake(mix); ok("no separation: told not to trust the ranking", abs(S3["auc"] - .5) < .2 and ("NOT" in S3["verdict"] or "weak" in S3["verdict"]))
S4, _, _ = fake({"pos_a": -9, "neg_a": -5, "z": -7}); ok("too few controls says so", "too few" in S4["verdict"])
S5, _, _ = fake({"a": -9, "b": -5, "c": -7}); ok("no controls says so and still ranks", "no controls" in S5["verdict"] and S5["docked"] == 3 and S5["auc"] is None)
S6, _, R6 = fake({"a": -9, "b": None, "c": -7}); ok("a compound that failed is listed as not docked, not ranked", S6["docked"] == 2 and any(r["status"] == "not docked" and r["rank"] == "" for r in R6))
bw = {**{f"pos_{i}": -5 - i * .1 for i in range(4)}, **{f"neg_{i}": -9 - i * .1 for i in range(4)}}
S7, _, _ = fake(bw); ok("inverted controls (positives score worse) fail loudly", S7["auc"] == 0.0 and "NOT" in S7["verdict"])

# ---------- report, pages, privacy
rp = c.get(f"/api/report/{syn}").json()
ok("condition report counts docking jobs", rp["jobs"].get("vina", {}).get("done", 0) >= 2 and any(a["analyzer"] == "rank_compounds" for a in rp["analyses"]))
ok("submit page has the docking form", b"/api/submit-vina" in c.get("/submit.html").content and b'id="dgo"' in c.get("/submit.html").content)
ok("downloads page offers docking work", b'value="vina"' in c.get("/downloads.html").content)
inst = c.get("/get/install.sh?work=vina").text; ok("installer script carries work=vina", 'WORK="vina"' in inst)
ok("an unknown work type is refused", c.get("/get/install.sh?work=evil").status_code == 400)
print(f"{sum(res)}/{len(res)} passed")
