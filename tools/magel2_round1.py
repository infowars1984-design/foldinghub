#!/usr/bin/env python3
"""MAGEL2 round 1: 20 Boltz pair predictions from PUBLIC UniProt sequences (data/magel2_constructs.csv, data/magel2_first_jobs.csv).
  python magel2_round1.py            show what would be queued
  python magel2_round1.py --queue    queue on the local server (token read from ..\\.env)
Nothing about any person is used. Predictions are for researchers to look at, not proof."""
import sys, csv, argparse, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import yaml
import pws_campaign as P

def y(*seqs):
    return yaml.safe_dump({"version": 1, "sequences": [{"protein": {"id": chr(65 + i), "sequence": s}} for i, s in enumerate(seqs)]}, sort_keys=False)

def build(root):
    seq = {r["id"]: r["sequence"] for r in csv.DictReader(open(root / "data" / "magel2_constructs.csv", encoding="utf-8"))}
    jobs = []
    for r in csv.DictReader(open(root / "data" / "magel2_first_jobs.csv", encoding="utf-8")):
        a, b = seq[r["protein_a"]], seq[r["protein_b"]]
        assert a.isalpha() and b.isalpha() and a.isupper() and b.isupper()
        tier = 6 if r["tier"].startswith("1") else 5
        jobs.append({"name": r["job"][:80], "syndrome": "Schaaf-Yang syndrome", "gene": "MAGEL2", "kind": "complex",
                     "yaml": y(a, b), "priority": tier, "engine": "boltz", "batch": "magel2-round1"})
    return jobs

def main():
    here = pathlib.Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(); ap.add_argument("--queue", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(here.parent / ".env"))
    a = ap.parse_args()
    jobs = build(here.parent)
    for j in jobs:
        tot = sum(len(x["protein"]["sequence"]) for x in yaml.safe_load(j["yaml"])["sequences"])
        print(f"  {j['name']:55s} {tot:5d} residues  priority {j['priority']}")
    if not a.queue:
        print("PLAN ONLY. Run with --queue to add these."); return
    print("queued:", P.Hub(a.server, P.read_token(a.env)).admin("/api/jobs", jobs))

if __name__ == "__main__":
    main()
