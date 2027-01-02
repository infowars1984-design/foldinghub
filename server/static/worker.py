#!/usr/bin/env python3
"""Folding Hub worker. Setup: pip install requests psutil pyyaml numpy   (plus boltz and PyTorch for structure jobs; rdkit and meeko for drug docking)
Run:  python worker.py --server http://YOUR-SERVER:8000 [--syndrome PWS] [--work auto|boltz|crispr|vina] [--scan]
It only ever does three things: run `boltz predict` on a plain sequence file, scan a reference chromosome for CRISPR off-target sites,
or dock compounds into a protein with AutoDock Vina, all using the code in this file. It never runs anything the server sends. Every job is checked again here before it starts."""
import os, sys, time, json, uuid, shutil, zipfile, argparse, subprocess, tempfile, pathlib
import requests
# Cloudflare's Browser Integrity Check blocks the stock "python-requests" agent, so identify ourselves plainly.
requests.utils.default_user_agent = lambda name="FoldingHubWorker": "FoldingHubWorker/1.0 (+https://foldinghub.org)"
try:
    import psutil
except ImportError:
    psutil = None

import datetime, socket

def _setup_log():
    """Also write everything this worker prints to ~/FoldingHub/helper.log (timestamped), so a problem can be looked at after the window is closed."""
    try:
        d = pathlib.Path.home() / "FoldingHub"; d.mkdir(exist_ok=True)
        f = d / "helper.log"
        if f.exists() and f.stat().st_size > 2_000_000:
            f.replace(d / "helper.old.log")
        fh = open(f, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        return None
    class Tee:
        def __init__(self, s): self.s, self.start = s, True
        def write(self, t):
            if self.s is not None:
                try: self.s.write(t)
                except Exception: pass
            try:
                for part in t.splitlines(True):
                    if self.start and part.strip(): fh.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S  "))
                    fh.write(part); self.start = part.endswith("\n")
            except Exception: pass
            return len(t)
        def flush(self):
            try:
                if self.s is not None: self.s.flush()
                fh.flush()
            except Exception: pass
        def isatty(self): return False
        def __getattr__(self, n):
            if self.s is None: raise AttributeError(n)
            return getattr(self.s, n)
    sys.stdout, sys.stderr = Tee(sys.stdout), Tee(sys.stderr)
    return f

_diag_at = [0.0]
def net_diag(server):
    """When the site does not answer, say which network addresses of it this computer can and cannot connect to (at most once every 5 minutes)."""
    if time.time() - _diag_at[0] < 300: return
    _diag_at[0] = time.time()
    try:
        from urllib.parse import urlparse
        u = urlparse(server); port = u.port or (443 if u.scheme == "https" else 80)
        infos = socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)
    except Exception as e:
        print("  network check: cannot look up the site's address:", e); return
    for fam, _, _, _, sa in infos[:6]:
        kind, t0 = ("IPv6" if fam == socket.AF_INET6 else "IPv4"), time.time()
        try:
            with socket.create_connection(sa[:2], timeout=8): pass
            print(f"  network check: {kind} {sa[0]} connects in {time.time() - t0:.1f} s")
        except Exception as e:
            print(f"  network check: {kind} {sa[0]} FAILED after {time.time() - t0:.1f} s: {e}")

def scan():
    gpu, vram = "none", 0
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total",
                                           "--format=csv,noheader,nounits"], text=True).splitlines()[0]
            name, mem = out.split(",")
            gpu, vram = name.strip(), round(float(mem) / 1024)
        except Exception:
            pass
    return {"gpu": gpu, "vram_gb": vram, "cpus": os.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 2**30) if psutil else 0,
            "disk_gb": round(shutil.disk_usage(".").free / 2**30)}

def crispr_ok_ram(h):
    return h["ram_gb"] == 0 or h["ram_gb"] >= 4

def tier(h):
    if h["vram_gb"] >= 24: return "A", "Large and small Boltz jobs, and CRISPR checks"
    if h["vram_gb"] >= 8:  return "B", "Small Boltz jobs (under ~500 residues), and CRISPR checks"
    return "C", "Too limited for Boltz structure jobs. It can still run CRISPR checks and drug docking (no graphics card needed), or run Folding@home: https://foldingathome.org"

def gpu_busy(limit=25):
    try:
        o = subprocess.check_output(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], text=True).split()[0]
        return int(o) > limit
    except Exception:
        return False

def in_hours(spec):
    if not spec:
        return True
    a, b = [int(x) for x in spec.split("-")]
    h = time.localtime().tm_hour
    return a <= h < b if a < b else (h >= a or h < b)

def metrics_from(out):
    keep = ("confidence_score", "ptm", "iptm", "complex_plddt", "affinity_pred_value", "affinity_probability_binary")
    m = {}
    for p in sorted(pathlib.Path(out).rglob("*.json")):
        if p.name.startswith(("confidence_", "affinity_")):
            try:
                d = json.loads(p.read_text())
                m.update({k: d[k] for k in keep if k in d and k not in m})
            except Exception:
                pass
    return m

def check_job(text):
    """Refuse anything but plain sequences and ligands, even if the server were compromised."""
    import re, yaml
    ok = {"protein": {"id", "sequence"}, "dna": {"id", "sequence"}, "rna": {"id", "sequence"}, "ligand": {"id", "smiles", "ccd"}}
    d = yaml.safe_load(text)
    if not isinstance(d, dict) or set(d) - {"version", "sequences", "properties"} or not d.get("sequences"):
        raise ValueError("job file rejected: unexpected content")
    for s in d["sequences"]:
        if not isinstance(s, dict) or len(s) != 1:
            raise ValueError("job file rejected")
        k, b = next(iter(s.items()))
        if k not in ok or not isinstance(b, dict) or set(b) - ok[k]:
            raise ValueError("job file rejected")
        if k == "ligand":
            if not re.fullmatch(r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,300}", str(b.get("smiles", b.get("ccd", "")))):
                raise ValueError("job file rejected")
        elif not re.fullmatch(r"[A-Z]{1,3000}", str(b.get("sequence", ""))):
            raise ValueError("job file rejected")
    for p in d.get("properties") or []:
        if not (isinstance(p, dict) and list(p) == ["affinity"]):
            raise ValueError("job file rejected")


# ---------------------------------------------------------------- CRISPR off-target scan (CPU, numpy)
CAS = {"SpCas9": ("NGG", 20, 3), "SaCas9": ("NNGRRT", 21, 3), "Cas12a": ("TTTV", 20, 5)}     # PAM, spacer length, PAM side
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
GENOME_URL = {"hg38": "https://hgdownload.soe.ucsc.edu/goldenPath/hg38/chromosomes/{chrom}.fa.gz"}   # fixed here, never taken from a job
IUPAC = {"A": "A", "C": "C", "G": "G", "T": "T", "R": "AG", "Y": "CT", "S": "CG", "W": "AT", "K": "GT", "M": "AC", "B": "CGT", "D": "AGT", "H": "ACT", "V": "ACG", "N": "ACGT"}
HIT_COLS = ("guide", "chrom", "start", "strand", "mismatches", "site", "pam")
MAX_HITS = 300_000

def check_crispr(text):
    """Refuse anything but a plain off-target spec, even if the server were compromised."""
    import re
    d = json.loads(text)
    base = {"task", "system", "guides", "max_mismatches", "genome", "chrom"}
    if not isinstance(d, dict) or set(d) not in (base, base | {"alt_pams"}):
        raise ValueError("crispr job rejected: unexpected content")
    if "alt_pams" in d and (d["alt_pams"] is not True or d["system"] != "SpCas9"):
        raise ValueError("crispr job rejected")
    if d["task"] != "offtarget" or d["system"] not in CAS or d["genome"] not in GENOME_URL or d["chrom"] not in CHROMS:
        raise ValueError("crispr job rejected")
    if not isinstance(d["max_mismatches"], int) or isinstance(d["max_mismatches"], bool) or not 0 <= d["max_mismatches"] <= 4:
        raise ValueError("crispr job rejected")
    if not isinstance(d["guides"], list) or not 1 <= len(d["guides"]) <= 20:
        raise ValueError("crispr job rejected")
    for g in d["guides"]:
        if not isinstance(g, dict) or set(g) != {"id", "spacer"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(g["id"])) \
                or not re.fullmatch("[ACGT]{%d}" % CAS[d["system"]][1], str(g["spacer"])):
            raise ValueError("crispr job rejected")
    return d

def genome_file(genome, chrom, log=print):
    """Finds the chromosome file in the cache folder, or downloads it once from the fixed address above."""
    folder = pathlib.Path(os.environ.get("FOLDINGHUB_GENOME_DIR") or pathlib.Path.home() / ".folding_hub_genomes" / genome)
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"{chrom}.fa.gz", f"{chrom}.fa"):
        if (folder / name).exists():
            return folder / name
    dest = folder / f"{chrom}.fa.gz"
    log(f"  Downloading {chrom} of the reference genome (one time, up to about 80 MB)...")
    with requests.get(GENOME_URL[genome].format(chrom=chrom), stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(str(dest) + ".part", "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    os.replace(str(dest) + ".part", dest)
    return dest

def load_chrom(path):
    """Reads a FASTA chromosome into a numpy array: A 0, C 1, G 2, T 3, anything else 4."""
    import gzip, numpy as np
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rb") as f:
        raw = f.read()
    start = raw.index(b"\n") + 1 if raw.startswith(b">") else 0
    arr = np.frombuffer(raw, np.uint8)[start:]
    lut = np.full(256, 4, np.uint8)
    for i, ch in enumerate("ACGT"):
        lut[ord(ch)] = i; lut[ord(ch.lower())] = i
    lut[10] = lut[13] = 255                                  # line ends are dropped below
    codes = lut[arr]
    return codes[codes != 255]

def scan_codes(codes, spec, chrom):
    """Every place where a guide matches with at most max_mismatches differences next to a valid PAM, on both strands."""
    import numpy as np
    pam, L, side = CAS[spec["system"]]
    P, W, n, maxmm = len(pam), L + len(pam), len(codes), spec["max_mismatches"]
    letters = np.array(list("ACGTN"))
    comp = np.array([3, 2, 1, 0, 4], np.uint8)
    pamsets = []                                              # the main PAM, plus the weaker NAG and NGA when the job asks for them (they never overlap)
    for pat in [pam] + (["NAG", "NGA"] if spec.get("alt_pams") else []):
        pk = []
        for p in pat:
            t = np.zeros(5, bool)
            for ch in IUPAC[p]: t["ACGT".index(ch)] = True
            pk.append(t)
        pamsets.append(pk)
    guides = [(g["id"], np.frombuffer(g["spacer"].encode(), np.uint8)) for g in spec["guides"]]
    lut = np.zeros(256, np.uint8)
    for i, ch in enumerate("ACGT"): lut[ord(ch)] = i
    guides = [(gid, lut[sp]) for gid, sp in guides]
    rows, CH = [], 6_000_000
    for strand in "+-":
        g = codes if strand == "+" else comp[codes[::-1]]
        a, pa = (0, L) if side == 3 else (P, 0)             # where the spacer and the PAM sit inside a window
        for s0 in range(0, max(n - W + 1, 0), CH):
            s1 = min(s0 + CH, n - W + 1)
            valid = np.zeros(s1 - s0, bool)
            for pk in pamsets:
                ok = np.ones(s1 - s0, bool)
                for k, t in enumerate(pk):
                    ok &= t[g[s0 + pa + k: s1 + pa + k]]
                valid |= ok
            cand = np.flatnonzero(valid) + s0
            if not len(cand): continue
            win = g[cand[:, None] + np.arange(W)[None, :]]
            keep = (win[:, a:a + L] < 4).all(1)
            cand, win = cand[keep], win[keep]
            for gid, sp in guides:
                mm = (win[:, a:a + L] != sp[None, :]).sum(1)
                for idx in np.flatnonzero(mm <= maxmm):
                    i = int(cand[idx])
                    start = i + a + 1 if strand == "+" else n - (i + a + L) + 1
                    rows.append((gid, chrom, start, strand, int(mm[idx]), "".join(letters[win[idx, a:a + L]]), "".join(letters[win[idx, pa:pa + P]])))
            if len(rows) > MAX_HITS:
                raise RuntimeError("too many hits: this job needs fewer mismatches")
    rows.sort(key=lambda r: (r[0], r[2], r[3]))
    return rows

UPLOAD_TRIES = 6
UPLOAD_WAITS = (20, 40, 60, 90, 120)      # seconds between tries, about 5.5 minutes in all

def post_complete(a, job, wid, metrics, zp, _sleep=time.sleep):
    """Upload a finished result. The finished result is kept and the upload is tried again if the connection stalls
    or the site answers with a server error (for example 524 from Cloudflare). If the site says 'slow down' (429), wait and try again.
    A 400-level answer other than 429 is final. If an earlier try may have got through, 'not assigned to you' (409) means it did."""
    r, tries = None, 0
    while tries < UPLOAD_TRIES:
        tries += 1
        try:
            with open(zp, "rb") as fh:
                r = requests.post(f"{a.server}/api/complete", timeout=600, data={"job_id": job["id"], "worker": wid, "metrics": metrics},
                                  files={"file": ("result.zip", fh)})
        except (requests.ConnectionError, requests.Timeout) as e:
            r = None
            if tries >= UPLOAD_TRIES: raise
            wait = UPLOAD_WAITS[min(tries - 1, len(UPLOAD_WAITS) - 1)]
            print(f"  Upload did not go through ({type(e).__name__}); the result is kept. Trying again in {wait} s ({tries}/{UPLOAD_TRIES}).")
            _sleep(wait); continue
        if r.status_code == 429:
            _sleep(10 + 5 * tries); continue
        if r.status_code == 409 and tries > 1:
            print("  The site already has this result from an earlier try."); return
        if r.status_code >= 500 and tries < UPLOAD_TRIES:
            wait = UPLOAD_WAITS[min(tries - 1, len(UPLOAD_WAITS) - 1)]
            print(f"  The site answered {r.status_code}; the result is kept. Trying again in {wait} s ({tries}/{UPLOAD_TRIES}).")
            _sleep(wait); continue
        break
    r.raise_for_status()

def work_crispr(a, wid, job):
    task = json.loads(job["yaml"]).get("task") if job["yaml"].lstrip().startswith("{") else None
    if task == "oligo_offtarget":
        return work_oligo(a, wid, job)
    if task == "rna_fold":
        return work_rnafold(a, wid, job)
    spec = check_crispr(job["yaml"])
    print(f"  Searching {spec['chrom']} for {len(spec['guides'])} guide(s) with up to {spec['max_mismatches']} mismatches")
    codes = load_chrom(genome_file(spec["genome"], spec["chrom"]))
    rows = scan_codes(codes, spec, spec["chrom"])
    with tempfile.TemporaryDirectory() as td:
        zp = pathlib.Path(td) / "result.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("hits.tsv", "\n".join(["\t".join(HIT_COLS)] + ["\t".join(map(str, r)) for r in rows]) + "\n")
        with open(zp, "rb") as fh:
            post_complete(a, job, wid, "{}", zp)

# ---------------------------------------------------------------- Antisense / siRNA off-target search in the human transcriptome (CPU only)
ENS_RELEASE = 115                                           # fixed here and in the job; a different release is a different dataset
TRANSCRIPT_URL = {"cdna": "https://ftp.ensembl.org/pub/release-%d/fasta/homo_sapiens/cdna/Homo_sapiens.GRCh38.cdna.all.fa.gz" % ENS_RELEASE,
                  "ncrna": "https://ftp.ensembl.org/pub/release-%d/fasta/homo_sapiens/ncrna/Homo_sapiens.GRCh38.ncrna.fa.gz" % ENS_RELEASE}   # never taken from a job
OLIGO_COLS = ("oligo", "transcript", "gene", "biotype", "start", "mismatches", "site")
SEED_COLS = ("oligo", "gene", "sites", "transcripts")
OLIGO_BASE = {"task", "oligos", "max_mismatches", "source", "release", "seed"}

def oligo_check_seqs(d):
    import re
    if not isinstance(d["oligos"], list) or not 1 <= len(d["oligos"]) <= 10:
        raise ValueError("oligo job rejected")
    seen = set()
    for g in d["oligos"]:
        if not isinstance(g, dict) or set(g) != {"id", "seq"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(g["id"])) or g["id"] in seen \
                or not re.fullmatch(r"[ACGT]{16,30}", str(g["seq"])) or len(g["seq"]) // (d["max_mismatches"] + 1) < 4:
            raise ValueError("oligo job rejected")
        seen.add(g["id"])

def check_oligo(text):
    """Refuse anything but a plain transcriptome search, even if the server were compromised."""
    d = json.loads(text)
    if not isinstance(d, dict) or set(d) != OLIGO_BASE or d["task"] != "oligo_offtarget" or d["source"] not in TRANSCRIPT_URL \
            or d["release"] != ENS_RELEASE or not isinstance(d["seed"], bool) or isinstance(d["release"], bool):
        raise ValueError("oligo job rejected: unexpected content")
    if not isinstance(d["max_mismatches"], int) or isinstance(d["max_mismatches"], bool) or not 0 <= d["max_mismatches"] <= 3:
        raise ValueError("oligo job rejected")
    oligo_check_seqs(d)
    return d

def transcript_file(source, log=print):
    """Finds the transcript file in the cache folder, or downloads it once from the fixed address above."""
    folder = pathlib.Path(os.environ.get("FOLDINGHUB_GENOME_DIR") or pathlib.Path.home() / ".folding_hub_genomes") / f"ensembl{ENS_RELEASE}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{source}.fa.gz"
    if dest.exists():
        return dest
    log(f"  Downloading the Ensembl {ENS_RELEASE} {source} transcript file (one time, about 100 MB)...")
    with requests.get(TRANSCRIPT_URL[source], stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(str(dest) + ".part", "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    os.replace(str(dest) + ".part", dest)
    return dest

def load_transcripts(path):
    """Reads an Ensembl FASTA into one numpy array (A 0, C 1, G 2, T 3, anything else 4) with a 4 between transcripts,
    plus where each transcript starts and its id, gene and biotype."""
    import gzip, re, numpy as np
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rb") as f:
        raw = f.read()
    seqs, info = [], []
    for rec in raw.split(b"\n>"):
        rec = rec.lstrip(b">")
        if not rec.strip(): continue
        head, _, body = rec.partition(b"\n")
        h = head.decode("ascii", "replace")
        tid = h.split()[0]
        sym = re.search(r"gene_symbol:(\S+)", h); gid = re.search(r"gene:(\S+)", h); bt = re.search(r"gene_biotype:(\S+)", h)
        gene = sym.group(1) if sym else (gid.group(1).split(".")[0] if gid else tid)
        info.append((tid, gene, bt.group(1) if bt else "unknown"))
        seqs.append(body.replace(b"\n", b"").replace(b"\r", b""))
    lens = np.array([len(x) for x in seqs], np.int64)
    starts = np.concatenate([[0], np.cumsum(lens + 1)[:-1]]) if len(seqs) else np.zeros(0, np.int64)
    arr = np.frombuffer(b"N".join(seqs), np.uint8)
    lut = np.full(256, 4, np.uint8)
    for i, ch in enumerate("ACGT"):
        lut[ord(ch)] = i; lut[ord(ch.lower())] = i
    return lut[arr], starts, info

def _kmer_codes(codes, k):
    """2-bit code of every k-long window; -1 where the window holds anything but A, C, G, T."""
    import numpy as np
    m = len(codes) - k + 1
    if m <= 0: return np.zeros(0, np.int32)
    kc = np.zeros(m, np.int32); bad = np.zeros(m, bool)
    for j in range(k):
        part = codes[j:j + m]
        bad |= part > 3
        kc = kc * 4 + (part & 3)
    kc[bad] = -1
    return kc

def _encode(arr):
    v = 0
    for x in arr: v = v * 4 + int(x)
    return v

def scan_oligos(codes, starts, info, spec, chunk=16_000_000):
    """Every place in the transcripts that an oligo could pair with: the transcript matches the reverse complement of the oligo with at most
    max_mismatches differences. Also (seed=true) every exact match of the seed, oligo letters 2 to 8, counted per gene (the way many siRNA
    off-target effects work). An exact seed of the right length must occur in every site with few enough mismatches (pigeonhole), so only
    those places are checked in full."""
    import numpy as np
    letters = np.array(list("ACGTN"))
    lut = np.zeros(256, np.uint8)
    for i, ch in enumerate("ACGT"): lut[ord(ch)] = i
    comp = np.array([3, 2, 1, 0], np.uint8)
    n, maxmm, L_ = len(codes), spec["max_mismatches"], None
    rows, seed = [], {}
    targets = []
    for g in spec["oligos"]:
        o = lut[np.frombuffer(g["seq"].encode(), np.uint8)]
        targets.append((g["id"], comp[o[::-1]]))          # what the transcript must look like
    for a in range(0, max(n, 1), chunk):
        b = min(a + chunk, n)
        sub = codes[a:min(b + 40, n)]
        kcs = {}
        def kc(k):
            if k not in kcs: kcs[k] = _kmer_codes(sub, k)
            return kcs[k]
        for oid, t in targets:
            L = len(t); seg = min(L // (maxmm + 1), 12)        # k-mer codes must fit in 32 bits
            cands = []
            for s in range(maxmm + 1):
                off = s * seg
                hit = np.flatnonzero(kc(seg) == _encode(t[off:off + seg])) - off
                cands.append(hit)
            p = np.unique(np.concatenate(cands)) if cands else np.zeros(0, np.int64)
            p = p[(p >= 0) & (p < b - a) & (p + L <= len(sub))]
            if len(p):
                win = sub[p[:, None] + np.arange(L)[None, :]]
                ok = (win < 4).all(1)
                mm = (win != t[None, :]).sum(1)
                for idx in np.flatnonzero(ok & (mm <= maxmm)):
                    pos = int(p[idx]) + a
                    ti = int(np.searchsorted(starts, pos, "right")) - 1
                    tid, gene, bt = info[ti]
                    rows.append((oid, tid, gene, bt, pos - int(starts[ti]) + 1, int(mm[idx]), "".join(letters[win[idx]])))
            if spec["seed"]:
                sd = t[L - 8:L - 1]
                q = np.flatnonzero(kc(7) == _encode(sd))
                q = q[(q >= 0) & (q < b - a)] + a
                for pos in q:
                    ti = int(np.searchsorted(starts, int(pos), "right")) - 1
                    tid, gene, bt = info[ti]
                    e = seed.setdefault((oid, gene), [0, set()])
                    e[0] += 1; e[1].add(tid)
        if len(rows) > MAX_HITS:
            raise RuntimeError("too many hits: this job needs fewer mismatches")
    rows.sort(key=lambda r: (r[0], r[1], r[4]))
    seed_rows = sorted((oid, gene, v[0], len(v[1])) for (oid, gene), v in seed.items())
    return rows, seed_rows

def work_oligo(a, wid, job):
    spec = check_oligo(job["yaml"])
    print(f"  Searching the Ensembl {spec['source']} transcripts for {len(spec['oligos'])} oligo(s) with up to {spec['max_mismatches']} mismatches")
    codes, starts, info = load_transcripts(transcript_file(spec["source"]))
    rows, seed_rows = scan_oligos(codes, starts, info, spec)
    with tempfile.TemporaryDirectory() as td:
        zp = pathlib.Path(td) / "result.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("hits.tsv", "\n".join(["\t".join(OLIGO_COLS)] + ["\t".join(map(str, r)) for r in rows]) + "\n")
            if spec["seed"]:
                z.writestr("seed.tsv", "\n".join(["\t".join(SEED_COLS)] + ["\t".join(map(str, r)) for r in seed_rows]) + "\n")
        post_complete(a, job, wid, "{}", zp)

# ---------------------------------------------------------------- RNA secondary structure (ViennaRNA), optional
FOLD_BASE = {"task", "seqs", "temperature", "vienna"}
FOLD_COLS = ("id", "length", "mfe", "structure")

def have_vienna():
    try:
        import RNA
        return str(RNA.__version__).split(".")[0] == "2"
    except Exception:
        return False

def check_rnafold(text):
    """Refuse anything but a plain list of short RNA sequences to fold."""
    import re
    d = json.loads(text)
    if not isinstance(d, dict) or set(d) != FOLD_BASE or d["task"] != "rna_fold" or d["vienna"] != 2 or isinstance(d["vienna"], bool):
        raise ValueError("rna_fold job rejected: unexpected content")
    t = d["temperature"]
    if not isinstance(t, int) or isinstance(t, bool) or not 0 <= t <= 60:
        raise ValueError("rna_fold job rejected: temperature")
    g = d["seqs"]
    if not isinstance(g, list) or not 1 <= len(g) <= 10:
        raise ValueError("rna_fold job rejected: 1 to 10 sequences")
    ids = set(); total = 0
    for x in g:
        if not isinstance(x, dict) or set(x) != {"id", "seq"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) or x["id"] in ids \
                or not re.fullmatch(r"[ACGT]{8,1500}", str(x["seq"])):
            raise ValueError("rna_fold job rejected: bad sequence entry")
        ids.add(x["id"]); total += len(x["seq"])
    if total > 6000:
        raise ValueError("rna_fold job rejected: too long")
    return d

def fold_rows(spec):
    import RNA
    md = RNA.md(); md.temperature = float(spec["temperature"])
    out = []
    for x in spec["seqs"]:
        s = x["seq"].replace("T", "U")
        st, e = RNA.fold_compound(s, md).mfe()
        out.append((x["id"], len(s), "%.2f" % e, st))
    return out

def work_rnafold(a, wid, job):
    spec = check_rnafold(job["yaml"])
    print(f"  Folding {len(spec['seqs'])} RNA sequence(s) at {spec['temperature']} C")
    rows = fold_rows(spec)
    with tempfile.TemporaryDirectory() as td:
        zp = pathlib.Path(td) / "result.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("fold.tsv", "\n".join(["\t".join(FOLD_COLS)] + ["\t".join(map(str, r)) for r in rows]) + "\n")
        post_complete(a, job, wid, "{}", zp)

# ---------------------------------------------------------------- Drug docking with AutoDock Vina (CPU only)
VINA_VERSION = "1.2.5"
VINA_URL = "https://github.com/ccsb-scripps/AutoDock-Vina/releases/download/v" + VINA_VERSION + "/{file}"     # fixed here, never taken from a job
VINA_FILES = {   # (platform, machine) -> (file name, SHA-256). The download is refused unless the hash matches.
    ("linux", "x86_64"):  ("vina_1.2.5_linux_x86_64", "fa0126a28a9ea9162d1b161dfa92bc76e632416db28ca246278ea4b2dc6860cb"),
    ("linux", "amd64"):   ("vina_1.2.5_linux_x86_64", "fa0126a28a9ea9162d1b161dfa92bc76e632416db28ca246278ea4b2dc6860cb"),
    ("win32", "amd64"):   ("vina_1.2.5_win.exe", "b5a23b226ee5dc1b028df04082d13a7b0e5b9b12b988bbcf9498cb351e20b38f"),
    ("darwin", "x86_64"): ("vina_1.2.5_mac_x86_64", "de9402701fba0f69bce53aec94254a08a7044c7d1d459958896022a7f98b073d"),
    ("darwin", "arm64"):  ("vina_1.2.5_mac_x86_64", "de9402701fba0f69bce53aec94254a08a7044c7d1d459958896022a7f98b073d"),   # runs under Rosetta
}
STD_RES = {"ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE", "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL"}
SMILES_RE = r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,200}"

def tools_dir():
    d = pathlib.Path(os.environ.get("FOLDINGHUB_TOOLS_DIR") or pathlib.Path.home() / ".folding_hub_tools")
    d.mkdir(parents=True, exist_ok=True)
    return d

def check_vina(text):
    """Refuse anything but a plain docking spec, even if the server were compromised."""
    import re
    d = json.loads(text)
    if not isinstance(d, dict) or set(d) != {"task", "receptor", "box", "exhaustiveness", "seed", "ligands"} or d["task"] != "dock":
        raise ValueError("docking job rejected: unexpected content")
    if not re.fullmatch(r"[0-9a-f]{64}", str(d["receptor"])):
        raise ValueError("docking job rejected")
    b = d["box"]
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if not isinstance(b, dict) or set(b) != {"center", "size"} or not all(isinstance(b[k], list) and len(b[k]) == 3 and all(num(v) for v in b[k]) for k in b):
        raise ValueError("docking job rejected: bad box")
    if not all(abs(v) <= 1000 for v in b["center"]) or not all(8 <= v <= 40 for v in b["size"]) or b["size"][0] * b["size"][1] * b["size"][2] > 64000:
        raise ValueError("docking job rejected: box out of range")
    for k, lo, hi in (("exhaustiveness", 4, 16), ("seed", 0, 2**31 - 1)):
        if not isinstance(d[k], int) or isinstance(d[k], bool) or not lo <= d[k] <= hi:
            raise ValueError("docking job rejected")
    if not isinstance(d["ligands"], list) or not 1 <= len(d["ligands"]) <= 10:
        raise ValueError("docking job rejected")
    seen = set()
    for x in d["ligands"]:
        if not isinstance(x, dict) or set(x) != {"id", "smiles"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) \
                or x["id"] in seen or not re.fullmatch(SMILES_RE, str(x["smiles"])):
            raise ValueError("docking job rejected")
        seen.add(x["id"])
    return d

def check_pdb_text(text):
    """A receptor file may only hold standard amino-acid ATOM lines (and TER)."""
    lines = text.splitlines()
    if not lines or len(lines) > 25000 or len(text) > 2_000_000:
        raise ValueError("receptor file rejected: size")
    for ln in lines:
        if ln.startswith("TER") or (ln.startswith("ATOM  ") and len(ln) <= 100 and ln[17:20] in STD_RES):
            continue
        raise ValueError("receptor file rejected: unexpected line")

def find_vina():
    key = (sys.platform if sys.platform != "linux2" else "linux", __import__("platform").machine().lower())
    if key not in VINA_FILES:
        return None
    return VINA_FILES[key]

def ensure_vina(log=print):
    """Returns the path to the Vina program, downloading the pinned release once and checking its hash."""
    import hashlib
    spec = find_vina()
    if not spec:
        raise RuntimeError("no AutoDock Vina program is available for this kind of computer")
    fname, want = spec
    dest = tools_dir() / fname
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == want:
        return dest
    log(f"  Downloading AutoDock Vina {VINA_VERSION} (one time, about 4 MB)...")
    r = requests.get(VINA_URL.format(file=fname), timeout=180)
    r.raise_for_status()
    if hashlib.sha256(r.content).hexdigest() != want:
        raise RuntimeError("the downloaded Vina program did not match its expected checksum, so it was not used")
    tmp = str(dest) + ".part"
    open(tmp, "wb").write(r.content)
    os.chmod(tmp, 0o755)
    os.replace(tmp, dest)
    return dest

def vina_packages_ok():
    try:
        import numpy, rdkit, meeko, gemmi, scipy        # noqa: F401
        return True
    except ImportError:
        return False

def add_chain_breaks(text):
    """Puts a TER line wherever the protein chain is physically broken (missing residues, or an engineered insert), so the receptor
    preparation tool does not try to join residues that are not bonded. Without this, crystal structures with gaps fail with
    'matched with excess inter-residue bond(s)'."""
    import math
    out, prev = [], None            # prev = (chain, resnum key, {atom: xyz})
    def flush_check(cur, prev):
        if prev is None or cur is None: return False
        if prev[0] != cur[0]: return False
        a, b = prev[2], cur[2]
        if "C" in a and "N" in b: return math.dist(a["C"], b["N"]) > 2.0
        if "CA" in a and "CA" in b: return math.dist(a["CA"], b["CA"]) > 4.5
        return True
    lines = [l[:16] + " " + l[17:] for l in text.splitlines() if l.startswith("ATOM")]     # also blank the alternate-location letter
    # group by residue in file order
    groups = []
    for l in lines:
        key = (l[21], l[22:27])
        if not groups or groups[-1][0] != key: groups.append([key, []])
        groups[-1][1].append(l)
    # drop residues with missing atoms (their side chains were not seen in the experiment) and tiny floating pieces such as purification tags
    full = {"GLY": 4, "ALA": 5, "SER": 6, "CYS": 6, "VAL": 7, "THR": 7, "PRO": 7, "ILE": 8, "LEU": 8, "ASP": 8, "ASN": 8, "GLU": 9, "GLN": 9,
            "LYS": 9, "MET": 8, "HIS": 10, "PHE": 11, "ARG": 11, "TYR": 12, "TRP": 14}
    groups = [g for g in groups if len({l[12:16].strip() for l in g[1]}) >= full.get(g[1][0][17:20].strip(), 0)]
    segs, cur_seg, last = [], [], None
    for g in groups:
        xyz = {l[12:16].strip(): (float(l[30:38]), float(l[38:46]), float(l[46:54])) for l in g[1]}
        cur = (g[0][0], g[0][1], xyz)
        if cur_seg and (last[0] != cur[0] or flush_check(cur, last)):
            segs.append(cur_seg); cur_seg = []
        cur_seg.append(g); last = cur
    if cur_seg: segs.append(cur_seg)
    groups = [g for sg in segs if len(sg) >= 8 for g in sg]
    prevres = None
    for key, ls in groups:
        xyz = {}
        for l in ls:
            try: xyz[l[12:16].strip()] = (float(l[30:38]), float(l[38:46]), float(l[46:54]))
            except ValueError: pass
        cur = (key[0], key[1], xyz)
        if prevres is not None and (prevres[0] != cur[0] or flush_check(cur, prevres)):
            out.append("TER")
        out.extend(ls); prevres = cur
    out.append("TER")
    return "\n".join(out) + "\n"

def prepare_receptor(a, sha):
    """Downloads the receptor by its hash, checks it, and turns it into the file Vina reads. Cached for next time."""
    import hashlib
    out = tools_dir() / f"receptor_{sha}.pdbqt"
    if out.exists():
        return out
    r = requests.get(f"{a.server}/api/blob/{sha}", timeout=60)
    r.raise_for_status()
    text = r.text
    if hashlib.sha256(text.encode()).hexdigest() != sha:
        raise RuntimeError("receptor file does not match its hash")
    check_pdb_text(text)
    with tempfile.TemporaryDirectory() as td:
        pdb = pathlib.Path(td) / "receptor.pdb"
        pdb.write_text(add_chain_breaks(text))
        base = pathlib.Path(td) / "rec"
        run = lambda extra: subprocess.run([sys.executable, "-c", "import sys; from meeko.cli.mk_prepare_receptor import main; sys.exit(main())",
                                            "-i", str(pdb), "-o", str(base), "-p"] + extra, capture_output=True, text=True, timeout=600)
        p = run([])
        if not (pathlib.Path(str(base) + ".pdbqt")).exists():
            p = run(["--allow_bad_res"])             # skip the few residues the tool cannot match (modified or incomplete ones)
        if not (pathlib.Path(str(base) + ".pdbqt")).exists():
            raise RuntimeError("could not prepare the receptor: " + (p.stderr or p.stdout)[-200:])
        shutil.copy(str(base) + ".pdbqt", out)
    return out

def prepare_ligand(smiles, seed):
    """SMILES -> 3D -> PDBQT. Returns None if the molecule is too big, odd, or cannot be built."""
    from rdkit import Chem
    from rdkit.Chem import AllChem, rdMolDescriptors
    from meeko import MoleculePreparation, PDBQTWriterLegacy
    mol = Chem.MolFromSmiles(smiles)
    if mol is None or mol.GetNumHeavyAtoms() > 60 or rdMolDescriptors.CalcNumRotatableBonds(mol) > 20:
        return None
    mol = Chem.AddHs(mol)
    if AllChem.EmbedMolecule(mol, randomSeed=seed) != 0 and AllChem.EmbedMolecule(mol, randomSeed=seed, useRandomCoords=True) != 0:
        return None
    try:
        AllChem.MMFFOptimizeMolecule(mol, maxIters=500)
    except Exception:
        pass
    setups = MoleculePreparation().prepare(mol)
    text, ok, err = PDBQTWriterLegacy.write_string(setups[0])
    return text if ok else None

PDBQT_LINES = ("REMARK", "ROOT", "ENDROOT", "BRANCH", "ENDBRANCH", "TORSDOF", "ATOM  ", "HETATM", "MODEL", "ENDMDL")

def vina_score(pdbqt_text):
    import re
    m = re.search(r"REMARK VINA RESULT:\s+(-?\d+\.\d+)", pdbqt_text)
    return float(m.group(1)) if m else None

def dock_one(vina, rec, lig_text, spec, td, name):
    lig = pathlib.Path(td) / f"{name}_in.pdbqt"; out = pathlib.Path(td) / f"{name}_out.pdbqt"
    lig.write_text(lig_text)
    c, s = spec["box"]["center"], spec["box"]["size"]
    cmd = [str(vina), "--receptor", str(rec), "--ligand", str(lig), "--out", str(out), "--seed", str(spec["seed"]),
           "--exhaustiveness", str(spec["exhaustiveness"]), "--num_modes", "1", "--cpu", str(max(1, (os.cpu_count() or 2) - 1)),
           "--center_x", str(c[0]), "--center_y", str(c[1]), "--center_z", str(c[2]),
           "--size_x", str(s[0]), "--size_y", str(s[1]), "--size_z", str(s[2])]
    subprocess.run(cmd, check=True, capture_output=True, timeout=1800)
    text = out.read_bytes().decode("ascii", "ignore").replace("\x00", "")     # some Windows runs leave stray NUL bytes in the file
    keep = []
    for ln in text.replace("\r", "").split("\n"):                              # keep only the best pose, and only real PDBQT lines
        if ln.strip() and ln.startswith(PDBQT_LINES):
            keep.append(ln)
            if ln.startswith("ENDMDL"): break
    first = "\n".join(keep) + "\n"
    return vina_score(first), first

def work_vina(a, wid, job):
    spec = check_vina(job["yaml"])
    print(f"  Docking {len(spec['ligands'])} compound(s) with AutoDock Vina")
    vina = ensure_vina(); rec = prepare_receptor(a, spec["receptor"])
    rows, poses = [], {}
    with tempfile.TemporaryDirectory() as td:
        for x in spec["ligands"]:
            try:
                lig = prepare_ligand(x["smiles"], spec["seed"])
                if lig is None:
                    raise ValueError("cannot build or too large")
                sc, pose = dock_one(vina, rec, lig, spec, td, x["id"])
                if sc is None:
                    raise ValueError("no score")
                rows.append((x["id"], f"{sc:.3f}")); poses[x["id"]] = pose
            except Exception as e:
                print(f"    {x['id']}: not docked ({str(e)[:60]})")
                rows.append((x["id"], "NA"))
        if not poses:
            raise RuntimeError("none of the compounds could be docked")
        zp = pathlib.Path(td) / "result.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("scores.tsv", "id\tscore\n" + "\n".join("\t".join(r) for r in rows) + "\n")
            for k, v in poses.items():
                z.writestr(f"poses/{k}.pdbqt", v)
        with open(zp, "rb") as fh:
            post_complete(a, job, wid, "{}", zp)

BOLTZ_MOLS_URL = "https://huggingface.co/boltz-community/boltz-2/resolve/main/mols.tar"
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

def fix_boltz_cache(log=print, cache=None, windows=None, url=None):
    """Boltz unpacks its chemistry data (mols.tar) with tarfile.extractall, which stops at AUX.pkl on Windows because AUX is a reserved
    device name there. The half-filled folder then makes every job fail with 'CCD component ALA not found'. This unpacks the archive
    ourselves, skipping the few files Windows cannot store, so Boltz finds a complete folder and goes on to download its model weights.
    Returns True when the data is in place."""
    import tarfile, shutil, urllib.request
    cache = pathlib.Path(cache) if cache else pathlib.Path.home() / ".boltz"
    windows = (os.name == "nt") if windows is None else windows
    mols, tar_path = cache / "mols", cache / "mols.tar"
    if (mols / "ALA.pkl").exists():
        return True
    try:
        cache.mkdir(parents=True, exist_ok=True)
        if mols.exists():
            log("  Boltz's chemistry data is incomplete; repairing it.")
            shutil.rmtree(mols, ignore_errors=True)
        def tar_ok():
            try:
                with tarfile.open(str(tar_path), "r") as t:
                    for _ in t: pass
                return True
            except Exception:
                return False
        if not (tar_path.exists() and tar_ok()):
            log("  Downloading Boltz's chemistry data (one time, about 2 GB)...")
            req = urllib.request.Request(url or BOLTZ_MOLS_URL, headers={"User-Agent": "FoldingHubHelper"})
            with urllib.request.urlopen(req, timeout=120) as r, open(tar_path, "wb") as out:
                total, got, mark = int(r.headers.get("Content-Length") or 0), 0, 0
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    out.write(b); got += len(b)
                    if total and got * 10 // total > mark:
                        mark = got * 10 // total; log(f"    {mark * 10}%")
        skipped = []
        with tarfile.open(str(tar_path), "r") as t:
            for m in t:
                stem = os.path.basename(m.name).split(".")[0].upper()
                if windows and stem in WIN_RESERVED:
                    skipped.append(m.name); continue
                try:
                    t.extract(m, str(cache))
                except Exception as e:
                    skipped.append(m.name); log(f"    could not unpack {m.name}: {e}")
        if skipped: log(f"  Left out {len(skipped)} file(s) Windows cannot store: {', '.join(skipped[:6])}")
        if not (mols / "ALA.pkl").exists():
            log("  The chemistry data is still incomplete."); return False
        log("  Boltz chemistry data is ready.")
        return True
    except Exception as e:
        log(f"  Could not repair Boltz's chemistry data: {e}")
        return False

_BOLTZ_HELP = {}
def kernels_present():
    import importlib.util
    try: return all(importlib.util.find_spec(m) is not None for m in ("cuequivariance_torch", "cuequivariance_ops_torch"))
    except Exception: return False

def boltz_extra_args(help_text=None, has_kernels=None):
    """Boltz 2.1+ uses the optional cuequivariance GPU kernels by default and crashes when that package is missing. Without it, ask for the
    plain code path (--no_kernels). Older Boltz versions do not have the flag, so it is only added when `boltz predict --help` lists it."""
    if has_kernels is None: has_kernels = kernels_present()
    if has_kernels: return []
    if help_text is None:
        if "t" not in _BOLTZ_HELP:
            try: _BOLTZ_HELP["t"] = subprocess.run(["boltz", "predict", "--help"], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace").stdout
            except Exception: _BOLTZ_HELP["t"] = ""
        help_text = _BOLTZ_HELP["t"]
    return ["--no_kernels"] if "--no_kernels" in help_text else []

def run_logged(cmd, timeout, keep=90):
    """Runs a program, prints what it says (so it reaches the window and helper.log) and, if it fails, raises an error that ends with the last lines it printed."""
    import collections, threading
    tail = collections.deque(maxlen=keep)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                         env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
    timer = threading.Timer(timeout, p.kill); timer.start()
    try:
        for line in p.stdout:
            line = line.rstrip()
            if not line: continue
            tail.append(line)
            if "it/s" in line or "s/it" in line or "%|" in line: continue       # progress bars would flood the log
            print("    " + line[:300])
        rc = p.wait()
    finally:
        timer.cancel()
        if p.poll() is None: p.kill()
    if rc != 0:
        last = " | ".join(list(tail)[-6:])
        err = RuntimeError(f"{os.path.basename(str(cmd[0]))} exited with code {rc}: {last[-240:]}")
        err.tail = "\n".join(tail)                     # the last lines in full, so callers can tell what kind of failure it was
        raise err

def boltz_result_complete(out, job_yaml):
    """True when Boltz wrote every file a finished prediction has: a structure, a readable confidence file with the scores, and the per-residue confidence.
    An affinity job also needs its affinity file."""
    out = pathlib.Path(out)
    cifs = [f for f in out.rglob("*.cif") if f.stat().st_size > 0]
    plddt = list(out.rglob("plddt_*.npz"))
    conf = False
    for f in out.rglob("confidence_*.json"):
        try:
            d = json.loads(f.read_text())
            conf = conf or ("confidence_score" in d and "complex_plddt" in d)
        except Exception:
            pass
    aff = True
    if "affinity" in (job_yaml or ""):
        aff = False
        for f in out.rglob("affinity_*.json"):
            try: aff = aff or ("affinity_pred_value" in json.loads(f.read_text()))
            except Exception: pass
    return bool(cifs and plddt and conf and aff)

def boltz_closedown_only(err, out, job_yaml):
    """Boltz sometimes runs out of the computer's memory only while closing down, after it has already written a finished result.
    Returns True for exactly that case: the error is in the close-down step and all result files are complete."""
    tail = getattr(err, "tail", "") or str(err)
    low = tail.lower()
    closing = "teardown" in low and ("not enough memory" in low or "alloc_cpu" in low or "out of memory" in low)
    return closing and boltz_result_complete(out, job_yaml)

def work(a, wid, job):
    check_job(job["yaml"])
    fix_boltz_cache(print)          # a no-op once Boltz's data folder is complete
    with tempfile.TemporaryDirectory() as td:
        y = pathlib.Path(td) / "job.yaml"
        y.write_text(job["yaml"])
        out = pathlib.Path(td) / "out"
        cmd = ["boltz", "predict", str(y), "--out_dir", str(out), "--use_msa_server"]
        extra = boltz_extra_args()
        try:
            try:
                run_logged(cmd + extra, timeout=3 * 3600)
            except RuntimeError as e:
                if boltz_closedown_only(e, out, job["yaml"]): raise
                if extra or not kernels_present(): raise
                print("  The GPU speed-up did not work; trying once more in Boltz's standard mode.")
                shutil.rmtree(out, ignore_errors=True)
                run_logged(cmd + ["--no_kernels"], timeout=3 * 3600)
        except RuntimeError as e:
            if not boltz_closedown_only(e, out, job["yaml"]): raise
            print("  Boltz ran out of memory only while closing down; its result files are complete, so they are kept.")
        zp = pathlib.Path(td) / "result.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            for f in out.rglob("*"):
                if f.is_file() and f.suffix in (".cif", ".pdb", ".json", ".npz"):
                    z.write(f, f.relative_to(out))
        with open(zp, "rb") as fh:
            post_complete(a, job, wid, json.dumps(metrics_from(out)), zp)

def show_points(a, wid, name=""):
    """Prints the volunteer's points. Optionally sets the public display name first."""
    try:
        if name:
            r = requests.post(f"{a.server}/api/profile", json={"worker": wid, "name": name}, timeout=20)
            print("Display name set." if r.ok else "Display name not set: " + r.json().get("detail", "error"))
        m = requests.post(f"{a.server}/api/me", json={"worker": wid}, timeout=20).json()
        if m.get("rank"):
            print(f"  Your points: {m['points']}  ({m['results']} verified results, rank {m['rank']} of {m['of']})")
    except Exception:
        pass

def main():
    logf = _setup_log()
    if logf: print("Helper log file:", logf)
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--syndrome", default="", help="only take jobs for this condition (e.g. PWS)")
    ap.add_argument("--work", choices=["auto", "boltz", "crispr", "vina"], default="auto",
                    help="auto: whatever this computer can do (structures, CRISPR checks, drug docking); or pick one")
    ap.add_argument("--scan", action="store_true", help="just check this computer and exit")
    ap.add_argument("--hours", default="", help='only run in these hours, for example "22-7" for 10 pm to 7 am')
    ap.add_argument("--name", default="", help="display name for the top-100 board (optional; leave out to stay anonymous)")
    ap.add_argument("--no-yield", action="store_true", help="do not wait while the GPU is busy with something else")
    a = ap.parse_args()
    a.server = a.server.rstrip("/")
    h = scan(); t, desc = tier(h)
    print(f"GPU: {h['gpu']} ({h['vram_gb']} GB)  RAM: {h['ram_gb']} GB  Free disk: {h['disk_gb']} GB")
    print(f"Your tier: {t}. {desc}")
    try:
        import numpy                       # needed for CRISPR checks
        crispr_ok = h["ram_gb"] == 0 or h["ram_gb"] >= 4
        if not crispr_ok: print("This computer has under 4 GB of memory, which is too little for CRISPR checks.")
    except ImportError:
        crispr_ok = False
    if a.scan:
        print("CRISPR checks: " + ("yes (no graphics card needed)" if crispr_ok else "no (install numpy and use a computer with 4 GB or more of memory)"))
        print("Drug docking: " + ("yes (no graphics card needed)" if vina_packages_ok() and find_vina() and crispr_ok_ram(h) else "not yet (needs rdkit and meeko, which the setup installs, and a 64-bit Windows, Linux or macOS computer)"))
        sys.exit(3 if t == "C" else 0)     # 3 = no structure jobs here; the installers then set up CPU work (CRISPR checks, docking) only
    here = os.path.dirname(os.path.abspath(sys.executable))       # the helper runs this with its own venv's python; the boltz program sits beside it
    os.environ["PATH"] = here + os.pathsep + os.environ.get("PATH", "")
    boltz_ok = t != "C" and shutil.which("boltz") is not None
    if a.work == "boltz":
        if t == "C": sys.exit(3)
        if not boltz_ok: sys.exit("Boltz is not installed. Run: pip install boltz")
    if a.work == "crispr" and not crispr_ok:
        sys.exit("CRISPR checks need numpy and at least 4 GB of memory: pip install numpy")
    vina_ok = crispr_ok_ram(h) and vina_packages_ok() and find_vina() is not None
    if a.work == "vina" and not vina_ok:
        sys.exit("Drug docking needs: pip install numpy rdkit meeko gemmi scipy   (and Windows, Linux or macOS on a 64-bit computer)")
    engines = [e for e, ok in (("boltz", boltz_ok and a.work in ("auto", "boltz")), ("crispr", crispr_ok and a.work in ("auto", "crispr")),
                               ("vina", vina_ok and a.work in ("auto", "vina"))) if ok]
    if not engines:
        sys.exit("Nothing this computer can run yet. Run the setup again, or use Folding@home: https://foldingathome.org/start-folding/")
    print("This computer will run:", " and ".join({"boltz": "structure jobs", "crispr": "CRISPR checks", "vina": "drug docking"}[e] for e in engines))
    if "vina" in engines:
        try: ensure_vina()
        except Exception as e:
            print("Drug docking is turned off:", e); engines.remove("vina")
        if not engines: sys.exit("Nothing this computer can run yet.")
    idf = pathlib.Path.home() / ".folding_hub_id"
    wid = idf.read_text().strip() if idf.exists() else uuid.uuid4().hex[:12]
    idf.write_text(wid)
    print("Worker id:", wid, "- press Ctrl+C to stop. Keep this id private: it is your password for your display name.")
    pending_name = a.name
    while True:
        try:
            busy = not a.no_yield and gpu_busy()
            now = [e for e in engines if not (e == "boltz" and busy)]       # a busy graphics card only pauses structure jobs
            if not in_hours(a.hours) or not now:
                time.sleep(120); continue
            _t0 = time.time()
            r = requests.post(f"{a.server}/api/claim", timeout=30,
                              json={"worker": wid, "vram_gb": h["vram_gb"], "ram_gb": h["ram_gb"], "syndrome": a.syndrome, "engines": now, "caps": ["altpam", "oligo"] + (["rnafold"] if have_vienna() else [])})
            job = r.json().get("job")
            if time.time() - _t0 > 5: print(f"  (asking for a job took {time.time() - _t0:.0f} s)")
            if not job:
                time.sleep(60); continue
            if pending_name:                       # a name can be set once the server has seen one of our runs
                show_points(a, wid, pending_name); pending_name = ""
            print("Running", job["name"])
            try:
                {"crispr": work_crispr, "vina": work_vina}.get(job.get("engine"), work)(a, wid, job)
                print("  done"); show_points(a, wid)
            except Exception as e:
                print("  failed:", e)
                requests.post(f"{a.server}/api/fail", timeout=30,
                              json={"job_id": job["id"], "worker": wid, "error": str(e)[-300:]})
        except KeyboardInterrupt:
            return
        except requests.RequestException as e:
            print("Server unreachable, retrying in 60 s:", type(e).__name__, e); net_diag(a.server); time.sleep(60)

if __name__ == "__main__":
    main()
