import sys, os, gzip, random, tempfile, pathlib, json
sys.path.insert(0, "PROJECT/server/static")
import worker as W
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
random.seed(5)
def rc(s): return s[::-1].translate(str.maketrans("ACGTN", "TGCAN"))
def rnd(n): return "".join(random.choice("ACGT") for _ in range(n))
def mutate(s, k):
    s = list(s)
    for i in random.sample(range(len(s)), k): s[i] = random.choice([c for c in "ACGT" if c != s[i]])
    return "".join(s)
# a small "chromosome": random DNA with planted near-matches on both strands, some N, soft-masked lowercase, wrapped at 60
guides = [rnd(20) for _ in range(3)]
g = list(rnd(60000))
def plant(pos, seq): g[pos:pos + len(seq)] = seq
plant(1000, guides[0] + "TGG")                       # perfect, + strand
plant(5000, mutate(guides[0], 2) + "AGG")            # 2 mismatches
plant(9000, rc(mutate(guides[1], 3) + "CGG"))        # 3 mismatches, - strand
plant(20000, rc(guides[2] + "GGG"))                  # perfect, - strand
plant(30000, mutate(guides[0], 4) + "CAG")           # bad PAM: must NOT be found
plant(40000, guides[1][:10] + "NNNN" + guides[1][14:] + "TGG")   # contains N: must not be found
plant(0, guides[2] + "AGG")                          # at the very start of the sequence
plant(len(g) - 23, guides[1] + "CGG")                # at the very end
chrom = "".join(g)
td = pathlib.Path(tempfile.mkdtemp())
fa = ">chrTest some description\n" + "\n".join(chrom[i:i+60].lower() if (i // 60) % 3 == 0 else chrom[i:i+60] for i in range(0, len(chrom), 60)) + "\n"
with gzip.open(td / "chr15.fa.gz", "wt") as f: f.write(fa)
codes = W.load_chrom(td / "chr15.fa.gz")
ok("FASTA loaded: header, line ends and lowercase handled", len(codes) == len(chrom) and "".join("ACGTN"[c] for c in codes) == chrom)

def brute(chrom, guides, k):                          # independent, plain-string implementation for NGG
    out = []
    for strand, s in (("+", chrom), ("-", rc(chrom))):
        for i in range(len(s) - 22):
            pam = s[i + 20:i + 23]
            if pam[1:] != "GG" or "N" in s[i:i + 23]: continue
            for gid, sp in guides:
                mm = sum(a != b for a, b in zip(s[i:i + 20], sp))
                if mm <= k:
                    start = i + 1 if strand == "+" else len(chrom) - (i + 20) + 1
                    out.append((gid, "chr15", start, strand, mm, s[i:i + 20], pam))
    return sorted(out, key=lambda r: (r[0], r[2], r[3]))
G = [{"id": f"g{i}", "spacer": s} for i, s in enumerate(guides)]
for k in (0, 2, 4):
    spec = {"task": "offtarget", "system": "SpCas9", "guides": G, "max_mismatches": k, "genome": "hg38", "chrom": "chr15"}
    got = W.scan_codes(codes, spec, "chr15"); exp = brute(chrom, [(x["id"], x["spacer"]) for x in G], k)
    ok(f"scanner equals brute force at {k} mismatches ({len(exp)} hits)", got == exp and len(exp) > 0)
spec = {"task": "offtarget", "system": "SpCas9", "guides": G, "max_mismatches": 4, "genome": "hg38", "chrom": "chr15"}
hits = {(r[0], r[2], r[3], r[4]) for r in W.scan_codes(codes, spec, "chr15")}
ok("planted + strand perfect site found at 1001", ("g0", 1001, "+", 0) in hits)
# the - strand coordinate: planted rc(guide+PAM) at forward 0-based 20000..20022, spacer occupies forward 20003..20022 -> 1-based start 20004
ok("- strand site reported on forward coordinates (20004)", ("g2", 20004, "-", 0) in hits)
ok("site at the very start and very end are found", ("g2", 1, "+", 0) in hits and ("g1", len(chrom) - 22, "+", 0) in hits)
ok("bad PAM site not reported", not any(h[1] in range(30000, 30025) for h in hits))
ok("window with N not reported", not any(h[1] in range(40000, 40025) for h in hits))
# other systems run and respect PAM shape
for sysn, L in (("SaCas9", 21), ("Cas12a", 20)):
    s2 = {"task": "offtarget", "system": sysn, "guides": [{"id": "x", "spacer": rnd(L)}], "max_mismatches": 4, "genome": "hg38", "chrom": "chr15"}
    r = W.scan_codes(codes, s2, "chr15")
    ok(f"{sysn} runs; every PAM valid", all((len(x[6]) == (6 if sysn == "SaCas9" else 4)) for x in r))
# job checking
good = json.dumps(spec)
ok("check_crispr accepts a normal job", W.check_crispr(good)["chrom"] == "chr15")
bad = []
for mod in ({"chrom": "../../etc/passwd"}, {"genome": "http://evil"}, {"max_mismatches": 9}, {"task": "shell"}, {"extra": 1}, {"guides": [{"id": "a b", "spacer": "A" * 20}]}, {"guides": []}):
    d = {**spec, **mod}; 
    try: W.check_crispr(json.dumps(d)); bad.append(mod)
    except ValueError: pass
ok("worker refuses malformed or hostile CRISPR jobs", not bad)
ok("genome file lookup uses cache dir without network", (os.environ.__setitem__("FOLDINGHUB_GENOME_DIR", str(td)) or W.genome_file("hg38", "chr15")).name == "chr15.fa.gz")
print(f"{sum(res)}/{len(res)} passed")
