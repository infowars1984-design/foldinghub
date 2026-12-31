#!/usr/bin/env python3
"""Runs a public benchmark through the site, so you learn whether docking screens can be trusted BEFORE a scientist's real job arrives.

A benchmark target (for example from DUD-E, https://dude.docking.org) comes with compounds known to bind it ("actives") and
look-alike compounds that are assumed not to bind ("decoys"), chosen to match the actives in size and chemistry.
This program picks some of each, names them pos_... and neg_..., and submits one docking batch. When the volunteers finish,
the Analyses page reports how well the screen told them apart (AUC) and whether molecule size explains it.

    python benchmark_dude.py ./usp7_folder --server http://my-server:8000 --key RESEARCHER_KEY --syndrome "Prader-Willi syndrome"

The folder needs: a receptor PDB file, the crystal ligand (.mol2, .sdf or .pdb) to locate the pocket, and the lists of actives and decoys
(.ism / .smi, optionally .gz). File names are found by pattern: *receptor*.pdb, *crystal_ligand*, *actives*, *decoys*.
Run with --dry-run first. Uses the Python standard library plus the requests package. Check the benchmark's own terms of use and cite it."""
import re, sys, json, random, argparse, pathlib
try:
    import requests
except ImportError:
    sys.exit("pip install requests")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from compound_library import read_any, tidy

def find(folder, *patterns):
    for pat in patterns:
        hits = sorted(p for p in folder.iterdir() if re.search(pat, p.name, re.I))
        if hits:
            return hits[0]
    sys.exit(f"Could not find a file matching {' or '.join(patterns)} in {folder}")

def ligand_center(path):
    """Mean position of the heavy atoms of the crystal ligand (mol2, sdf or pdb)."""
    text = path.read_text(errors="replace"); xyz = []
    if path.suffix.lower() == ".mol2":
        sec = text.split("@<TRIPOS>ATOM", 1)[1].split("@<TRIPOS>", 1)[0]
        for ln in sec.strip().splitlines():
            f = ln.split()
            if len(f) >= 6 and not f[5].upper().startswith("H"):
                xyz.append((float(f[2]), float(f[3]), float(f[4])))
    elif path.suffix.lower() in (".sdf", ".mol"):
        lines = text.splitlines(); n = int(lines[3][:3])
        for ln in lines[4:4 + n]:
            f = ln.split()
            if f[3].upper() != "H":
                xyz.append((float(f[0]), float(f[1]), float(f[2])))
    else:
        for ln in text.splitlines():
            if ln.startswith(("ATOM", "HETATM")) and ln[76:78].strip().upper() not in ("H", "D"):
                xyz.append((float(ln[30:38]), float(ln[38:46]), float(ln[46:54])))
    if not xyz:
        sys.exit(f"No atoms found in {path.name}")
    mid = [round(sum(p[i] for p in xyz) / len(xyz), 2) for i in range(3)]
    extent = max(max(p[i] for p in xyz) - min(p[i] for p in xyz) for i in range(3))
    return mid, min(30.0, max(18.0, round(extent + 12, 1)))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder"); ap.add_argument("--server", required=True); ap.add_argument("--key", required=True, help="a researcher key from the server owner")
    ap.add_argument("--syndrome", required=True, help="condition name exactly as listed on the site"); ap.add_argument("--gene", default="")
    ap.add_argument("--actives", type=int, default=25); ap.add_argument("--decoys", type=int, default=25)
    ap.add_argument("--exhaustiveness", type=int, default=8); ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(); folder = pathlib.Path(a.folder)
    rec = find(folder, r"receptor.*\.pdb$"); lig = find(folder, r"crystal_ligand", r"ligand.*\.(mol2|sdf|pdb)$")
    act = find(folder, r"actives.*\.(ism|smi|smiles)(\.gz)?$"); dec = find(folder, r"decoys.*\.(ism|smi|smiles)(\.gz)?$")
    center, size = ligand_center(lig); rep = {"bad_smiles": 0, "wrong_size": 0, "repeats": 0}
    pos = tidy(list(read_any(act)), "a", 6, 60, rep); neg = tidy(list(read_any(dec)), "d", 6, 60, rep)
    rnd = random.Random(a.seed)
    pos = rnd.sample(pos, min(a.actives, len(pos))); neg = rnd.sample(neg, min(a.decoys, len(neg)))
    if len(pos) < 3 or len(neg) < 3:
        sys.exit("Need at least 3 usable actives and 3 usable decoys.")
    lines = [f"pos_{n},{s}" for n, s, _ in pos] + [f"neg_{n},{s}" for n, s, _ in neg]
    body = {"syndrome": a.syndrome, "gene": a.gene or ("bench_" + folder.name)[:40], "receptor": rec.read_text(errors="replace"), "center": center, "size": size,
            "exhaustiveness": a.exhaustiveness, "ligands": "\n".join(lines), "dry_run": a.dry_run}
    print(f"Receptor {rec.name}; pocket centre {center}; box {size} A; {len(pos)} actives and {len(neg)} decoys.")
    r = requests.post(a.server.rstrip("/") + "/api/submit-vina", json=body, headers={"X-Researcher-Key": a.key}, timeout=120)
    if not r.ok:
        sys.exit(f"The server said no: {r.status_code} {r.text[:300]}")
    print(("Dry run OK: " if a.dry_run else "Submitted: ") + json.dumps(r.json()))
    if not a.dry_run:
        print("When the volunteers finish, open the Analyses page. A good screen scores AUC 0.8 or more; a coin flip is 0.5. "
              "Results differ a lot from one target to another, so one benchmark is a check on this pipeline, not a promise for your real target.")

if __name__ == "__main__":
    main()
