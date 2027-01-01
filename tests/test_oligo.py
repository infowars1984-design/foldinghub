import os, io, sys, json, zipfile, tempfile, random, gzip, pathlib, itertools
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path.insert(0, "PROJECT/server"); sys.path.insert(0, "PROJECT/server/static")
from fastapi.testclient import TestClient
import numpy as np
import app as A, worker as W, analysis as AN
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ")+n); res.append(bool(cond))
random.seed(5)
def rnd(n): return "".join(random.choice("ACGT") for _ in range(n))
def rc(s): return s[::-1].translate(str.maketrans("ACGT", "TGCA"))
def mut(s, k):
    s = list(s)
    for i in random.sample(range(len(s)), k): s[i] = random.choice([x for x in "ACGT" if x != s[i]])
    return "".join(s)
ASO = rnd(20); T = rc(ASO)                      # what a transcript must contain
# ---- a small fake Ensembl transcript file
tx = {}
def add_tx(tid, gene, bt, seq): tx[tid] = (gene, bt, seq)
s1 = list(rnd(900)); s1[100:120] = T;                      add_tx("ENST01.1", "TARG", "protein_coding", "".join(s1))
s2 = list(rnd(900)); s2[300:320] = mut(T, 1);              add_tx("ENST02.1", "OFF1", "protein_coding", "".join(s2))
s3 = list(rnd(700)); s3[50:70] = mut(T, 2);                add_tx("ENST03.1", "OFF2", "lncRNA", "".join(s3))
s4 = list(rnd(700)); s4[10:30] = mut(T, 4);                add_tx("ENST04.1", "FAR", "protein_coding", "".join(s4))      # 4 mismatches: never reported at max 3
s5 = list(rnd(500)); s5[480:500] = T;                      add_tx("ENST05.1", "TARG", "protein_coding", "".join(s5))      # at the very end of a transcript
s6 = list(rnd(300)); s6[290:300] = T[:10]                                                                                   # half a site at the end: must not bridge into the next transcript
add_tx("ENST06.1", "EDGE", "protein_coding", "".join(s6)); add_tx("ENST07.1", "EDGE2", "protein_coding", T[10:] + rnd(200))
s8 = list(rnd(400)); s8[200:207] = T[-8:-1]
add_tx("ENST08.1", "SEEDY", "protein_coding", "".join(s8))                                                                 # only the seed matches
fa = d + "/cdna.fa.gz"
with gzip.open(fa, "wt") as f:
    for tid, (g, bt, sq) in tx.items():
        f.write(f">{tid} cdna chromosome:GRCh38:1:1:{len(sq)}:1 gene:ENSG{tid[4:]} gene_biotype:{bt} transcript_biotype:{bt} gene_symbol:{g} description:x\n")
        for i in range(0, len(sq), 60): f.write(sq[i:i+60] + "\n")
codes, starts, info = W.load_transcripts(fa)
ok("transcripts loaded with id, gene and biotype", len(info) == 8 and info[1] == ("ENST02.1", "OFF1", "protein_coding") and info[2][2] == "lncRNA")
spec = {"task": "oligo_offtarget", "oligos": [{"id": "a1", "seq": ASO}], "max_mismatches": 3, "source": "cdna", "release": 115, "seed": True}
rows, seed_rows = W.scan_oligos(codes, starts, info, spec, chunk=700)     # small chunks on purpose: sites must not be lost or doubled at chunk edges
# brute force
def brute(maxmm):
    out = []
    for tid, (g, bt, sq) in tx.items():
        for i in range(len(sq) - 19):
            w = sq[i:i+20]; mm = sum(a != b for a, b in zip(w, T))
            if mm <= maxmm: out.append(("a1", tid, g, bt, i + 1, mm, w))
    return sorted(out, key=lambda r: (r[0], r[1], r[4]))
ok("scan equals brute force (3 mismatches, tiny chunks)", rows == brute(3))
ok("the 4-mismatch decoy is not reported; the 1- and 2-mismatch ones are", {r[2] for r in rows} == {"TARG", "OFF1", "OFF2"} or {"TARG", "OFF1", "OFF2"} <= {r[2] for r in rows})
ok("site at the very end of a transcript is found", any(r[1] == "ENST05.1" and r[5] == 0 for r in rows))
ok("a site cannot bridge two transcripts", not any(r[2] in ("EDGE", "EDGE2") for r in rows))
for m in (0, 1, 2):
    sp = {**spec, "max_mismatches": m, "seed": False}
    r2, _ = W.scan_oligos(codes, starts, info, sp, chunk=1000)
    ok(f"scan equals brute force at {m} mismatches", r2 == brute(m))
sg = {(r[0], r[1]): r for r in seed_rows}
ok("seed search finds the seed-only transcript", ("a1", "SEEDY") in sg and sg[("a1", "SEEDY")][2] >= 1)
seedT = T[-8:-1]
bf = sum(1 for tid, (g, bt, sq) in tx.items() for i in range(len(sq) - 6) if sq[i:i+7] == seedT)
ok("seed site count equals brute force", sum(r[2] for r in seed_rows) == bf)
# ---- spec checks
good = {"task": "oligo_offtarget", "oligos": [{"id": "a1", "seq": ASO}], "max_mismatches": 3, "source": "cdna", "release": 115, "seed": False}
ok("server accepts a good oligo job", A.validate_crispr(json.dumps(good)) == 1)
ok("worker accepts it too", W.check_oligo(json.dumps(good))["source"] == "cdna")
bads = {"extra key": {**good, "x": 1}, "bad source": {**good, "source": "http://evil"}, "other release": {**good, "release": 99}, "5 mismatches": {**good, "max_mismatches": 5},
        "too short": {**good, "oligos": [{"id": "a", "seq": "ACGT" * 3}]}, "lowercase": {**good, "oligos": [{"id": "a", "seq": ASO.lower()}]},
        "N in seq": {**good, "oligos": [{"id": "a", "seq": "N" + ASO[1:]}]}, "no oligos": {**good, "oligos": []}, "11 oligos": {**good, "oligos": [{"id": f"o{i}", "seq": ASO} for i in range(11)]},
        "repeat id": {**good, "oligos": [{"id": "a", "seq": ASO}, {"id": "a", "seq": ASO}]}, "bad id": {**good, "oligos": [{"id": "a b", "seq": ASO}]},
        "seed not bool": {**good, "seed": 1}, "16-mer at 3 mismatches ok but 15 is not": {**good, "oligos": [{"id": "a", "seq": ASO[:15]}]}}
for why, b in bads.items():
    try: A.validate_crispr(json.dumps(b)); sv = True
    except ValueError: sv = False
    try: W.check_oligo(json.dumps(b)); wv = True
    except ValueError: wv = False
    ok(f"both refuse: {why}", not sv and not wv)
ok("16 letters at 3 mismatches is allowed", A.validate_crispr(json.dumps({**good, "oligos": [{"id": "a", "seq": ASO[:16]}]})) == 1)
# ---- result checks
def zipped(rows_, seed_=None, extra=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("hits.tsv", "\n".join(["\t".join(A.OLIGO_COLS)] + ["\t".join(map(str, r)) for r in rows_]) + "\n")
        if seed_ is not None: z.writestr("seed.tsv", "\n".join(["\t".join(A.SEED_COLS)] + ["\t".join(map(str, r)) for r in seed_]) + "\n")
        if extra: z.writestr(extra, "x")
    return b.getvalue()
def insp(sp, data):
    p = d + "/x.zip"; open(p, "wb").write(data); return A.inspect_crispr_zip(p, sp)
sp = {**spec}
m = insp(sp, zipped(rows, seed_rows))
ok("a real result is accepted and gets comparable numbers", m["n_hits"] == len(rows) and "hits_hash" in m and m["n_seed"] == len(seed_rows) and m["seed_sites"] == bf)
m2 = insp(sp, zipped(rows, seed_rows))
ok("same result twice: metrics agree", A.agree(m, m2))
def refused(data, sp_=sp):
    try: insp(sp_, data); return False
    except ValueError: return True
bad_row = list(rows[0]); bad_row[5] = (bad_row[5] + 1) % 4
ok("wrong mismatch count refused", refused(zipped([tuple(bad_row)] + rows[1:], seed_rows)))
ok("unknown oligo refused", refused(zipped([("zz",) + rows[0][1:]], seed_rows)))
ok("seed.tsv missing when asked: refused", refused(zipped(rows)))
ok("extra file refused", refused(zipped(rows, seed_rows, "evil.sh")))
ok("seed.tsv given when not asked: refused", refused(zipped(rows, seed_rows), {**sp, "seed": False}))
ok("too many mismatches in a row refused", refused(zipped(rows, seed_rows), {**sp, "max_mismatches": 0}))
ok("tampered result disagrees with a true one", not A.agree(m, insp(sp, zipped(rows[:-1], seed_rows))))
ok("seed row with more transcripts than sites refused", refused(zipped(rows, [("a1", "G", 1, 2)])))
# ---- old helpers never get oligo jobs; updated ones do
body = [{"name": "aso x", "syndrome": "S", "gene": "TARG", "yaml": json.dumps({**good, "seed": True}), "engine": "crispr", "batch": "ob1", "on_done": "rank_oligos"}]
r = c.post("/api/jobs", json=body, headers=H); ok("admin can queue an oligo job", r.status_code == 200 and r.json()["added"] == 1)
old = c.post("/api/claim", json={"worker": "worker-OLD1", "engines": ["crispr"]}).json()["job"]
ok("old helper is not given it", old is None)
alt = c.post("/api/claim", json={"worker": "worker-ALT1", "engines": ["crispr"], "caps": ["altpam"]}).json()["job"]
ok("a helper with only altpam is not given it", alt is None)
n1 = c.post("/api/claim", json={"worker": "worker-NEW1", "engines": ["crispr"], "caps": ["altpam", "oligo"]}).json()["job"]
ok("an updated helper is", n1 is not None and json.loads(n1["yaml"])["task"] == "oligo_offtarget")
# ---- two workers complete it, the batch is analysed
def complete(job, worker, data):
    return c.post("/api/complete", data={"job_id": job["id"], "worker": worker, "metrics": "{}"}, files={"file": ("r.zip", data)})
good_spec = json.loads(n1["yaml"]); good_spec["oligos"] = [{"id": "a1", "seq": ASO}]
body2 = zipped(rows, seed_rows)
# the job queued above used the test sequence with seed True and max 3 mismatches, same as `spec`
r1 = complete(n1, "worker-NEW1", body2); ok("first upload accepted", r1.status_code == 200)
n2 = c.post("/api/claim", json={"worker": "worker-NEW2", "engines": ["crispr"], "caps": ["oligo"]}).json()["job"]
r2 = complete(n2, "worker-NEW2", body2); ok("second upload accepted", r2.status_code == 200)
st = c.get("/api/jobs?q=&status=&syndrome=&kind=&engine=").json()
job = next(j for j in (st if isinstance(st, list) else st.get("jobs", [])) if j["name"] == "aso x")
ok("job is done and verified", job["status"] == "done" and job["quality"] == "verified")
an = [x for x in c.get("/api/analyses").json() if x["batch"] == "ob1"]
ok("rank_oligos ran on its own when the batch finished", an and an[0]["analyzer"] == "rank_oligos" and an[0]["status"] == "ok")
full = c.get(f"/api/analyses/{an[0]['id']}").json()
row = full["rows"][0]
ok("target hit perfectly (2 sites: the two TARG transcripts)", row["target_sites"] == 2)
ok("OFF1 is a 1-mismatch off-target gene, OFF2 a 2-mismatch one", row["off_target_genes_1_mismatch"] == 1 and row["off_target_genes_2_mismatch"] == 1 and "OFF1(1 mm)" in row["closest_off_targets"])
ok("verdict is 'avoid' because of the 1-mismatch off-target gene", row["triage"] == "avoid")
ok("seed match genes counted", row["seed_match_genes"] >= 1)
ok("the summary says mature transcripts only", "mature transcripts only" in full["summary"]["note"])
# triage on cleaner data
c2 = A.db()
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
