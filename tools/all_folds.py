#!/usr/bin/env python3
"""One structure (Boltz) job per listed gene, from the reviewed human UniProt sequence. Public data only. Nothing about any person is used.
  python all_folds.py            show the plan and save data/fold_plan.csv (queues nothing)
  python all_folds.py --queue    queue the jobs on the local server (token read from ..\\.env)
Skips entries that are not a single gene (deletions, trisomies), genes with no reviewed human UniProt entry, proteins over 3000 residues
(the limit of one job), and genes that already have a full-length fold job. Long proteins (over 1500 residues) get a low priority because
they need a big graphics card. Predictions are for researchers to look at, not proof of anything. Gene lists are not yet reviewed by a geneticist."""
import sys, re, csv, json, sqlite3, argparse, pathlib
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "server"))
import yaml
import pws_campaign as P
import discover

SYMBOL = re.compile(r"^[A-Z][A-Z0-9-]{1,11}$")

def y(seq):
    return yaml.safe_dump({"version": 1, "sequences": [{"protein": {"id": "A", "sequence": seq}}]}, sort_keys=False)

def gene_list(root):
    first, seen = [], set()
    for r in csv.DictReader(open(root / "data" / "syndromes.csv", encoding="utf-8")):
        for g in r["genes"].split(";"):
            g = g.strip()
            if SYMBOL.match(g) and g not in seen:
                seen.add(g); first.append((g, r["name"]))
    return first

def existing(db):
    try:
        c = sqlite3.connect("file:" + pathlib.Path(db).as_posix() + "?mode=ro", uri=True)
        return {r[0] for r in c.execute("SELECT DISTINCT gene FROM jobs WHERE engine='boltz' AND kind='fold'")}
    except Exception:
        return set()

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--queue", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(HERE.parent / ".env")); ap.add_argument("--cache", default=str(HERE.parent / "campaign" / "cache"))
    ap.add_argument("--db", default=str(HERE.parent / "server" / "data" / "jobs.db")); ap.add_argument("--batch", default="folds-all-20270101")
    a = ap.parse_args()
    net = discover.Net(a.cache); have = existing(a.db)
    jobs, plan = [], []
    for gene, syn in gene_list(HERE.parent):
        row = {"gene": gene, "syndrome": syn, "accession": "", "residues": "", "status": ""}
        if gene in have:
            row["status"] = "skipped: already has a fold job"
        else:
            try:
                acc = discover.uniprot_accession(net, gene); row["accession"] = acc
                seq = discover.uniprot_sequence(net, acc, gene); row["residues"] = len(seq)
                pr = 3 if len(seq) <= 1500 else 2
                jobs.append({"name": f"{gene} full length", "syndrome": syn, "gene": gene, "kind": "fold", "yaml": y(seq), "priority": pr,
                             "engine": "boltz", "batch": a.batch})
                row["status"] = "queued" if a.queue else "planned"
            except Exception as e:
                row["status"] = "skipped: " + str(e)[:90]
        plan.append(row)
    out = HERE.parent / "data" / "fold_plan.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(plan[0])); w.writeheader(); w.writerows(plan)
    big = sum(1 for j in jobs if yaml.safe_load(j["yaml"])["sequences"][0]["protein"]["sequence"].__len__() > 1500)
    print(f"{len(plan)} genes looked at, {len(jobs)} jobs ({big} over 1500 residues, low priority). Plan saved to {out}")
    for r in plan:
        if r["status"].startswith("skipped"):
            print("  ", r["gene"], r["status"])
    if not a.queue:
        print("PLAN ONLY. Run with --queue to add these."); return
    hub = P.Hub(a.server, P.read_token(a.env))
    for i in range(0, len(jobs), 50):
        print("queued:", hub.admin("/api/jobs", jobs[i:i + 50]))

if __name__ == "__main__":
    main()
