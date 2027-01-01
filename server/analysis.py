"""Second layer: built-in analyses of finished jobs. They read verified results only and never run anything a volunteer sent.
rank_guides      merges the per-chromosome CRISPR off-target scans of a batch into one table per guide.
compare_variants compares each variant's predicted structure with the wild type and with the wild type's own run-to-run noise.
check_controls   tells you whether known positives outscore known negatives, i.e. whether a screen can be trusted."""
import io, os, re, json, zipfile, math
import numpy as np

MAX_STRUCT_BYTES = 60 * 1024 * 1024

# ---------------------------------------------------------------- CRISPR
def _spec(row):
    return json.loads(row["yaml"])

def _campaign_meta():
    """Optional notes written by tools/pws_campaign.py: where each guide sits in the genome and why the region was chosen."""
    try:
        with open(os.environ.get("CAMPAIGN_META") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "campaign_meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ---------------------------------------------------------------- independent genome check
_COMP = str.maketrans("ACGT", "TGCA")

def _rc(x):
    return x.translate(_COMP)[::-1]

def _ensembl_seq(chrom, start, end):
    """Reference sequence (GRCh38) from Ensembl, cached on disk. Raises if the network is unreachable."""
    import discover
    net = _NET.get("n") or _NET.setdefault("n", discover.Net(os.environ.get("CACHE_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cache")))
    ch = {"M": "MT"}.get(chrom.replace("chr", ""), chrom.replace("chr", ""))
    d = net.json(f"{discover.ENSEMBL}/sequence/region/human/{ch}:{start}..{end}:1?coord_system_version=GRCh38", tries=2, timeout=30)
    return d["seq"].upper()

_NET = {}
MAX_CHECKED = 400

def genome_check(row, fetch=None):
    """Look up the reference genome at the reported position and confirm the guide is really there.
    Position is the leftmost base of the whole target site: the guide then its PAM on the + strand, or the PAM then the guide's reverse complement on the - strand.
    Returns 'confirmed', 'not checked: <why>' or 'MISMATCH: <why>'."""
    try:
        pos = int(row.get("position_GRCh38"))
    except (TypeError, ValueError):
        return "not checked: no position"
    chrom, st, sp, system = str(row.get("chrom") or ""), row.get("strand"), (row.get("spacer") or "").upper(), row.get("system") or "SpCas9"
    if not chrom or st not in ("+", "-") or not sp:
        return "not checked: no position"
    fetch = fetch or _ensembl_seq
    try:
        if system == "SpCas9" and len(sp) == 20:
            seq = fetch(chrom, pos, pos + 22)
            site = seq if st == "+" else _rc(seq)
            if len(site) != 23:
                return "not checked: short sequence returned"
            if site[:20] != sp:
                return "MISMATCH: the guide is not at this position"
            if site[21:23] != "GG":
                return "MISMATCH: no NGG PAM next to the guide"
            return "confirmed"
        seq = fetch(chrom, max(pos - 10, 1), pos + len(sp) + 40)
        return "confirmed (guide found; PAM not checked)" if sp in seq or _rc(sp) in seq else "MISMATCH: the guide is not near this position"
    except Exception as e:
        return "not checked: lookup failed (" + str(e)[:50] + ")"

def add_genome_check(rows, fetch=None, limit=MAX_CHECKED):
    n, down = 0, False
    for r in rows:
        if down:
            r["genome_check"] = "not checked: Ensembl unreachable"
        elif n < limit and r.get("position_GRCh38") not in ("", None):
            r["genome_check"] = genome_check(r, fetch); n += 1
            down = r["genome_check"].startswith("not checked: lookup failed")      # give up after the first failure so an offline server is not slowed down
        else:
            r["genome_check"] = "not checked: no position" if r.get("position_GRCh38") in ("", None) else "not checked: limit"
    return {"checked": sum(not r["genome_check"].startswith("not checked") for r in rows),
            "confirmed": sum(r["genome_check"].startswith("confirmed") for r in rows),
            "mismatch": sum(r["genome_check"].startswith("MISMATCH") for r in rows)}

def rank_guides(c, batch, fetch=None, post=None):
    jobs = c.execute("SELECT id,name,status,yaml,result,syndrome FROM jobs WHERE batch=? AND engine='crispr' ORDER BY id", (batch,)).fetchall()
    if not jobs:
        raise ValueError("no CRISPR jobs in this batch")
    guides, chroms, done = {}, set(), set()
    for j in jobs:
        s = _spec(j); chroms.add(s["chrom"])
        for g in s["guides"]:
            guides.setdefault(g["id"], {"spacer": g["spacer"], "system": s["system"], "maxmm": s["max_mismatches"], "chroms": set(), "cnt": [0] * 5, "alt": [0] * 5, "altjobs": 0, "jobs": 0})
    for j in jobs:
        if j["status"] != "done" or not j["result"] or not os.path.exists(j["result"]):
            continue
        s = _spec(j)
        for g in s["guides"]:
            guides[g["id"]]["jobs"] += 1
            guides[g["id"]]["altjobs"] += bool(s.get("alt_pams"))
        with zipfile.ZipFile(j["result"]) as z:
            for ln in z.read("hits.tsv").decode().splitlines()[1:]:
                f = ln.split("\t")
                main = CAS_MAIN.get(s["system"])
                is_alt = bool(s.get("alt_pams")) and main is not None and f[6][1:] != main[1:]
                guides[f[0]]["alt" if is_alt else "cnt"][int(f[4])] += 1
        done.add(s["chrom"])
        for g in s["guides"]:
            guides[g["id"]]["chroms"].add(s["chrom"])
    rows = []
    for gid, g in guides.items():
        rows.append(guide_row(gid, g["spacer"], g["system"], g["cnt"], len(g["chroms"]) == len(chroms), f"{len(g['chroms'])} of {len(chroms)} chromosomes",
                              g["alt"] if g["jobs"] and g["altjobs"] == g["jobs"] else None))
    rows.sort(key=lambda r: r["_k"])
    for r in rows: del r["_k"]
    ann = {}
    try:
        with open(os.environ.get("REQUESTS_META") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "requests_meta.json"), encoding="utf-8") as f:
            for it in json.load(f).get("items", []):
                if it.get("kind") == "crispr":
                    for g in it.get("guides", []):
                        ann[g["id"]] = {"target": it["key"], "chrom": g.get("chrom", ""), "position_GRCh38": g.get("pos", ""), "strand": g.get("strand", ""), "design_score": g.get("score", "")}
    except Exception:
        pass
    for tname, t in ((_campaign_meta().get("crispr") or {}).get("targets") or {}).items():
        for g in t.get("guides", []):
            ann[g["id"]] = {"target": tname, "chrom": g.get("chrom", ""), "position_GRCh38": g.get("pos", ""), "strand": g.get("strand", ""), "design_score": g.get("score", "")}
    for r in rows:
        r.update(ann.get(r["guide"], {"target": "", "chrom": "", "position_GRCh38": "", "strand": "", "design_score": ""}))
    gc = add_genome_check(rows, fetch)
    import checker_link
    cc = None
    if checker_link.configured():
        def _ctx(r):
            try:
                p = int(r["position_GRCh38"]); return (fetch or _ensembl_seq)(r["chrom"], max(p - 40, 1), p + 62)
            except Exception:
                return None
        cc = checker_link.add_crispor_check(rows, _ctx, post)
    missing = sorted(chroms - done)
    maxmm = max(g["maxmm"] for g in guides.values())
    alt_all = bool(rows) and all(r["alt_pam_sites_1_mismatch"] != "" for r in rows)
    summary = {"title": "CRISPR guide specificity", "guides": len(rows), "chromosomes_searched": len(done), "chromosomes_total": len(chroms),
               "missing": missing, "max_mismatches_searched": maxmm, "genome_position_check": gc, **({"crispor_check": cc} if cc else {}),
               "better": sum(r["triage"].startswith("better") for r in rows),
               "note": ("Counts of places in the reference genome that match each guide with up to %d mismatches next to a valid PAM. "
                        "'better' = the one intended perfect site and nothing within 2 mismatches; 'caution' = sites within 2 mismatches, or no perfect site found; "
                        "'avoid' = more than one perfect site or a site with 1 mismatch. This is a simple screen, not a measured cutting score, and it does not "
                        "weigh where the mismatches fall or whether a site is in a gene. " % maxmm
                        + (("Weaker alternative PAMs (NAG and NGA) were also searched. They are counted in the alt_pam_* columns, apart from the main-PAM counts, "
                            "and a guide that would be 'better' but has such a site within 2 mismatches is shown as 'caution'. " if alt_all else
                            "Only the main PAM of the Cas system is counted (NGG for SpCas9); weaker alternative PAMs such as NAG and NGA were NOT searched in this batch, "
                            "so the CRISPOR website, which adds them to its totals, will show higher numbers for the same guide. ")
                           + "On 14 MAGEL2 guides our NGG counts (1 to 3 mismatches) matched CRISPOR's own site lists exactly. Check a shortlist with CRISPOR or Cas-OFFinder, then in the lab."))
                       + (f" Genome check: {gc['confirmed']} of {len(rows)} guides were looked up in the Ensembl reference genome and found at the reported position next to a valid PAM"
                          + (f"; {gc['mismatch']} did NOT match and should not be used" if gc["mismatch"] else "") + "." if gc["checked"] else "")
                       + (f" CRISPOR cross-check (run separately on the owner's computer): {cc['agree']} of {cc['checked']} checked guides got the same triage class; {cc['differ']} differ, so look at those first. CRISPOR's own totals also include weaker NAG/NGA sites that we do not count, so it can label a guide more cautiously." if cc and cc["checked"] else "")
                       + (f" INCOMPLETE: {len(missing)} chromosome job(s) did not finish ({', '.join(missing)})." if missing else "")}
    extra = ["crispor_perfect", "crispor_sites_1to3_mismatch", "crispor_triage", "crispor_agreement"] if cc is not None else []
    cols = ["guide", "target", "spacer", "system", "chrom", "position_GRCh38", "strand", "design_score", "perfect_sites", "sites_1_mismatch", "sites_2_mismatch", "sites_3_mismatch", "sites_4_mismatch", "alt_pam_sites_1_mismatch", "alt_pam_sites_2_mismatch", "alt_pam_sites_3_mismatch", "searched", "triage", "genome_check"] + extra
    return summary, cols, rows


# ---------------------------------------------------------------- antisense / siRNA oligos
def rank_oligos(c, batch):
    """Merges the transcriptome searches of a batch into one table per oligo. An 'off-target' is a hit in a gene other than the job's target gene.
    Only mature transcripts (Ensembl cDNA and non-coding RNA) are searched: introns and unspliced RNA are not, so this is a first screen."""
    jobs = c.execute("SELECT id,name,status,yaml,result,gene FROM jobs WHERE batch=? AND engine='crispr' ORDER BY id", (batch,)).fetchall()
    jobs = [j for j in jobs if _spec(j).get("task") == "oligo_offtarget"]
    if not jobs:
        raise ValueError("no oligo jobs in this batch")
    ol, sources, done, seed_on = {}, set(), set(), False
    for j in jobs:
        s = _spec(j); sources.add(s["source"]); seed_on = seed_on or s["seed"]
        for g in s["oligos"]:
            ol.setdefault(g["id"], {"seq": g["seq"], "target": j["gene"], "maxmm": s["max_mismatches"], "src": set(), "seed": s["seed"], "on": 0,
                                    "off": {}, "seedg": set()})
    for j in jobs:
        if j["status"] != "done" or not j["result"] or not os.path.exists(j["result"]):
            continue
        s = _spec(j)
        with zipfile.ZipFile(j["result"]) as z:
            for ln in z.read("hits.tsv").decode().splitlines()[1:]:
                f = ln.split("\t"); o = ol[f[0]]; mm = int(f[5])
                if f[2] == o["target"]:
                    o["on"] += mm == 0
                else:
                    o["off"][f[2]] = min(o["off"].get(f[2], 9), mm)
            if s["seed"]:
                for ln in z.read("seed.tsv").decode().splitlines()[1:]:
                    f = ln.split("\t"); ol[f[0]]["seedg"].add(f[1])
        for g in s["oligos"]:
            ol[g["id"]]["src"].add(s["source"])
    rows = []
    for oid, o in ol.items():
        by = [sum(1 for v in o["off"].values() if v == k) for k in range(4)]
        complete = len(o["src"]) == len(sources)
        if by[0] or by[1]: tri, rk = "avoid", 2
        elif by[2] or o["on"] == 0: tri, rk = "caution", 1
        else: tri, rk = "better", 0
        if not complete: tri += " (incomplete)"
        closest = "; ".join(f"{g}({m} mm)" for g, m in sorted(o["off"].items(), key=lambda kv: (kv[1], kv[0]))[:6])
        rows.append({"oligo": oid, "target_gene": o["target"], "sequence": o["seq"], "target_sites": o["on"], "off_target_genes_0_mismatch": by[0],
                     "off_target_genes_1_mismatch": by[1], "off_target_genes_2_mismatch": by[2], "off_target_genes_3_mismatch": by[3],
                     "closest_off_targets": closest, "seed_match_genes": len(o["seedg"]) if o["seed"] and complete else "",
                     "searched": f"{len(o['src'])} of {len(sources)} transcript sets", "triage": tri, "_k": (rk, by[2], by[3], oid)})
    rows.sort(key=lambda r: r["_k"])
    for r in rows: del r["_k"]
    summary = {"title": "Antisense / siRNA off-target screen", "oligos": len(rows), "transcript_sets": sorted(sources), "better": sum(r["triage"].startswith("better") for r in rows),
               "note": ("Counts of genes other than the target that have a transcript matching each oligo's binding site with up to %d mismatches (Ensembl %d, human, "
                        "mature transcripts only: introns and unspliced RNA are NOT searched, and neither is the genome). 'better' = the intended target is hit perfectly and "
                        "no other gene is within 2 mismatches; 'caution' = another gene within 2 mismatches, or the target was not found; 'avoid' = another gene with a perfect or "
                        "1-mismatch match. Paralogs of the target gene count as off-targets. seed_match_genes (siRNA only) is how many genes contain an exact match to letters 2 to 8 of the oligo "
                        "anywhere in a transcript, which is common and only a rough hint. This is a simple screen, not a measured knockdown or toxicity prediction; check a shortlist "
                        "with a dedicated tool and in the lab." % (max(o["maxmm"] for o in ol.values()), 115))}
    cols = ["oligo", "target_gene", "sequence", "target_sites", "off_target_genes_0_mismatch", "off_target_genes_1_mismatch", "off_target_genes_2_mismatch",
            "off_target_genes_3_mismatch", "closest_off_targets", "seed_match_genes", "searched", "triage"]
    return summary, cols, rows


def summarize_folds(c, batch):
    """One table of predicted minimum-free-energy structures (ViennaRNA) for a batch. A prediction from the sequence alone, not a measured structure."""
    jobs = [j for j in c.execute("SELECT id,name,status,yaml,result,gene FROM jobs WHERE batch=? AND engine='crispr' ORDER BY id", (batch,)).fetchall() if _spec(j).get("task") == "rna_fold"]
    if not jobs:
        raise ValueError("no RNA folding jobs in this batch")
    rows, total = [], 0
    for j in jobs:
        s = _spec(j); total += len(s["seqs"])
        if j["status"] != "done" or not j["result"] or not os.path.exists(j["result"]):
            continue
        seqs = {x["id"]: x["seq"] for x in s["seqs"]}
        with zipfile.ZipFile(j["result"]) as z:
            for ln in z.read("fold.tsv").decode().splitlines()[1:]:
                i, n, e, st = ln.split("\t"); n = int(n); e = float(e)
                rows.append({"sequence_id": i, "gene": j["gene"], "length": n, "mfe_kcal_per_mol": e, "mfe_per_nt": round(e / n, 3),
                             "paired_fraction": round(2 * st.count("(") / n, 3), "sequence": seqs[i].replace("T", "U"), "structure": st})
    rows.sort(key=lambda r: (r["mfe_per_nt"], r["sequence_id"]))
    cols = ["sequence_id", "gene", "length", "mfe_kcal_per_mol", "mfe_per_nt", "paired_fraction", "sequence", "structure"]
    return {"title": "RNA minimum-free-energy structures", "sequences": total, "done": len(rows),
            "note": "Predicted with ViennaRNA (lowest-energy fold of the sequence alone, given temperature). This is a computer prediction of one structure; real RNA may fold "
                    "differently in the cell, bind proteins, or switch between shapes. Treat it as a hypothesis to test, not a result."}, cols, rows

# ---------------------------------------------------------------- structures
def read_ca(blob, name):
    """CA atoms of the first protein chain: {residue number: (x, y, z, bfactor)}. Reads mmCIF or PDB text."""
    text = blob.decode("utf-8", "ignore")
    out, chain = {}, None
    if name.lower().endswith(".pdb"):
        for ln in text.splitlines():
            if ln.startswith("ATOM") and ln[12:16].strip() == "CA":
                ch = ln[21]
                chain = chain or ch
                if ch != chain: continue
                try: out[int(ln[22:26])] = (float(ln[30:38]), float(ln[38:46]), float(ln[46:54]), float(ln[60:66]))
                except ValueError: continue
        return out
    lines = text.splitlines(); cols = []; i = 0
    while i < len(lines):
        if lines[i].strip() == "loop_" and i + 1 < len(lines) and lines[i + 1].startswith("_atom_site."):
            j = i + 1
            while j < len(lines) and lines[j].startswith("_atom_site."):
                cols.append(lines[j].strip()[len("_atom_site."):]); j += 1
            ix = {k: n for n, k in enumerate(cols)}
            atom = ix.get("label_atom_id", ix.get("auth_atom_id")); ch_i = ix.get("label_asym_id", ix.get("auth_asym_id"))
            seq = ix.get("label_seq_id", ix.get("auth_seq_id")); bf = ix.get("B_iso_or_equiv")
            xs = [ix.get("Cartn_x"), ix.get("Cartn_y"), ix.get("Cartn_z")]
            if None in (atom, ch_i, seq) or None in xs: return {}
            while j < len(lines) and not lines[j].startswith(("loop_", "_", "#", "data_")):
                f = lines[j].split()
                j += 1
                if len(f) < len(cols) or f[atom].strip("\"'") != "CA": continue
                chain = chain or f[ch_i]
                if f[ch_i] != chain: continue
                try: out[int(f[seq])] = (float(f[xs[0]]), float(f[xs[1]]), float(f[xs[2]]), float(f[bf]) if bf is not None else 0.0)
                except ValueError: continue
            return out
        i += 1
    return out

def kabsch(P, Q):
    """Best rigid fit of P onto Q. Returns the RMSD and the distance each residue moves after fitting."""
    Pc, Qc = P - P.mean(0), Q - Q.mean(0)
    U, S, Vt = np.linalg.svd(Pc.T @ Qc)
    d = np.sign(np.linalg.det(U @ Vt))
    R = U @ np.diag([1, 1, d]) @ Vt
    moved = np.linalg.norm(Pc @ R - Qc, axis=1)
    return float(math.sqrt((moved ** 2).mean())), moved

def _struct_from_zip(path):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith((".cif", ".pdb"))]
        pick = next((n for n in names if "model_0" in n), names[0] if names else None)
        if not pick or z.getinfo(pick).file_size > MAX_STRUCT_BYTES: return {}
        return read_ca(z.read(pick), pick)

def compare(ref, var):
    common = sorted(set(ref) & set(var))
    if len(common) < 10: return None
    P = np.array([var[i][:3] for i in common]); Q = np.array([ref[i][:3] for i in common])
    rmsd, moved = kabsch(P, Q)
    return rmsd, moved, common

def variant_table(ref_name, ref_ca, noise, variants, ref_metrics):
    """variants: list of {name, status, ca, metrics}. Pure function, used by the server and by tools/local_run.py."""
    threshold = max(2 * noise, 1.0) if noise is not None else 2.0
    rows = []
    for j in variants:
        row = {"variant": j["name"], "status": j["status"]}
        if j["status"] == "done" and j.get("ca"):
            var_ca = j["ca"]; r = compare(ref_ca, var_ca)
            if r:
                rmsd, moved, common = r
                top = np.argsort(-moved)[:3]
                m = re.search(r"_([A-Z])(\d+)([A-Z]|stop)$", j["name"]); pos = int(m.group(2)) if m else None
                def mean_b(ca, lo, hi):
                    v = [ca[i][3] for i in range(lo, hi + 1) if i in ca]; return sum(v) / len(v) if v else None
                bl = lambda ca: mean_b(ca, min(ca), max(ca))
                local = (mean_b(var_ca, pos - 5, pos + 5), mean_b(ref_ca, pos - 5, pos + 5)) if pos else (None, None)
                vm = j.get("metrics") or {}
                row.update({"residues_compared": len(common), "ca_rmsd_A": round(rmsd, 2), "largest_shifts": ", ".join(f"{common[k]}:{moved[k]:.1f}A" for k in top),
                            "plddt_change": round(bl(var_ca) - bl(ref_ca), 1) if var_ca and ref_ca else "",
                            "plddt_change_near_site": round(local[0] - local[1], 1) if None not in local else "",
                            "confidence_change": round(vm.get("confidence_score", 0) - ref_metrics.get("confidence_score", 0), 3) if "confidence_score" in vm and "confidence_score" in ref_metrics else "",
                            "verdict": "larger than noise" if rmsd > threshold else "within noise"})
            else:
                row["verdict"] = "no structure to compare"
        else:
            row["verdict"] = "not finished"
        rows.append(row)
    rows.sort(key=lambda r: -(r.get("ca_rmsd_A") or -1))
    cols = ["variant", "status", "residues_compared", "ca_rmsd_A", "largest_shifts", "plddt_change", "plddt_change_near_site", "confidence_change", "verdict"]
    summary = {"title": "Variant structures compared with wild type", "variants": len(rows), "wildtype": ref_name,
               "noise_rmsd_A": round(noise, 2) if noise is not None else None, "threshold_A": round(threshold, 2),
               "larger_than_noise": sum(r.get("verdict") == "larger than noise" for r in rows),
               "note": ("Each variant is superposed on the wild type using the alpha-carbon atoms of the first chain, then the RMSD and per-residue shifts are measured. "
                        + (f"Running the wild type twice gave an RMSD of {noise:.2f} A on its own, so only differences above {threshold:.2f} A are marked 'larger than noise'. "
                           if noise is not None else "There was only one wild-type run, so run-to-run noise could not be measured; a fixed 2 A cut-off was used. ")
                        + "pLDDT change is the Boltz confidence stored in the file. Much of MAGEL2 is intrinsically disordered, where predicted structures vary a lot and a difference "
                          "means little. These are computer predictions that a lab would need to test.")}
    return summary, cols, rows

def compare_variants(c, batch):
    jobs = c.execute("SELECT id,name,status,result,metrics,syndrome FROM jobs WHERE batch=? AND COALESCE(engine,'boltz')='boltz' ORDER BY id", (batch,)).fetchall()
    ref = next((j for j in jobs if re.search(r"(^|_)wildtype$", j["name"], re.I)), None)
    if not ref:
        raise ValueError("no job named ..._wildtype in this batch, so there is nothing to compare against")
    if ref["status"] != "done":
        raise ValueError("the wild-type job did not finish")
    ref_ca = _struct_from_zip(ref["result"])
    # run-to-run noise: the two verified runs of the wild type, compared with each other
    paths = [r["path"] for r in c.execute("SELECT path FROM runs WHERE job_id=? AND status='done' AND path IS NOT NULL ORDER BY id", (ref["id"],))]
    noise = None
    if len(paths) >= 2:
        r = compare(_struct_from_zip(paths[0]), _struct_from_zip(paths[1]))
        noise = r[0] if r else None
    variants = [{"name": j["name"], "status": j["status"], "metrics": json.loads(j["metrics"] or "{}"),
                 "ca": _struct_from_zip(j["result"]) if j["status"] == "done" and j["result"] and os.path.exists(j["result"]) else None}
                for j in jobs if j is not ref]
    return variant_table(ref["name"], ref_ca, noise, variants, json.loads(ref["metrics"] or "{}"))

CAS_MAIN = {"SpCas9": "NGG"}          # systems where weaker alternative PAMs (NAG, NGA) can also be searched

def guide_row(gid, spacer, system, cnt, complete, searched, alt=None):
    m0, m1, m2, m3, m4 = cnt
    if m0 > 1 or m1 > 0: tri, rk = "avoid", 2
    elif m2 > 0 or m0 == 0: tri, rk = "caution", 1
    else: tri, rk = "better", 0
    if alt is not None and rk == 0 and (alt[0] + alt[1] + alt[2]) > 0:
        tri, rk = "caution", 1                                    # weak NAG/NGA sites within 2 mismatches: worth a look, never 'avoid' on their own
    if not complete: tri += " (incomplete)"
    extra = ({"alt_pam_sites_1_mismatch": alt[1], "alt_pam_sites_2_mismatch": alt[2], "alt_pam_sites_3_mismatch": alt[3]} if alt is not None
             else {"alt_pam_sites_1_mismatch": "", "alt_pam_sites_2_mismatch": "", "alt_pam_sites_3_mismatch": ""})
    return {**extra, "guide": gid, "spacer": spacer, "system": system, "perfect_sites": m0, "sites_1_mismatch": m1, "sites_2_mismatch": m2,
            "sites_3_mismatch": m3, "sites_4_mismatch": m4, "searched": searched, "triage": tri, "_k": (rk, m2, m3, m4, gid)}

# ---------------------------------------------------------------- controls
SCORE_PREF = ("affinity_probability_binary", "iptm", "confidence_score")

def check_controls(c, batch):
    """Do known positives score higher than known negatives? A control's name starts with pos_ or neg_ (or has +pos_ / +neg_ for a compound). Tells you if a screen can be trusted."""
    jobs = c.execute("SELECT id,name,status,metrics FROM jobs WHERE batch=? AND COALESCE(engine,'boltz')='boltz' ORDER BY id", (batch,)).fetchall()
    items = []
    for j in jobs:
        lab = "positive" if re.search(r"(^|\+)pos_", j["name"], re.I) else "negative" if re.search(r"(^|\+)neg_", j["name"], re.I) else None
        if lab and j["status"] == "done":
            items.append((j["name"], lab, json.loads(j["metrics"] or "{}")))
    key = next((k for k in SCORE_PREF if items and all(k in m for _, _, m in items)), None)
    if not key:
        raise ValueError("no finished controls with a common score yet")
    pos = [(n, m[key]) for n, l, m in items if l == "positive"]; neg = [(n, m[key]) for n, l, m in items if l == "negative"]
    auc = None
    if pos and neg:
        auc = sum((p > q) + 0.5 * (p == q) for _, p in pos for _, q in neg) / (len(pos) * len(neg))
    if len(pos) < 3 or len(neg) < 3: verdict = "too few controls to judge (use at least 3 known positives and 3 known negatives)"
    elif auc >= 0.8: verdict = "the screen separates known positives from negatives"
    elif auc >= 0.6: verdict = "weak separation: treat rankings with great caution"
    else: verdict = "the screen does NOT separate the controls: do not trust its rankings"
    rows = sorted(([{"control": n, "label": "positive" if (n, s) in pos else "negative", "score": round(s, 4)} for n, s in pos + neg]), key=lambda r: -r["score"])
    for i, r in enumerate(rows, 1): r["rank"] = i
    summary = {"title": "Controls check", "score_used": key, "positives": len(pos), "negatives": len(neg), "auc": round(auc, 2) if auc is not None else None, "verdict": verdict,
               "note": (f"Scored with {key}. AUC is the chance that a random known positive scores above a random known negative: 1.0 is perfect, 0.5 is a coin flip. "
                        f"Result: {verdict}. A screen that cannot tell known binders from decoys cannot be trusted to rank new compounds. With few controls this number is itself uncertain.")}
    return summary, ["rank", "control", "label", "score"], rows

# ---------------------------------------------------------------- docking: rank compounds
ATOM_RE = re.compile(r"Cl|Br|\[[^\]]+\]|[BCNOPSFIcnops]")

def heavy_atoms(smiles):
    """Rough count of non-hydrogen atoms from a SMILES string (good enough to spot a size bias)."""
    n = 0
    for tok in ATOM_RE.findall(smiles):
        if tok.startswith("["):
            if re.match(r"\[\d*(H|D)[+\-\d]*\]", tok):
                continue
        n += 1
    return n

def _auc(pos, neg):
    return sum((p > q) + 0.5 * (p == q) for p in pos for q in neg) / (len(pos) * len(neg))

def rank_compounds(c, batch):
    """Ranks the docked compounds by Vina score (lower, more negative, is a stronger predicted fit) and, when the batch has
    known binders (pos_) and decoys (neg_), says whether the screen can tell them apart and whether it is just measuring size."""
    jobs = c.execute("SELECT status,yaml,metrics FROM jobs WHERE batch=? AND COALESCE(engine,'boltz')='vina' ORDER BY id", (batch,)).fetchall()
    if not jobs:
        raise ValueError("no docking jobs in this batch")
    comps = []
    for j in jobs:
        spec = json.loads(j["yaml"]); m = json.loads(j["metrics"] or "{}")
        for i, x in enumerate(spec["ligands"]):
            sc = m.get(f"s{i}") if j["status"] == "done" else None
            lab = "positive" if x["id"].lower().startswith("pos_") else "negative" if x["id"].lower().startswith("neg_") else ""
            comps.append({"compound": x["id"], "label": lab, "score": sc, "heavy": heavy_atoms(x["smiles"]), "smiles": x["smiles"],
                          "status": "docked" if sc is not None else ("not docked" if j["status"] == "done" else "not finished")})
    done = sorted([r for r in comps if r["score"] is not None], key=lambda r: r["score"])
    rows = []
    for k, r in enumerate(done, 1):
        rows.append({"rank": k, "compound": r["compound"], "label": r["label"], "score_kcal_mol": round(r["score"], 2), "approx_heavy_atoms": r["heavy"],
                     "score_per_heavy_atom": round(r["score"] / r["heavy"], 3) if r["heavy"] else "", "smiles": r["smiles"], "status": r["status"]})
    rows += [{"rank": "", "compound": r["compound"], "label": r["label"], "score_kcal_mol": "", "approx_heavy_atoms": r["heavy"], "score_per_heavy_atom": "",
              "smiles": r["smiles"], "status": r["status"]} for r in comps if r["score"] is None]
    pos = [r for r in done if r["label"] == "positive"]; neg = [r for r in done if r["label"] == "negative"]
    auc = auc_size = None
    if len(pos) >= 1 and len(neg) >= 1:
        auc = _auc([-r["score"] for r in pos], [-r["score"] for r in neg])           # a more negative score is a better predicted fit
        auc_size = _auc([r["heavy"] for r in pos], [r["heavy"] for r in neg])
    if auc is None:
        verdict = "no controls in this batch, so the ranking cannot be checked: add at least 3 known binders named pos_... and 3 known non-binders named neg_..."
    elif len(pos) < 3 or len(neg) < 3:
        verdict = "too few controls to judge (use at least 3 known binders and 3 known non-binders)"
    elif auc >= 0.8: verdict = "the screen separates known binders from non-binders"
    elif auc >= 0.6: verdict = "weak separation: treat the ranking with great caution"
    else: verdict = "the screen does NOT separate the controls: do not trust this ranking"
    size_warn = ""
    if auc is not None and len(pos) >= 3 and len(neg) >= 3 and auc_size >= 0.75:
        size_warn = (f" Warning: the controls also differ in size, and size alone separates them with AUC {auc_size:.2f}, so a good score may just mean a bigger molecule. "
                     "Check the per-atom column, or use decoys of similar size.")
    if size_warn and verdict.startswith("the screen separates"):
        verdict = "the controls are separated, but molecule size alone separates them just as well, so this does not yet show that the screen can tell binders apart"
    summary = {"title": "Docking: compounds ranked", "size_warning": bool(size_warn), "compounds": len(comps), "docked": len(done), "not_docked": sum(r["status"] == "not docked" for r in comps),
               "not_finished": sum(r["status"] == "not finished" for r in comps), "positives": len(pos), "negatives": len(neg),
               "auc": round(auc, 2) if auc is not None else None, "auc_size_only": round(auc_size, 2) if auc_size is not None else None, "verdict": verdict,
               "note": ("Each compound was docked into the protein with AutoDock Vina. The score is a predicted binding energy in kcal/mol: more negative means a stronger predicted fit. "
                        "Vina scores are rough: they rank real binders above random compounds only modestly, they favour larger molecules, and they cannot say whether a compound works in a body. "
                        f"Controls: {verdict}.{size_warn} A lab would need to test any compound before it means anything.")}
    cols = ["rank", "compound", "label", "score_kcal_mol", "approx_heavy_atoms", "score_per_heavy_atom", "smiles", "status"]
    return summary, cols, rows

ANALYZERS = {"rank_guides": rank_guides, "compare_variants": compare_variants, "check_controls": check_controls, "rank_compounds": rank_compounds, "rank_oligos": rank_oligos, "summarize_folds": summarize_folds}
