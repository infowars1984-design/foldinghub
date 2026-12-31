"""A stored copy of approved drugs (ChEMBL max phase 4) so jobs are reproducible and people can browse and download it.
Source: ChEMBL, EMBL-EBI, licence CC BY-SA 3.0 (share-alike). Public compounds only. Nothing about any person."""
import json, os, re, time, csv, io

CREDIT = ("Drug records come from ChEMBL (EMBL-EBI), https://www.ebi.ac.uk/chembl/, licensed CC BY-SA 3.0. "
          "A copy of that data stays under the same licence. Approved status is as ChEMBL records it and may be out of date.")
COLS = ["chembl_id", "name", "smiles", "mol_weight", "first_approval", "type"]

def _f(x):
    try: return round(float(x), 2)
    except (TypeError, ValueError): return ""

def fetch(net, limit=6000, log=print):
    """Pages through ChEMBL approved molecules. Returns a list of dicts. Raises if nothing came back."""
    out, seen, off = [], set(), 0
    while len(out) < limit:
        d = net.json("https://www.ebi.ac.uk/chembl/api/data/molecule.json?max_phase=4&molecule_structures__canonical_smiles__isnull=false"
                     f"&limit=500&offset={off}")
        mols = d.get("molecules", [])
        if not mols: break
        for m in mols:
            cid = m.get("molecule_chembl_id")
            smi = (m.get("molecule_structures") or {}).get("canonical_smiles")
            if not cid or not smi or cid in seen: continue
            seen.add(cid)
            out.append({"chembl_id": cid, "name": (m.get("pref_name") or "").title() or cid, "smiles": smi,
                        "mol_weight": _f((m.get("molecule_properties") or {}).get("full_mwt")),
                        "first_approval": m.get("first_approval") or "", "type": m.get("molecule_type") or ""})
        off += 500
        log(f"   {len(out)} drugs so far")
        if not d.get("page_meta", {}).get("next"): break
    if not out: raise ValueError("ChEMBL returned no drugs")
    return out[:limit]

def save(path, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"fetched": time.strftime("%Y-%m-%d"), "source": "ChEMBL", "license": "CC BY-SA 3.0", "credit": CREDIT, "drugs": rows}, f)
    os.replace(tmp, path)

def load(path):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError):
        return {"fetched": None, "source": "ChEMBL", "license": "CC BY-SA 3.0", "credit": CREDIT, "drugs": []}

def search(rows, q="", limit=50, offset=0):
    q = re.sub(r"\s+", " ", (q or "").strip().lower())[:60]
    hit = [r for r in rows if not q or q in r["name"].lower() or q == r["chembl_id"].lower()]
    return len(hit), hit[offset:offset + max(1, min(limit, 200))]

def to_csv(rows):
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(COLS)
    for r in rows: w.writerow([r.get(k, "") for k in COLS])
    return buf.getvalue()

def as_ligands(rows, n=400):
    """Turns stored drugs into the 'name,SMILES' lines the docking form takes, using the same cleaning as the campaign tool."""
    import discover
    taken, out = set(), []
    for r in rows:
        c = discover.clean_compound(r["name"], r["smiles"], taken)
        if c: taken.add(c[0]); out.append(f"{c[0]},{c[1]}")
        if len(out) >= n: break
    return "\n".join(out)
