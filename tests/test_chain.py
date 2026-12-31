import os, io, sys, json, gzip, math, random, zipfile, tempfile, pathlib
d = pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d/"j.db"), RESULTS=str(d/"res"), ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2", FOLDINGHUB_GENOME_DIR=str(d/"genome"))
(d/"genome").mkdir()
sys.path[:0] = ["PROJECT/server", "PROJECT/server/static"]
from fastapi.testclient import TestClient
import app as A, worker as W
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
def calm(): A.HITS.clear()
random.seed(11)
def rc(s): return s[::-1].translate(str.maketrans("ACGTN", "TGCAN"))
def rnd(n): return "".join(random.choice("ACGT") for _ in range(n))
def mutate(s, k):
    s = list(s)
    for i in random.sample(range(len(s)), k): s[i] = random.choice([x for x in "ACGT" if x != s[i]])
    return "".join(s)

# ---- two small synthetic "chromosomes" with planted sites
gA, gB, gC = rnd(20), rnd(20), rnd(20)
def make(plants):
    g = list(rnd(40000))
    for pos, seq in plants: g[pos:pos + len(seq)] = seq
    return "".join(g)
chr15 = make([(1000, gA + "TGG"), (6000, gB + "AGG"), (9000, rc(gC + "CGG"))])
chr1 = make([(2000, mutate(gA, 2) + "AGG"), (7000, gB + "TGG")])
for name, s in (("chr15", chr15), ("chr1", chr1)):
    with gzip.open(d/"genome"/f"{name}.fa.gz", "wt") as f: f.write(f">{name}\n" + "\n".join(s[i:i+60] for i in range(0, len(s), 60)) + "\n")

# ---- researcher key, submission
key = c.post("/api/keys", json={"name": "Dr Test"}, headers=H).json()["key"]; RK = {"X-Researcher-Key": key}
c.post("/api/syndromes") if False else None
syn = c.get("/api/syndromes").json()[0]["name"]
guides = f"gA,{gA}\ngB,{gB}\ngC,{gC}"
body = {"syndrome": syn, "gene": "MAGEL2", "system": "SpCas9", "guides": guides, "max_mismatches": 3, "chromosomes": "chr15,chr1"}
ok("dry run counts jobs", c.post("/api/submit-crispr", json={**body, "dry_run": True}, headers=RK).json() == {"jobs": 2, "guides": 3, "chromosomes": 2})
for n, mod in (("short spacer", {"guides": "x,ACGT"}), ("bad chromosome", {"chromosomes": "chr99"}), ("bad system", {"system": "Cas99"}), ("too many mismatches", {"max_mismatches": 9}), ("no key", None)):
    r = c.post("/api/submit-crispr", json={**body, **(mod or {})}, headers={} if mod is None else RK)
    ok(f"submit refused: {n}", r.status_code in (400, 401, 422))
calm()
r = c.post("/api/submit-crispr", json=body, headers=RK).json(); batch = r["batch"]
ok("submission creates one job per chromosome in a batch", r["added"] == 2 and batch.startswith("crispr-"))
jobs = c.get("/api/jobs?engine=crispr").json()["jobs"]
ok("jobs listed with engine and batch", len(jobs) == 2 and all(j["engine"] == "crispr" and j["batch"] == batch for j in jobs))

# ---- claiming rules
ok("old workers (no engines field) never get CRISPR jobs", c.post("/api/claim", json={"worker": "old-worker-1", "vram_gb": 24}).json()["job"] is None)
ok("boltz-only worker gets none", c.post("/api/claim", json={"worker": "boltz-only-1", "vram_gb": 24, "engines": ["boltz"]}).json()["job"] is None)
# a Boltz job waiting too: GPU machine in auto mode takes it first, CPU machine in auto mode takes CRISPR
Y = "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: MKLVAAGGHKMKLVAAGGHK\n"
c.post("/api/jobs", json=[{"name": "fold1", "syndrome": syn, "yaml": Y}], headers=H)
gpu = c.post("/api/claim", json={"worker": "gpu-auto-001", "vram_gb": 24, "engines": ["boltz", "crispr"]}).json()["job"]
cpu = c.post("/api/claim", json={"worker": "cpu-auto-001", "vram_gb": 0, "engines": ["boltz", "crispr"]}).json()["job"]
ok("auto: graphics card takes the structure job first", gpu["engine"] == "boltz")
ok("auto: plain computer takes a CRISPR job", cpu["engine"] == "crispr")
c.post("/api/fail", json={"job_id": gpu["id"], "worker": "gpu-auto-001", "error": "test"})   # put things back
c.post("/api/fail", json={"job_id": cpu["id"], "worker": "cpu-auto-001", "error": "test"})
ok("a CRISPR job with no graphics card and only boltz allowed is not handed out", c.post("/api/claim", json={"worker": "cpu-boltz-01", "vram_gb": 0, "engines": ["boltz"]}).json()["job"] is None)

# ---- real worker code does the work (network replaced by the test client)
class Resp:
    def __init__(s, r): s.r = r; s.status_code = r.status_code; s.headers = {}
    def raise_for_status(s): assert s.r.status_code == 200, s.r.text
def fake_post(url, **kw):
    f = kw["files"]["file"][1]; return Resp(c.post("/api/complete", data=kw["data"], files={"file": ("result.zip", f.read())}))
W.requests.post = fake_post
class Arg: server = "http://x"
def run_worker(wid, engines=("crispr",), tamper=None):
    calm()
    job = c.post("/api/claim", json={"worker": wid, "vram_gb": 0, "engines": list(engines)}).json()["job"]
    if not job: return None
    if tamper:
        real = W.scan_codes; W.scan_codes = lambda codes, spec, chrom: tamper(real(codes, spec, chrom))
    try: W.work_crispr(Arg, wid, job)
    finally:
        if tamper: W.scan_codes = real
    return job
for _ in range(2): run_worker("volunteer-a1"); break
run_worker("volunteer-a1"); 
# volunteer-a1 holds one job at a time and cannot run the same job twice: do the rest with b1
run_worker("volunteer-b1"); run_worker("volunteer-b1")
st = {j["name"]: j["status"] for j in c.get("/api/jobs?engine=crispr").json()["jobs"]}
ok("all CRISPR jobs verified by two independent workers", set(st.values()) == {"done"})
an = c.get("/api/analyses").json()
ok("analysis ran by itself when the last job finished", len(an) == 1 and an[0]["analyzer"] == "rank_guides" and an[0]["batch"] == batch and an[0]["status"] == "ok")
full = c.get(f"/api/analyses/{an[0]['id']}").json()
rows = {r["guide"]: r for r in full["rows"]}
ok("guide with one clean site -> 'better'", rows["gC"]["triage"] == "better" and rows["gC"]["perfect_sites"] == 1 and rows["gC"]["sites_2_mismatch"] == 0)
ok("guide with a 2-mismatch site elsewhere -> 'caution'", rows["gA"]["triage"] == "caution" and rows["gA"]["perfect_sites"] == 1 and rows["gA"]["sites_2_mismatch"] == 1)
ok("guide with a second perfect site -> 'avoid'", rows["gB"]["triage"] == "avoid" and rows["gB"]["perfect_sites"] == 2)
ok("ranked best first", [r["guide"] for r in full["rows"]][0] == "gC" and [r["guide"] for r in full["rows"]][-1] == "gB")
ok("summary says all chromosomes searched", full["summary"]["chromosomes_searched"] == 2 and not full["summary"]["missing"])
csvtxt = c.get(f"/get/analysis/{an[0]['id']}").text
ok("analysis CSV", csvtxt.splitlines()[0].startswith("guide,target,spacer,system") and "gC" in csvtxt)
ok("CRISPR results excluded from structure datasets", c.get("/api/datasets").json() == [] or all(r["done"] == 0 for r in c.get("/api/datasets").json()))
me = c.post("/api/me", json={"worker": "volunteer-b1"}).json()
ok("points for CRISPR work (15 + 3 guides = 18 each)", me["points"] == 36 and me["results"] == 2)

# ---- tampering
def fresh(worker):
    calm(); c.post("/api/submit-crispr", json={**body, "chromosomes": "chr15"}, headers=RK)
    return c.post("/api/claim", json={"worker": worker, "vram_gb": 0, "engines": ["crispr"]}).json()["job"]
def zipof(hits_text, extra=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("hits.tsv", hits_text)
        for k, v in (extra or {}).items(): z.writestr(k, v)
    return b.getvalue()
def post(wid, jid, blob, fname="r.zip"): calm(); return c.post("/api/complete", data={"job_id": jid, "worker": wid}, files={"file": (fname, blob)})
hdr = "\t".join(W.HIT_COLS) + "\n"
def attempt(n, blob_fn, codes=(400,)):
    j = fresh(f"cheater-{n:04d}")
    return post(f"cheater-{n:04d}", j["id"], blob_fn()).status_code in codes
ok("wrong header refused", attempt(1, lambda: zipof("nonsense\n")))
ok("invented guide refused", attempt(2, lambda: zipof(hdr + f"zzz\tchr15\t5\t+\t0\t{gA}\tTGG\n")))
ok("mismatch count that does not match the sequence refused", attempt(3, lambda: zipof(hdr + f"gA\tchr15\t5\t+\t0\t{mutate(gA, 3)}\tTGG\n")))
ok("wrong chromosome refused", attempt(4, lambda: zipof(hdr + f"gA\tchr1\t5\t+\t0\t{gA}\tTGG\n")))
ok("extra files refused", attempt(5, lambda: zipof(hdr, {"evil.sh": "x"})))
ok("more mismatches than the job allows refused", attempt(6, lambda: zipof(hdr + f"gA\tchr15\t5\t+\t4\t{mutate(gA, 4)}\tTGG\n")))
ok("not a zip refused", attempt(7, lambda: b"MZ not a zip"))
# disagreement: an honest worker and one that quietly drops a hit -> tie-break -> a third worker decides; only the two that agree are paid
syn2 = c.get("/api/syndromes").json()[1]["name"]
calm(); c.post("/api/submit-crispr", json={**body, "syndrome": syn2, "chromosomes": "chr15"}, headers=RK)
def run_in(wid, tamper=None):
    calm(); job = c.post("/api/claim", json={"worker": wid, "vram_gb": 0, "syndrome": syn2, "engines": ["crispr"]}).json()["job"]
    if tamper:
        real = W.scan_codes; W.scan_codes = lambda codes, spec, chrom: tamper(real(codes, spec, chrom))
    try: W.work_crispr(Arg, wid, job)
    finally:
        if tamper: W.scan_codes = real
who = ("honest-0001", "lazy-00001", "honest-0002")
before = {w: c.post("/api/me", json={"worker": w}).json()["points"] for w in who}
run_in("honest-0001"); run_in("lazy-00001", tamper=lambda rows: rows[:-1])
mid = c.get("/api/jobs?syndrome=" + syn2.replace(" ", "%20")).json()["jobs"][0]["status"]
run_in("honest-0002")
fin = c.get("/api/jobs?syndrome=" + syn2.replace(" ", "%20")).json()["jobs"][0]["status"]
after = {w: c.post("/api/me", json={"worker": w}).json()["points"] for w in who}
ok("dropping a hit makes the runs disagree, then the tie-break decides", mid == "queued" and fin == "done")
ok("the worker that dropped a hit earns nothing; the two that agree earn points", after["lazy-00001"] == before["lazy-00001"] and after["honest-0001"] > before["honest-0001"] and after["honest-0002"] > before["honest-0002"])

# ---- structures: compare_variants (synthetic structures with a known answer)
def cif(coords, plddt):
    L = ["data_x", "loop_", "_atom_site.group_PDB", "_atom_site.id", "_atom_site.type_symbol", "_atom_site.label_atom_id", "_atom_site.label_comp_id",
         "_atom_site.label_asym_id", "_atom_site.label_seq_id", "_atom_site.Cartn_x", "_atom_site.Cartn_y", "_atom_site.Cartn_z", "_atom_site.B_iso_or_equiv"]
    for i, (x, y, z) in enumerate(coords, 1):
        L.append(f"ATOM {i} C CA ALA A {i} {x:.3f} {y:.3f} {z:.3f} {plddt[i-1]:.2f}")
    return "\n".join(L) + "\n#\n"
def helix(n): return [(2.3 * math.cos(i * 100 * math.pi / 180), 2.3 * math.sin(i * 100 * math.pi / 180), 1.5 * i) for i in range(n)]
def rot_z(p, deg):
    a = math.radians(deg); return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a), p[2])
def jitter(coords, s, seed): 
    r = random.Random(seed); return [(x + r.gauss(0, s), y + r.gauss(0, s), z + r.gauss(0, s)) for x, y, z in coords]
def bent(coords):                      # swing the second half sideways around a hinge at residue 30
    hinge = coords[30]; out = list(coords[:30])
    for p in coords[30:]:
        q = (p[0] - hinge[0], p[1] - hinge[1], p[2] - hinge[2]); a = math.radians(50)
        out.append((hinge[0] + q[0], hinge[1] + q[1] * math.cos(a) - q[2] * math.sin(a), hinge[2] + q[1] * math.sin(a) + q[2] * math.cos(a)))
    return out
def boltz_zip(coords, plddt, conf):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x/x_model_0.cif", cif(coords, plddt)); z.writestr("x/confidence_x_model_0.json", json.dumps({"confidence_score": conf, "ptm": .5, "iptm": .5}))
    return b.getvalue()
seq = "MKLVAAGGHKLMNPQRSTVWYMKLVAAGGHKLMNPQRSTVWYMKLVAAGGHKLMNPQRSTVWYMKLVAAGGHK"      # 70 aa
fa = c.post("/api/variants", json={"name": "MAGEL2", "sequence": seq, "changes": "K10W\nM12P"}).json()["fasta"]
calm()
sub = c.post("/api/submit", json={"syndrome": syn, "gene": "MAGEL2", "kind": "variant", "fasta": fa}, headers=RK).json()
vb = sub["batch"]
ok("variant submission is chained to a comparison", sub["added"] == 3 and vb.startswith("variants-"))
calm(); c.post("/api/admin/delete", json={"ids": [j["id"] for j in c.get("/api/jobs?q=fold1").json()["jobs"]]}, headers=H)
base = helix(70)
shapes = {"MAGEL2_wildtype": [base, jitter(base, 0.15, 2)],                                   # two runs of the wild type differ by noise
          "MAGEL2_K10W": [jitter(base, 0.15, 3), jitter(base, 0.15, 4)],                      # same shape, only noise
          "MAGEL2_M12P": [bent(base), jitter(bent(base), 0.15, 5)]}                           # genuinely different
pl = {"MAGEL2_wildtype": [80] * 70, "MAGEL2_K10W": [80] * 70, "MAGEL2_M12P": [60] * 70}
done = 0
for w in ("struct-w-01", "struct-w-02"):
    for _ in range(3):
        calm(); jb = c.post("/api/claim", json={"worker": w, "vram_gb": 24, "syndrome": syn, "engines": ["boltz"]}).json()["job"]
        if not jb or jb["name"] not in shapes: continue
        k = 0 if w == "struct-w-01" else 1
        r = c.post("/api/complete", data={"job_id": jb["id"], "worker": w}, files={"file": ("r.zip", boltz_zip(shapes[jb["name"]][k], pl[jb["name"]], .8 if "wildtype" in jb["name"] else .7))})
        done += r.status_code == 200
        if r.status_code != 200: print("   complete failed", jb["name"], r.status_code, r.text[:120])
ok("six structure results accepted", done == 6)
an2 = [a for a in c.get("/api/analyses").json() if a["analyzer"] == "compare_variants"]
ok("comparison ran by itself", len(an2) == 1 and an2[0]["status"] == "ok")
f2 = c.get(f"/api/analyses/{an2[0]['id']}").json(); r2 = {r["variant"]: r for r in f2["rows"]}
print("   noise", f2["summary"]["noise_rmsd_A"], "threshold", f2["summary"]["threshold_A"], {k: (v["ca_rmsd_A"], v["verdict"]) for k, v in r2.items()})
ok("noise floor measured from the two wild-type runs (~0.2 A)", 0.1 < f2["summary"]["noise_rmsd_A"] < 0.4)
ok("noise-level change is called 'within noise'", r2["MAGEL2_K10W"]["verdict"] == "within noise" and r2["MAGEL2_K10W"]["ca_rmsd_A"] < 0.5)
ok("a bent structure is called 'larger than noise'", r2["MAGEL2_M12P"]["verdict"] == "larger than noise" and r2["MAGEL2_M12P"]["ca_rmsd_A"] > 3)
ok("pLDDT drop reported", r2["MAGEL2_M12P"]["plddt_change"] == -20.0)
top = int(r2["MAGEL2_M12P"]["largest_shifts"].split(":")[0])
ok("worst-moving residues are at the ends, not at the hinge", top <= 10 or top >= 60)
ok("results sorted biggest change first", f2["rows"][0]["variant"] == "MAGEL2_M12P")

# ---- admin
calm()
ok("admin analyze via tunnel refused", c.post("/api/admin/analyze", json={"batch": vb, "analyzer": "compare_variants"}, headers={**H, "cf-connecting-ip": "1.2.3.4"}).status_code == 403)
ok("admin analyze reruns", c.post("/api/admin/analyze", json={"batch": vb, "analyzer": "compare_variants"}, headers=H).status_code == 200 and any(a["batch"] == vb and a["analyzer"] == "compare_variants" for a in c.get("/api/analyses").json()))
ok("admin analyze rejects bad names", c.post("/api/admin/analyze", json={"batch": "../x", "analyzer": "compare_variants"}, headers=H).status_code == 400 and c.post("/api/admin/analyze", json={"batch": vb, "analyzer": "rm"}, headers=H).status_code == 400)
ok("analysis on an empty batch records an error, does not crash", (c.post("/api/admin/analyze", json={"batch": "nothing-here", "analyzer": "rank_guides"}, headers=H), c.get("/api/analyses").json()[0]["status"])[1] == "error")
ok("analysis pages served", b"Analyses" in c.get("/analysis.html").content if c.get("/analysis.html").status_code == 200 else False)
print(f"{sum(res)}/{len(res)} passed")
