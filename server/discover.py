"""Lookups against public databases (Ensembl, UniProt, RCSB PDB, ChEMBL) and guide design. Shared by tools/pws_campaign.py and the server's
researcher requests. Public data only; nothing here reads or sends anything about a person."""
import os, re, sys, json, time, csv, pathlib, urllib.request, urllib.error, urllib.parse

UA = "FoldingHubCampaign/1.0 (+https://foldinghub.org)"

ENSEMBL = "https://rest.ensembl.org"

# ligand codes that are buffers, sugars, lipids, ions and so on, not drugs
NOT_DRUGS = set("""GOL EDO PEG PGE PG4 P6G 1PE 2PE MPD DMS ACT ACY FMT SO4 PO4 NO3 CL NA K MG CA ZN MN FE CU NI CO CD HG BR IOD EOH IPA BME TRS
EPE MES HEZ TLA CIT FLC TAR MLI SCN NH4 NAG NDG MAN BMA GAL FUC SIA BGC GLC OLC OLA OLB PLM STE MYR LDA BOG DDM LMT UNL UNX ATP ADP AMP ANP GTP GDP
GNP NAD NAP NDP FAD FMN HEM COA SAM SAH PLP TPP HOH DOD CLR CLR PC1 POPC PEE PTY LPE 6OU PCW""".split())

STD_CHROMS = {str(i) for i in range(1, 23)} | {"X", "Y"}

# ---------------------------------------------------------------- tiny HTTP helper (urllib only, polite, cached)
class Net:
    def __init__(self, cache_dir, log=print):
        self.cache = pathlib.Path(cache_dir); self.cache.mkdir(parents=True, exist_ok=True); self.log = log; self.last = 0.0

    def _key(self, method, url, body):
        import hashlib
        return self.cache / (hashlib.sha256((method + url + (body or "")).encode()).hexdigest()[:40] + ".txt")

    def request(self, url, body=None, headers=None, method=None, cache=True, tries=4, timeout=60):
        method = method or ("POST" if body is not None else "GET")
        kp = self._key(method, url, body if isinstance(body, str) else None)
        if cache and method == "GET" and kp.exists():
            return kp.read_text(encoding="utf-8")
        data = body.encode() if isinstance(body, str) else body
        for i in range(tries):
            wait = 0.15 - (time.time() - self.last)
            if wait > 0: time.sleep(wait)
            self.last = time.time()
            req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, **(headers or {})})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    text = r.read().decode("utf-8", "replace")
                if cache and method == "GET": kp.write_text(text, encoding="utf-8")
                return text
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                    time.sleep(float(e.headers.get("Retry-After") or 2 * (i + 1))); continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if i < tries - 1: time.sleep(2 * (i + 1)); continue
                raise

    def json(self, url, body=None, headers=None, **kw):
        h = {"Accept": "application/json"}
        if body is not None: h["Content-Type"] = "application/json"
        h.update(headers or {})
        return json.loads(self.request(url, body=body, headers=h, **kw))

# ---------------------------------------------------------------- CRISPR design (pure functions, tested offline)
COMP = str.maketrans("ACGT", "TGCA")

def revcomp(s):
    return s.translate(COMP)[::-1]

def spacer_ok(sp):
    if len(sp) != 20 or set(sp) - set("ACGT"): return False
    gc = (sp.count("G") + sp.count("C")) / 20
    if not 0.35 <= gc <= 0.70: return False
    if "TTTT" in sp or re.search(r"(.)\1{4,}", sp): return False
    if sp[-4:] == "GGGG": return False
    return True

def score(sp):
    """A simple, honest ranking: GC near 50%, a G at position 20 helps, avoid very repetitive guides. Not a prediction of cutting."""
    gc = (sp.count("G") + sp.count("C")) / 20
    s = 1 - abs(gc - 0.5) * 2
    s += 0.1 if sp[-1] == "G" else 0
    s -= 0.1 * len(re.findall(r"(.)\1{2,}", sp))
    return round(s, 3)

def find_guides(seq, chrom, start):
    """All SpCas9 NGG guides in seq (plus-strand text that begins at genomic position `start`, 1-based). Returns dicts with spacer, strand, pos."""
    seq = seq.upper(); out = []
    for m in re.finditer(r"(?=([ACGT]{20})[ACGT]GG)", seq):
        out.append({"spacer": m.group(1), "strand": "+", "pos": start + m.start(), "chrom": chrom})
    rc = revcomp(seq); n = len(seq)
    for m in re.finditer(r"(?=([ACGT]{20})[ACGT]GG)", rc):
        out.append({"spacer": m.group(1), "strand": "-", "pos": start + n - m.start() - 23, "chrom": chrom})
    return [g for g in out if spacer_ok(g["spacer"])]

def pick(guides, n, label):
    """Best n guides, unique spacers, spread out so they are not all neighbours."""
    seen, ranked = set(), sorted(guides, key=lambda g: -score(g["spacer"]))
    chosen = []
    for g in ranked:
        if g["spacer"] in seen: continue
        if any(abs(g["pos"] - c["pos"]) < 15 and g["chrom"] == c["chrom"] for c in chosen): continue
        seen.add(g["spacer"]); chosen.append(g)
        if len(chosen) >= n: break
    for i, g in enumerate(chosen, 1):
        g["id"] = re.sub(r"[^A-Za-z0-9_.+-]", "_", f"{label}_{i}{'f' if g['strand'] == '+' else 'r'}")[:40]
        g["score"] = score(g["spacer"])
    return chosen

# ---------------------------------------------------------------- Ensembl
def ens_lookup(net, symbol, expand=False):
    u = f"{ENSEMBL}/lookup/symbol/homo_sapiens/{urllib.parse.quote(symbol)}" + ("?expand=1" if expand else "")
    return net.json(u)

def ens_seq(net, chrom, start, end):
    """Plus-strand sequence of a GRCh38 region (1-based inclusive). Ensembl allows 10 Mb; we ask for a few kb."""
    c = chrom.replace("chr", "")
    return net.request(f"{ENSEMBL}/sequence/region/human/{c}:{start}..{end}:1?content-type=text/plain").strip().upper()

def regions_for(net, t, log=print):
    """Returns [(label, chrom, start, end)] for a CRISPR target."""
    k = t["kind"]
    if k == "snorna":
        out = []
        for sym in t["symbols"]:
            try:
                g = ens_lookup(net, sym)
            except Exception as e:
                log(f"   {sym}: not found ({e})"); continue
            if str(g.get("seq_region_name")) not in STD_CHROMS:
                log(f"   {sym}: on {g.get('seq_region_name')}, not a main chromosome, skipped"); continue
            out.append((sym.replace("-", "_"), "chr" + str(g["seq_region_name"]), g["start"], g["end"]))
        return out
    g = ens_lookup(net, t["symbol"], expand=True)
    if g.get("display_name", "").upper() != t["symbol"].upper():
        raise RuntimeError(f"Ensembl returned {g.get('display_name')} for {t['symbol']}")
    if str(g["seq_region_name"]) not in STD_CHROMS:
        raise RuntimeError(f"{t['symbol']} is on {g['seq_region_name']}, not a main chromosome")
    chrom = "chr" + str(g["seq_region_name"])
    if k == "promoter":
        if g["strand"] == 1: tss = g["start"]; lo, hi = tss - t["up"], tss + t["down"]
        else: tss = g["end"]; lo, hi = tss - t["down"], tss + t["up"]
        return [(t["name"], chrom, lo, hi)]
    if k == "gene_cds":
        return [(t["name"], chrom, g["start"], min(g["end"], g["start"] + 6000))]
    tr = next((x for x in g.get("Transcript", []) if x.get("is_canonical")), None) or (g.get("Transcript") or [None])[0]
    if not tr: raise RuntimeError(f"no transcript for {t['symbol']}")
    ex = sorted(tr["Exon"], key=lambda e: e["start"], reverse=(g["strand"] == -1))[: t["exons"]]
    return [(f"{t['name']}_e{i}", chrom, e["start"], e["end"]) for i, e in enumerate(ex, 1)]

# ---------------------------------------------------------------- docking: find structure, ligand, compounds
def heavy_atoms_by_residue(pdb_text):
    """{(resname, chain, resnum): [(x,y,z), ...]} for HETATM, no waters or hydrogens."""
    out = {}
    for ln in pdb_text.splitlines():
        if not ln.startswith("HETATM") or len(ln) < 54: continue
        rn = ln[17:20].strip().upper()
        if rn in ("HOH", "DOD"): continue
        el = (ln[76:78].strip() or ln[12:16].strip().lstrip("0123456789")[:1]).upper()
        if el in ("H", "D"): continue
        try: xyz = (float(ln[30:38]), float(ln[38:46]), float(ln[46:54]))
        except ValueError: continue
        out.setdefault((rn, ln[21], ln[22:27].strip()), []).append(xyz)
    return out

def best_ligand(pdb_text):
    """The biggest drug-like ligand: (code, chain, n_atoms) or None."""
    best = None
    for (rn, ch, num), atoms in heavy_atoms_by_residue(pdb_text).items():
        if rn in NOT_DRUGS or len(atoms) < 12 or len(atoms) > 90: continue
        if best is None or len(atoms) > best[2]: best = (rn, ch, len(atoms))
    return best

def protein_chain_atoms(pdb_text):
    """{chain: [(x,y,z) of heavy atoms of standard residues]}"""
    out = {}
    for ln in pdb_text.splitlines():
        if not ln.startswith("ATOM  ") or len(ln) < 54: continue
        if ln[17:20].strip() not in STD3: continue
        el = (ln[76:78].strip() or ln[12:16].strip().lstrip("0123456789")[:1]).upper()
        if el in ("H", "D"): continue
        try: out.setdefault(ln[21], []).append((float(ln[30:38]), float(ln[38:46]), float(ln[46:54])))
        except ValueError: pass
    return out

STD3 = set("ALA ARG ASN ASP CYS GLN GLU GLY HIS ILE LEU LYS MET PHE PRO SER THR TRP TYR VAL".split())

def receptor_chain(pdb_text, lig_code, lig_chain):
    """The protein chain that actually holds the ligand: the one with most atoms within 6 A of it. Returns (chain, n_heavy_atoms) or None."""
    het = [xyz for (rn, ch, num), a in heavy_atoms_by_residue(pdb_text).items() if rn == lig_code and ch == lig_chain for xyz in a]
    if not het: return None
    chains = protein_chain_atoms(pdb_text); best = None
    for ch, atoms in chains.items():
        near = sum(1 for a in atoms if any((a[0]-h[0])**2 + (a[1]-h[1])**2 + (a[2]-h[2])**2 < 36 for h in het))
        if near and (best is None or near > best[2]): best = (ch, len(atoms), near)
    return (best[0], best[1]) if best and 100 <= best[1] <= 19000 else None

def rcsb_candidates(net, acc, rows=30):
    q = {"query": {"type": "group", "logical_operator": "and", "nodes": [
        {"type": "terminal", "service": "text", "parameters": {"attribute": "rcsb_polymer_entity_container_identifiers.reference_sequence_identifiers.database_accession", "operator": "exact_match", "value": acc}},
        {"type": "terminal", "service": "text", "parameters": {"attribute": "rcsb_polymer_entity_container_identifiers.reference_sequence_identifiers.database_name", "operator": "exact_match", "value": "UniProt"}},
        {"type": "terminal", "service": "text", "parameters": {"attribute": "rcsb_entry_info.nonpolymer_entity_count", "operator": "greater", "value": 0}},
        {"type": "terminal", "service": "text", "parameters": {"attribute": "rcsb_entry_info.resolution_combined", "operator": "less_or_equal", "value": 3.2}}]},
        "return_type": "entry", "request_options": {"paginate": {"start": 0, "rows": rows}, "sort": [{"sort_by": "rcsb_entry_info.resolution_combined", "direction": "asc"}]}}
    try:
        r = net.json("https://search.rcsb.org/rcsbsearch/v2/query", body=json.dumps(q), cache=False)
    except urllib.error.HTTPError as e:
        if e.code == 204: return []
        raise
    return [x["identifier"] for x in r.get("result_set", [])]

def find_structure(net, acc, log=print, extra_ligands=6):
    """Best structure (first usable one) plus the drug-like ligands of other entries of the same protein, used as known-binder controls."""
    main, others = None, []
    for pid in rcsb_candidates(net, acc):
        try:
            txt = net.request(f"https://files.rcsb.org/download/{pid}.pdb")
        except Exception as e:
            log(f"   {pid}: could not download ({e})"); continue
        lig = best_ligand(txt)
        if not lig: continue
        code, chain, n = lig
        if main is None:
            rc = receptor_chain(txt, code, chain)
            if rc and len(txt) < 7_000_000:
                pts = [x for (rn, ch, num), a in heavy_atoms_by_residue(txt).items() if rn == code and ch == chain for x in a]
                cen = [round(sum(q[i] for q in pts) / len(pts), 2) for i in range(3)]      # centre of the one ligand copy that touches the chosen chain
                main = {"pdb": pid, "ligand": code, "chain": chain, "text": txt, "chains": rc[0], "center": cen}
        elif code != main["ligand"] and code not in [o[0] for o in others]:
            others.append((code, pid))
        if main and len(others) >= extra_ligands: break
    if main: main["others"] = others
    return main

def ligand_smiles(net, code):
    try:
        d = net.json(f"https://data.rcsb.org/rest/v1/core/chemcomp/{code}")
    except Exception:
        return None
    desc = d.get("rcsb_chem_comp_descriptor", {}) or {}
    return desc.get("smiles") or desc.get("SMILES")

SMILES_OK = re.compile(r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,200}")

ATOM_RE = re.compile(r"Cl|Br|\[[^\]]+\]|[BCNOPSFIcnops]")

def clean_compound(name, smi, taken):
    if not smi: return None
    if "." in smi: smi = max(smi.split("."), key=lambda p: (len(ATOM_RE.findall(p)), len(p)))
    if not SMILES_OK.fullmatch(smi): return None
    n = len(ATOM_RE.findall(smi))
    if not 6 <= n <= 70: return None
    nm = re.sub(r"[^A-Za-z0-9_.+-]+", "_", (name or "").strip()).strip("_")[:40] or "cpd"
    base, i = nm, 1
    while nm in taken: i += 1; nm = f"{base}_{i}"[:40]
    return nm, smi

def chembl_actives(net, acc, n=6, log=print):
    """Potent, measured binders of this human protein from ChEMBL (pChEMBL >= 7, i.e. about 100 nM or better), drug-sized, one per structure.
    Used as positive controls when too few ligands are found in the structures. They may be agonists or antagonists: all bind the protein."""
    try:
        t = net.json(f"https://www.ebi.ac.uk/chembl/api/data/target.json?target_components__accession={acc}&target_type=SINGLE%20PROTEIN&limit=5")
        tid = (t.get("targets") or [{}])[0].get("target_chembl_id")
        if not tid: return []
        d = net.json(f"https://www.ebi.ac.uk/chembl/api/data/activity.json?target_chembl_id={tid}&pchembl_value__gte=7&standard_relation=%3D&assay_type=B&order_by=-pchembl_value&limit=100")
    except Exception as e:
        log(f"   ChEMBL actives unavailable ({e})"); return []
    out, seen = [], set()
    for a in d.get("activities", []):
        smi = a.get("canonical_smiles"); mid = a.get("molecule_chembl_id")
        c = clean_compound("pos_" + str(mid), smi, set()) if smi and mid else None
        if not c or c[1] in seen or not 15 <= len(ATOM_RE.findall(c[1])) <= 60: continue
        seen.add(c[1]); out.append(c)
        if len(out) >= n: break
    return out

def make_decoys(pos, comps, n=6):
    """Presumed non-binders: approved drugs matched to the known binders on size (heavy-atom count). Named neg_... so the server can test
    whether a score separates binders from decoys and whether it is only measuring size. 'Presumed' is the honest word: an approved drug
    could still bind a target nobody tested it on. Returns (decoys, remaining compounds)."""
    size = lambda smi: len(ATOM_RE.findall(smi))
    want = sorted(size(x[1]) for x in pos) or [30]
    pool, decoys = list(comps), []
    for i in range(n):
        tgt = want[i % len(want)]
        if not pool: break
        j = min(range(len(pool)), key=lambda k: abs(size(pool[k][1]) - tgt))
        nm, sm = pool.pop(j)
        decoys.append(("neg_" + nm[:36], sm))
    return decoys, pool

def chembl_approved(net, limit, log=print):
    """Approved drugs from ChEMBL (max_phase 4), cleaned, one row per structure."""
    out, seen_smi, taken, off = [], set(), set(), 0
    while len(out) < limit:
        d = net.json(f"https://www.ebi.ac.uk/chembl/api/data/molecule.json?max_phase=4&molecule_structures__canonical_smiles__isnull=false&limit=500&offset={off}")
        mols = d.get("molecules", [])
        if not mols: break
        for m in mols:
            s = ((m.get("molecule_structures") or {}).get("canonical_smiles"))
            c = clean_compound(m.get("pref_name") or m.get("molecule_chembl_id"), s, taken)
            if not c or c[1] in seen_smi: continue
            seen_smi.add(c[1]); taken.add(c[0]); out.append(c)
            if len(out) >= limit: break
        off += 500
        if not (d.get("page_meta") or {}).get("next"): break
    log(f"   {len(out)} approved drugs from ChEMBL")
    return out

# ---------------------------------------------------------------- AlphaFold Database fallback (predicted structures, CC BY 4.0)
def afdb_structure(net, acc, min_plddt=70.0):
    """Predicted structure for a UniProt accession from the AlphaFold Protein Structure Database. Residues with pLDDT below min_plddt
    (usually disordered tails and linkers) are dropped. Returns {"entry", "text", "kept", "total", "mean_plddt"} or None."""
    try:
        d = net.json(f"https://alphafold.ebi.ac.uk/api/prediction/{acc}")
    except Exception:
        return None
    d = d[0] if isinstance(d, list) and d else d
    url = (d or {}).get("pdbUrl")
    if not url or not url.startswith("https://alphafold.ebi.ac.uk/"): return None
    txt = net.request(url)
    keep, seen, kept_res, vals = [], set(), set(), []
    for ln in txt.splitlines():
        if not ln.startswith("ATOM") or len(ln) < 66: continue
        res = ln[22:27]; seen.add(res)
        try: b = float(ln[60:66])
        except ValueError: continue
        if b >= min_plddt:
            keep.append(ln); kept_res.add(res); vals.append(b)
    if len(kept_res) < 30: return None
    return {"entry": (d or {}).get("entryId") or f"AF-{acc}-F1", "text": "\n".join(keep) + "\nEND\n", "kept": len(kept_res), "total": len(seen),
            "mean_plddt": round(sum(vals) / len(vals), 1)}

def afdb_full(net, acc):
    """The whole predicted model, untrimmed, for display and comparison. Returns {"entry", "text"} or None."""
    try: j = net.json(f"https://alphafold.ebi.ac.uk/api/prediction/{acc}")
    except Exception: return None
    j = j[0] if isinstance(j, list) and j else j
    url = (j or {}).get("pdbUrl")
    if not url or not url.startswith("https://alphafold.ebi.ac.uk/"): return None
    return {"entry": j.get("entryId") or f"AF-{acc}-F1", "text": net.request(url)}

def find_pocket(pdb_text, probe_min=3.2, grid=1.0, buried_min=14):
    """Geometric guess at the best drug-binding cavity: empty grid points that are surrounded by protein in most directions, grouped into
    connected cavities. Returns {"center": [x,y,z], "points": n, "buriedness": mean fraction} for the largest cavity, or None.
    This is a guess. A predicted structure has no ligand to show where the pocket is, so the docking controls are what tell you if it was right."""
    import numpy as np
    xyz = np.array([[float(l[30:38]), float(l[38:46]), float(l[46:54])] for l in pdb_text.splitlines() if l.startswith("ATOM") and len(l) >= 54 and l[76:78].strip() != "H"])
    if len(xyz) < 100: return None
    lo, hi = xyz.min(0) - 6, xyz.max(0) + 6
    shape = np.ceil((hi - lo) / grid).astype(int) + 1
    if int(np.prod(shape)) > 40_000_000: return None
    occ = np.zeros(shape, bool); near = np.zeros(shape, bool)
    r1, r2 = int(np.ceil(1.8 / grid)), int(np.ceil(probe_min / grid))
    def stamp(arr, r, rad):
        off = np.array([(i, j, k) for i in range(-r, r + 1) for j in range(-r, r + 1) for k in range(-r, r + 1) if (i * i + j * j + k * k) * grid * grid <= rad * rad])
        idx = np.rint((xyz - lo) / grid).astype(int)
        for o in off:
            q = idx + o; arr[q[:, 0], q[:, 1], q[:, 2]] = True
    stamp(occ, r1, 1.8); stamp(near, r2, probe_min)
    dirs = [v for v in np.array([(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if (x, y, z) != (0, 0, 0)], float)]
    dirs = [v / np.linalg.norm(v) for v in dirs]
    cand = np.argwhere(~near)
    cand = cand[(cand >= 1).all(1) & (cand < shape - 1).all(1)]
    # only points within 8 A of some protein atom matter
    hits = np.zeros(len(cand), int)
    for v in dirs:
        alive = np.ones(len(cand), bool); got = np.zeros(len(cand), bool)
        for step in range(1, int(10 / grid) + 1):
            q = np.rint(cand + v * step).astype(int)
            ok = (q >= 0).all(1) & (q < shape).all(1)
            h = np.zeros(len(cand), bool); h[ok] = occ[q[ok, 0], q[ok, 1], q[ok, 2]]
            got |= alive & h; alive &= ~h
            if not alive.any(): break
        hits += got
    sel = cand[hits >= buried_min]; hv = hits[hits >= buried_min]
    if len(sel) < 20: return None
    S = {tuple(p): h for p, h in zip(sel.tolist(), hv.tolist())}
    seen, best = set(), None
    for p in S:
        if p in seen: continue
        comp, stack = [], [p]; seen.add(p)
        while stack:
            c = stack.pop(); comp.append(c)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        n = (c[0] + dx, c[1] + dy, c[2] + dz)
                        if n in S and n not in seen: seen.add(n); stack.append(n)
        score = sum(S[c] for c in comp)
        if best is None or score > best[0]: best = (score, comp)
    comp = best[1]
    if len(comp) < 20: return None
    cen = lo + np.array(comp, float).mean(0) * grid
    return {"center": [round(float(x), 2) for x in cen], "points": len(comp), "buriedness": round(sum(S[c] for c in comp) / len(comp) / len(dirs), 2)}

# ---------------------------------------------------------------- builders used for researcher requests
GENE_RE = re.compile(r"[A-Za-z0-9-]{1,15}")

def uniprot_accession(net, gene):
    """Reviewed human UniProt entry for a gene symbol."""
    q = urllib.parse.quote(f"gene_exact:{gene} AND organism_id:9606 AND reviewed:true")
    d = net.json(f"https://rest.uniprot.org/uniprotkb/search?query={q}&fields=accession&format=json&size=2")
    res = d.get("results") or []
    if not res: raise ValueError(f"UniProt has no reviewed human entry for {gene}")
    return res[0]["primaryAccession"]

def uniprot_sequence(net, acc, gene):
    t = net.request(f"https://rest.uniprot.org/uniprotkb/{acc}.fasta")
    head, seq = t.splitlines()[0], "".join(t.splitlines()[1:]).strip().upper()
    if "OS=Homo sapiens" not in head or not re.fullmatch(r"[A-Z]{10,3000}", seq):
        raise ValueError(f"{acc} did not look like a human protein of 10 to 3000 residues")
    return seq

def build_guides(net, gene, region="promoter", n=20, log=print):
    """Candidate SpCas9 guides for a gene region. Returns (list of guide dicts, description)."""
    kind = {"promoter": "promoter", "exons": "gene_exons", "gene": "gene_cds"}.get(region)
    if not kind: raise ValueError("region must be promoter, exons or gene")
    t = {"kind": kind, "symbol": gene.upper(), "name": f"{gene.upper()}_{region}", "up": 400, "down": 600, "exons": 3}
    regs = regions_for(net, t, log)
    allg = []
    for label, chrom, lo, hi in regs:
        seq = ens_seq(net, chrom, lo, hi)
        if len(seq) >= 23: allg += find_guides(seq, chrom, lo)
    guides = pick(allg, n, t["name"])
    if not guides: raise ValueError("no usable guides were found in that region")
    return guides, f"{len(guides)} guides from {sum(r[3]-r[2]+1 for r in regs)} bp of {gene.upper()} ({region}, GRCh38)"

def build_docking(net, gene, n_compounds=400, log=print):
    """Everything needed for a drug-docking submission against one human protein, from public data. Uses an experimental structure with a bound
    drug-like ligand when there is one. Otherwise falls back to the AlphaFold Database prediction and a guessed pocket, which needs known binders
    from ChEMBL as controls. Raises ValueError when neither works."""
    acc = uniprot_accession(net, gene)
    st = find_structure(net, acc, log)
    comps_n = max(50, min(n_compounds, 2000))
    if st:
        comps = chembl_approved(net, comps_n, log)
        pos = []
        for code in [st["ligand"]] + [o[0] for o in st.get("others", [])]:
            sm = ligand_smiles(net, code)
            c = clean_compound("pos_" + code, sm, {x[0] for x in pos}) if sm else None
            if c: pos.append(c)
        src = {"source": "pdb", "pdb": st["pdb"], "ligand": st["ligand"], "chains": st["chains"], "center": st["center"], "receptor": st["text"], "predicted": False}
    else:
        log(f"   no experimental structure with a drug-like ligand for {gene}; trying the AlphaFold Database")
        af = afdb_structure(net, acc)
        if not af: raise ValueError(f"no experimental structure with a drug-like ligand and no usable AlphaFold Database prediction for {gene} ({acc})")
        if af["kept"] * 8 > 19000: raise ValueError(f"the {gene} prediction is too large to dock here ({af['kept']} confident residues)")
        pk = find_pocket(af["text"])
        if not pk: raise ValueError(f"no clear drug-binding cavity was found in the predicted structure of {gene}")
        pos = chembl_actives(net, acc, 6, log)
        if len(pos) < 3: raise ValueError(f"{gene} has too few measured binders in ChEMBL ({len(pos)}) to act as controls, so a docking result on a guessed pocket could not be checked")
        comps = chembl_approved(net, comps_n, log)
        src = {"source": "alphafold", "pdb": af["entry"], "ligand": "predicted pocket", "chains": "", "center": pk["center"], "receptor": af["text"], "predicted": True,
               "mean_plddt": af["mean_plddt"], "residues_kept": af["kept"], "residues_total": af["total"], "pocket_points": pk["points"], "pocket_buriedness": pk["buriedness"]}
    if len(pos) < 6:
        have = {x[1] for x in pos}
        for c in chembl_actives(net, acc, 6, log):
            if c[1] not in have and len(pos) < 6: pos.append(c); have.add(c[1])
    pool = [x for x in comps if x[1] not in {p[1] for p in pos}]
    neg, rest = make_decoys(pos, pool)
    lig = pos + neg + rest[:max(1, comps_n - len(pos) - len(neg))]
    return {**src, "acc": acc, "ligands": "\n".join(f"{n},{s}" for n, s in lig), "npos": len(pos), "nneg": len(neg), "n_compounds": len(lig)}
