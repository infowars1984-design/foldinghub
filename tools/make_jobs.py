#!/usr/bin/env python3
"""Create jobs on the server. Run this from your home network (admin actions are refused over the public tunnel).
Fold each sequence:       make_jobs.py --server URL --token T --syndrome PWS --gene MAGEL2 --fasta variants.fasta --kind variant
Complexes with a partner: ... --fasta variants.fasta --partner usp7.fasta
Drug / control screens:   ... --fasta usp7.fasta --smiles drugs.csv --kind docking   (csv columns: name,smiles)
Always add known binders and decoys with --kind control so you can tell if the screen means anything.
Each job is run by independent volunteers and compared. The number of runs is set by REPLICAS on the server (default 2)."""
import argparse, csv, requests, yaml

def fasta(path):
    out, name = {}, None
    for line in open(path):
        line = line.strip()
        if line.startswith(">"):
            name = line[1:].split()[0]; out[name] = ""
        elif name and line:
            out[name] += line.upper()
    return out

def make(seqs, smiles=None):
    s = [{"protein": {"id": chr(65 + i), "sequence": q}} for i, q in enumerate(seqs)]
    d = {"version": 1, "sequences": s}
    if smiles:
        s.append({"ligand": {"id": "L", "smiles": smiles}})
        d["properties"] = [{"affinity": {"binder": "L"}}]
    return yaml.safe_dump(d, sort_keys=False)

ap = argparse.ArgumentParser()
ap.add_argument("--server", required=True); ap.add_argument("--token", required=True)
ap.add_argument("--syndrome", required=True); ap.add_argument("--gene", default="")
ap.add_argument("--fasta", required=True); ap.add_argument("--partner")
ap.add_argument("--smiles"); ap.add_argument("--kind", default="fold"); ap.add_argument("--priority", type=int, default=0)
a = ap.parse_args()

targets = fasta(a.fasta)
partner = next(iter(fasta(a.partner).values())) if a.partner else None
jobs = []
for name, seq in targets.items():
    base = [seq] + ([partner] if partner else [])
    if a.smiles:
        for row in csv.DictReader(open(a.smiles)):
            jobs.append((f"{name}+{row['name']}", make(base, row["smiles"])))
    else:
        jobs.append((name, make(base)))

payload = [{"name": n, "syndrome": a.syndrome, "gene": a.gene, "kind": a.kind, "yaml": y, "priority": a.priority} for n, y in jobs]
for i in range(0, len(payload), 500):
    r = requests.post(a.server.rstrip("/") + "/api/jobs", json=payload[i:i + 500], headers={"X-Admin-Token": a.token})
    print(r.status_code, r.text)
