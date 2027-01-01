import os, io, sys, json, zipfile, tempfile, random, gzip, pathlib
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234", REPLICAS="2")
sys.path.insert(0, "PROJECT/server"); sys.path.insert(0, "PROJECT/server/static")
from fastapi.testclient import TestClient
import app as A, worker as W, analysis as AN
c = TestClient(A.app); H = {"X-Admin-Token": "a-long-test-token-1234"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ")+n); res.append(bool(cond))
random.seed(11)
def rnd(n): return "".join(random.choice("ACGT") for _ in range(n))
def rc(s): return s[::-1].translate(str.maketrans("ACGT", "TGCA"))
G = rnd(20)
def mut(s, k):
    s = list(s)
    for i in random.sample(range(20), k): s[i] = random.choice([x for x in "ACGT" if x != s[i]])
    return "".join(s)
g = list(rnd(30000))
def plant(p, s): g[p:p+len(s)] = s
plant(1000, G + "TGG"); plant(3000, mut(G, 1) + "TAG"); plant(5000, mut(G, 2) + "CGA"); plant(7000, rc(mut(G, 3) + "AAG"))
plant(9000, mut(G, 1) + "TCC")        # not a PAM at all
chrom = "".join(g)
# ---- worker scan
def scan(alt):
    spec = {"system": "SpCas9", "guides": [{"id": "g1", "spacer": G}], "max_mismatches": 3, **({"alt_pams": True} if alt else {})}
    codes = W.load_chrom_from_str(chrom) if hasattr(W, "load_chrom_from_str") else None
    if codes is None:
        td = pathlib.Path(tempfile.mkdtemp()); p = td / "chr15.fa.gz"
        with gzip.open(p, "wt") as f: f.write(">c\n" + "\n".join(chrom[i:i+60] for i in range(0, len(chrom), 60)) + "\n")
        codes = W.load_chrom(p)
    return W.scan_codes(codes, spec, "chr15")
a, b = scan(False), scan(True)
ok("without alt_pams: only the NGG site", len(a) == 1 and a[0][6] == "TGG")
ok("with alt_pams: NGG, NAG and NGA sites all found, on both strands", sorted(r[6] for r in b) == sorted(["TGG", "TAG", "CGA", "AAG"]) or sorted(r[6] for r in b) == sorted(["TGG", "TAG", "CGA", "CTT"]))
ok("the NGG hit is unchanged by the option", [r for r in b if r[6] == "TGG"] == a)
ok("a non-PAM is never reported", not any(r[2] == 9001 for r in b))
# ---- spec checks
base = {"task": "offtarget", "system": "SpCas9", "guides": [{"id": "g1", "spacer": G}], "max_mismatches": 3, "genome": "hg38", "chrom": "chr15"}
ok("server accepts alt_pams true", A.validate_crispr(json.dumps({**base, "alt_pams": True})) == 1)
for bad, why in (({**base, "alt_pams": False}, "false"), ({**base, "alt_pams": 1}, "number"), ({**base, "alt_pams": True, "extra": 1}, "extra key")):
    try: A.validate_crispr(json.dumps(bad)); ok("server refuses alt_pams " + why, False)
    except ValueError: ok("server refuses alt_pams " + why, True)
ok("worker accepts alt_pams true", W.check_crispr(json.dumps({**base, "alt_pams": True}))["alt_pams"] is True)
try: W.check_crispr(json.dumps({**base, "alt_pams": "yes"})); ok("worker refuses alt_pams 'yes'", False)
except ValueError: ok("worker refuses alt_pams 'yes'", True)
# ---- old helpers never get alt-PAM jobs
def add(name, spec): c.post("/api/jobs", json=[{"name": name, "syndrome": "S", "yaml": json.dumps(spec), "engine": "crispr"}], headers=H)
add("alt job", {**base, "alt_pams": True})
old = c.post("/api/claim", json={"worker": "worker-OLD1", "engines": ["crispr"]}).json()["job"]
ok("old helper (no caps) is not given the alt-PAM job", old is None)
new = c.post("/api/claim", json={"worker": "worker-NEW1", "engines": ["crispr"], "caps": ["altpam"]}).json()["job"]
ok("updated helper gets it", new is not None and json.loads(new["yaml"]).get("alt_pams") is True)
add("plain job", base)
old = c.post("/api/claim", json={"worker": "worker-OLD1", "engines": ["crispr"]}).json()["job"]
ok("old helper still gets ordinary jobs", old is not None and "alt_pams" not in json.loads(old["yaml"]))
# ---- result check: PAM must be NGG/NAG/NGA on an alt job, and any 3 letters on a plain job as before
def hits(rows):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("hits.tsv", "\n".join(["\t".join(A.HIT_COLS)] + ["\t".join(map(str, r)) for r in rows]) + "\n")
    b.seek(0); return b
def insp(spec, rows):
    p = d + "/x.zip"; open(p, "wb").write(hits(rows).getvalue()); return A.inspect_crispr_zip(p, spec)
spec = {**base, "alt_pams": True}
r1 = ("g1", "chr15", 100, "+", 0, G, "TAG")
ok("alt job: NAG hit accepted", insp(spec, [r1])["n_hits"] == 1)
try: insp(spec, [("g1", "chr15", 100, "+", 0, G, "TCC")]); ok("alt job: non-PAM hit refused", False)
except ValueError: ok("alt job: non-PAM hit refused", True)
# ---- triage
row = AN.guide_row("g", G, "SpCas9", [1, 0, 0, 3, 0], True, "24 of 24", [0, 0, 1, 2, 0])
ok("better + weak site within 2 mismatches -> caution", row["triage"] == "caution" and row["alt_pam_sites_2_mismatch"] == 1)
row = AN.guide_row("g", G, "SpCas9", [1, 0, 0, 3, 0], True, "24 of 24", [0, 0, 0, 5, 0])
ok("weak sites only at 3 mismatches do not change the label", row["triage"] == "better")
row = AN.guide_row("g", G, "SpCas9", [1, 0, 0, 3, 0], True, "24 of 24", [0, 3, 0, 0, 0])
ok("weak 1-mismatch site never makes 'avoid'", row["triage"] == "caution")
row = AN.guide_row("g", G, "SpCas9", [1, 0, 0, 3, 0], True, "24 of 24")
ok("not searched: label unchanged and columns blank", row["triage"] == "better" and row["alt_pam_sites_1_mismatch"] == "")
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
