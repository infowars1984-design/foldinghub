#!/usr/bin/env python3
"""PWS / Schaaf-Yang structure (Boltz) jobs from PUBLIC UniProt sequences. Nothing about any person is used.
  python pws_fold_jobs.py            show what would be queued
  python pws_fold_jobs.py --queue    queue on the local server (token read from ..\\.env)
Jobs: MAGEL2 full length, the recurrent Schaaf-Yang truncation (c.1996delC, p.Gln666fs, protein kept up to residue 665),
USP7, MAGEL2+USP7 complexes (partners in the MUST complex), and necdin (NDN) and MKRN3, two other PWS-region proteins.
Structures are predictions. They are for researchers to look at, not proof of anything."""
import sys, re, json, argparse, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import yaml
import pws_campaign as P

PROT = {"MAGEL2": ("Q9UJ55", "Schaaf-Yang syndrome"), "USP7": ("Q93009", "Schaaf-Yang syndrome"),
        "NDN": ("Q99608", "Prader-Willi syndrome"), "MKRN3": ("Q13064", "Prader-Willi syndrome")}

def fetch(net, gene, acc):
    t = net.request(f"https://rest.uniprot.org/uniprotkb/{acc}.fasta")
    head, seq = t.splitlines()[0], "".join(t.splitlines()[1:]).strip().upper()
    if f"GN={gene}" not in head or "OS=Homo sapiens" not in head or not re.fullmatch(r"[A-Z]{50,3000}", seq):
        raise SystemExit(f"{acc} did not look like human {gene}: {head[:100]}")
    return seq

def y(*seqs):
    return yaml.safe_dump({"version": 1, "sequences": [{"protein": {"id": chr(65 + i), "sequence": s}} for i, s in enumerate(seqs)]}, sort_keys=False)

def build(net):
    s = {g: fetch(net, g, a) for g, (a, _) in PROT.items()}
    mg = s["MAGEL2"]
    if mg[665] != "Q": raise SystemExit(f"MAGEL2 residue 666 is {mg[665]}, expected Q. Different isoform?")
    t665 = mg[:665]
    J = [("MAGEL2 full length", "Schaaf-Yang syndrome", "MAGEL2", "fold", y(mg)),
         ("MAGEL2 trunc665 (Q666fs)", "Schaaf-Yang syndrome", "MAGEL2", "variant", y(t665)),
         ("USP7 full length", "Schaaf-Yang syndrome", "USP7", "fold", y(s["USP7"])),
         ("MAGEL2 trunc665 + USP7", "Schaaf-Yang syndrome", "MAGEL2", "complex", y(t665, s["USP7"])),
         ("MAGEL2 + USP7", "Schaaf-Yang syndrome", "MAGEL2", "complex", y(mg, s["USP7"])),
         ("NDN full length", "Prader-Willi syndrome", "NDN", "fold", y(s["NDN"])),
         ("MKRN3 full length", "Prader-Willi syndrome", "MKRN3", "fold", y(s["MKRN3"]))]
    return [{"name": n, "syndrome": sy, "gene": g, "kind": k, "yaml": ym, "priority": 5, "engine": "boltz"} for n, sy, g, k, ym in J], s

def main():
    here = pathlib.Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(); ap.add_argument("--queue", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(here.parent / ".env")); ap.add_argument("--cache", default=str(here.parent / "campaign" / "cache"))
    a = ap.parse_args()
    jobs, s = build(P.Net(a.cache))
    for j in jobs:
        tot = sum(len(x["protein"]["sequence"]) for x in yaml.safe_load(j["yaml"])["sequences"])
        print(f"  {j['name']:30s} {tot:5d} residues  needs {8 if tot <= 500 else 16 if tot <= 1000 else 24} GB video memory")
    if not a.queue:
        print("PLAN ONLY. Run with --queue to add these."); return
    r = P.Hub(a.server, P.read_token(a.env)).admin("/api/jobs", jobs)
    print("queued:", r)

if __name__ == "__main__":
    main()
