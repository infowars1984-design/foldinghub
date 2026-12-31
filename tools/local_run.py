#!/usr/bin/env python3
"""Run analyses on YOUR OWN computer only. Nothing is sent to the Folding Hub server or its volunteers.
Use this for anything that should stay private, such as modelling a family's own variant.

  Variants:  python local_run.py variants --fasta proteins.fasta --out results_folder [--private]
             (the FASTA must include a sequence named ..._wildtype; each other sequence is compared with it)
  CRISPR:    python local_run.py crispr --guides guides.txt --genome-dir ~/genome --out results_folder [--system SpCas9] [--mismatches 3]
             (guides.txt has name,SEQUENCE per line; the genome folder holds chr1.fa.gz ... chrX.fa.gz from UCSC hg38)

About privacy. Boltz normally builds its input by sending your protein sequence to a public alignment server (ColabFold). Even when you run
everything on your own computer, that one step leaves your computer. Add --private to skip it: the sequence then stays on your machine,
at the cost of lower-quality predictions, because Boltz has no related sequences to learn from. Run both ways if you want to see the difference.

Needs: pip install numpy pyyaml requests, and for variants also Boltz (pip install boltz) and an NVIDIA graphics card."""
import argparse, csv, json, os, pathlib, re, shutil, subprocess, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
for p in (HERE.parent / "server", HERE.parent / "server" / "static", HERE):
    sys.path.insert(0, str(p))
import analysis

def fasta(path):
    out, name = {}, None
    for ln in open(path):
        ln = ln.strip()
        if ln.startswith(">"): name = re.sub(r"[^A-Za-z0-9_.+\-]", "_", ln[1:].split()[0])[:60]; out[name] = ""
        elif ln and name: out[name] += re.sub(r"\s", "", ln).upper()
    return out

def run_boltz(name, seq, folder, private, boltz):
    """Predicts one structure and returns its path (or None). Uses a temporary folder so only the model file is kept."""
    prot = {"id": "A", "sequence": seq}
    if private: prot["msa"] = "empty"
    import yaml
    with tempfile.TemporaryDirectory() as td:
        y = pathlib.Path(td) / f"{name}.yaml"; y.write_text(yaml.safe_dump({"version": 1, "sequences": [{"protein": prot}]}, sort_keys=False))
        out = pathlib.Path(td) / "out"
        cmd = [boltz, "predict", str(y), "--out_dir", str(out)] + ([] if private else ["--use_msa_server"])
        print("  running:", name, "(private, no alignment server)" if private else "(sequence is sent to the public alignment server)")
        subprocess.run(cmd, check=True)
        model = next(iter(sorted(out.rglob("*model_0.cif")) + sorted(out.rglob("*model_0.pdb"))), None)
        if not model: return None
        dest = folder / f"{name}{model.suffix}"; shutil.copyfile(model, dest)
        for js in out.rglob("confidence_*model_0.json"): shutil.copyfile(js, folder / f"{name}_confidence.json"); break
        return dest

def metrics_of(folder, name):
    p = folder / f"{name}_confidence.json"
    try: return {k: v for k, v in json.loads(p.read_text()).items() if isinstance(v, (int, float))}
    except Exception: return {}

def cmd_variants(a):
    seqs = fasta(a.fasta)
    ref = next((n for n in seqs if re.search(r"(^|_)wildtype$", n, re.I)), None)
    if not ref: sys.exit("The FASTA needs a sequence whose name ends in _wildtype.")
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    if not a.private: print("NOTE: without --private, sequences are sent to the public ColabFold alignment server. Press Ctrl+C now if that is not acceptable.")
    ca = lambda p: analysis.read_ca(p.read_bytes(), p.name) if p else None
    w1 = run_boltz(ref + "_run1", seqs[ref], out, a.private, a.boltz); w2 = run_boltz(ref + "_run2", seqs[ref], out, a.private, a.boltz)
    noise = None
    if w1 and w2 and (r := analysis.compare(ca(w1), ca(w2))): noise = r[0]
    vs = []
    for n, s in seqs.items():
        if n == ref: continue
        p = run_boltz(n, s, out, a.private, a.boltz)
        vs.append({"name": n, "status": "done" if p else "failed", "ca": ca(p) if p else None, "metrics": metrics_of(out, n)})
    summary, cols, rows = analysis.variant_table(ref, ca(w1), noise, vs, metrics_of(out, ref + "_run1"))
    with open(out / "comparison.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows([{k: r.get(k, "") for k in cols} for r in rows])
    (out / "README.txt").write_text(summary["note"] + ("\n\nRun with --private: single-sequence mode, expect lower-quality structures.\n" if a.private else "") + "\nThis analysis ran on this computer only.\n")
    print(f"\nDone. {len(rows)} variants compared. Noise floor: {summary['noise_rmsd_A']} A. Results: {out/'comparison.csv'}")
    for r in rows: print(f"  {r['variant']:<28} {r.get('ca_rmsd_A', ''):>6}  {r['verdict']}")

def cmd_crispr(a):
    import worker as W
    guides = []
    for i, ln in enumerate([l for l in open(a.guides) if l.strip()], 1):
        name, sep, sp = ln.strip().partition(",")
        if not sep: name, sp = f"g{i}", ln.strip()
        guides.append({"id": re.sub(r"[^A-Za-z0-9_.+-]", "_", name)[:40], "spacer": sp.strip().upper()})
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    chroms = W.CHROMS if a.chroms == "all" else a.chroms.split(",")
    cnt = {g["id"]: [0] * 5 for g in guides}; done = []; hits = []
    for ch in chroms:
        for grp in [guides[i:i + 20] for i in range(0, len(guides), 20)]:
            spec = W.check_crispr(json.dumps({"task": "offtarget", "system": a.system, "guides": grp, "max_mismatches": a.mismatches, "genome": "hg38", "chrom": ch}))
            f = next((p for n in (f"{ch}.fa.gz", f"{ch}.fa") if (p := pathlib.Path(a.genome_dir).expanduser() / n).exists()), None)
            if not f: print(f"  {ch}: file not found in {a.genome_dir}, skipped"); continue
            print("  scanning", ch)
            for r in W.scan_codes(W.load_chrom(f), spec, ch): cnt[r[0]][r[4]] += 1; hits.append(r)
        done.append(ch)
    with open(out / "hits.tsv", "w") as f:
        f.write("\t".join(W.HIT_COLS) + "\n"); f.writelines("\t".join(map(str, r)) + "\n" for r in sorted(hits))
    rows = sorted((analysis.guide_row(g["id"], g["spacer"], a.system, cnt[g["id"]], len(done) == len(chroms), f"{len(done)} of {len(chroms)} chromosomes") for g in guides), key=lambda r: r["_k"])
    cols = ["guide", "spacer", "system", "perfect_sites", "sites_1_mismatch", "sites_2_mismatch", "sites_3_mismatch", "sites_4_mismatch", "searched", "triage"]
    with open(out / "guide_ranking.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    print(f"\nDone. Results in {out}. This screen counts sequence matches only; confirm a shortlist with CRISPOR or Cas-OFFinder.")
    for r in rows: print(f"  {r['guide']:<14} perfect {r['perfect_sites']}  1mm {r['sites_1_mismatch']}  2mm {r['sites_2_mismatch']}  {r['triage']}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("variants"); v.add_argument("--fasta", required=True); v.add_argument("--out", required=True); v.add_argument("--private", action="store_true"); v.add_argument("--boltz", default="boltz")
    c = sub.add_parser("crispr"); c.add_argument("--guides", required=True); c.add_argument("--genome-dir", required=True); c.add_argument("--out", required=True)
    c.add_argument("--system", default="SpCas9"); c.add_argument("--mismatches", type=int, default=3); c.add_argument("--chroms", default="all")
    a = ap.parse_args()
    {"variants": cmd_variants, "crispr": cmd_crispr}[a.cmd](a)
