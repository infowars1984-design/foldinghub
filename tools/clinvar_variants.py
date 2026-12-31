#!/usr/bin/env python3
"""Turn a ClinVar download into a list of protein changes for the variant builder.

Get the file once (it is public, about 400 MB, no login):
  https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/variant_summary.txt.gz
Get the reference protein as a FASTA file (for MAGEL2 look up its UniProt entry and download the FASTA), then:
  python clinvar_variants.py --file variant_summary.txt.gz --gene MAGEL2 --ref magel2.fasta --out magel2_changes.txt
Paste the contents of the output file into the "Changes" box on the Add jobs page.

What it does and does not do:
 - keeps only the gene you name, the genome build GRCh38 rows (so each variant is counted once), and the clinical classes you choose
 - missense (p.Arg100Trp) becomes R100W; nonsense (p.Gln200Ter) becomes Q200*;
   frameshifts (p.Gln666fs) become a truncation that keeps the residues before the change. That ignores the new, wrong tail a real
   frameshift would add, so it is an approximation, and the report says so
 - checks that the residue ClinVar names really is at that position of YOUR reference. If many do not match, you have a different isoform.
 - never reads or writes anything about a person. ClinVar lists public submissions about variants, not patients."""
import argparse, csv, gzip, io, re, sys, collections

AA = {"Ala": "A", "Arg": "R", "Asn": "N", "Asp": "D", "Cys": "C", "Gln": "Q", "Glu": "E", "Gly": "G", "His": "H", "Ile": "I", "Leu": "L", "Lys": "K",
      "Met": "M", "Phe": "F", "Pro": "P", "Ser": "S", "Thr": "T", "Trp": "W", "Tyr": "Y", "Val": "V"}
CLASSES = {"pathogenic": ("pathogenic", "likely pathogenic", "pathogenic/likely pathogenic"),
           "uncertain": ("uncertain significance",),
           "benign": ("benign", "likely benign", "benign/likely benign")}

def read_fasta(path):
    seq = "".join(l.strip() for l in open(path) if not l.startswith(">")).upper()
    if not re.fullmatch(r"[A-Z]{10,}", seq): raise SystemExit("The reference file does not look like a protein FASTA.")
    return seq

def parse_change(name):
    """Pulls the protein change out of a ClinVar name like 'NM_019066.5(MAGEL2):c.1996dup (p.Gln666fs)'. Returns (kind, ref, pos, new) or None."""
    m = re.search(r"\(p\.([A-Za-z]{3})(\d+)(?:(?:[A-Za-z]{3})?(fs)[^)]*|([A-Za-z]{3}|=|\?|\*))\)", name)
    if not m: return None
    ref, pos, fs, new = AA.get(m.group(1)), int(m.group(2)), m.group(3), m.group(4)
    if not ref: return None
    if fs: return ("frameshift", ref, pos, None)
    if new in ("Ter", "*"): return ("nonsense", ref, pos, "*")
    if new in AA: return ("missense", ref, pos, AA[new]) if AA[new] != ref else None
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True); ap.add_argument("--gene", required=True); ap.add_argument("--ref", required=True)
    ap.add_argument("--classes", default="pathogenic,uncertain", help="comma list of: pathogenic, uncertain, benign (benign ones make good negative controls)")
    ap.add_argument("--max", type=int, default=150, help="most changes to write (the Add jobs page takes 200)")
    ap.add_argument("--out", default="changes.txt")
    a = ap.parse_args()
    ref = read_fasta(a.ref)
    want = tuple(x for c in a.classes.split(",") for x in CLASSES[c.strip()])
    op = gzip.open if a.file.endswith(".gz") else open
    seen, rows, skipped = {}, [], collections.Counter()
    with op(a.file, "rt", encoding="utf-8", errors="replace", newline="") as f:
        rd = csv.DictReader(f, delimiter="\t")
        rd.fieldnames = [x.lstrip("#") for x in rd.fieldnames]
        for r in rd:
            if r.get("GeneSymbol") != a.gene or r.get("Assembly", "GRCh38") != "GRCh38": continue
            sig = r.get("ClinicalSignificance", "").lower()
            if not any(sig == w for w in want): skipped["other class"] += 1; continue
            ch = parse_change(r.get("Name", ""))
            if not ch: skipped["no protein change (splice, intron, deletion...)"] += 1; continue
            kind, rr, pos, new = ch
            if not 1 <= pos <= len(ref) or ref[pos - 1] != rr: skipped["residue does not match your reference (different isoform?)"] += 1; continue
            token = f"{rr}{pos}{new}" if kind != "frameshift" else f"trunc:{pos - 1}"
            if kind == "frameshift" and pos < 2: continue
            if token in seen: continue
            seen[token] = 1
            rows.append((pos, token, kind, r.get("ClinicalSignificance", ""), r.get("ReviewStatus", ""), r.get("VariationID", "")))
    rows.sort()
    kept = rows[:a.max]
    open(a.out, "w").write("\n".join(t for _, t, *_ in kept) + "\n")
    with open(a.out.rsplit(".", 1)[0] + "_details.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["change", "kind", "clinvar_class", "review_status", "variation_id"])
        w.writerows([(t, k, c, rv, vid) for _, t, k, c, rv, vid in kept])
    print(f"Wrote {len(kept)} changes to {a.out} (details in the _details.csv next to it).")
    if len(rows) > a.max: print(f"  {len(rows) - a.max} more were left out to stay under the limit; run again with --max or a narrower --classes.")
    print(f"  by kind: {dict(collections.Counter(k for _, _, k, *_ in kept))}")
    for k, n in skipped.items(): print(f"  skipped {n}: {k}")
    if any(k == "frameshift" for _, _, k, *_ in kept): print("  note: frameshifts are modelled as a plain truncation (the new wrong tail is not included).")
    if skipped["residue does not match your reference (different isoform?)"] > 5: print("  WARNING: many residues did not match. Check you used the same protein isoform ClinVar uses.")

if __name__ == "__main__":
    main()
