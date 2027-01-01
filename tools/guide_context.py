#!/usr/bin/env python3
"""Add epigenome-editing context and plain-language flags to a ranked CRISPR guide table. Reads results only; changes nothing on the server.

What it adds to each guide:
  nearest_validated_guide / _effector / distance_to_validated_bp
      the closest guide that Rohm et al. 2025 (Cell Genomics) tested and found to work in cells, on the same chromosome.
      Positions come from our own genome search of those guides (perfect-match sites in hits.tsv), not from a liftover.
  epi_zone
      'Tet1 zone (PWS-IC)', 'VP64 zone (mat1)', 'VP64 zone (mat2)' or 'KRAB zone (pat#)' if the guide sits within --window bp of
      the validated guides of that region. Nearness to a validated region is a reason to test a guide, not evidence that it works.
  multi_copy_flag
      'multi-copy target (N perfect sites)' when the guide has 2 or more perfect sites (for example SNORD116, which has many copies).
      Such a guide is labelled 'avoid' by the triage because it hits more than one place; here we say whether that is a problem
      or the point (a cluster-wide guide).
  pam_flag
      guides known to need a PAM other than NGG (our search counts NGG only, so their on-target site can look missing).
  epi_shortlist
      'yes' when triage is 'better', the guide is in an epi zone and it is not multi-copy. A shortlist to test first, nothing more.

Usage (on the PC, from the source folder):
  python tools/guide_context.py --ranked pws-ranked-guides-with-efficiency.csv --db server/data/jobs.db \
      --results server/data/results --rohm-batch published-rohm-20270101 --out pws-ranked-guides-epi-context.csv
"""
import argparse, csv, json, os, sqlite3, zipfile, shutil, tempfile

# Guides we know were designed for a different PAM than NGG. Add to this list, or pass --non-ngg ID=note.
NON_NGG = {
    "PUB_SNORD116_bs_SEQ43": "designed for a VQR SpCas9 variant (NGAN PAM); our search counted NGG only, so 'avoid' here is not meaningful",
}
EFFECTOR = {"mat1": "VP64 (activation)", "mat2": "VP64 (activation)", "mat3": "Tet1 (demethylation)"}
ZONE_NAME = {"mat1": "VP64 zone (mat1, upstream SNRPN exons)", "mat2": "VP64 zone (mat2)", "mat3": "Tet1 zone (PWS-IC, SNRPN exon 1 CpG island)"}


def group_of(guide_id):
    """ROHM_mat3_g5 -> mat3, ROHM_pat4 -> pat4, ROHM_NT -> None"""
    parts = guide_id.split("_")
    if len(parts) < 2 or parts[0] != "ROHM":
        return None
    g = parts[1]
    return g if g.startswith(("mat", "pat")) else None


def validated_positions(db, results_dir, batch, chrom="chr15"):
    """Leftmost position (hg38) of every perfect-match site of each validated guide, read from our own search results."""
    tmp = tempfile.mkdtemp()
    try:
        cp = os.path.join(tmp, "j.db")
        shutil.copyfile(db, cp)
        c = sqlite3.connect("file:" + cp + "?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        jobs = c.execute("SELECT status,result,yaml FROM jobs WHERE batch=? AND engine='crispr'", (batch,)).fetchall()
    finally:
        pass
    out, seen_chrom, total = {}, set(), set()
    for j in jobs:
        ch = json.loads(j["yaml"])["chrom"]
        total.add(ch)
        if j["status"] != "done" or not j["result"]:
            continue
        seen_chrom.add(ch)
        p = os.path.join(results_dir, os.path.basename(j["result"].replace("\\", "/")))
        for ln in zipfile.ZipFile(p).read("hits.tsv").decode().splitlines()[1:]:
            f = ln.split("\t")
            if f[4] == "0" and f[1] == chrom and group_of(f[0]):
                out.setdefault(f[0], []).append(int(f[2]))
    shutil.rmtree(tmp, ignore_errors=True)
    return out, (chrom in seen_chrom), sorted(total - seen_chrom)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ranked", required=True, help="ranked guide CSV (needs guide, chrom, position_GRCh38, perfect_sites, triage)")
    ap.add_argument("--db", required=True)
    ap.add_argument("--results", required=True, help="server/data/results folder")
    ap.add_argument("--rohm-batch", default="published-rohm-20270101")
    ap.add_argument("--window", type=int, default=1000, help="bp either side of the validated guides of a region that count as inside its zone")
    ap.add_argument("--non-ngg", action="append", default=[], help="ID=note, may be repeated")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    for kv in a.non_ngg:
        k, _, v = kv.partition("=")
        NON_NGG[k] = v or "needs a PAM other than NGG"
    val, chr15_done, missing = validated_positions(a.db, a.results, a.rohm_batch)
    groups = {}
    for gid, pos in val.items():
        groups.setdefault(group_of(gid), []).extend(pos)
    zones = {g: (min(p) - a.window, max(p) + a.window) for g, p in groups.items()}
    flat = [(gid, p) for gid, ps in val.items() for p in ps]

    rows = list(csv.DictReader(open(a.ranked, encoding="utf-8")))
    cols = list(rows[0].keys())
    new = ["nearest_validated_guide", "nearest_validated_effector", "distance_to_validated_bp", "epi_zone", "multi_copy_flag", "pam_flag", "epi_shortlist"]
    for r in rows:
        pos = None
        try:
            pos = int(r.get("position_GRCh38") or "")
        except ValueError:
            pass
        near, dist, eff, zone, activating = "", "", "", "", False
        if pos is not None and r.get("chrom") == "chr15" and flat:
            gid, vp = min(flat, key=lambda t: abs(t[1] - pos))
            near, dist = gid, abs(vp - pos)
            g = group_of(gid)
            eff = EFFECTOR.get(g, "KRAB (repression, paternal allele)")
            inside = [g2 for g2, (lo, hi) in sorted(zones.items()) if lo <= pos <= hi]
            zone = "; ".join(ZONE_NAME.get(g2, f"KRAB zone ({g2})") for g2 in inside)
            activating = any(g2.startswith("mat") for g2 in inside)
        try:
            perfect = int(r.get("perfect_sites") or 0)
        except ValueError:
            perfect = 0
        multi = f"multi-copy target ({perfect} perfect sites)" if perfect >= 2 else ""
        pam = NON_NGG.get(r["guide"], "")
        short = "yes" if (r.get("triage", "").startswith("better") and activating and not multi and not pam) else ""
        r.update({"nearest_validated_guide": near, "nearest_validated_effector": eff, "distance_to_validated_bp": dist, "epi_zone": zone,
                  "multi_copy_flag": multi, "pam_flag": pam, "epi_shortlist": short})
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols + new)
        w.writeheader(); w.writerows(rows)
    print(f"validated guides with a perfect site on chr15: {len(val)}; zones (hg38): " + ", ".join(f"{g} {lo+a.window}-{hi-a.window}" for g, (lo, hi) in sorted(zones.items())))
    if not chr15_done or missing:
        print("NOTE: the Rohm batch is not finished; chromosomes still missing: " + (", ".join(missing) or "none") + ". Re-run when it is complete.")
    print(f"{len(rows)} guides written to {a.out}; in an epi zone: {sum(1 for r in rows if r['epi_zone'])}; "
          f"multi-copy: {sum(1 for r in rows if r['multi_copy_flag'])}; shortlist: {sum(1 for r in rows if r['epi_shortlist'])}")


if __name__ == "__main__":
    main()
