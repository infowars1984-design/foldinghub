#!/usr/bin/env python3
"""Queue RNA secondary-structure predictions (ViennaRNA minimum free energy) for public RNA sequences, e.g. SNORD116 snoRNAs.
  python rnafold_campaign.py --csv rnas.csv --batch fold-snord116 [--temperature 37]
  python rnafold_campaign.py --analyze --batch fold-snord116
CSV columns: id, gene, sequence (A C G T or U, 8 to 1500 letters). Only public sequences. Only helpers that have ViennaRNA installed
(run the helper from source with: pip install ViennaRNA) are given these jobs; others never see them."""
import csv, json, argparse, pathlib, collections, urllib.request as U

def token(env):
    for ln in pathlib.Path(env).read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"')
    raise SystemExit("ADMIN_TOKEN not found in " + str(env))

def call(server, tok, path, payload=None):
    req = U.Request(server + path, data=None if payload is None else json.dumps(payload).encode(), headers={"x-admin-token": tok, "content-type": "application/json"})
    return json.load(U.urlopen(req, timeout=600))

def jobs(path, batch, temp):
    rows = []
    for i, r in enumerate(csv.DictReader(open(path, encoding="utf-8-sig", newline="")), 2):
        seq = (r.get("sequence") or "").strip().upper().replace("U", "T")
        if not (r.get("id") or "").strip() or not (r.get("gene") or "").strip() or not 8 <= len(seq) <= 1500 or set(seq) - set("ACGT"):
            raise SystemExit(f"line {i}: need id, gene and a sequence of 8 to 1500 letters A, C, G, T or U")
        rows.append((r["id"].strip(), r["gene"].strip(), seq))
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("repeated id")
    by = collections.defaultdict(list)
    for r in rows: by[r[1]].append(r)
    out = []
    for gene, lst in by.items():
        cur, n = [], 0
        for r in lst + [None]:
            if r is None or len(cur) == 10 or n + len(r[2]) > 6000:
                if cur:
                    out.append({"name": f"rnafold {gene} {len(out) + 1}", "syndrome": "", "gene": gene, "kind": "crispr", "priority": 1, "engine": "crispr", "batch": batch,
                                "on_done": "summarize_folds", "yaml": json.dumps({"task": "rna_fold", "seqs": [{"id": c[0], "seq": c[2]} for c in cur], "temperature": temp, "vienna": 2}, separators=(",", ":"))})
                cur, n = [], 0
            if r is not None: cur.append(r); n += len(r[2])
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv"); ap.add_argument("--batch", required=True); ap.add_argument("--temperature", type=int, default=37); ap.add_argument("--analyze", action="store_true")
    ap.add_argument("--server", default="http://localhost:8000"); ap.add_argument("--env", default=str(pathlib.Path(__file__).resolve().parent.parent / ".env"))
    a = ap.parse_args(); tok = token(a.env)
    if a.analyze:
        print(call(a.server, tok, "/api/admin/analyze", {"batch": a.batch, "analyzer": "summarize_folds"}))
        an = [x for x in call(a.server, tok, "/api/analyses") if x["batch"] == a.batch and x["analyzer"] == "summarize_folds"][0]
        out = pathlib.Path(a.env).parent.parent / f"{a.batch}-rna-folds.csv"
        out.write_bytes(U.urlopen(U.Request(a.server + "/get/analysis/%d" % an["id"]), timeout=600).read()); print("saved", out); return
    if not a.csv: raise SystemExit("give --csv")
    js = jobs(a.csv, a.batch, a.temperature)
    for i in range(0, len(js), 100): print(call(a.server, tok, "/api/jobs", js[i:i + 100]))
    print("queued", len(js), "jobs")

if __name__ == "__main__":
    main()
