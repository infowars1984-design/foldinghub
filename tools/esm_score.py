#!/usr/bin/env python3
"""Scores missense variants with a protein language model (ESM-2): how much less likely is the changed amino acid than the original,
given the rest of the protein? A strongly negative score means the change is unusual for this protein family. It is a different kind of
evidence from structure prediction, and is usually a better predictor of harmful changes.

    pip install torch transformers
    python esm_score.py --reference MAGEL2.fasta --details clinvar_variants_details.csv --out esm.csv
    python esm_score.py --reference MAGEL2.fasta --changes my_changes.txt --model facebook/esm2_t33_650M_UR50D --out esm.csv

Only single amino-acid changes (such as R100W) can be scored here; truncations and frameshifts are skipped.
The model is downloaded from Hugging Face on first use (35M parameters is the small default, 650M is better but needs a few GB of memory).
Long proteins are scored in windows of up to 1000 residues around each position, because ESM-2 reads at most 1022."""
import re, sys, csv, math, argparse, collections

AA = "ACDEFGHIKLMNPQRSTVWY"
WINDOW = 1000
MISSENSE = re.compile(r"([A-Z])(\d+)([A-Z])")

def read_fasta(path):
    try:
        seq = "".join(l.strip() for l in open(path) if not l.startswith(">")).upper()
    except OSError as e:
        sys.exit(f"Cannot read the reference file: {e.strerror or e}")
    if not re.fullmatch(r"[A-Z]+", seq):
        sys.exit("The reference file does not look like a protein sequence.")
    return seq

def window(seq, pos, size=WINDOW):
    """Returns (sub-sequence, index of pos inside it), both zero-based."""
    if len(seq) <= size:
        return seq, pos
    lo = min(max(pos - size // 2, 0), len(seq) - size)
    return seq[lo:lo + size], pos - lo

def score_changes(seq, changes, log_probs):
    """log_probs(subsequence, index) -> {amino acid: log probability} with that position hidden from the model.
    Returns rows (change, delta or None, note). delta = log p(new) - log p(original)."""
    rows, cache = [], {}
    for ch in changes:
        m = MISSENSE.fullmatch(ch.strip())
        if not m:
            rows.append((ch, None, "not a single amino-acid change")); continue
        wt, pos, mut = m.group(1), int(m.group(2)) - 1, m.group(3)
        if pos >= len(seq) or seq[pos] != wt:
            rows.append((ch, None, f"reference has {seq[pos] if pos < len(seq) else 'nothing'} at {pos + 1}, not {wt}")); continue
        if wt not in AA or mut not in AA:
            rows.append((ch, None, "unusual amino acid")); continue
        if pos not in cache:
            sub, idx = window(seq, pos)
            cache[pos] = log_probs(sub, idx)
        lp = cache[pos]
        rows.append((ch, round(lp[mut] - lp[wt], 4), ""))
    return rows

def load_model(name):
    try:
        import torch
        from transformers import AutoTokenizer, EsmForMaskedLM
    except ImportError:
        sys.exit("This needs: pip install torch transformers")
    tok = AutoTokenizer.from_pretrained(name); model = EsmForMaskedLM.from_pretrained(name).eval()
    ids = {a: tok.convert_tokens_to_ids(a) for a in AA}
    def log_probs(sub, idx):
        enc = tok(sub, return_tensors="pt")
        enc["input_ids"][0, idx + 1] = tok.mask_token_id          # +1 for the start token
        with torch.no_grad():
            out = model(**enc).logits[0, idx + 1]
        lp = torch.log_softmax(out, dim=-1)
        return {a: float(lp[i]) for a, i in ids.items()}
    return log_probs

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reference", required=True); ap.add_argument("--out", default="esm_scores.csv")
    ap.add_argument("--details", help="the _details.csv written by clinvar_variants.py"); ap.add_argument("--changes", help="text file, one change per line (R100W)")
    ap.add_argument("--model", default="facebook/esm2_t12_35M_UR50D")
    a = ap.parse_args()
    seq = read_fasta(a.reference)
    if a.details:
        changes = [r["change"] for r in csv.DictReader(open(a.details))]
    elif a.changes:
        changes = [l.strip() for l in open(a.changes) if l.strip()]
    else:
        sys.exit("Give --details or --changes")
    rows = score_changes(seq, changes, load_model(a.model))
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["change", "esm_delta", "note"]); w.writerows(rows)
    ok = sum(r[1] is not None for r in rows)
    print(f"Scored {ok} of {len(rows)} changes with {a.model}. More negative = a less likely amino acid at that spot. Wrote {a.out}.")

if __name__ == "__main__":
    main()
