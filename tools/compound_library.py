#!/usr/bin/env python3
"""Turns a public compound list into the "name,SMILES" lines the docking form accepts.

Reads .smi / .smiles / .ism (SMILES then name), .csv / .tsv (with a header row), or .sdf (needs RDKit).
Cleans it up (keeps the biggest piece of a salt, drops odd or huge molecules, removes repeats), can add
known binders (pos_...) and known non-binders (neg_...), can pick size-matched decoys from the list itself,
and can split a big list into files of at most 2000 compounds, each with the controls repeated at the top,
because the site checks every submission on its own.

    python compound_library.py approved_drugs.csv --out drugs
    python compound_library.py library.smi --pos known_binders.csv --neg known_nonbinders.csv --out screen
    python compound_library.py library.smi --pos known_binders.csv --decoys 20 --out screen    (decoys are chosen for you)

Only public compounds belong here. Nothing is sent anywhere by this program.
Optional: pip install rdkit   (better salt handling, atom counts, the SDF format, and a similarity check on decoys)"""
import re, sys, csv, gzip, random, argparse, pathlib

SMILES_RE = re.compile(r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,200}")
NAME_RE = re.compile(r"[A-Za-z0-9_.+-]{1,40}")
ATOM_RE = re.compile(r"Cl|Br|\[[^\]]+\]|[BCNOPSFIcnops]")
SMILES_COLS = ("smiles", "canonical_smiles", "isomeric_smiles", "structure", "molecule_smiles")
NAME_COLS = ("name", "drug_name", "pref_name", "preferred_name", "compound_name", "molecule_name", "id", "chembl_id", "drugcentral_id", "title")
PER_FILE = 2000

try:
    from rdkit import Chem, DataStructs, RDLogger
    from rdkit.Chem import AllChem
    RDLogger.DisableLog("rdApp.*")
except ImportError:
    Chem = None

def heavy(smiles):
    if Chem:
        m = Chem.MolFromSmiles(smiles)
        return m.GetNumHeavyAtoms() if m else 0
    return sum(1 for t in ATOM_RE.findall(smiles) if not re.match(r"\[\d*[HD][+\-\d]*\]", t))

def biggest_piece(smiles):
    """Salts and solvents are written as pieces joined with dots. Keep the largest piece."""
    if "." not in smiles:
        return smiles
    return max(smiles.split("."), key=lambda p: (heavy(p), len(p)))

def clean_name(n, fallback):
    n = re.sub(r"[^A-Za-z0-9_.+-]+", "_", (n or "").strip()).strip("_")[:40]
    return n if NAME_RE.fullmatch(n or "") else fallback

def opener(p):
    return gzip.open(p, "rt", encoding="utf-8", errors="replace") if str(p).endswith(".gz") else open(p, encoding="utf-8", errors="replace")

def read_any(path):
    """Yields (name, smiles) pairs from a file."""
    p = pathlib.Path(path); low = p.name.lower().removesuffix(".gz")
    if low.endswith(".sdf"):
        if not Chem:
            sys.exit("SDF files need RDKit: pip install rdkit  (or save the list as .smi or .csv)")
        with opener(p) as f:
            import io
            for m in Chem.ForwardSDMolSupplier(io.BytesIO(f.read().encode()), removeHs=True):
                if m is not None:
                    yield (m.GetProp("_Name") if m.HasProp("_Name") else ""), Chem.MolToSmiles(m)
        return
    with opener(p) as f:
        if low.endswith((".smi", ".smiles", ".ism", ".txt")):
            for line in f:
                parts = line.strip().replace("\t", " ").split(None, 1)
                if parts and not parts[0].startswith("#") and parts[0].lower() != "smiles":
                    yield (parts[1] if len(parts) > 1 else ""), parts[0]
            return
        sample = f.read(4096); f.seek(0)
        delim = "\t" if sample.count("\t") > sample.count(",") else ","
        rows = csv.reader(f, delimiter=delim)
        head = next(rows, [])
        cols = [h.strip().lower().replace(" ", "_") for h in head]
        si = next((cols.index(c) for c in SMILES_COLS if c in cols), None)
        if si is None:
            sys.exit(f"{p.name}: no SMILES column found. Columns seen: {', '.join(head)[:200]}")
        ni = next((cols.index(c) for c in NAME_COLS if c in cols), None)
        for r in rows:
            if len(r) > si:
                yield (r[ni] if ni is not None and len(r) > ni else ""), r[si]

def tidy(pairs, tag, lo, hi, report):
    """Cleans a list of (name, smiles): one piece, plain characters, sensible size, no repeats."""
    out, seen_s, seen_n = [], set(), set()
    for i, (name, sm) in enumerate(pairs, 1):
        sm = biggest_piece((sm or "").strip())
        if not sm or not SMILES_RE.fullmatch(sm):
            report["bad_smiles"] += 1; continue
        h = heavy(sm)
        if not lo <= h <= hi:
            report["wrong_size"] += 1; continue
        if Chem and Chem.MolFromSmiles(sm) is None:
            report["bad_smiles"] += 1; continue
        if sm in seen_s:
            report["repeats"] += 1; continue
        n = clean_name(name, f"{tag}{i}")
        while n in seen_n:
            n = (n[:34] + f"_{i}")[:40]
        seen_s.add(sm); seen_n.add(n); out.append((n, sm, h))
    return out

def pick_decoys(pool, positives, count, seed):
    """Chooses compounds from the library to act as assumed non-binders, matched to the known binders on size.
    They are assumed inactive, not tested. With RDKit, anything quite similar to a known binder is excluded."""
    rnd = random.Random(seed)
    sizes = sorted(h for _, _, h in positives)
    lo, hi = sizes[0] - 3, sizes[-1] + 3
    fps = []
    if Chem:
        fps = [AllChem.GetMorganFingerprintAsBitVect(Chem.MolFromSmiles(s), 2, 2048) for _, s, _ in positives]
    cand = []
    for n, s, h in pool:
        if not lo <= h <= hi:
            continue
        if fps:
            fp = AllChem.GetMorganFingerprintAsBitVect(Chem.MolFromSmiles(s), 2, 2048)
            if max(DataStructs.BulkTanimotoSimilarity(fp, fps)) >= 0.4:
                continue
        cand.append((n, s, h))
    rnd.shuffle(cand)
    return cand[:count]

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("library", nargs="+", help="one or more compound files")
    ap.add_argument("--out", default="compounds", help="output name; writes <out>.txt, or <out>_1.txt, <out>_2.txt ... for long lists")
    ap.add_argument("--pos", help="file of known binders (name,SMILES); they are named pos_...")
    ap.add_argument("--neg", help="file of known non-binders (name,SMILES); they are named neg_...")
    ap.add_argument("--decoys", type=int, default=0, help="pick this many size-matched compounds from the library as assumed non-binders (needs --pos)")
    ap.add_argument("--min-heavy", type=int, default=6, help="smallest molecule to keep, in non-hydrogen atoms (default 6)")
    ap.add_argument("--max-heavy", type=int, default=60, help="largest molecule to keep (default 60; the worker refuses more)")
    ap.add_argument("--sample", type=int, default=0, help="keep only a random sample of this many library compounds")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    report = {"bad_smiles": 0, "wrong_size": 0, "repeats": 0}

    def load(paths, tag):
        pairs = []
        for p in ([paths] if isinstance(paths, str) else paths):
            pairs += list(read_any(p))
        return tidy(pairs, tag, a.min_heavy, a.max_heavy, report)

    lib = load(a.library, "c")
    pos = [("pos_" + n.removeprefix("pos_"), s, h) for n, s, h in load(a.pos, "p")] if a.pos else []
    neg = [("neg_" + n.removeprefix("neg_"), s, h) for n, s, h in load(a.neg, "n")] if a.neg else []
    pos_smiles = {s for _, s, _ in pos}; neg_smiles = {s for _, s, _ in neg}
    lib = [x for x in lib if x[1] not in pos_smiles | neg_smiles]            # a control is not also a library compound
    if a.decoys:
        if not pos:
            sys.exit("--decoys needs --pos, so the decoys can be matched to the known binders")
        d = pick_decoys(lib, pos, a.decoys, a.seed)
        if len(d) < a.decoys:
            print(f"Only {len(d)} suitable decoys were found in the library (wanted {a.decoys}).")
        chosen = {s for _, s, _ in d}
        lib = [x for x in lib if x[1] not in chosen]
        neg += [("neg_" + n, s, h) for n, s, h in d]
    if a.sample and len(lib) > a.sample:
        lib = random.Random(a.seed).sample(lib, a.sample)
    controls = pos + neg
    room = PER_FILE - len(controls)
    if room < 1:
        sys.exit(f"Too many controls: with {len(controls)} controls no room is left in a {PER_FILE}-compound submission.")
    parts = [lib[i:i + room] for i in range(0, len(lib), room)] or [[]]
    out = pathlib.Path(a.out)
    names = []
    for k, part in enumerate(parts, 1):
        fn = out.with_name(out.name + ("" if len(parts) == 1 else f"_{k}") + ".txt")
        fn.write_text("".join(f"{n},{s}\n" for n, s, _ in controls + part))
        names.append(fn.name)
    print(f"Library: {len(lib)} compounds kept. Skipped: {report['bad_smiles']} unreadable, {report['wrong_size']} outside {a.min_heavy}-{a.max_heavy} atoms, {report['repeats']} repeats.")
    print(f"Controls in every file: {len(pos)} known binders (pos_), {len(neg)} non-binders (neg_)" + (f", of which {a.decoys} are chosen decoys (assumed inactive, not tested)" if a.decoys else "") + ".")
    if len(pos) < 3 or len(neg) < 3:
        print("Warning: use at least 3 known binders and 3 known non-binders, or the site cannot say whether its ranking can be trusted.")
    print(f"Wrote {len(parts)} file(s): {', '.join(names)}. Each is one submission on the researcher page (Drug docking). {sum(len(p) for p in parts)} compounds -> about {-(-len(lib) // 10)} jobs.")
    if not Chem:
        print("(RDKit is not installed: atom counts are approximate and decoys are not checked for similarity to the binders.)")

if __name__ == "__main__":
    main()
