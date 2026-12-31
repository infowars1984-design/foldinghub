#!/usr/bin/env python3
"""Checks predictions against ClinVar: do variants labelled pathogenic score differently from variants labelled benign?

Inputs (all CSV):
  --details    the _details.csv from clinvar_variants.py (columns change, kind, clinvar_class). Must include both pathogenic and benign
               variants: run clinvar_variants.py with --classes pathogenic,benign (add uncertain to see where they fall).
  --structure  the CSV downloaded from a "Variants compared with wild type" analysis on the site (ca_rmsd_A, plddt_change_near_site, verdict)
  --esm        optional: the CSV from esm_score.py
Writes a short Markdown report (and a per-variant CSV) with, for each predictor, the AUC and a 95% interval from resampling.
AUC 0.5 is a coin flip, 1.0 is perfect. If the interval includes 0.5, the predictor is not shown to be better than chance on this data.

    python validate_variants.py --details clinvar_details.csv --structure analysis.csv --esm esm.csv --out validation

Only missense variants are used: a truncation is expected to be damaging by its nature and says nothing about the predictor.
Caveats are printed in the report. Needs numpy."""
import re, sys, csv, random, argparse, collections
import numpy as np

MISS = re.compile(r"[A-Z]\d+[A-Z]")

def label(cls):
    """1 = pathogenic or likely pathogenic, 0 = benign or likely benign, None = uncertain, conflicting or mixed."""
    c = cls.strip().lower()
    if "uncertain" in c or "conflict" in c or ("pathogenic" in c and "benign" in c):
        return None
    return 1 if "pathogenic" in c else 0 if "benign" in c else None

def auc(pos, neg):
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    return float(((pos[:, None] > neg[None, :]) + 0.5 * (pos[:, None] == neg[None, :])).mean())

def auc_ci(pos, neg, n=1000, seed=1):
    rnd = np.random.default_rng(seed); pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    vals = [auc(rnd.choice(pos, len(pos)), rnd.choice(neg, len(neg))) for _ in range(n)]
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))

def short(name):
    m = re.search(r"([A-Z]\d+[A-Z])$", name.strip()); return m.group(1) if m else name.strip()

def judge(pos, neg, name, higher_is_damaging):
    """Returns a report line and a dict of numbers for one predictor."""
    if len(pos) < 5 or len(neg) < 5:
        return {"predictor": name, "n_pathogenic": len(pos), "n_benign": len(neg), "auc": None, "verdict": "too few variants with this score (need at least 5 pathogenic and 5 benign)"}
    sgn = 1 if higher_is_damaging else -1
    p = [sgn * x for x in pos]; n = [sgn * x for x in neg]
    a = auc(p, n); lo, hi = auc_ci(p, n)
    v = ("better than chance on this data" if lo > 0.5 else "WORSE than chance on this data (check the sign)" if hi < 0.5 else "NOT shown to be better than chance: the interval includes 0.5")
    return {"predictor": name, "n_pathogenic": len(pos), "n_benign": len(neg), "auc": round(a, 2), "ci_low": round(lo, 2), "ci_high": round(hi, 2), "verdict": v}

def run(details, structure, esm):
    lab = {}
    for r in details:
        if r.get("kind", "missense") == "missense" and MISS.fullmatch(r["change"]):
            lab[r["change"]] = (label(r["clinvar_class"]), r["clinvar_class"])
    table = {c: {"change": c, "clinvar": cls, "label": l} for c, (l, cls) in lab.items()}
    for r in structure:
        c = short(r["variant"])
        if c in table and r.get("ca_rmsd_A") not in (None, ""):
            table[c]["ca_rmsd_A"] = float(r["ca_rmsd_A"]); table[c]["structure_verdict"] = r.get("verdict", "")
            if r.get("plddt_change_near_site") not in (None, ""): table[c]["abs_plddt_change"] = abs(float(r["plddt_change_near_site"]))
    for r in esm or []:
        c = r["change"].strip()
        if c in table and r.get("esm_delta") not in (None, ""): table[c]["esm_delta"] = float(r["esm_delta"])
    rows = list(table.values()); out = []
    def split(key):
        return [x[key] for x in rows if x["label"] == 1 and key in x], [x[key] for x in rows if x["label"] == 0 and key in x]
    out.append(judge(*split("ca_rmsd_A"), "structure change (CA RMSD, larger = more damaging)", True))
    out.append(judge(*split("abs_plddt_change"), "confidence change near the site (larger = more damaging)", True))
    if esm is not None:
        out.append(judge(*split("esm_delta"), "ESM-2 language model score (more negative = more damaging)", False))
    flagged = [x for x in rows if x["label"] == 1 and "structure_verdict" in x]
    seen = [x for x in flagged if x["structure_verdict"] == "larger than noise"]
    blind = [x["change"] for x in flagged if x["structure_verdict"] != "larger than noise"]
    benflag = [x for x in rows if x["label"] == 0 and x.get("structure_verdict") == "larger than noise"]
    nben = sum(1 for x in rows if x["label"] == 0 and "structure_verdict" in x)
    return rows, out, {"pathogenic_seen": len(seen), "pathogenic_total": len(flagged), "benign_flagged": len(benflag), "benign_total": nben, "blind": blind,
                       "uncertain": sum(1 for x in rows if x["label"] is None)}

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--details", required=True); ap.add_argument("--structure", required=True); ap.add_argument("--esm"); ap.add_argument("--out", default="validation")
    a = ap.parse_args()
    rows, res, extra = run(list(csv.DictReader(open(a.details))), list(csv.DictReader(open(a.structure))), list(csv.DictReader(open(a.esm))) if a.esm else None)
    cols = ["change", "clinvar", "label", "ca_rmsd_A", "abs_plddt_change", "structure_verdict", "esm_delta"]
    with open(a.out + "_variants.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    L = ["# Checking predictions against ClinVar", "", "Only single amino-acid (missense) variants are used. AUC 0.5 is a coin flip; 1.0 is perfect. The interval comes from resampling the variants 1000 times.", "",
         "| predictor | pathogenic | benign | AUC | 95% interval | result |", "|---|---|---|---|---|---|"]
    for r in res:
        L.append(f"| {r['predictor']} | {r['n_pathogenic']} | {r['n_benign']} | {r['auc'] if r['auc'] is not None else '-'} | " + (f"{r['ci_low']} to {r['ci_high']}" if r["auc"] is not None else "-") + f" | {r['verdict']} |")
    L += ["", f"**Structure method, simple rule.** The site marks a variant 'larger than noise' when its predicted shape change beats run-to-run noise. This flagged {extra['pathogenic_seen']} of {extra['pathogenic_total']} pathogenic variants and {extra['benign_flagged']} of {extra['benign_total']} benign ones.",
          f"Pathogenic variants it did not flag: {', '.join(extra['blind'][:40]) or 'none'}" + (" ..." if len(extra["blind"]) > 40 else "") + ".", f"Variants with uncertain or conflicting ClinVar class are left out of every AUC: {extra['uncertain']}.", "",
          "## Read this before believing a number",
          "- ClinVar labels are submissions by labs, some from computer predictions themselves, and benign variants are fewer and often easier. A good score here is encouraging, not proof.",
          "- Structure prediction measures how the folded shape changes. Many harmful changes do not change the shape, and much of a protein like MAGEL2 is intrinsically disordered, where predicted structures are unreliable.",
          "- A language-model score may have seen ClinVar-like sequences in training. If you compare it with other published predictors (AlphaMissense, for example), use variants those tools did not train on.",
          "- With few variants the interval is wide. Report the interval, not just the AUC.", "- None of this says anything about an individual person."]
    open(a.out + ".md", "w").write("\n".join(L) + "\n"); print("\n".join(L[:12])); print(f"\nWrote {a.out}.md and {a.out}_variants.csv")

if __name__ == "__main__":
    main()
