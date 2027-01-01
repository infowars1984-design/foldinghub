import sys
sys.path.insert(0, "PROJECT/server")
import analysis as A
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
SP = "ATTGACGTTGGAATCTCGTG"
def rc(x): return x.translate(str.maketrans("ACGT", "TGCA"))[::-1]
def fake(chrom, a, b):            # a tiny fake genome: the + strand holds SP then TGG starting at 1000
    g = {1000: SP + "ATGG"}       # SP(20) A TGG -> site = SP + "ATG"?  keep exact: site is 23 bases
    site = SP + "TGG"             # spacer + N + GG -> positions 1000..1022
    seq = ("C" * 999 + site + "C" * 1000)
    return seq[a - 1:b]
plus = {"position_GRCh38": 1000, "chrom": "chr1", "strand": "+", "spacer": SP, "system": "SpCas9"}
ok("plus strand confirmed", A.genome_check(plus, fake) == "confirmed")
# minus strand: the + strand holds rc(site) starting at 2000
def fake2(chrom, a, b):
    site = SP + "TGG"
    seq = "C" * 2000 + rc(site) + "C" * 1000
    return seq[a - 1:b]
minus = {"position_GRCh38": 2001, "chrom": "chr1", "strand": "-", "spacer": SP, "system": "SpCas9"}
ok("minus strand confirmed", A.genome_check(minus, fake2) == "confirmed")
ok("wrong position is a mismatch", A.genome_check(dict(plus, position_GRCh38=1005), fake).startswith("MISMATCH"))
ok("wrong strand is a mismatch", A.genome_check(dict(plus, strand="-"), fake).startswith("MISMATCH"))
def nopam(chrom, a, b):
    seq = "C" * 999 + SP + "TAA" + "C" * 1000
    return seq[a - 1:b]
ok("missing PAM is a mismatch", "PAM" in A.genome_check(plus, nopam))
ok("no position -> not checked", A.genome_check({"position_GRCh38": "", "chrom": "", "strand": "", "spacer": SP}, fake).startswith("not checked"))
def down(*a): raise OSError("network down")
rows = [dict(plus) for _ in range(5)]
calls = []
def counting(*a): calls.append(1); raise OSError("down")
out = A.add_genome_check(rows, counting)
ok("stops after the first failed lookup", len(calls) == 1 and out["checked"] == 0 and rows[4]["genome_check"] == "not checked: Ensembl unreachable")
rows = [dict(plus), dict(plus, position_GRCh38=1005), dict(plus, position_GRCh38="")]
out = A.add_genome_check(rows, fake)
ok("counts", out == {"checked": 2, "confirmed": 1, "mismatch": 1})
other = {"position_GRCh38": 1000, "chrom": "chr1", "strand": "+", "spacer": SP, "system": "Cas12a"}
ok("other systems: guide found, PAM not checked", A.genome_check(other, fake).startswith("confirmed (guide found"))
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
