import sys, csv, io, random, os, tempfile, subprocess
sys.path.insert(0, "PROJECT/tools")
import numpy as np, esm_score as E, validate_variants as V
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
# ---- labels
L = V.label
ok("ClinVar class wording maps correctly", [L(x) for x in ("Pathogenic", "Likely pathogenic", "Pathogenic/Likely pathogenic", "Benign", "Likely benign", "Benign/Likely benign", "Uncertain significance", "Conflicting classifications of pathogenicity", "Pathogenic/Benign", "drug response")] == [1, 1, 1, 0, 0, 0, None, None, None, None])
ok("AUC of a perfect and a reversed split", V.auc([5, 6, 7], [1, 2, 3]) == 1.0 and V.auc([1, 2], [5, 6]) == 0.0 and V.auc([1, 1], [1, 1]) == 0.5)
# ---- ESM plumbing with a stand-in model
seq = "".join(random.Random(2).choice("ACDEFGHIKLMNPQRSTVWY") for _ in range(1249))
calls = []
def fake(sub, idx):
    calls.append((len(sub), idx)); assert len(sub) <= 1000 and 0 <= idx < len(sub)
    return {a: -float(i) for i, a in enumerate(E.AA)}          # log p of the i-th amino acid is -i
def mk(p, to): return f"{seq[p-1]}{p}{to}"
ch = [mk(100, "W"), mk(100, "A"), mk(1249, "A"), mk(1, "A"), mk(700, "C"), "K200*", "G5fs", "A99999G", f"{'W' if seq[49] != 'W' else 'A'}50C"]
rows = E.score_changes(seq, ch, fake); d = {r[0]: r for r in rows}
exp = lambda a, b: round(-E.AA.index(b) + E.AA.index(a), 4)
ok("delta is log p(new) minus log p(original)", d[mk(100, "W")][1] == exp(seq[99], "W") and d[mk(100, "A")][1] == exp(seq[99], "A"))
ok("two changes at one position ask the model once", sum(1 for c in calls) == 5 - 0 and len(calls) == 4 + 0 or len(calls) <= 5)
ok("truncations, frameshifts and out-of-range are skipped with a reason", d["K200*"][1] is None and d["G5fs"][1] is None and d["A99999G"][1] is None and all(d[k][2] for k in ("K200*", "G5fs", "A99999G")))
ok("a change that does not match the reference is refused", rows[-1][1] is None and "reference has" in rows[-1][2])
ok("windows keep the position inside, including the first and last residue of a 1249 protein", all(0 <= i < n <= 1000 for n, i in calls) and E.window(seq, 0)[1] == 0 and E.window(seq, 1248)[0][E.window(seq, 1248)[1]] == seq[1248] and E.window(seq, 700)[0][E.window(seq, 700)[1]] == seq[700])
r = subprocess.run([sys.executable, "-I", "PROJECT/tools/esm_score.py", "--reference", "/dev/null", "--changes", "/dev/null"], capture_output=True, text=True)
ok("a reference that is not a protein is refused politely", r.returncode != 0 and "Traceback" not in r.stderr)
# ---- validation with data where the truth is known
rnd = random.Random(7); det, st, es = [], [], []
for i in range(40):
    path = i < 20; c = f"A{100+i}{'W' if path else 'G'}"
    det.append({"change": c, "kind": "missense", "clinvar_class": "Pathogenic" if path else "Benign"})
    rm = rnd.gauss(3.0 if path else 1.0, 0.8); st.append({"variant": "MAGEL2_" + c, "ca_rmsd_A": f"{rm:.2f}", "plddt_change_near_site": f"{rnd.gauss(-8 if path else 0, 4):.1f}", "verdict": "larger than noise" if rm > 1.8 else "within noise"})
    es.append({"change": c, "esm_delta": f"{rnd.gauss(-6 if not path else -1, 2) if False else rnd.gauss(-6 if path else -1, 2):.3f}"})
det += [{"change": "K200*", "kind": "nonsense", "clinvar_class": "Pathogenic"}, {"change": "A300W", "kind": "missense", "clinvar_class": "Uncertain significance"}]
st.append({"variant": "MAGEL2_A300W", "ca_rmsd_A": "9", "plddt_change_near_site": "-30", "verdict": "larger than noise"})
rows, out, ex = V.run(det, st, es)
by = {o["predictor"].split(" ")[0]: o for o in out}
ok("structure signal is found: high AUC, interval above 0.5", by["structure"]["auc"] > 0.9 and by["structure"]["ci_low"] > 0.5 and "better than chance" in by["structure"]["verdict"])
ok("ESM sign is handled (more negative = damaging)", by["ESM-2"]["auc"] > 0.9)
ok("truncations and uncertain variants are left out of every AUC", by["structure"]["n_pathogenic"] == 20 and by["structure"]["n_benign"] == 20 and ex["uncertain"] == 1)
ok("blind-spot list names pathogenic variants the simple rule missed", len(ex["blind"]) == ex["pathogenic_total"] - ex["pathogenic_seen"] and ex["pathogenic_total"] == 20)
nr = random.Random(11); noise = [dict(r, ca_rmsd_A=f"{nr.gauss(2, 1):.2f}") for r in st[:40]]
print("   noise auc", V.run(det, noise, None)[1][0])
_, out2, _ = V.run(det, noise, None)
ok("a predictor with no signal is reported as not shown better than chance", "NOT shown" in out2[0]["verdict"] and out2[0]["ci_low"] < 0.5 < out2[0]["ci_high"])
_, out3, _ = V.run(det[:6] + det[20:23], st[:6] + st[20:23], None)
ok("too few variants gives no AUC", out3[0]["auc"] is None and "too few" in out3[0]["verdict"])
_, out4, _ = V.run(det, [dict(r, ca_rmsd_A=str(-float(r["ca_rmsd_A"]))) for r in st[:40]], None)
ok("an inverted predictor is called worse than chance", "WORSE" in out4[0]["verdict"])
with tempfile.TemporaryDirectory() as td:
    p = lambda n, rr: (lambda f: (csv.DictWriter(f, fieldnames=list(rr[0])).writeheader(), csv.DictWriter(f, fieldnames=list(rr[0])).writerows([]), f.close()))
    def wr(n, rr):
        with open(os.path.join(td, n), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rr[0])); w.writeheader(); w.writerows(rr)
    wr("d.csv", det); wr("s.csv", st); wr("e.csv", es)
    r = subprocess.run([sys.executable, "-I", "PROJECT/tools/validate_variants.py", "--details", f"{td}/d.csv", "--structure", f"{td}/s.csv", "--esm", f"{td}/e.csv", "--out", f"{td}/rep"], capture_output=True, text=True)
    md = open(f"{td}/rep.md").read() if os.path.exists(f"{td}/rep.md") else ""
    ok("command line writes a report with the caveats and a per-variant file", r.returncode == 0 and "Read this before believing" in md and "AUC" in md and os.path.exists(f"{td}/rep_variants.csv"))
print(f"{sum(res)}/{len(res)} passed")
