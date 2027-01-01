#!/usr/bin/env python3
"""Queue antisense-oligo / siRNA off-target screens against the human transcriptome (Ensembl 115).
  python oligo_campaign.py --csv oligos.csv --batch aso-magel2 [--mismatches 3] [--seed]      queue the oligos in a CSV
  python oligo_campaign.py --tile transcript.fa --gene MAGEL2 --batch aso-tile [--length 20 --step 5]   tile a transcript you supply
  python oligo_campaign.py --analyze --batch aso-magel2                                         save the ranked table
The CSV needs three columns: id, gene, sequence. The sequence is the oligo itself (antisense strand, 5'->3', letters A C G T; write U as T).
Each oligo is searched for the reverse complement of its sequence in every mature human transcript (cDNA and non-coding RNA, two jobs per 10 oligos).
Only public sequences: never put a patient's own sequence in a file like this. Needs the local server and the admin token from ..\\.env."""
import sys, csv, json, argparse, pathlib, collections, urllib.request as U

def token(env):
    for ln in pathlib.Path(env).read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"')
    raise SystemExit("ADMIN_TOKEN not found in " + str(env))

def call(server, tok, path, payload=None):
    req = U.Request(server + path, data=None if payload is None else json.dumps(payload).encode(), headers={"x-admin-token": tok, "content-type": "application/json"})
    return json.load(U.urlopen(req, timeout=600))

def read_csv(path):
    out = []
    for i, r in enumerate(csv.DictReader(open(path, encoding="utf-8-sig", newline="")), 2):
        seq = (r.get("sequence") or "").strip().upper().replace("U", "T")
        if not (r.get("id") or "").strip() or not (r.get("gene") or "").strip():
            raise SystemExit(f"line {i}: id and gene are required")
        out.append((r["id"].strip(), r["gene"].strip(), seq))
    return out

def tile(fasta, gene, length, step):
    seq = "".join(l.strip() for l in open(fasta) if not l.startswith(">")).upper().replace("U", "T")
    comp = str.maketrans("ACGT", "TGCA")
    out = []
    for i in range(0, len(seq) - length + 1, step):
        w = seq[i:i + length]
        if set(w) <= set("ACGT") and 0.35 <= (w.count("G") + w.count("C")) / length <= 0.65:
            out.append((f"{gene}_t{i + 1}", gene, w.translate(comp)[::-1]))       # the oligo is the reverse complement of the transcript window
    return out

def jobs(oligos, batch, mm, seed):
    bad = [o for o in oligos if len(o[2]) < 16 or len(o[2]) > 30 or set(o[2]) - set("ACGT") or len(o[2]) // (mm + 1) < 4]
    if bad:
        raise SystemExit("not usable (16 to 30 letters A, C, G, T): " + ", ".join(o[0] for o in bad[:5]))
    ids = collections.Counter(o[0] for o in oligos)
    if any(v > 1 for v in ids.values()):
        raise SystemExit("repeated oligo id: " + ", ".join(k for k, v in ids.items() if v > 1))
    by_gene = collections.defaultdict(list)
    for o in oligos:
        by_gene[o[1]].append(o)
    out = []
    for gene, lst in by_gene.items():
        for k in range(0, len(lst), 10):
            chunk = lst[k:k + 10]
            for src in ("cdna", "ncrna"):
                spec = {"task": "oligo_offtarget", "oligos": [{"id": o[0], "seq": o[2]} for o in chunk], "max_mismatches": mm, "source": src, "release": 115, "seed": seed}
                out.append({"name": f"oligo {gene} {k // 10 + 1} {src}", "syndrome": "", "gene": gene, "kind": "crispr", "yaml": json.dumps(spec, separators=(",", ":")),
                            "priority": 1, "engine": "crispr", "batch": batch, "on_done": "rank_oligos"})
    return out

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv"); ap.add_argument("--tile"); ap.add_argument("--gene"); ap.add_argument("--batch", required=True)
    ap.add_argument("--mismatches", type=int, default=3); ap.add_argument("--seed", action="store_true", help="also count seed (letters 2-8) matches: for siRNA")
    ap.add_argument("--length", type=int, default=20); ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--analyze", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(pathlib.Path(__file__).resolve().parent.parent / ".env"))
    a = ap.parse_args()
    tok = token(a.env)
    if a.analyze:
        print(call(a.server, tok, "/api/admin/analyze", {"batch": a.batch, "analyzer": "rank_oligos"}))
        an = [x for x in call(a.server, tok, "/api/analyses") if x["batch"] == a.batch and x["analyzer"] == "rank_oligos"][0]
        print(an["status"], json.dumps(an["summary"])[:400])
        out = pathlib.Path(a.env).parent.parent / f"{a.batch}-ranked-oligos.csv"
        out.write_bytes(U.urlopen(U.Request(a.server + "/get/analysis/%d" % an["id"]), timeout=600).read()); print("saved", out); return
    if a.csv: oligos = read_csv(a.csv)
    elif a.tile and a.gene: oligos = tile(a.tile, a.gene, a.length, a.step)
    else: raise SystemExit("give --csv, or --tile with --gene")
    js = jobs(oligos, a.batch, a.mismatches, a.seed)
    for i in range(0, len(js), 100):
        print(call(a.server, tok, "/api/jobs", js[i:i + 100]))
    print(f"queued {len(js)} jobs for {len(oligos)} oligos in batch {a.batch}")

if __name__ == "__main__":
    main()
