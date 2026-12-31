"""Predicted-structure helpers: read an AlphaFold Database model, describe it in plain terms, place a protein change on it, and compare it with
a structure we predicted ourselves. Pure functions (no network, no database) so they can be tested on their own.
Data from the AlphaFold Protein Structure Database is CC BY 4.0 (credit: Jumper et al. 2021; Fleming et al. 2025)."""
import re, math
import numpy as np

AA3 = {"ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K",
       "MET": "M", "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V"}
CREDIT = "Structure predictions: AlphaFold Protein Structure Database (EMBL-EBI and Google DeepMind), CC BY 4.0. Cite Jumper et al., Nature 2021 and Fleming et al., J Mol Biol 2025."

def parse_model(pdb_text):
    """Sequence, CA coordinates and per-residue confidence (pLDDT, stored in the B-factor column) of a one-chain AlphaFold model."""
    seq, ca, pl, seen = [], [], [], set()
    for ln in pdb_text.splitlines():
        if not ln.startswith("ATOM") or len(ln) < 66 or ln[12:16].strip() != "CA": continue
        key = ln[22:27]
        if key in seen: continue
        seen.add(key)
        try: xyz = [round(float(ln[30:38]), 2), round(float(ln[38:46]), 2), round(float(ln[46:54]), 2)]; b = round(float(ln[60:66]), 1)
        except ValueError: continue
        ca.append(xyz); pl.append(b); seq.append(AA3.get(ln[17:20].strip().upper(), "X"))
    return "".join(seq), ca, pl

def level(p):
    return "very high" if p >= 90 else "confident" if p >= 70 else "low" if p >= 50 else "very low"

def _runs(flags, min_len, max_gap=0):
    """Runs of True in flags, merging gaps of up to max_gap, keeping runs of at least min_len. 1-based inclusive (start, end)."""
    runs, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while True:
                k = j + 1
                while k < n and not flags[k] and k - j - 1 < max_gap + 1: k += 1
                if k < n and flags[k] and k - j - 1 <= max_gap: j = k
                else: break
            if j - i + 1 >= min_len: runs.append((i + 1, j + 1))
            i = j + 1
        else: i += 1
    return runs

def describe(seq, pl):
    n = len(pl)
    frac = lambda f: round(100 * sum(1 for p in pl if f(p)) / n, 1) if n else 0
    domains = _runs([p >= 70 for p in pl], 30, max_gap=5)
    disordered = _runs([p < 50 for p in pl], 20)
    return {"length": n, "mean_plddt": round(sum(pl) / n, 1) if n else 0, "pct_confident": frac(lambda p: p >= 70), "pct_very_low": frac(lambda p: p < 50),
            "domains": [{"start": a, "end": b, "length": b - a + 1, "mean_plddt": round(sum(pl[a - 1:b]) / (b - a + 1), 1)} for a, b in domains],
            "disordered": [{"start": a, "end": b, "length": b - a + 1} for a, b in disordered]}

def neighbours(ca, i, radius=10.0):
    """How many other residues have a CA within `radius` of residue i (0-based). Many neighbours means packed in the core; few means exposed."""
    P = np.asarray(ca, float); d = np.linalg.norm(P - P[i], axis=1)
    return int((d < radius).sum() - 1)

def _burial_class(count, med):
    return "buried (packed core)" if count >= med * 1.15 else "exposed (surface or loop)" if count <= med * 0.75 else "partly buried"

VAR_RE = re.compile(r"(?:p\.)?([A-Z])(\d+)([A-Z*])")
def map_change(change, seq, pl, ca, desc):
    """Where a protein change sits in the predicted structure. This describes location only. It does not predict whether the change causes disease."""
    ch = change.strip(); out = {"change": ch}
    t = re.fullmatch(r"(?:trunc|del)(?:cation)?:?(\d+)", ch, re.I)
    m = VAR_RE.fullmatch(ch.replace("X", "*") if ch.endswith("X") else ch)
    n = len(seq)
    if t:
        k = int(t.group(1))
        if not 1 <= k < n: out["error"] = "position is outside the protein"; return out
        lost = sum(b - max(a, k + 1) + 1 for a, b in [(d["start"], d["end"]) for d in desc["domains"]] if b > k)
        total = sum(d["length"] for d in desc["domains"])
        out.update({"position": k, "kind": "truncation", "residues_lost": n - k,
                    "confident_residues_lost": lost, "confident_residues_total": total,
                    "note": f"Keeps residues 1 to {k} and loses {n - k} of {n}. {lost} of the {total} residues in confident folded regions are lost" + (" (all folded regions after this point)." if lost else ", so the loss is in uncertain or disordered sequence.")})
        return out
    if not m: out["error"] = "use a form like R100W, Q200* or trunc:665"; return out
    ref, pos, new = m.group(1), int(m.group(2)), m.group(3)
    if not 1 <= pos <= n: out["error"] = "position is outside the protein"; return out
    if seq[pos - 1] != ref: out["error"] = f"position {pos} is {seq[pos - 1]} in the UniProt sequence, not {ref}"; return out
    p = pl[pos - 1]; cnt = neighbours(ca, pos - 1)
    med = float(np.median([neighbours(ca, i) for i in range(0, n, max(1, n // 200))]))
    dom = next((d for d in desc["domains"] if d["start"] <= pos <= d["end"]), None)
    dis = next((d for d in desc["disordered"] if d["start"] <= pos <= d["end"]), None)
    if new == "*":
        k = pos - 1; sub = map_change(f"trunc:{k}", seq, pl, ca, desc) if k >= 1 else {}
        out.update({"position": pos, "kind": "stop", "plddt": p, "confidence": level(p), "note": f"A stop at {pos} ends the protein after residue {k}. " + sub.get("note", "")})
        return out
    kind = "disordered" if dis else "folded" if dom else "uncertain"
    where = {"disordered": f"inside a region the model calls disordered ({dis['start']} to {dis['end']})" if dis else "",
             "folded": f"inside a confident folded region ({dom['start']} to {dom['end']})" if dom else "",
             "uncertain": "in sequence the model is unsure about"}[kind]
    burial = _burial_class(cnt, med) if kind == "folded" else None
    note = f"Residue {pos} ({ref}) is {where}; model confidence there is {p} ({level(p)})."
    if kind == "folded": note += f" It looks {burial}. Changes in a packed core more often disturb folding than changes on the surface, but this is only a rule of thumb."
    else: note += " Predictions here are unreliable, so the model says little about this change."
    out.update({"position": pos, "kind": "substitution", "ref": ref, "alt": new, "plddt": p, "confidence": level(p), "region": kind, "neighbours_within_10A": cnt, "burial": burial, "note": note})
    return out

def region_table(desc):
    return {"domains": desc["domains"], "disordered": desc["disordered"],
            "note": "Folded regions (confidence 70 or more, at least 30 residues) are the usual places to look for drug-binding pockets. Disordered regions rarely have one."}

# ------------------------------------------------------------ compare with a structure we predicted
def seq_from_yaml(y):
    import yaml
    try: d = yaml.safe_load(y)
    except Exception: return ""
    for s in (d or {}).get("sequences", []):
        if "protein" in s: return str(s["protein"].get("sequence", "")).upper()
    return ""

def input_check(job_seq, ref_seq):
    """Does the sequence a job folded match the human reference? Same numbering is assumed (point changes and truncations keep it)."""
    if not job_seq: return {"ok": False, "verdict": "no protein sequence found in the job"}
    n = min(len(job_seq), len(ref_seq))
    diffs = [i + 1 for i in range(n) if job_seq[i] != ref_seq[i]]
    ident = round(100 * (n - len(diffs)) / n, 1) if n else 0
    v = "identical to the reference" if not diffs and len(job_seq) == len(ref_seq) else \
        "a prefix of the reference (a truncation)" if not diffs and len(job_seq) < len(ref_seq) else \
        f"differs from the reference at {len(diffs)} position(s)" if len(diffs) <= 5 else "does not match the reference; the job may be the wrong protein or isoform"
    return {"ok": ident >= 95, "identity_pct": ident, "job_length": len(job_seq), "reference_length": len(ref_seq), "differences_at": diffs[:10], "verdict": v}

def compare_structures(job_ca, afdb_ca, afdb_pl, desc, kabsch):
    """job_ca: {resnum: (x,y,z,b)} from our prediction. afdb_ca/afdb_pl: lists. Compares only residues present in both, and only where
    AlphaFold's own confidence is 70 or more. Also fits each folded region separately, since two models can agree on every domain and still
    place the domains differently."""
    common = [i for i in range(1, len(afdb_ca) + 1) if i in job_ca and afdb_pl[i - 1] >= 70]
    if len(common) < 20: return {"status": "too few shared confident residues", "residues": len(common)}
    P = np.array([job_ca[i][:3] for i in common]); Q = np.array([afdb_ca[i - 1] for i in common])
    rmsd, _ = kabsch(P, Q)
    doms = []
    for d in desc["domains"]:
        idx = [i for i in common if d["start"] <= i <= d["end"]]
        if len(idx) >= 20:
            r, _ = kabsch(np.array([job_ca[i][:3] for i in idx]), np.array([afdb_ca[i - 1] for i in idx]))
            doms.append({"start": d["start"], "end": d["end"], "residues": len(idx), "rmsd_A": round(r, 2)})
    worst = max((d["rmsd_A"] for d in doms), default=None)
    if worst is not None and worst <= 2.5 and rmsd > 4:
        verdict = "each folded region agrees, but the regions are arranged differently (common for multi-domain proteins)"
    else:
        verdict = "agree" if rmsd <= 2 else "partly agree" if rmsd <= 4 else "disagree"
    return {"status": "compared", "residues": len(common), "rmsd_A": round(rmsd, 2), "domains": doms, "verdict": verdict,
            "note": "RMSD is the average distance between matching backbone atoms after the best overlay; under 2 \u00c5 is close. Agreement between two predictors is reassuring but is not proof the shape is right: both can share the same mistakes."}
