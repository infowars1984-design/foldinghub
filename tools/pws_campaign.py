#!/usr/bin/env python3
"""PWS / Schaaf-Yang starter campaign: turns PUBLIC data into real jobs for the hub.

Run it on the server PC (it needs the internet and the local server). It never reads or sends anything about a person.
It uses only public sources:  Ensembl (genome sequence), RCSB PDB (protein structures), ChEMBL (approved drugs).

  python pws_campaign.py            PLAN only: fetch, design, write campaign\\ files and a report. Nothing is queued.
  python pws_campaign.py --queue    Same, then queue the jobs on the server at http://localhost:8000 (reads ADMIN_TOKEN from ..\\.env)

Options:  --server URL   --env PATH   --out DIR   --compounds N (drugs per target, default 400, max 2000)
          --max-targets N (docking targets to queue, default 3)   --guides N (guides per CRISPR target, default 20)
          --skip-crispr  --skip-docking

CRISPR part: finds SpCas9 (NGG) guides in regions of interest, keeps the ones with sensible GC and no poly-T, and queues genome-wide
off-target checks (volunteers run them). The server then ranks the guides. These are CANDIDATES for researchers, not proven guides.
Docking part: for each target protein it finds a public X-ray/cryo-EM structure that already holds a drug-like ligand, docks approved
drugs into that ligand's pocket with AutoDock Vina, and includes the original ligand as a positive control (pos_...). A docking score is a
hypothesis. It has to be tested in a lab before it means anything."""
import os, re, sys, json, time, csv, argparse, pathlib, urllib.request, urllib.error, urllib.parse
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server"))
from discover import *
from discover import UA, ENSEMBL, NOT_DRUGS, STD_CHROMS, STD3, SMILES_OK, ATOM_RE

OUT_DEFAULT = "campaign"

# ---------------------------------------------------------------- what to work on
# CRISPR regions. kind: "gene_exons" = first exons of the canonical transcript, "gene_cds" = whole single-exon gene,
# "promoter" = window around the transcription start, "snorna" = each listed small RNA gene.
CRISPR_TARGETS = [
    {"name": "SNRPN_promoter", "symbol": "SNRPN", "kind": "promoter", "up": 400, "down": 600, "syndrome": "Prader-Willi syndrome",
     "why": "The PWS imprinting centre sits at the SNRPN promoter. Reactivating the silent maternal copy is a published strategy (epigenetic editing)."},
    {"name": "SNORD116", "symbols": [f"SNORD116-{i}" for i in range(1, 30)], "kind": "snorna", "per_gene": 2, "syndrome": "Prader-Willi syndrome",
     "why": "The SNORD116 cluster is the smallest region whose loss causes the PWS picture. Guides here are for activation or tracking studies."},
    {"name": "MAGEL2", "symbol": "MAGEL2", "kind": "gene_cds", "syndrome": "Schaaf-Yang syndrome",
     "why": "MAGEL2 is one exon. Truncating variants cause Schaaf-Yang syndrome. Candidates for allele-specific knockdown or editing research."},
    {"name": "SMCHD1", "symbol": "SMCHD1", "kind": "gene_exons", "exons": 3, "syndrome": "Prader-Willi syndrome",
     "why": "Lowering SMCHD1 is a reported route to switch the maternal PWS region back on (see FPWR Scientific Day abstracts)."},
    {"name": "ZNF274", "symbol": "ZNF274", "kind": "gene_exons", "exons": 3, "syndrome": "Prader-Willi syndrome",
     "why": "ZNF274 helps keep the maternal SNORD116 region silent. Reducing it has been explored as a PWS strategy. Check the literature before relying on this."},
]

# Docking targets: UniProt accession, gene, syndrome, why it matters. The structure is found automatically.
DOCK_TARGETS = [
    {"acc": "Q93009", "gene": "USP7", "syndrome": "Schaaf-Yang syndrome", "why": "USP7 is a MAGEL2 partner (MUST complex). Many drug-bound structures exist."},
    {"acc": "P30559", "gene": "OXTR", "syndrome": "Prader-Willi syndrome", "why": "Oxytocin receptor, a main PWS drug target."},
    {"acc": "P32245", "gene": "MC4R", "syndrome": "Prader-Willi syndrome", "why": "Melanocortin-4 receptor, central to appetite control."},
    {"acc": "P43220", "gene": "GLP1R", "syndrome": "Prader-Willi syndrome", "why": "GLP-1 receptor, studied for weight and metabolism in PWS."},
    {"acc": "Q92847", "gene": "GHSR", "syndrome": "Prader-Willi syndrome", "why": "Ghrelin receptor. Ghrelin is very high in PWS."},
    {"acc": "Q14654", "gene": "KCNJ11", "syndrome": "Prader-Willi syndrome", "why": "KATP channel pore (diazoxide choline acts on KATP)."},
    {"acc": "Q09428", "gene": "ABCC8", "syndrome": "Prader-Willi syndrome", "why": "KATP channel SUR1 subunit, the diazoxide binding side."},
    {"acc": "A6NHR9", "gene": "SMCHD1", "syndrome": "Prader-Willi syndrome", "why": "Epigenetic regulator. Lowering it may reactivate the maternal region."},
]













def design_crispr(net, per_target, log=print):
    plan = []
    for t in CRISPR_TARGETS:
        log(f"CRISPR target {t['name']} ...")
        try:
            regs = regions_for(net, t, log)
        except Exception as e:
            log(f"   skipped: {e}"); continue
        allg = []
        for label, chrom, lo, hi in regs:
            try:
                seq = ens_seq(net, chrom, lo, hi)
            except Exception as e:
                log(f"   {label} {chrom}:{lo}-{hi}: could not fetch sequence ({e}), skipped"); continue
            if len(seq) < 23: continue
            gs = find_guides(seq, chrom, lo)
            if t["kind"] == "snorna":
                gs = pick(gs, t["per_gene"], label)
            allg += gs
        chosen = allg if t["kind"] == "snorna" else pick(allg, per_target, t["name"])
        if t["kind"] == "snorna":                                     # ids already unique per gene; make unique overall
            for i, g in enumerate(chosen, 1): g["id"] = f"{g['id']}"[:34] + f"_{i}"
        log(f"   {len(chosen)} guides picked from {len(regs)} region(s), {sum(r[3]-r[2]+1 for r in regs)} bp")
        if chosen:
            plan.append({"target": t["name"], "syndrome": t["syndrome"], "gene": t.get("symbol", "SNORD116")[:40], "why": t["why"], "guides": chosen})
    return plan














# ---------------------------------------------------------------- the server
class Hub:
    def __init__(self, base, token):
        self.base, self.token = base.rstrip("/"), token

    def call(self, path, payload=None, headers=None):
        h = {"Content-Type": "application/json", "User-Agent": UA, **(headers or {})}
        req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode() if payload is not None else None, headers=h,
                                     method="POST" if payload is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{path}: HTTP {e.code} {e.read().decode('utf-8','replace')[:300]}")

    def admin(self, path, payload):
        return self.call(path, payload, {"X-Admin-Token": self.token})

def read_token(env_path):
    for ln in pathlib.Path(env_path).read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"')
    raise SystemExit("ADMIN_TOKEN not found in " + str(env_path))

def crispr_jobs(plan, chroms):
    jobs = []
    for p in plan:
        gs = p["guides"]
        for gi in range(0, len(gs), 20):
            grp = [{"id": g["id"], "spacer": g["spacer"]} for g in gs[gi:gi + 20]]
            for ch in chroms:
                spec = {"task": "offtarget", "system": "SpCas9", "guides": grp, "max_mismatches": 3, "genome": "hg38", "chrom": ch}
                jobs.append({"name": f"off-target {p['target']} {ch} part {gi // 20 + 1}", "syndrome": p["syndrome"], "gene": p["gene"], "kind": "offtarget",
                             "yaml": json.dumps(spec, separators=(",", ":")), "priority": 0, "engine": "crispr"})
    return jobs

def meta_path(here):
    return here.parent / "data" / "campaign_meta.json"

def load_meta(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

def crispr_meta_from_csv(csv_path, batch):
    """Rebuilds the CRISPR notes from a campaign\\crispr_guides.csv written earlier (used when CRISPR jobs were queued before the notes file existed)."""
    tg = {t["name"]: t for t in CRISPR_TARGETS}; out = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = tg.get(r["target"], {})
            e = out.setdefault(r["target"], {"gene": t.get("symbol", "SNORD116"), "syndrome": t.get("syndrome", ""), "why": t.get("why", ""), "guides": []})
            e["guides"].append({"id": r["guide_id"], "spacer": r["spacer_5to3"], "strand": r["strand"], "chrom": r["chrom"], "pos": int(r["position_GRCh38"]), "score": float(r["design_score"])})
    return {"batch": batch, "targets": out}

def replace_old_docking(hub, log):
    jobs = hub.call("/api/jobs?engine=vina&limit=200")["jobs"]
    mine = [j for j in jobs if str(j.get("batch") or "").startswith("dock-")]
    started = [j for j in mine if j["status"] != "queued"]
    if started:
        log(f"NOT replacing: {len(started)} earlier docking job(s) have already started. Leaving them alone and adding the new ones.")
        return
    for i in range(0, len(mine), 200):
        hub.admin("/api/admin/delete", {"ids": [j["id"] for j in mine[i:i + 200]]})
    log(f"removed {len(mine)} earlier queued docking jobs (they had too few controls)")

# ---------------------------------------------------------------- main
def main():
    here = pathlib.Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="PWS / Schaaf-Yang starter campaign")
    ap.add_argument("--queue", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(here.parent / ".env")); ap.add_argument("--out", default=str(here.parent / OUT_DEFAULT))
    ap.add_argument("--compounds", type=int, default=400); ap.add_argument("--max-targets", type=int, default=3)
    ap.add_argument("--guides", type=int, default=20); ap.add_argument("--skip-crispr", action="store_true"); ap.add_argument("--skip-docking", action="store_true")
    ap.add_argument("--replace-docking", action="store_true", help="first delete this campaign's earlier docking jobs, but only if none has started")
    ap.add_argument("--meta", default="", help="where to write the notes the server reads (default: ..\\data\\campaign_meta.json)")
    ap.add_argument("--crispr-batch", default="pws-" + time.strftime("%Y%m%d"))
    a = ap.parse_args()
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "campaign-log.txt", "a", encoding="utf-8")
    def log(*x):
        s = " ".join(str(i) for i in x); print(s, flush=True); logf.write(s + "\n"); logf.flush()
    log("=== campaign", time.strftime("%Y-%m-%d %H:%M:%S"), "queue" if a.queue else "plan only")
    net = Net(out / "cache", log)
    report = ["# PWS / Schaaf-Yang starter campaign", "", "Built only from public data (Ensembl, RCSB PDB, ChEMBL). Candidates, not results.", ""]
    jobs_crispr, dock_plan = [], []

    if not a.skip_crispr:
        plan = design_crispr(net, a.guides, log)
        with open(out / "crispr_guides.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["target", "guide_id", "spacer_5to3", "strand", "chrom", "position_GRCh38", "design_score", "why_this_region"])
            for p in plan:
                for g in p["guides"]: w.writerow([p["target"], g["id"], g["spacer"], g["strand"], g["chrom"], g["pos"], g["score"], p["why"]])
        jobs_crispr = crispr_jobs(plan, [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"])
        report += ["## CRISPR guide candidates", ""] + [f"- **{p['target']}** ({p['syndrome']}): {len(p['guides'])} guides. {p['why']}" for p in plan] + [""]
        log(f"CRISPR: {sum(len(p['guides']) for p in plan)} guides, {len(jobs_crispr)} off-target jobs")

    if not a.skip_docking:
        log("Fetching approved drugs ...")
        comps = chembl_approved(net, min(a.compounds, 2000), log)
        for t in DOCK_TARGETS:
            if len(dock_plan) >= a.max_targets: break
            log(f"Docking target {t['gene']} ({t['acc']}) ...")
            try:
                st = find_structure(net, t["acc"], log)
            except Exception as e:
                log(f"   skipped: {e}"); continue
            if not st:
                log("   no usable structure with a drug-like ligand"); continue
            pos = []
            for code in [st["ligand"]] + [o[0] for o in st.get("others", [])]:
                sm = ligand_smiles(net, code)
                c = clean_compound("pos_" + code, sm, {x[0] for x in pos}) if sm else None
                if c: pos.append(c)
            if len(pos) < 6:
                have = {x[1] for x in pos}
                for c in chembl_actives(net, t["acc"], 6, log):
                    if c[1] not in have and len(pos) < 6: pos.append(c); have.add(c[1])
            pool = [x for x in comps if x[1] not in {p_[1] for p_ in pos}]
            neg, rest = make_decoys(pos, pool)
            log(f"   structure {st['pdb']} chain {st['chains']}, pocket of {st['ligand']}; {len(pos)} known ligands (controls), {len(neg)} size-matched decoys")
            if len(pos) < 3 or len(neg) < 3:
                log("   WARNING: fewer than 3 positives or negatives, so the screen's verdict will read 'too few controls'")
            dock_plan.append({**t, **st, "npos": len(pos), "nneg": len(neg), "ligands": pos + neg + rest[:max(1, min(a.compounds, 2000) - len(pos) - len(neg))]})
        report += ["## Docking screens", "",
               "How to read these: the server checks whether known ligands of the same protein (pos_) outscore size-matched decoys (neg_). If they do not, do not trust the ranking. "
               "Positives come from other structures of the same protein and may bind a different site. Decoys are approved drugs presumed not to bind. Neither is proven.", ""] + [f"- **{d['gene']}**: structure {d['pdb']}, pocket of ligand {d['ligand']}, {len(d['ligands'])} compounds, {d['npos']} known-ligand controls and {d['nneg']} size-matched decoys. {d['why']}" for d in dock_plan] + [""]
        (out / "docking_targets.json").write_text(json.dumps([{k: v for k, v in d.items() if k not in ("text", "ligands", "others")} | {"compounds": len(d["ligands"])} for d in dock_plan], indent=1), encoding="utf-8")

    (out / "REPORT.md").write_text("\n".join(report), encoding="utf-8")
    log("Plan written to", out)
    if not a.queue:
        log("PLAN ONLY. Run again with --queue to put these jobs on the server."); return

    hub = Hub(a.server, read_token(a.env))
    batch_tag = a.crispr_batch
    mp = pathlib.Path(a.meta) if a.meta else meta_path(here); meta = load_meta(mp); today = time.strftime("%Y-%m-%d")
    meta["generated_ts"] = time.time()
    meta["sources"] = [
        {"name": "Ensembl REST", "what": "human genome sequence (GRCh38) and gene positions for guide design", "url": "https://rest.ensembl.org", "accessed": today},
        {"name": "RCSB Protein Data Bank", "what": "experimental protein structures with bound ligands", "url": "https://www.rcsb.org", "accessed": today},
        {"name": "ChEMBL", "what": "approved drugs used as the screening set", "url": "https://www.ebi.ac.uk/chembl/", "accessed": today},
        {"name": "AutoDock Vina 1.2.5", "what": "docking program run by volunteers", "url": "https://github.com/ccsb-scripps/AutoDock-Vina", "accessed": today}]
    if jobs_crispr:
        meta["crispr"] = {"batch": batch_tag + "-crispr", "targets": {p["target"]: {"gene": p["gene"], "syndrome": p["syndrome"], "why": p["why"],
                          "guides": [{"id": g["id"], "spacer": g["spacer"], "strand": g["strand"], "chrom": g["chrom"], "pos": g["pos"], "score": g["score"]} for g in p["guides"]]} for p in plan}}
    elif a.skip_crispr and not meta.get("crispr") and (out / "crispr_guides.csv").exists():
        meta["crispr"] = crispr_meta_from_csv(out / "crispr_guides.csv", batch_tag + "-crispr")
    if a.replace_docking and dock_plan:
        replace_old_docking(hub, log)
    if jobs_crispr:
        for i in range(0, len(jobs_crispr), 100):
            hub.admin("/api/jobs", [{**j, "batch": batch_tag + "-crispr", "on_done": "rank_guides"} for j in jobs_crispr[i:i + 100]])
        log(f"queued {len(jobs_crispr)} CRISPR jobs (batch {batch_tag}-crispr)")
    if dock_plan:
        key = hub.admin("/api/keys", {"name": "pws-campaign"})["key"]
        for d in dock_plan:
            lines = "\n".join(f"{n},{s}" for n, s in d["ligands"])
            body = {"syndrome": d["syndrome"], "gene": d["gene"], "receptor": d["text"], "chains": d["chains"], "center": d["center"], "size": 22,
                    "exhaustiveness": 8, "ligands": lines}
            try:
                r = hub.call("/api/submit-vina", body, {"X-Researcher-Key": key})
                log(f"queued docking {d['gene']}: {r['added']} jobs, {r['compounds']} compounds, batch {r['batch']}, controls {r['controls']}")
                dm = meta.setdefault("docking", [])
                dm[:] = [x for x in dm if x["key"] != f"{d['gene']}-docking"]
                dm.append({"key": f"{d['gene']}-docking", "gene": d["gene"], "syndrome": d["syndrome"], "why": d["why"], "pdb": d["pdb"], "ligand": d["ligand"], "chain": d["chains"],
                           "batch": r["batch"], "n_compounds": r["compounds"], "npos": d["npos"], "nneg": d["nneg"], "accessed": today})
            except Exception as e:
                log(f"docking {d['gene']} refused: {e}")
    mp.parent.mkdir(parents=True, exist_ok=True); mp.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    log("notes for the summary pages written to", mp)
    log("DONE")

if __name__ == "__main__":
    main()