"""Folding Hub server. Run: ADMIN_TOKEN=a-long-random-string uvicorn app:app --host 0.0.0.0 --port 8000
Security model: strict job validation, every job run by independent workers and compared, uploads inspected,
rate limits, hashed researcher keys, admin actions only from the local network."""
import io, os, sys, re, csv, json, time, sqlite3, secrets, hashlib, zipfile, collections, tempfile, threading
from typing import List, Optional
import yaml
from fastapi import FastAPI, HTTPException, Header, UploadFile, File, Form, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel
import analysis
import discover, structure, drugs

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)                       # running as the single-file program
ROOT = HERE if FROZEN else os.path.join(HERE, "..")         # where tools/ and data/ live
DB = os.environ.get("DB", os.path.join(HERE, "data", "jobs.db"))
RESULTS = os.environ.get("RESULTS", os.path.join(HERE, "data", "results"))
TOKEN = os.environ.get("ADMIN_TOKEN", "")
if TOKEN.lower().startswith("change-me"):      # the placeholder from .env.example must never work as a real password
    print("ERROR: ADMIN_TOKEN is still the example placeholder, so admin actions are switched off. Set a real random token.")
    TOKEN = ""
ADMIN_PUBLIC = os.environ.get("ADMIN_PUBLIC") == "1"      # allow admin actions through the public tunnel (not recommended)
TRUST_PROXY = os.environ.get("TRUST_PROXY") == "1"        # set to 1 only behind Cloudflare Tunnel
REPLICAS = int(os.environ.get("REPLICAS", "2"))           # independent runs that must agree
STALE, MAX_TRIES = 3 * 3600, 3
MAX_UPLOAD, MAX_UNZIPPED = 90 * 1024 * 1024, 600 * 1024 * 1024   # Cloudflare's free plan caps uploads at 100 MB
os.makedirs(RESULTS, exist_ok=True)
if TOKEN and len(TOKEN) < 16:
    print("WARNING: ADMIN_TOKEN is short. Use at least 16 random characters.")

def db():
    c = sqlite3.connect(DB, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c

_c = db()
try:    # write-ahead log: readers and the one writer no longer block each other, which removes the "database is locked" errors. Stays on in the file.
    _c.execute("PRAGMA journal_mode=WAL")
except sqlite3.OperationalError:
    print("WARNING: could not switch the database to WAL mode (it is busy); it will stay in the old mode until the next start.")
_c.execute("""CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, name TEXT, syndrome TEXT, gene TEXT, kind TEXT, yaml TEXT,
 min_vram INTEGER, priority INTEGER DEFAULT 0, status TEXT DEFAULT 'queued',
 created REAL, finished REAL, metrics TEXT, error TEXT, need INTEGER DEFAULT 2, result TEXT, submitter TEXT)""")
for col in ("need INTEGER DEFAULT 2", "result TEXT", "submitter TEXT"):
    try: _c.execute(f"ALTER TABLE jobs ADD COLUMN {col}")
    except sqlite3.OperationalError: pass
for col in ("engine TEXT DEFAULT 'boltz'", "batch TEXT", "on_done TEXT", "quality TEXT", "spread REAL", "expected TEXT", "control TEXT", "caps TEXT", "min_ram INTEGER"):
    try: _c.execute(f"ALTER TABLE jobs ADD COLUMN {col}")
    except sqlite3.OperationalError: pass
def ram_needed(residues):
    """Computer memory (GB) a structure job needs. Rounded down a little so a 16 GB or 32 GB computer that reports 15.x or 31.x still qualifies."""
    return 0 if residues <= 500 else 14 if residues <= 1000 else 28
def _residues(y):
    return sum(len(x) for x in re.findall(r"sequence:\s*([A-Za-z]+)", y or ""))
for _i, _y in _c.execute("SELECT id,yaml FROM jobs WHERE min_ram IS NULL AND COALESCE(engine,'boltz')='boltz'").fetchall():
    _c.execute("UPDATE jobs SET min_ram=? WHERE id=?", (ram_needed(_residues(_y)), _i))
_c.execute("UPDATE jobs SET quality=CASE WHEN need>? THEN 'verified-after-tiebreak' ELSE 'verified' END WHERE status='done' AND quality IS NULL", (REPLICAS,))
_c.execute("CREATE TABLE IF NOT EXISTS blobs(sha TEXT PRIMARY KEY, data TEXT, created REAL)")     # receptor files for docking jobs, stored once by hash
_c.execute("""CREATE TABLE IF NOT EXISTS analyses(id INTEGER PRIMARY KEY, batch TEXT, analyzer TEXT, syndrome TEXT, created REAL,
 status TEXT, summary TEXT, columns TEXT, rows TEXT, UNIQUE(batch, analyzer))""")
_c.execute("""CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, job_id INTEGER, worker TEXT,
 claimed REAL, finished REAL, status TEXT, metrics TEXT, path TEXT, error TEXT)""")
try: _c.execute("ALTER TABLE runs ADD COLUMN points INTEGER DEFAULT 0")
except sqlite3.OperationalError: pass
_c.execute("CREATE INDEX IF NOT EXISTS runs_job ON runs(job_id)")
_c.execute("""CREATE TABLE IF NOT EXISTS profiles(worker TEXT PRIMARY KEY, name TEXT, name_lc TEXT UNIQUE, hidden INTEGER DEFAULT 0, created REAL)""")
_c.execute("""CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, created REAL, status TEXT DEFAULT 'pending', syndrome TEXT, gene TEXT, task TEXT, region TEXT,
 contact TEXT, note TEXT, decided REAL, message TEXT, result TEXT)""")
_c.execute("CREATE TABLE IF NOT EXISTS keys(key TEXT PRIMARY KEY, name TEXT, created REAL, active INTEGER DEFAULT 1)")  # key = sha256 hash

app = FastAPI(title="Folding Hub", docs_url=None, redoc_url=None, openapi_url=None)

# ---------------- rate limits, size limits, security headers ----------------
HITS = collections.defaultdict(collections.deque)
LIMITS = {"/api/claim": 120, "/api/complete": 120, "/api/fail": 30, "/api/submit": 20, "/api/variants": 20, "/api/keys": 10, "/get/dataset": 4, "/api/profile": 10, "/api/submit-crispr": 20, "/api/submit-vina": 20, "/api/requests": 30, "/api/structure": 30, "/api/drugs": 30, "/api/blob": 120, "/api/me": 30, "/api/leaderboard": 60, "/api/admin": 30, "/api/helper-log": 3}
HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"}

def client_ip(r: Request):
    return (r.headers.get("cf-connecting-ip") if TRUST_PROXY else None) or (r.client.host if r.client else "?")

@app.middleware("http")
async def guard(request: Request, call_next):
    path, now = request.url.path, time.time()
    group = next((k for k in LIMITS if path.startswith(k)), "other")
    q = HITS[(client_ip(request), group)]
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= LIMITS.get(group, 120):
        return JSONResponse({"detail": "too many requests, slow down"}, status_code=429)
    q.append(now)
    if len(HITS) > 5000:
        for k in [k for k, v in HITS.items() if not v or v[-1] < now - 60]:
            HITS.pop(k, None)
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > (MAX_UPLOAD + 1_000_000 if path == "/api/complete" else 2_000_000):
        return JSONResponse({"detail": "request too large"}, status_code=413)
    resp = await call_next(request)
    resp.headers.update(HEADERS)
    if path.startswith("/get/"):
        resp.headers["Cache-Control"] = "no-cache"      # Cloudflare must not keep an old copy of a helper program after an update
    return resp

def need_admin(request: Request, tok):
    if (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for")) and not ADMIN_PUBLIC:
        raise HTTPException(403, "admin actions are only allowed from your local network")
    if not TOKEN or not secrets.compare_digest(tok or "", TOKEN):
        raise HTTPException(401, "bad admin token")

# ---------------- job validation: workers only ever run `boltz predict` on this ----------------
ALLOWED = {"protein": {"id", "sequence"}, "dna": {"id", "sequence"}, "rna": {"id", "sequence"}, "ligand": {"id", "smiles", "ccd"}}

def validate(text: str) -> int:
    d = yaml.safe_load(text)
    if not isinstance(d, dict) or set(d) - {"version", "sequences", "properties"}:
        raise ValueError("only version/sequences/properties keys allowed")
    total = 0
    for s in d.get("sequences") or []:
        if not isinstance(s, dict) or len(s) != 1:
            raise ValueError("bad sequence entry")
        kind, body = next(iter(s.items()))
        if kind not in ALLOWED or not isinstance(body, dict) or set(body) - ALLOWED[kind]:
            raise ValueError(f"bad entry: {kind}")
        if kind == "ligand":
            if not re.fullmatch(r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,300}", str(body.get("smiles", body.get("ccd", "")))):
                raise ValueError("bad ligand")
        else:
            if not re.fullmatch(r"[A-Z]{1,3000}", str(body.get("sequence", ""))):
                raise ValueError("bad sequence")
            total += len(body["sequence"])
    if not d.get("sequences") or total > 3000:
        raise ValueError("no sequences or too long")
    for p in d.get("properties") or []:
        if not (isinstance(p, dict) and list(p) == ["affinity"]):
            raise ValueError("only affinity property allowed")
    return total

# ---------------- CRISPR off-target jobs: a strict JSON spec, never code ----------------
CAS = {"SpCas9": ("NGG", 20, 3), "SaCas9": ("NNGRRT", 21, 3), "Cas12a": ("TTTV", 20, 5)}     # PAM, spacer length, PAM side
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
GENOMES = {"hg38"}
ANALYZERS = {"rank_guides", "compare_variants", "check_controls", "rank_compounds", "rank_oligos", "summarize_folds"}
ENGINES = ("boltz", "crispr", "vina")
BATCH_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")

ENS_RELEASE = 115                      # must match worker.py: a different release is a different dataset
OLIGO_SOURCES = ("cdna", "ncrna")
OLIGO_BASE = {"task", "oligos", "max_mismatches", "source", "release", "seed"}
OLIGO_COLS = ("oligo", "transcript", "gene", "biotype", "start", "mismatches", "site")
SEED_COLS = ("oligo", "gene", "sites", "transcripts")
_RC = str.maketrans("ACGT", "TGCA")

def validate_oligo(d) -> int:
    """An antisense / siRNA off-target search of the human transcripts: a strict JSON spec, never code."""
    if not isinstance(d, dict) or set(d) != OLIGO_BASE or d["source"] not in OLIGO_SOURCES or d["release"] != ENS_RELEASE or not isinstance(d["seed"], bool) or isinstance(d["release"], bool):
        raise ValueError("oligo job: unexpected keys or values")
    mm = d["max_mismatches"]
    if not isinstance(mm, int) or isinstance(mm, bool) or not 0 <= mm <= 3:
        raise ValueError("oligo job: mismatches must be 0 to 3")
    g = d["oligos"]
    if not isinstance(g, list) or not 1 <= len(g) <= 10:
        raise ValueError("oligo job: 1 to 10 oligos per job")
    seen = set()
    for x in g:
        if not isinstance(x, dict) or set(x) != {"id", "seq"}:
            raise ValueError("oligo job: bad oligo entry")
        if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) or x["id"] in seen:
            raise ValueError("oligo job: bad or repeated oligo id")
        if not re.fullmatch(r"[ACGT]{16,30}", str(x["seq"])) or len(x["seq"]) // (mm + 1) < 4:
            raise ValueError("oligo job: each oligo must be 16 to 30 letters A, C, G, T (and long enough for the mismatches asked)")
        seen.add(x["id"])
    return len(g)

FOLD_COLS = ("id", "length", "mfe", "structure")

def validate_rnafold(d) -> int:
    if not isinstance(d, dict) or set(d) != {"task", "seqs", "temperature", "vienna"} or d["vienna"] != 2 or isinstance(d["vienna"], bool):
        raise ValueError("rna_fold job: unexpected keys or values")
    t = d["temperature"]
    if not isinstance(t, int) or isinstance(t, bool) or not 0 <= t <= 60:
        raise ValueError("rna_fold job: temperature must be 0 to 60")
    g = d["seqs"]
    if not isinstance(g, list) or not 1 <= len(g) <= 10:
        raise ValueError("rna_fold job: 1 to 10 sequences per job")
    ids, total = set(), 0
    for x in g:
        if not isinstance(x, dict) or set(x) != {"id", "seq"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) or x["id"] in ids \
                or not re.fullmatch(r"[ACGT]{8,1500}", str(x["seq"])):
            raise ValueError("rna_fold job: each sequence is 8 to 1500 letters A, C, G, T with a plain id")
        ids.add(x["id"]); total += len(x["seq"])
    if total > 6000:
        raise ValueError("rna_fold job: at most 6000 letters per job")
    return len(g)

def _balanced(st):
    n = 0
    for ch in st:
        n += ch == "("; n -= ch == ")"
        if n < 0: return False
    return n == 0

def _inspect_fold_zip(z, spec):
    names = [i.filename for i in z.infolist()]
    if names != ["fold.tsv"] or z.infolist()[0].file_size > 2_000_000:
        raise ValueError("rna_fold result must be one fold.tsv")
    lines = z.read("fold.tsv").decode("ascii", "strict").splitlines()
    if not lines or lines[0] != "\t".join(FOLD_COLS):
        raise ValueError("fold.tsv: bad header")
    want = {x["id"]: len(x["seq"]) for x in spec["seqs"]}
    seen = []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != 4 or f[0] not in want or f[0] in [s[0] for s in seen] or f[1] != str(want[f[0]]) or not re.fullmatch(r"-?\d{1,5}\.\d\d", f[2]) \
                or not re.fullmatch(r"[().]+", f[3]) or len(f[3]) != want[f[0]] or not _balanced(f[3]) or float(f[2]) > 0.001:
            raise ValueError("fold.tsv: bad row")
        seen.append(f)
    if len(seen) != len(want):
        raise ValueError("fold.tsv: a sequence is missing")
    h = int(hashlib.sha256("\n".join(sorted("|".join(r) for r in seen)).encode()).hexdigest()[:12], 16)
    return {"n_seq": float(len(seen)), "fold_hash": float(h)}

def validate_crispr(text: str) -> int:
    d = json.loads(text)
    if isinstance(d, dict) and d.get("task") == "rna_fold":
        return validate_rnafold(d)
    if isinstance(d, dict) and d.get("task") == "oligo_offtarget":
        return validate_oligo(d)
    base = {"task", "system", "guides", "max_mismatches", "genome", "chrom"}
    if not isinstance(d, dict) or set(d) not in (base, base | {"alt_pams"}):
        raise ValueError("crispr job: unexpected keys")
    if "alt_pams" in d and (d["alt_pams"] is not True or d["system"] != "SpCas9"):
        raise ValueError("crispr job: alt_pams must be true and is only for SpCas9")
    if d["task"] != "offtarget" or d["system"] not in CAS or d["genome"] not in GENOMES or d["chrom"] not in CHROMS:
        raise ValueError("crispr job: unknown task, system, genome or chromosome")
    if not isinstance(d["max_mismatches"], int) or isinstance(d["max_mismatches"], bool) or not 0 <= d["max_mismatches"] <= 4:
        raise ValueError("crispr job: mismatches must be 0 to 4")
    g = d["guides"]
    if not isinstance(g, list) or not 1 <= len(g) <= 20:
        raise ValueError("crispr job: 1 to 20 guides per job")
    seen = set()
    for x in g:
        if not isinstance(x, dict) or set(x) != {"id", "spacer"}:
            raise ValueError("crispr job: bad guide entry")
        if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) or x["id"] in seen:
            raise ValueError("crispr job: bad or repeated guide id")
        if not re.fullmatch("[ACGT]{%d}" % CAS[d["system"]][1], str(x["spacer"])):
            raise ValueError(f"crispr job: spacer must be {CAS[d['system']][1]} letters A, C, G, T")
        seen.add(x["id"])
    return len(g)

# ---------------- drug docking jobs (AutoDock Vina): a strict JSON spec, never code ----------------
STD_RES = {"ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE", "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL"}
SMILES_RE = r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\.%:*]{1,200}"
VINA_KEYS = {"task", "receptor", "box", "exhaustiveness", "seed", "ligands"}
LIG_PER_JOB = 10

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)

def validate_vina(text: str, c=None) -> int:
    d = json.loads(text)
    if not isinstance(d, dict) or set(d) != VINA_KEYS or d["task"] != "dock" or not re.fullmatch(r"[0-9a-f]{64}", str(d["receptor"])):
        raise ValueError("docking job: unexpected content")
    b = d["box"]
    if not isinstance(b, dict) or set(b) != {"center", "size"} or not all(isinstance(b[k], list) and len(b[k]) == 3 and all(_num(v) for v in b[k]) for k in b):
        raise ValueError("docking job: bad box")
    if not all(abs(v) <= 1000 for v in b["center"]) or not all(8 <= v <= 40 for v in b["size"]) or b["size"][0] * b["size"][1] * b["size"][2] > 64000:
        raise ValueError("docking job: box out of range (each side 8 to 40 A, volume at most 64000 A^3)")
    for k, lo, hi in (("exhaustiveness", 4, 16), ("seed", 0, 2**31 - 1)):
        if not isinstance(d[k], int) or isinstance(d[k], bool) or not lo <= d[k] <= hi:
            raise ValueError(f"docking job: {k} out of range")
    g = d["ligands"]
    if not isinstance(g, list) or not 1 <= len(g) <= LIG_PER_JOB:
        raise ValueError(f"docking job: 1 to {LIG_PER_JOB} compounds per job")
    seen = set()
    for x in g:
        if not isinstance(x, dict) or set(x) != {"id", "smiles"} or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}", str(x["id"])) or x["id"] in seen \
                or not re.fullmatch(SMILES_RE, str(x["smiles"])):
            raise ValueError("docking job: bad compound entry")
        seen.add(x["id"])
    if c is not None and not c.execute("SELECT 1 FROM blobs WHERE sha=?", (d["receptor"],)).fetchone():
        raise ValueError("docking job: receptor file is not stored on this server")
    return len(g)

def sanitize_receptor(text, chains=""):
    """Keeps only the protein atoms Vina needs: standard amino acids, first model, no hydrogens, no water, no ligands.
    Returns (clean text, {resname: [xyz atoms]}, {(chain, resnum): [xyz atoms]}) so a binding site can be located before the ligand is removed."""
    if len(text) > 1_500_000:
        raise ValueError("receptor file is over 1.5 MB")
    keep, het, res, last_chain = [], {}, {}, None
    for ln in text.splitlines():
        if ln.startswith("ENDMDL"):
            break
        if not ln.startswith(("ATOM  ", "HETATM")) or len(ln) < 54:
            continue
        if ln[16] not in " A":                                        # one alternate position only
            continue
        try:
            xyz = (float(ln[30:38]), float(ln[38:46]), float(ln[46:54]))
        except ValueError:
            raise ValueError("receptor file has a bad coordinate line")
        rn, ch = ln[17:20].strip().upper(), ln[21]
        elem = (ln[76:78].strip() or ln[12:16].strip().lstrip("0123456789")[:1]).upper()
        if ln.startswith("HETATM"):
            if rn != "HOH" and elem not in ("H", "D"):
                het.setdefault(rn, {}).setdefault((ch, ln[22:27].strip()), []).append(xyz)
            continue
        if rn not in STD_RES or elem in ("H", "D") or (chains and ch not in chains):
            continue
        if last_chain is not None and ch != last_chain:
            keep.append("TER")
        last_chain = ch
        keep.append(ln.rstrip()[:80])
        res.setdefault((ch, ln[22:27].strip()), []).append(xyz)
    if len(keep) < 100 or len(keep) > 20000:
        raise ValueError("receptor file needs between 100 and 20000 protein atoms after cleaning")
    keep.append("TER")
    return "\n".join(keep) + "\n", het, res

def centroid(pts):
    n = len(pts)
    return [round(sum(p[i] for p in pts) / n, 2) for i in range(3)]

def find_site(site, het, res):
    """site is a 3-letter ligand code in the file (such as STI), or residues like A:290,A:315 (or just 290,315)."""
    s = site.strip()
    if re.fullmatch(r"[A-Za-z0-9]{1,3}", s) and s.upper() in het:
        inst = next(iter(het[s.upper()].values()))
        return centroid(inst), f"centre of the {s.upper()} ligand in the file"
    pts, missing = [], []
    for tok in [x for x in re.split(r"[,\s]+", s) if x]:
        ch, _, num = tok.rpartition(":")
        hits = [v for (c_, n_), v in res.items() if n_ == num and (not ch or c_ == ch)]
        if not hits:
            missing.append(tok)
        for v in hits:
            pts += v
    if missing or not pts:
        raise ValueError("could not find these in the file: " + (", ".join(missing) or s))
    return centroid(pts), f"centre of residues {s}"

def insert_jobs(c, items, submitter, engine="boltz", batch=None, on_done=None):
    for name, syndrome, gene, kind, y, prio in items:
        ram = 0
        caps = None                      # a job that needs a newer helper says so; older helpers never claim it
        if engine == "crispr":
            validate_crispr(y); vram = 0
            sp = json.loads(y)
            caps = "oligo" if sp.get("task") == "oligo_offtarget" else "rnafold" if sp.get("task") == "rna_fold" else "altpam" if sp.get("alt_pams") else None
        elif engine == "vina":
            validate_vina(y, c); vram = 0
        else:
            res = validate(y); vram = 8 if res <= 500 else 16 if res <= 1000 else 24; ram = ram_needed(res)
        if on_done and (on_done not in ANALYZERS or not batch or not BATCH_RE.fullmatch(batch)):
            raise ValueError("bad batch or analysis name")
        c.execute("INSERT INTO jobs(name,syndrome,gene,kind,yaml,min_vram,priority,created,need,submitter,engine,batch,on_done,caps,min_ram) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (name[:80], syndrome[:80], gene[:40], kind, y, vram, prio, time.time(), REPLICAS, submitter, engine, batch or None, on_done or None, caps, ram))

class JobIn(BaseModel):
    name: str
    syndrome: str
    gene: str = ""
    kind: str = "fold"
    yaml: str
    priority: int = 0
    engine: str = "boltz"
    batch: str = ""
    on_done: str = ""

@app.post("/api/jobs")
def add_jobs(request: Request, jobs: List[JobIn], x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    try:
        for j in jobs:
            if j.engine not in ENGINES:
                raise ValueError("engine must be boltz, crispr or vina")
        c = db()
        for j in jobs:
            insert_jobs(c, [(j.name, j.syndrome, j.gene, j.kind, j.yaml, j.priority)], "admin", j.engine, j.batch, j.on_done)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"added": len(jobs)}

# ---------------- workers: claim, upload, verify ----------------
class Worker(BaseModel):
    worker: str
    vram_gb: int = 0
    ram_gb: int = 0                         # the computer's memory; 0 = not reported (an older helper), which is never held back
    syndrome: str = ""
    engines: List[str] = ["boltz"]          # what this computer is willing and able to run: any of boltz, crispr, vina (auto = all it can)
    caps: List[str] = []                    # newer abilities of this helper, for example "altpam"; an older helper sends none and is never given such jobs

def check_worker(w):
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", w):
        raise HTTPException(400, "bad worker id")

@app.post("/api/claim")
def claim(w: Worker):
    check_worker(w.worker)
    c = db()
    # a worker that keeps failing or sending bad uploads gets no jobs for an hour, so it cannot burn every job's retries
    if c.execute("SELECT COUNT(*) FROM runs WHERE worker=? AND status='failed' AND finished>?", (w.worker, time.time() - 3600)).fetchone()[0] >= 5:
        return {"job": None}
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("UPDATE runs SET status='failed',error='timed out' WHERE status='running' AND claimed<?", (time.time() - STALE,))
        c.execute("""UPDATE jobs SET status='failed',error='failed too many times' WHERE status IN ('queued','running')
                     AND (SELECT COUNT(*) FROM runs WHERE job_id=jobs.id AND status='failed')>=?""", (MAX_TRIES,))
        mine = c.execute("SELECT job_id FROM runs WHERE worker=? AND status='running'", (w.worker,)).fetchone()
        if mine:   # a worker holds one job at a time: hand back the same one
            r = c.execute("SELECT * FROM jobs WHERE id=?", (mine["job_id"],)).fetchone()
        else:
            eng = [e for e in w.engines if e in ENGINES] or ["boltz"]
            prefer = "boltz" if w.vram_gb >= 8 else ""           # auto mode: a graphics card goes to structures first; plain computers take whichever waited longest
            caps = [x for x in w.caps if x in ("altpam", "oligo", "rnafold")]
            capsql = "AND (COALESCE(caps,'')='' OR caps IN (%s))" % ",".join("?" * len(caps)) if caps else "AND COALESCE(caps,'')=''"
            r = c.execute(f"""SELECT * FROM jobs WHERE status IN ('queued','running') AND min_vram<=? AND COALESCE(min_ram,0)<=? AND (?='' OR syndrome=?)
              AND COALESCE(engine,'boltz') IN ({",".join("?" * len(eng))}) {capsql}
              AND (SELECT COUNT(*) FROM runs WHERE job_id=jobs.id AND status IN ('running','done'))<need
              AND NOT EXISTS (SELECT 1 FROM runs WHERE job_id=jobs.id AND worker=? AND status IN ('running','done'))
              ORDER BY priority DESC, CASE WHEN COALESCE(engine,'boltz')=? THEN 0 ELSE 1 END, COALESCE(min_ram,0) DESC, id LIMIT 1""",
                          (w.vram_gb, w.ram_gb if w.ram_gb > 0 else 10**6, w.syndrome, w.syndrome, *eng, *caps, w.worker, prefer)).fetchone()
            if r:
                c.execute("INSERT INTO runs(job_id,worker,claimed,status) VALUES(?,?,?,'running')", (r["id"], w.worker, time.time()))
                c.execute("UPDATE jobs SET status='running' WHERE id=?", (r["id"],))
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK"); raise
    return {"job": {"id": r["id"], "name": r["name"], "yaml": r["yaml"], "engine": r["engine"] or "boltz"} if r else None}

KEYS = ("confidence_score", "ptm", "iptm", "complex_plddt", "affinity_pred_value", "affinity_probability_binary")
TOL = {"affinity_pred_value": 1.0, "n_hits": 0, "hits_hash": 0, "guides_hit": 0, "n_ok": 0, "n_seed": 0, "n_seq": 0, "fold_hash": 0, "seed_sites": 0, "seed_hash": 0}

def inspect_crispr_zip(path, spec):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("not a valid zip file")
    with z:                                   # always release the file (Windows cannot delete an open file)
        return _inspect_crispr_zip(z, spec)

def _inspect_oligo_zip(z, spec):
    """An oligo result is hits.tsv (and seed.tsv when asked). The server re-reads every row and checks it against the job."""
    names = [i.filename for i in z.infolist()]
    want = {"hits.tsv"} | ({"seed.tsv"} if spec["seed"] else set())
    if set(names) != want or len(names) != len(want):
        raise ValueError("oligo result must contain " + " and ".join(sorted(want)))
    for i in z.infolist():
        if i.file_size > 60 * 1024 * 1024:
            raise ValueError(i.filename + " too large")
    ids = {g["id"]: g["seq"] for g in spec["oligos"]}
    lines = z.read("hits.tsv").decode("ascii", "strict").splitlines()
    if not lines or lines[0] != "\t".join(OLIGO_COLS):
        raise ValueError("hits.tsv: bad header")
    rows = lines[1:]
    if len(rows) > 300_000:
        raise ValueError("too many hits: use fewer mismatches")
    for ln in rows:
        f = ln.split("\t")
        if len(f) != len(OLIGO_COLS) or f[0] not in ids or not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", f[1]) or not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,60}", f[2]) \
                or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", f[3]):
            raise ValueError("hits.tsv: bad row")
        if not (f[4].isdigit() and f[5].isdigit() and int(f[5]) <= spec["max_mismatches"]):
            raise ValueError("hits.tsv: bad number")
        target = ids[f[0]].translate(_RC)[::-1]
        if not re.fullmatch("[ACGT]{%d}" % len(target), f[6]) or sum(a != b for a, b in zip(f[6], target)) != int(f[5]):
            raise ValueError("hits.tsv: the site does not match the mismatch count")
    out = {"n_hits": float(len(rows)), "hits_hash": float(int(hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()[:12], 16)),
           "guides_hit": float(len({r.split("\t")[0] for r in rows}))}
    if spec["seed"]:
        sl = z.read("seed.tsv").decode("ascii", "strict").splitlines()
        if not sl or sl[0] != "\t".join(SEED_COLS):
            raise ValueError("seed.tsv: bad header")
        if len(sl) > 400_001:
            raise ValueError("seed.tsv: too many rows")
        tot = 0
        for ln in sl[1:]:
            f = ln.split("\t")
            if len(f) != 4 or f[0] not in ids or not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,60}", f[1]) or not (f[2].isdigit() and f[3].isdigit()) \
                    or int(f[3]) < 1 or int(f[2]) < int(f[3]):
                raise ValueError("seed.tsv: bad row")
            tot += int(f[2])
        out["n_seed"] = float(len(sl) - 1); out["seed_sites"] = float(tot)
        out["seed_hash"] = float(int(hashlib.sha256("\n".join(sorted(sl[1:])).encode()).hexdigest()[:12], 16))
    return out

def _inspect_crispr_zip(z, spec):
    """A CRISPR result is one hits.tsv. The server re-reads it, checks every row against the job, and computes the numbers itself."""
    if spec.get("task") == "oligo_offtarget":
        return _inspect_oligo_zip(z, spec)
    if spec.get("task") == "rna_fold":
        return _inspect_fold_zip(z, spec)
    names = [i.filename for i in z.infolist()]
    if "hits.tsv" not in names or len(names) > 3 or any(n not in ("hits.tsv", "summary.json") for n in names):
        raise ValueError("crispr result must contain hits.tsv")
    info = z.getinfo("hits.tsv")
    if info.file_size > 60 * 1024 * 1024:
        raise ValueError("hits.tsv too large")
    lines = z.read("hits.tsv").decode("ascii", "strict").splitlines()
    if not lines or lines[0] != "\t".join(HIT_COLS):
        raise ValueError("hits.tsv: bad header")
    rows = lines[1:]
    if len(rows) > 300_000:
        raise ValueError("too many hits: use fewer mismatches")
    ids = {g["id"]: g["spacer"] for g in spec["guides"]}
    plen = len(CAS[spec["system"]][0])
    for ln in rows:
        f = ln.split("\t")
        if len(f) != len(HIT_COLS) or f[0] not in ids or f[1] != spec["chrom"] or f[3] not in ("+", "-"):
            raise ValueError("hits.tsv: bad row")
        if not (f[2].isdigit() and f[4].isdigit() and int(f[4]) <= spec["max_mismatches"]):
            raise ValueError("hits.tsv: bad number")
        if not re.fullmatch("[ACGT]{%d}" % len(ids[f[0]]), f[5]) or not re.fullmatch("[ACGT]{%d}" % plen, f[6]):
            raise ValueError("hits.tsv: bad sequence")
        if spec.get("alt_pams") and f[6][1:] not in ("GG", "AG", "GA"):
            raise ValueError("hits.tsv: PAM is not NGG, NAG or NGA")
        if sum(a != b for a, b in zip(f[5], ids[f[0]])) != int(f[4]):
            raise ValueError("hits.tsv: mismatch count does not match the sequence")
    digest = hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()
    return {"n_hits": float(len(rows)), "hits_hash": float(int(digest[:12], 16)), "guides_hit": float(len({r.split("\t")[0] for r in rows}))}

HIT_COLS = ("guide", "chrom", "start", "strand", "mismatches", "site", "pam")

PDBQT_OK = ("REMARK", "ROOT", "ENDROOT", "BRANCH", "ENDBRANCH", "TORSDOF", "ATOM  ", "HETATM", "MODEL", "ENDMDL")

def inspect_vina_zip(path, spec):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("not a valid zip file")
    with z:                                   # always release the file (Windows cannot delete an open file)
        return _inspect_vina_zip(z, spec)

def _inspect_vina_zip(z, spec):
    """A docking result is scores.tsv plus one best pose per compound. The server re-reads the pose files and checks that
    each pose really carries the score that was claimed, then computes the numbers itself."""
    infos = z.infolist()
    if not infos or len(infos) > 40 or sum(i.file_size for i in infos) > 8_000_000:
        raise ValueError("unexpected zip contents or size")
    names = {i.filename: i for i in infos}
    ids = [x["id"] for x in spec["ligands"]]
    allowed = {"scores.tsv"} | {f"poses/{i}.pdbqt" for i in ids}
    if set(names) - allowed or "scores.tsv" not in names:
        raise ValueError("unexpected file in zip")
    lines = z.read("scores.tsv").decode("ascii", "strict").splitlines()
    if not lines or lines[0].split("\t") != ["id", "score"]:
        raise ValueError("scores.tsv has the wrong header")
    scores = {}
    for ln in lines[1:]:
        parts = ln.split("\t")
        if len(parts) != 2 or parts[0] not in ids or parts[0] in scores:
            raise ValueError("scores.tsv has a bad or repeated row")
        if parts[1] != "NA":
            try:
                v = float(parts[1])
            except ValueError:
                raise ValueError("scores.tsv has a bad score")
            # an impossible score (a clashing or broken pose) means that compound did not dock; the rest of the job is still good
            scores[parts[0]] = v if -30 <= v <= 5 else None
        else:
            scores[parts[0]] = None
    if set(scores) != set(ids) or not any(v is not None for v in scores.values()):
        raise ValueError("scores.tsv must list every compound and score at least one")
    for i, v in scores.items():
        if v is None:
            continue
        if f"poses/{i}.pdbqt" not in names:
            raise ValueError("a scored compound has no pose file")
        text = z.read(f"poses/{i}.pdbqt").decode("ascii", "strict")
        bad = next((ln for ln in text.splitlines() if ln.strip() and not ln.startswith(PDBQT_OK)), None)
        if bad is not None:
            raise ValueError("pose file has unexpected content: " + repr(bad[:30]))
        m = re.search(r"REMARK VINA RESULT:\s+(-?\d+\.\d+)", text)
        if not m or abs(float(m.group(1)) - v) > 0.01:
            raise ValueError("a pose file does not match the score that was claimed")
    out = {f"s{n}": scores[i] for n, i in enumerate(ids) if scores[i] is not None}
    out["n_ok"] = float(len(out))
    return out

def inspect_zip(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("not a valid zip file")
    with z:                                   # always release the file (Windows cannot delete an open file)
        return _inspect_zip(z)

def _inspect_zip(z):
    """Checks the upload and reads the scores from inside it. Scores sent by the worker are never trusted."""
    infos = z.infolist()
    if not infos or len(infos) > 200 or sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise ValueError("unexpected zip contents or size")
    struct, m = False, {}
    for i in infos:
        n = i.filename
        if n.startswith("/") or "\\" in n or ".." in n.split("/") or not n.lower().endswith((".cif", ".pdb", ".json", ".npz")):
            raise ValueError("unexpected file in zip")
        base = os.path.basename(n)
        struct = struct or n.lower().endswith((".cif", ".pdb"))
        if base.endswith(".json") and base.startswith(("confidence_", "affinity_")) and i.file_size < 1_000_000:
            try:
                d = json.loads(z.open(i).read(1_000_001))
            except Exception:
                continue
            if base.startswith("affinity_") or "model_0" in base:
                for k in KEYS:
                    if isinstance(d.get(k), (int, float)) and k not in m:
                        m[k] = float(d[k])
    if not struct or not m:
        raise ValueError("zip has no structure file or scores")
    return m

VINA_TOL = 0.5      # kcal/mol. With a fixed seed, test runs gave identical scores; this leaves room for other processors

def tol(k):
    return VINA_TOL if re.fullmatch(r"s\d+", k) else TOL.get(k, 0.15)

def agree(a, b):
    ks = set(a) & set(b)
    return bool(ks) and all(abs(a[k] - b[k]) <= tol(k) for k in ks)

POINTS_BASE, POINTS_PER_100_RES, POINTS_MAX_SIZE, POINTS_AFFINITY, DAILY_CAP = 10, 1, 30, 10, 1000

def job_points(yaml_text, engine="boltz"):
    """Bigger jobs take more GPU time, so they earn more. Structure jobs 10 to 50; CRISPR scans 16 to 35."""
    if engine == "crispr":
        try:
            return 15 + validate_crispr(yaml_text)
        except ValueError:
            return 15
    if engine == "vina":
        try:
            return 10 + 2 * validate_vina(yaml_text)
        except ValueError:
            return 10
    try:
        res = validate(yaml_text)
    except ValueError:
        res = 0
    pts = POINTS_BASE + min(res // 100 * POINTS_PER_100_RES, POINTS_MAX_SIZE)
    return pts + (POINTS_AFFINITY if "affinity" in yaml_text else 0)

def award(c, job_id, run_ids):
    """Points go only to runs that were verified by agreeing with an independent run. A worker earns at most DAILY_CAP a day."""
    jr = c.execute("SELECT yaml, engine FROM jobs WHERE id=?", (job_id,)).fetchone()
    pts = job_points(jr["yaml"], jr["engine"] or "boltz")
    for rid in run_ids:
        r = c.execute("SELECT worker,points FROM runs WHERE id=?", (rid,)).fetchone()
        if not r or r["points"]:
            continue
        today = c.execute("SELECT COALESCE(SUM(points),0) FROM runs WHERE worker=? AND finished>?", (r["worker"], time.time() - 86400)).fetchone()[0]
        c.execute("UPDATE runs SET points=? WHERE id=?", (min(pts, max(DAILY_CAP - today, 0)), rid))

def spread_of(a, b):
    """Largest difference between two runs, as a number of tolerances (0 = identical, 1 = right at the limit)."""
    ks = set(a) & set(b)
    return round(max((abs(a[k] - b[k]) / tol(k) if tol(k) else (0 if a[k] == b[k] else 99) for k in ks), default=0), 3)

def settle(c, job_id):
    j = c.execute("SELECT need, expected FROM jobs WHERE id=?", (job_id,)).fetchone()
    runs = c.execute("SELECT id,metrics,path FROM runs WHERE job_id=? AND status='done' ORDER BY id", (job_id,)).fetchall()
    if len(runs) < j["need"]:
        return
    ms = [(r, json.loads(r["metrics"])) for r in runs]
    pair = (ms[0], ms[0]) if j["need"] == 1 else next(((a, b) for i, a in enumerate(ms) for b in ms[i + 1:] if agree(a[1], b[1])), None)
    if pair:
        (ra, ma), (_, mb) = pair
        avg = {k: round((ma[k] + mb[k]) / 2, 4) for k in set(ma) & set(mb)}
        quality = "single-run" if j["need"] == 1 else "verified" if j["need"] <= REPLICAS else "verified-after-tiebreak"
        spread = 0.0 if j["need"] == 1 else spread_of(ma, mb)
        control = None
        if j["expected"]:
            try:
                control = "ok" if agree(avg, json.loads(j["expected"])) else "fail"
            except ValueError:
                control = "fail"
        if control == "fail":     # the two runs agree with each other but not with the answer we already knew
            c.execute("UPDATE jobs SET status='disputed',error='check job: result differs from the known answer',quality='control-failed',spread=?,control='fail',metrics=? WHERE id=?",
                      (spread, json.dumps(avg), job_id))
            return
        c.execute("UPDATE jobs SET status='done',finished=?,metrics=?,result=?,error=NULL,quality=?,spread=?,control=? WHERE id=?",
                  (time.time(), json.dumps(avg), ra["path"], quality, spread, control, job_id))
        award(c, job_id, {ra["id"], pair[1][0]["id"]})
    elif j["need"] <= REPLICAS:      # runs disagree: ask for one tie-break run
        c.execute("UPDATE jobs SET need=need+1,status='queued' WHERE id=?", (job_id,))
    else:
        c.execute("UPDATE jobs SET status='disputed',error='independent runs disagree',quality='disputed' WHERE id=?", (job_id,))

@app.post("/api/complete")
async def complete(job_id: int = Form(...), worker: str = Form(...), metrics: str = Form(""), file: UploadFile = File(...)):
    check_worker(worker)
    c = db()
    run = c.execute("SELECT * FROM runs WHERE job_id=? AND worker=? AND status='running'", (job_id, worker)).fetchone()
    if not run:
        raise HTTPException(409, "job not assigned to this worker")
    path, size = os.path.join(RESULTS, f"{job_id}_{run['id']}.zip"), 0
    with open(path, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                f.close(); os.remove(path)
                raise HTTPException(413, "result too large")
            f.write(chunk)
    jb = c.execute("SELECT engine, yaml FROM jobs WHERE id=?", (job_id,)).fetchone()
    try:
        eng = jb["engine"] or "boltz"
        m = inspect_crispr_zip(path, json.loads(jb["yaml"])) if eng == "crispr" else inspect_vina_zip(path, json.loads(jb["yaml"])) if eng == "vina" else inspect_zip(path)
    except (ValueError, UnicodeDecodeError, KeyError) as e:
        os.remove(path)
        c.execute("UPDATE runs SET status='failed',finished=?,error=? WHERE id=?", (time.time(), str(e), run["id"]))
        raise HTTPException(400, str(e))
    c.execute("BEGIN IMMEDIATE")
    c.execute("UPDATE runs SET status='done',finished=?,metrics=?,path=? WHERE id=?", (time.time(), json.dumps(m), path, run["id"]))
    settle(c, job_id)
    c.execute("COMMIT")
    run_due_analyses()
    return {"ok": True}

class Fail(BaseModel):
    job_id: int
    worker: str
    error: str = ""

@app.post("/api/fail")
def fail(f: Fail):
    check_worker(f.worker)
    c = db()
    c.execute("BEGIN IMMEDIATE")
    r = c.execute("SELECT id FROM runs WHERE job_id=? AND worker=? AND status='running'", (f.job_id, f.worker)).fetchone()
    if not r:
        c.execute("ROLLBACK"); raise HTTPException(409, "job not assigned to this worker")
    c.execute("UPDATE runs SET status='failed',finished=?,error=? WHERE id=?", (time.time(), f.error[:300], r["id"]))
    bad = c.execute("SELECT COUNT(*) FROM runs WHERE job_id=? AND status='failed'", (f.job_id,)).fetchone()[0]
    live = c.execute("SELECT COUNT(*) FROM runs WHERE job_id=? AND status='running'", (f.job_id,)).fetchone()[0]
    st = "failed" if bad >= MAX_TRIES else "running" if live else "queued"
    c.execute("UPDATE jobs SET status=?,error=? WHERE id=?", (st, f.error[:300], f.job_id))
    c.execute("COMMIT")
    run_due_analyses()
    return {"status": st}

# ---------------- batches and the analysis layer ----------------
def run_analysis(batch, analyzer):
    """Runs one built-in analysis on a batch and stores it. Errors are stored too, so they show up instead of vanishing."""
    c = db()
    syn = (c.execute("SELECT syndrome FROM jobs WHERE batch=? LIMIT 1", (batch,)).fetchone() or {"syndrome": ""})["syndrome"]
    try:
        summary, cols, rows = analysis.ANALYZERS[analyzer](c, batch)
        status = "ok"
    except Exception as e:                                           # a bad or empty batch must never break uploads
        summary, cols, rows, status = {"title": analyzer, "note": f"Could not run: {e}"}, [], [], "error"
    c.execute("DELETE FROM analyses WHERE batch=? AND analyzer=?", (batch, analyzer))
    c.execute("INSERT INTO analyses(batch,analyzer,syndrome,created,status,summary,columns,rows) VALUES(?,?,?,?,?,?,?,?)",
              (batch, analyzer, syn, time.time(), status, json.dumps(summary), json.dumps(cols), json.dumps(rows)))

def run_due_analyses():
    """When every job of a batch has ended (done, failed or disputed), run the analysis its owner asked for, once."""
    c = db()
    due = c.execute("""SELECT DISTINCT batch, on_done FROM jobs j WHERE batch IS NOT NULL AND on_done IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM analyses a WHERE a.batch=j.batch AND a.analyzer=j.on_done)
        AND NOT EXISTS (SELECT 1 FROM jobs k WHERE k.batch=j.batch AND k.status IN ('queued','running'))""").fetchall()
    for r in due:
        run_analysis(r["batch"], r["on_done"])

@app.get("/api/analyses")
def analyses_list():
    rows = db().execute("SELECT id,batch,analyzer,syndrome,created,status,summary FROM analyses ORDER BY id DESC LIMIT 200").fetchall()
    return [{**{k: r[k] for k in ("id", "batch", "analyzer", "syndrome", "created", "status")}, "summary": json.loads(r["summary"])} for r in rows]

@app.get("/api/analyses/{aid}")
def analysis_one(aid: int):
    r = db().execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
    if not r:
        raise HTTPException(404, "no such analysis")
    return {"id": r["id"], "batch": r["batch"], "analyzer": r["analyzer"], "syndrome": r["syndrome"], "created": r["created"], "status": r["status"],
            "summary": json.loads(r["summary"]), "columns": json.loads(r["columns"]), "rows": json.loads(r["rows"])}

@app.get("/get/analysis/{aid}")
def analysis_csv(aid: int):
    r = analysis_one(aid)
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(r["columns"])
    for row in r["rows"]:
        w.writerow([row.get(k, "") for k in r["columns"]])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{clean(r["batch"])}_{r["analyzer"]}.csv"'})

class AnalyzeIn(BaseModel):
    batch: str
    analyzer: str

@app.post("/api/admin/analyze")
def admin_analyze(request: Request, b: AnalyzeIn, x_admin_token: Optional[str] = Header(None)):
    """Runs (or re-runs) an analysis now, even if some jobs in the batch are still waiting."""
    need_admin(request, x_admin_token)
    if b.analyzer not in ANALYZERS or not BATCH_RE.fullmatch(b.batch):
        raise HTTPException(400, "unknown analysis or batch name")
    run_analysis(b.batch, b.analyzer)
    return {"ok": True}

# ---------------- stored approved-drug library (ChEMBL) ----------------
DRUGS_FILE = os.environ.get("DRUGS_FILE") or os.path.join(ROOT, "data", "drugs.json")
_DRUGS = {"t": 0, "v": None}
_DRUG_JOB = {"running": False, "msg": ""}

def _drug_data():
    m = os.path.getmtime(DRUGS_FILE) if os.path.exists(DRUGS_FILE) else 0
    if _DRUGS["v"] is None or _DRUGS["t"] != m:
        _DRUGS.update(t=m, v=drugs.load(DRUGS_FILE))
    return _DRUGS["v"]

@app.get("/api/drugs")
def drugs_search(q: str = "", limit: int = 50, offset: int = 0):
    d = _drug_data()
    n, rows = drugs.search(d["drugs"], q, limit, max(0, offset))
    return {"total": len(d["drugs"]), "matches": n, "fetched": d["fetched"], "source": d["source"], "license": d["license"],
            "credit": d["credit"], "drugs": rows, "refreshing": _DRUG_JOB["running"], "note": _DRUG_JOB["msg"]}

@app.get("/get/drugs.csv")
def drugs_csv():
    d = _drug_data()
    body = "# " + d["credit"] + "\n# Fetched: " + str(d["fetched"]) + "\n" + drugs.to_csv(d["drugs"])
    return Response(body, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="approved_drugs_chembl.csv"'})

@app.get("/get/drugs.smi")
def drugs_smi():
    """name,SMILES lines ready to paste into the docking form (first 2000)."""
    return Response(drugs.as_ligands(_drug_data()["drugs"], 2000), media_type="text/plain")

@app.post("/api/admin/drugs/refresh")
def drugs_refresh(request: Request, x_admin_token: Optional[str] = Header(None)):
    """Downloads the approved-drug list from ChEMBL in the background and stores it. Run from the server PC."""
    need_admin(request, x_admin_token)
    if _DRUG_JOB["running"]: return {"ok": True, "note": "already running"}
    def work():
        _DRUG_JOB.update(running=True, msg="downloading")
        try:
            rows = drugs.fetch(discover.Net(os.path.join(ROOT, "data", "cache")), log=lambda m: _DRUG_JOB.update(msg=m.strip()))
            drugs.save(DRUGS_FILE, rows); _DRUG_JOB["msg"] = f"stored {len(rows)} drugs"
        except Exception as e:
            _DRUG_JOB["msg"] = f"failed: {e}"
        finally:
            _DRUG_JOB["running"] = False
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "note": "started"}

# ---------------- docking submissions ----------------
class VinaSubmit(BaseModel):
    syndrome: str
    gene: str = ""
    receptor: str                    # a protein structure in PDB format (for example from the AlphaFold database or the PDB)
    chains: str = ""                 # optional: keep only these chains, such as "A" or "AB"
    site: str = ""                   # where to dock: a ligand code in the file (STI) or residues (A:290,A:315)
    center: List[float] = []         # or give the centre of the search box yourself: x, y, z in angstroms
    size: float = 22                 # box side in angstroms (8 to 40)
    exhaustiveness: int = 8          # 4 to 16: more is slower and a little more thorough
    ligands: str                     # lines of "name,SMILES". Name known binders pos_... and known non-binders neg_...
    dry_run: bool = False

@app.get("/api/blob/{sha}")
def get_blob(sha: str):
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise HTTPException(400, "bad hash")
    r = db().execute("SELECT data FROM blobs WHERE sha=?", (sha,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    return PlainTextResponse(r["data"])

@app.post("/api/submit-vina")
def submit_vina(s: VinaSubmit, x_researcher_key: Optional[str] = Header(None)):
    c = db()
    k = c.execute("SELECT name FROM keys WHERE key=? AND active=1", (sha(x_researcher_key),)).fetchone()
    if not k:
        raise HTTPException(401, "unknown researcher key")
    known = {r["name"] for r in syndromes()}
    if known and s.syndrome not in known:
        raise HTTPException(400, "choose a condition from the list")
    try:
        clean_pdb, het, res = sanitize_receptor(s.receptor, re.sub(r"[^A-Za-z0-9]", "", s.chains))
        if len(s.center) == 3:
            center, how = [round(float(v), 2) for v in s.center], "the centre you gave"
        elif s.site.strip():
            center, how = find_site(s.site, het, res)
        else:
            raise ValueError("say where to dock: give a site (a ligand code or residues) or a centre (x, y, z)")
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not 8 <= s.size <= 40 or not 4 <= s.exhaustiveness <= 16:
        raise HTTPException(400, "box size must be 8 to 40 angstroms and exhaustiveness 4 to 16")
    comp, seen = [], set()
    for i, line in enumerate([x for x in s.ligands.splitlines() if x.strip()][:2000], 1):
        n, sep, sm = line.replace("\t", ",").partition(",")
        if not sep:
            n, sm = f"c{i}", line
        n, sm = clean(n.strip()), sm.strip()
        if not re.fullmatch(SMILES_RE, sm):
            raise HTTPException(400, f"line {i}: that does not look like a SMILES string")
        if n in seen:
            n = f"{n}_{i}"
        seen.add(n); comp.append({"id": n, "smiles": sm})
    if not comp:
        raise HTTPException(400, "no compounds found")
    groups = [comp[i:i + LIG_PER_JOB] for i in range(0, len(comp), LIG_PER_JOB)]
    if len(groups) > 200:
        raise HTTPException(400, "at most 2000 compounds (200 jobs) per submission")
    n_pos = sum(bool(re.match(r"pos_", x["id"], re.I)) for x in comp); n_neg = sum(bool(re.match(r"neg_", x["id"], re.I)) for x in comp)
    if s.dry_run:
        return {"jobs": len(groups), "compounds": len(comp), "center": center, "center_from": how, "protein_atoms": clean_pdb.count("\nATOM") + 1, "controls": {"positive": n_pos, "negative": n_neg}}
    open_jobs = c.execute("SELECT COUNT(*) FROM jobs WHERE submitter=? AND status IN ('queued','running')", (k["name"],)).fetchone()[0]
    if open_jobs + len(groups) > 1000:
        raise HTTPException(429, "too many open jobs for this key")
    digest = hashlib.sha256(clean_pdb.encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO blobs(sha,data,created) VALUES(?,?,?)", (digest, clean_pdb, time.time()))
    batch = "dock-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)
    items = []
    for n, grp in enumerate(groups, 1):
        spec = {"task": "dock", "receptor": digest, "box": {"center": center, "size": [s.size] * 3}, "exhaustiveness": s.exhaustiveness, "seed": 1, "ligands": grp}
        items.append((f"dock {s.gene or 'target'} part {n}", s.syndrome, s.gene, "docking", json.dumps(spec, separators=(",", ":")), 0))
    try:
        insert_jobs(c, items, k["name"], "vina", batch, "rank_compounds")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"added": len(groups), "compounds": len(comp), "batch": batch, "center": center, "controls": {"positive": n_pos, "negative": n_neg}}

# ---------------- CRISPR submissions ----------------
class CrisprSubmit(BaseModel):
    syndrome: str
    gene: str = ""
    system: str = "SpCas9"
    guides: str                      # lines of "name,SPACER" or just SPACER
    max_mismatches: int = 3
    alt_pams: bool = False       # also count the weaker NAG and NGA sites (SpCas9 only; needs an updated helper)
    chromosomes: str = "all"         # "all" or a comma list such as chr15,chr1
    dry_run: bool = False

@app.post("/api/submit-crispr")
def submit_crispr(s: CrisprSubmit, x_researcher_key: Optional[str] = Header(None)):
    c = db()
    k = c.execute("SELECT name FROM keys WHERE key=? AND active=1", (sha(x_researcher_key),)).fetchone()
    if not k:
        raise HTTPException(401, "unknown researcher key")
    known = {r["name"] for r in syndromes()}
    if known and s.syndrome not in known:
        raise HTTPException(400, "choose a condition from the list")
    if s.system not in CAS:
        raise HTTPException(400, "unknown Cas system")
    if s.alt_pams and s.system != "SpCas9":
        raise HTTPException(400, "alt_pams is only for SpCas9")
    if not 0 <= s.max_mismatches <= 4:
        raise HTTPException(400, "mismatches must be 0 to 4")
    gl, seen = [], set()
    for i, line in enumerate([x for x in s.guides.splitlines() if x.strip()][:100], 1):
        name, sep, sp = line.replace("\t", ",").partition(",")
        if not sep:
            name, sp = f"g{i}", line
        name, sp = clean(name.strip()), sp.strip().upper().replace("U", "T")
        if not re.fullmatch("[ACGT]{%d}" % CAS[s.system][1], sp):
            raise HTTPException(400, f"line {i}: a {s.system} spacer is {CAS[s.system][1]} letters A, C, G, T")
        if name in seen:
            name = f"{name}_{i}"
        seen.add(name); gl.append({"id": name, "spacer": sp})
    if not gl:
        raise HTTPException(400, "no guides found")
    chroms = CHROMS if s.chromosomes.strip().lower() == "all" else [x.strip() for x in s.chromosomes.split(",") if x.strip()]
    if not chroms or any(x not in CHROMS for x in chroms):
        raise HTTPException(400, "chromosomes: use 'all' or names like chr15,chrX")
    groups = [gl[i:i + 20] for i in range(0, len(gl), 20)]
    if len(groups) * len(chroms) > 200:
        raise HTTPException(400, "at most 200 jobs per submission")
    if s.dry_run:
        return {"jobs": len(groups) * len(chroms), "guides": len(gl), "chromosomes": len(chroms)}
    open_jobs = c.execute("SELECT COUNT(*) FROM jobs WHERE submitter=? AND status IN ('queued','running')", (k["name"],)).fetchone()[0]
    if open_jobs + len(groups) * len(chroms) > 1000:
        raise HTTPException(429, "too many open jobs for this key")
    batch = "crispr-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)
    items = [(f"off-target {ch} part {n}", s.syndrome, s.gene, "offtarget",
              json.dumps({"task": "offtarget", "system": s.system, "guides": grp, "max_mismatches": s.max_mismatches, "genome": "hg38", "chrom": ch, **({"alt_pams": True} if s.alt_pams else {})}, separators=(",", ":")), 0)
             for n, grp in enumerate(groups, 1) for ch in chroms]
    insert_jobs(c, items, k["name"], "crispr", batch, "rank_guides")
    return {"added": len(items), "batch": batch, "guides": len(gl)}

# ---------------- condition reports ----------------
@app.get("/api/report/{name}")
def report(name: str):
    """Everything the site knows about one condition, in one place, for a clinician, researcher or family to read."""
    c = db()
    syn = next((r for r in syndromes() if r["name"] == name), None)
    if not syn and not c.execute("SELECT 1 FROM jobs WHERE syndrome=? LIMIT 1", (name,)).fetchone():
        raise HTTPException(404, "no such condition")
    jobs = {}
    for r in c.execute("SELECT COALESCE(engine,'boltz') e, status, COUNT(*) n FROM jobs WHERE syndrome=? GROUP BY e,status", (name,)):
        jobs.setdefault(r["e"], {})[r["status"]] = r["n"]
    volunteers = c.execute("""SELECT COUNT(DISTINCT r.worker) FROM runs r JOIN jobs j ON j.id=r.job_id WHERE j.syndrome=? AND r.status='done'""", (name,)).fetchone()[0]
    ans = []
    for a in c.execute("SELECT id,analyzer,batch,created,status,summary,columns,rows FROM analyses WHERE syndrome=? AND status='ok' ORDER BY id DESC LIMIT 20", (name,)):
        ans.append({"id": a["id"], "analyzer": a["analyzer"], "batch": a["batch"], "created": a["created"], "summary": json.loads(a["summary"]),
                    "columns": json.loads(a["columns"]), "top_rows": json.loads(a["rows"])[:10], "total_rows": len(json.loads(a["rows"]))})
    return {"name": name, "genes": (syn or {}).get("genes", ""), "cluster": (syn or {}).get("cluster", ""), "jobs": jobs, "volunteers": volunteers,
            "analyses": ans, "license": LICENSE, "generated": time.time()}


# ---------------- one-page summaries per target (campaign results in plain language) ----------------
META_FILE = os.environ.get("CAMPAIGN_META") or os.path.join(ROOT, "data", "campaign_meta.json")
BANNER = ("Candidates for researchers, not results. Nothing here has been tested in a lab or in people, and none of it is medical advice. "
          "The numbers come from computer predictions that are often wrong. Please treat every row as a lead to check.")

REQ_META_FILE = os.environ.get("REQUESTS_META") or os.path.join(ROOT, "data", "requests_meta.json")

def requests_meta():
    try:
        with open(REQ_META_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"items": []}

def campaign_meta():
    try:
        with open(META_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _latest_analysis(c, batch, analyzer):
    r = c.execute("SELECT id,created,summary,columns,rows FROM analyses WHERE batch=? AND analyzer=? AND status='ok' ORDER BY id DESC LIMIT 1", (batch, analyzer)).fetchone()
    return None if not r else {"id": r["id"], "created": r["created"], "summary": json.loads(r["summary"]), "columns": json.loads(r["columns"]), "rows": json.loads(r["rows"])}

def _date(ts):
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else ""

def _targets():
    m = campaign_meta(); out = {}
    for name, t in ((m.get("crispr") or {}).get("targets") or {}).items():
        out[name] = {"kind": "crispr", "title": f"CRISPR guides for {name.replace('_', ' ')}", "gene": t.get("gene", ""), "syndrome": t.get("syndrome", ""), "t": t, "batch": (m.get("crispr") or {}).get("batch", "")}
    for d in m.get("docking") or []:
        out[d["key"]] = {"kind": "docking", "title": f"Drug docking: {d['gene']}", "gene": d["gene"], "syndrome": d.get("syndrome", ""), "t": d, "batch": d.get("batch", "")}
    for it in requests_meta().get("items", []):
        if it["kind"] == "crispr":
            out[it["key"]] = {"kind": "crispr", "title": f"CRISPR guides for {it['gene']} ({it['region']})" + ("" if it.get("bulk") else ", requested"), "gene": it["gene"], "syndrome": it["syndrome"], "t": {**it, "own_batch": True}, "batch": it["batch"]}
        elif it["kind"] == "docking":
            out[it["key"]] = {"kind": "docking", "title": f"Drug docking: {it['gene']}, requested", "gene": it["gene"], "syndrome": it["syndrome"], "t": {**it, "own_batch": True}, "batch": it["batch"]}
    return out, m

def _job_counts(c, kind, key, batch, t):
    if kind == "crispr" and not t.get("own_batch"):
        rows = c.execute("SELECT status, COUNT(*) n FROM jobs WHERE batch=? AND name LIKE ? GROUP BY status", (batch, f"off-target {key} %")).fetchall()
    else:
        rows = c.execute("SELECT status, COUNT(*) n FROM jobs WHERE batch=? GROUP BY status", (batch,)).fetchall()
    d = {r["status"]: r["n"] for r in rows}
    return d, sum(d.values())

@app.get("/api/summaries")
def summaries():
    tg, m = _targets(); c = db(); out = []
    for key, x in tg.items():
        counts, total = _job_counts(c, x["kind"], key, x["batch"], x["t"])
        an = _latest_analysis(c, x["batch"], "rank_guides" if x["kind"] == "crispr" else "rank_compounds")
        out.append({"key": key, "kind": x["kind"], "title": x["title"], "syndrome": x["syndrome"], "gene": x["gene"], "jobs_done": counts.get("done", 0), "jobs_total": total, "analysis_ready": bool(an)})
    return {"banner": BANNER, "generated": _date(m.get("generated_ts")), "targets": out}

@app.get("/api/summary/{key}")
def summary_one(key: str):
    tg, m = _targets(); c = db()
    if key not in tg:
        raise HTTPException(404, "no such target")
    x = tg[key]; t = x["t"]; kind = x["kind"]
    counts, total = _job_counts(c, kind, key, x["batch"], t)
    an = _latest_analysis(c, x["batch"], "rank_guides" if kind == "crispr" else "rank_compounds")
    vols = c.execute("SELECT COUNT(DISTINCT r.worker) FROM runs r JOIN jobs j ON j.id=r.job_id WHERE j.batch=? AND r.status='done'", (x["batch"],)).fetchone()[0]
    out = {"key": key, "kind": kind, "title": x["title"], "gene": x["gene"], "syndrome": x["syndrome"], "banner": BANNER, "why": t.get("why", ""),
           "jobs": {"done": counts.get("done", 0), "total": total, "failed": counts.get("failed", 0)}, "volunteers": vols,
           "generated": _date(m.get("generated_ts")), "license": LICENSE, "csv": f"/get/summary/{key}" if an else None, "analysis_id": an["id"] if an else None,
           "analysis_date": _date(an["created"]) if an else ""}
    if kind == "crispr":
        ng = len(t.get("guides", []))
        out["what_was_run"] = [f"{ng} SpCas9 guide candidates were designed in this region of the human genome (GRCh38, from Ensembl). {t.get('why', '')}",
                               "Volunteer computers then searched every chromosome for other places each guide could cut by mistake (up to 3 mismatches). Each check was run twice by different computers and the results compared."]
        out["test_next"] = ["Take the guides marked 'better' to a specialist tool (CRISPOR or Cas-OFFinder), which also scores cutting efficiency and whether off-target sites sit in genes.",
                            "Ask a lab that does epigenetic or CRISPR work on this region which guides suit their method. Guide design differs for editing, activation and repression.",
                            "Test a shortlist in cells. This list narrows the options only."]
        if an:
            ids = {g["id"] for g in t.get("guides", [])}
            rows = [r for r in an["rows"] if r.get("guide") in ids]
            better = sum(str(r.get("triage", "")).startswith("better") for r in rows)
            sm = an["summary"]
            out["columns"] = an["columns"]; out["rows"] = rows[:15]; out["total_rows"] = len(rows)
            out["what_came_out"] = [f"{len(rows)} guides ranked; {better} are in the 'better' group (one intended perfect site and nothing within 2 mismatches). Best first."]
            out["trust"] = [f"Chromosomes searched: {sm.get('chromosomes_searched')} of {sm.get('chromosomes_total')}." + (" The search is INCOMPLETE, so a guide may look better than it is." if sm.get("missing") else ""),
                            "This is a simple count of matching sites, not a measured cutting score. It does not weigh where mismatches fall or whether a site is inside a gene.",
                            "Results were produced twice by independent volunteers and compared before they counted."]
        else:
            out["what_came_out"] = [(f"All {total} checks for this target are done. " if total and out['jobs']['done'] == total else f"Not finished yet: {out['jobs']['done']} of {total} checks for this target are done. ")
                                    + ("The ranking appears when every check has two matching runs." if t.get("own_batch") else "The combined ranking appears when every check in the whole campaign batch (all five regions) has two matching runs.")]
            out["trust"] = ["Nothing to judge yet."]
    else:
        if t.get("predicted"):
            where = f"a pocket found by geometry in the AlphaFold Database predicted structure {t.get('pdb')} (confident parts only, {t.get('residues_kept')} of {t.get('residues_total')} residues, mean confidence {t.get('mean_plddt')} out of 100)"
        else:
            where = f"the drug-binding pocket of {x['gene']} (structure {t.get('pdb')} from the Protein Data Bank, around the ligand {t.get('ligand')})"
        out["what_was_run"] = [f"{t.get('n_compounds')} approved drugs (from ChEMBL) were docked into {where} with AutoDock Vina. {t.get('why', '')}",
                               f"The run includes {t.get('npos')} known ligands of the same protein as positive controls (pos_) and {t.get('nneg')} size-matched approved drugs presumed not to bind as decoys (neg_)."]
        out["test_next"] = ["Do not act on the ranking unless the controls check says the screen separates known binders from decoys.",
                            "For the top few compounds, read what is already known: does the drug reach the tissue, is it safe at needed doses, has it been tried for this target or condition?",
                            "Ask a lab or a drug-repurposing group to test a shortlist in an assay. A docking score is only a reason to test."]
        if an:
            sm = an["summary"]
            rows = [r for r in an["rows"] if r.get("status") == "docked"]
            out["columns"] = an["columns"]; out["rows"] = rows[:15]; out["total_rows"] = len(rows)
            drugs = [r for r in rows if not r.get("label")]
            out["what_came_out"] = [f"{sm.get('docked')} of {sm.get('compounds')} compounds docked. Top-scoring drugs (more negative = stronger predicted fit): " + (", ".join(r["compound"] for r in drugs[:5]) or "none yet") + "."]
            out["trust"] = [f"Controls check: {sm.get('verdict')}. (Binders vs decoys AUC {sm.get('auc')}; molecule size alone gives {sm.get('auc_size_only')}.)",
                            f"Positives: {sm.get('positives')}, decoys: {sm.get('negatives')}. Positives come from other structures of the same protein and may bind a different site. Decoys are presumed, not proven, non-binders.",
                            *(["This used a PREDICTED structure and a pocket chosen by a simple geometry rule, not one shown by an experiment. If the controls check above says binders were not separated from decoys, the pocket is probably wrong and the ranking means little."] if t.get("predicted") else []),
                            "Vina scores favour larger molecules and rank real binders above random ones only modestly. They cannot say whether a compound works in a body."]
        else:
            out["what_came_out"] = [f"Not finished yet: {out['jobs']['done']} of {total} docking jobs are done. The ranking appears when every job in the batch has two matching runs."]
            out["trust"] = ["Nothing to judge yet."] + (["This uses a PREDICTED structure and a pocket chosen by a simple geometry rule. Check the controls result when it appears before trusting any ranking."] if t.get("predicted") else [])
    out["sources"] = (requests_meta().get("sources", []) if t.get("own_batch") else m.get("sources", []))
    return out

@app.get("/get/summary/{key}")
def summary_csv(key: str, format: str = "csv"):
    tg, m = _targets(); c = db()
    if key not in tg:
        raise HTTPException(404, "no such target")
    x = tg[key]; kind = x["kind"]
    if format == "jobs":          # the exact job definitions, so a lab can check or rerun them
        jobs = c.execute("SELECT name,engine,kind,yaml FROM jobs WHERE batch=? ORDER BY id", (x["batch"],)).fetchall()
        if kind == "crispr" and not x["t"].get("own_batch"):
            jobs = [j for j in jobs if j["name"].startswith(f"off-target {key} ")]
        out = []
        for j in jobs:
            spec = json.loads(j["yaml"]) if j["engine"] in ("crispr", "vina") else j["yaml"]
            if j["engine"] == "vina" and isinstance(spec, dict) and spec.get("receptor"):
                b = c.execute("SELECT data FROM blobs WHERE sha=?", (spec["receptor"],)).fetchone()
                spec = {**spec, "receptor_pdb_text": b["data"] if b else None}
            out.append({"name": j["name"], "engine": j["engine"], "kind": j["kind"], "spec": spec})
        body = json.dumps({"target": key, "batch": x["batch"], "note": "Exact job definitions as given to volunteers. Candidates, not results.", "jobs": out}, indent=1)
        return Response(body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{clean(key)}_jobs.json"'})
    an = _latest_analysis(c, x["batch"], "rank_guides" if kind == "crispr" else "rank_compounds")
    if not an:
        raise HTTPException(404, "results are not ready yet")
    rows = an["rows"]
    if kind == "crispr":
        ids = {g["id"] for g in x["t"].get("guides", [])}; rows = [r for r in rows if r.get("guide") in ids]
    buf = io.StringIO(); buf.write(f"# CANDIDATES, NOT RESULTS. Not tested in a lab. {x['title']}. Analysis date {_date(an['created'])}. Data license: {LICENSE}. Sources: "
                                   + "; ".join(f"{s.get('name')} {s.get('url')} (accessed {s.get('accessed')})" for s in m.get("sources", [])) + "\n")
    if format == "guides" and kind == "crispr":     # plain "name,SPACER" lines that other tools accept
        txt = "\n".join(f"{r['guide']},{r['spacer']}" for r in rows) + "\n"
        return Response(txt, media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="{clean(key)}_guides.txt"'})
    w = csv.writer(buf); w.writerow(an["columns"])
    for row in rows:
        w.writerow([row.get(k, "") for k in an["columns"]])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{clean(key)}_candidates.csv"'})


# ---------------- researcher requests: anyone can ask, the site owner approves with one click ----------------
REQ_TASKS = {"guides": "CRISPR guide candidates", "fold": "protein structure prediction", "dock": "drug docking against a protein"}
REQ_OPEN_MAX = 200

class RequestIn(BaseModel):
    syndrome: str
    gene: str
    task: str
    region: str = "promoter"
    contact: str = ""
    note: str = ""

def _req_public(r):
    res = json.loads(r["result"]) if r["result"] else {}
    return {"id": r["id"], "status": r["status"], "gene": r["gene"], "task": r["task"], "task_label": REQ_TASKS.get(r["task"], r["task"]), "region": r["region"],
            "syndrome": r["syndrome"], "created": _date(r["created"]), "decided": _date(r["decided"]), "message": r["message"] or "", "summary_key": res.get("key"), "jobs": res.get("jobs")}

@app.post("/api/requests")
def new_request(q: RequestIn):
    c = db()
    gene = q.gene.strip().upper()
    if not discover.GENE_RE.fullmatch(gene):
        raise HTTPException(400, "gene: use an official symbol such as MAGEL2 (letters, digits and dashes, up to 15)")
    if q.task not in REQ_TASKS:
        raise HTTPException(400, "choose guides, fold or dock")
    if q.region not in ("promoter", "exons", "gene"):
        raise HTTPException(400, "region must be promoter, exons or gene")
    known = {r["name"] for r in syndromes()}
    if known and q.syndrome not in known:
        raise HTTPException(400, "choose a condition from the list")
    if len(q.contact) > 200 or len(q.note) > 1000:
        raise HTTPException(400, "contact up to 200 characters, note up to 1000")
    if c.execute("SELECT COUNT(*) FROM requests WHERE status='pending'").fetchone()[0] >= REQ_OPEN_MAX:
        raise HTTPException(429, "the request list is full right now, please try again later")
    if c.execute("SELECT 1 FROM requests WHERE status='pending' AND gene=? AND task=? AND region=? AND syndrome=?", (gene, q.task, q.region, q.syndrome)).fetchone():
        raise HTTPException(409, "that request is already waiting for approval")
    cur = c.execute("INSERT INTO requests(created,syndrome,gene,task,region,contact,note) VALUES(?,?,?,?,?,?,?)",
                    (time.time(), q.syndrome, gene, q.task, q.region if q.task == "guides" else "", q.contact.strip(), q.note.strip()))
    return {"id": cur.lastrowid, "status_url": f"/quickstart.html?id={cur.lastrowid}"}

# ---------------- helper log uploads (sent only when someone clicks "Send log" in the helper) ----------------
LOG_DIR = os.path.join(os.path.dirname(DB) or ".", "helper-logs")
LOG_MAX_BYTES, LOG_KEEP = 150_000, 200

class HelperLogIn(BaseModel):
    text: str
    worker: str = ""
    version: str = ""
    note: str = ""

@app.post("/api/helper-log")
def helper_log(b: HelperLogIn):
    worker = b.worker if re.fullmatch(r"[0-9a-f]{12}", b.worker or "") else "unknown"
    version = b.version if re.fullmatch(r"[0-9.]{1,12}", b.version or "") else "?"
    text = b.text[-LOG_MAX_BYTES:]
    if len(text.strip()) < 1:
        raise HTTPException(400, "the log is empty")
    os.makedirs(LOG_DIR, exist_ok=True)
    files = sorted(os.listdir(LOG_DIR))
    for old in files[:max(0, len(files) - LOG_KEEP + 1)]:
        try: os.remove(os.path.join(LOG_DIR, old))
        except OSError: pass
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{worker}-{secrets.token_hex(2)}.log"
    note = re.sub(r"[\r\n]+", " ", (b.note or "")[:300])
    with open(os.path.join(LOG_DIR, name), "w", encoding="utf-8", errors="replace") as f:
        f.write(f"# helper {version}, worker {worker}, note: {note}\n{text}")
    return {"id": name}

@app.get("/api/admin/helper-logs")
def admin_helper_logs(request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    return sorted(os.listdir(LOG_DIR), reverse=True) if os.path.isdir(LOG_DIR) else []

@app.get("/api/admin/helper-logs/{name}")
def admin_helper_log(name: str, request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-([0-9a-f]{12}|unknown)-[0-9a-f]{4}", name.removesuffix(".log")):
        raise HTTPException(404, "no such log")
    path = os.path.join(LOG_DIR, name)
    if not os.path.isfile(path): raise HTTPException(404, "no such log")
    return PlainTextResponse(open(path, encoding="utf-8", errors="replace").read())

@app.get("/api/requests/{rid}")
def request_status(rid: int):
    r = db().execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "no such request")
    return _req_public(r)

@app.get("/api/admin/requests")
def admin_requests(request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    rows = db().execute("SELECT * FROM requests ORDER BY (status='pending') DESC, id DESC LIMIT 100").fetchall()
    return [{**_req_public(r), "contact": r["contact"], "note": r["note"]} for r in rows]

class Decision(BaseModel):
    message: str = ""

def _save_req_meta(item):
    m = requests_meta(); items = [i for i in m.get("items", []) if i["key"] != item["key"]]; items.append(item)
    today = time.strftime("%Y-%m-%d")
    m["items"] = items
    m["sources"] = [{"name": "Ensembl REST", "what": "human genome sequence (GRCh38) and gene positions", "url": "https://rest.ensembl.org", "accessed": today},
                    {"name": "UniProt", "what": "protein sequences and accession numbers", "url": "https://rest.uniprot.org", "accessed": today},
                    {"name": "RCSB Protein Data Bank", "what": "experimental protein structures with bound ligands", "url": "https://www.rcsb.org", "accessed": today},
                    {"name": "ChEMBL", "what": "approved drugs and measured binders", "url": "https://www.ebi.ac.uk/chembl/", "accessed": today},
                    {"name": "AlphaFold Protein Structure Database (CC BY 4.0)", "what": "predicted structures, used only when no experimental structure with a drug-like ligand exists. Cite Jumper et al., Nature 2021 and Fleming et al., J Mol Biol 2025", "url": "https://alphafold.ebi.ac.uk", "accessed": today}]
    os.makedirs(os.path.dirname(REQ_META_FILE), exist_ok=True)
    with open(REQ_META_FILE, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1)

@app.post("/api/admin/requests/{rid}/approve")
def approve_request(rid: int, request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    c = db()
    r = c.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
    if not r or r["status"] != "pending":
        raise HTTPException(404, "no pending request with that number")
    net = discover.Net(os.path.join(ROOT, "data", "cache"))
    gene, task, syn = r["gene"], r["task"], r["syndrome"]
    key = secrets.token_urlsafe(24)
    c.execute("INSERT INTO keys(key,name,created) VALUES(?,?,?)", (sha(key), f"request-{rid}", time.time()))
    try:
        if task == "guides":
            guides, desc = discover.build_guides(net, gene, r["region"] or "promoter", 20)
            res = submit_crispr(CrisprSubmit(syndrome=syn, gene=gene, guides="\n".join(f"{g['id']},{g['spacer']}" for g in guides)), x_researcher_key=key)
            _save_req_meta({"key": f"req{rid}-guides", "kind": "crispr", "gene": gene, "region": r["region"], "syndrome": syn, "batch": res["batch"],
                            "bulk": str(r["note"] or "").startswith("[bulk]"),
                            "why": (f"Part of the starter set queued by the site owner for every listed condition. {desc}. The gene list has not been reviewed by a geneticist yet." if str(r["note"] or "").startswith("[bulk]") else f"Requested by a researcher (request {rid}). {desc}."), "guides": [{"id": g["id"], "spacer": g["spacer"], "strand": g["strand"], "chrom": g["chrom"], "pos": g["pos"], "score": g["score"]} for g in guides]})
            out = {"key": f"req{rid}-guides", "jobs": res["added"]}; msg = f"Approved. {desc}. {res['added']} off-target checks are queued."
        elif task == "dock":
            d = discover.build_docking(net, gene, 400)
            res = submit_vina(VinaSubmit(syndrome=syn, gene=gene, receptor=d["receptor"], chains=d["chains"], center=d["center"], size=26 if d["predicted"] else 22, exhaustiveness=8, ligands=d["ligands"]), x_researcher_key=key)
            _save_req_meta({"key": f"req{rid}-docking", "kind": "docking", "gene": gene, "syndrome": syn, "batch": res["batch"], "why": f"Requested by a researcher (request {rid}).",
                            "pdb": d["pdb"], "ligand": d["ligand"], "chain": d["chains"], "n_compounds": res["compounds"], "npos": d["npos"], "nneg": d["nneg"],
                            "predicted": d["predicted"], "mean_plddt": d.get("mean_plddt"), "residues_kept": d.get("residues_kept"), "residues_total": d.get("residues_total")})
            out = {"key": f"req{rid}-docking", "jobs": res["added"]}; msg = (f"Approved. Docking into the AlphaFold Database prediction {d['pdb']} (a predicted structure, pocket guessed): " if d["predicted"] else f"Approved. Docking into structure {d['pdb']}: ") + f"{res['compounds']} compounds, {d['npos']} known-binder and {d['nneg']} decoy controls."
        else:
            acc = discover.uniprot_accession(net, gene); seq = discover.uniprot_sequence(net, acc, gene)
            ym = build_yaml([seq]); batch = f"fold-req{rid}"
            insert_jobs(c, [(f"{gene} full length", syn, gene, "fold", ym, 5)], "admin", "boltz", batch, None)
            out = {"key": None, "jobs": 1}; msg = f"Approved. A structure prediction of {gene} ({len(seq)} residues, UniProt {acc}) is queued. It needs a computer with a graphics card."
    except HTTPException as e:
        c.execute("UPDATE requests SET status='error', decided=?, message=? WHERE id=?", (time.time(), f"Could not set this up: {e.detail}", rid))
        raise HTTPException(e.status_code, str(e.detail))
    except Exception as e:
        c.execute("UPDATE requests SET status='error', decided=?, message=? WHERE id=?", (time.time(), f"Could not set this up: {str(e)[:300]}", rid))
        raise HTTPException(400, f"Could not set this up: {str(e)[:300]}")
    c.execute("UPDATE requests SET status='approved', decided=?, message=?, result=? WHERE id=?", (time.time(), msg, json.dumps(out), rid))
    return {"ok": True, "message": msg}

@app.post("/api/admin/requests/{rid}/reject")
def reject_request(rid: int, d: Decision, request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    c = db()
    if not c.execute("SELECT 1 FROM requests WHERE id=? AND status='pending'", (rid,)).fetchone():
        raise HTTPException(404, "no pending request with that number")
    c.execute("UPDATE requests SET status='declined', decided=?, message=? WHERE id=?", (time.time(), (d.message.strip() or "Not taken up at this time.")[:300], rid))
    return {"ok": True}


# ---------------- predicted structures from the AlphaFold Database, shown for any gene ----------------
AFDB_DIR = os.path.join(ROOT, "data", "afdb")
AFDB_LOCK = threading.Lock()
AFDB_MAX_CACHED = 3000

def afdb_entry(gene):
    """Cached description of the AlphaFold Database model of a human gene. Fetches from the public database the first time."""
    gene = gene.strip().upper()
    if not discover.GENE_RE.fullmatch(gene):
        raise HTTPException(400, "gene: use an official symbol such as MAGEL2")
    os.makedirs(AFDB_DIR, exist_ok=True)
    gp = os.path.join(AFDB_DIR, f"gene_{gene}.json")
    with AFDB_LOCK:
        if os.path.exists(gp):
            acc = json.load(open(gp))["acc"]
        else:
            if len(os.listdir(AFDB_DIR)) > AFDB_MAX_CACHED:
                raise HTTPException(503, "the structure cache is full; try again later")
            net = discover.Net(os.path.join(ROOT, "data", "cache"))
            try:
                acc = discover.uniprot_accession(net, gene)
            except ValueError as e:
                raise HTTPException(404, str(e))
            except Exception:
                raise HTTPException(502, "could not reach UniProt right now")
            json.dump({"acc": acc}, open(gp, "w"))
        jp = os.path.join(AFDB_DIR, f"{acc}.json")
        if os.path.exists(jp):
            return json.load(open(jp))
        net = discover.Net(os.path.join(ROOT, "data", "cache"))
        m = discover.afdb_full(net, acc)
        if not m:
            raise HTTPException(404, f"the AlphaFold Database has no model for {gene} ({acc}); it may be too long, or not a human protein")
        seq, ca, pl = structure.parse_model(m["text"])
        if len(seq) < 16:
            raise HTTPException(404, "the model could not be read")
        desc = structure.describe(seq, pl)
        e = {"gene": gene, "acc": acc, "entry": m["entry"], "sequence": seq, "ca": ca, "plddt": pl, "summary": desc,
             "regions": structure.region_table(desc), "credit": structure.CREDIT, "license": "CC BY 4.0", "fetched": time.strftime("%Y-%m-%d")}
        with open(os.path.join(AFDB_DIR, f"{acc}.pdb"), "w") as f: f.write(m["text"])
        json.dump(e, open(jp, "w"), separators=(",", ":"))
        return e

@app.get("/api/structure/{gene}")
def structure_info(gene: str):
    e = afdb_entry(gene)
    return {k: e[k] for k in ("gene", "acc", "entry", "sequence", "ca", "plddt", "summary", "regions", "credit", "license", "fetched")} | {"pocket": e.get("pocket")}

@app.get("/api/structure/{gene}/variants")
def structure_variants(gene: str, changes: str = Query("", max_length=600)):
    e = afdb_entry(gene)
    items = [x.strip() for x in re.split(r"[,\n; ]+", changes) if x.strip()][:40]
    return {"gene": e["gene"], "entry": e["entry"], "results": [structure.map_change(x, e["sequence"], e["plddt"], e["ca"], e["summary"]) for x in items],
            "caution": "These describe where a change sits in a predicted structure. They do not say whether a change causes disease.", "credit": e["credit"]}

@app.get("/api/structure/{gene}/pocket")
def structure_pocket(gene: str):
    e = afdb_entry(gene)
    if e.get("pocket") is not None:
        return e["pocket"]
    with open(os.path.join(AFDB_DIR, f"{e['acc']}.pdb")) as f: text = f.read()
    keep = [ln for ln in text.splitlines() if ln.startswith("ATOM") and len(ln) >= 66 and float(ln[60:66]) >= 70]
    if len(keep) > 19000:
        res = {"found": False, "why": "the confident part of this protein is too large to search here"}
    else:
        pk = discover.find_pocket("\n".join(keep))
        if pk:
            c = pk["center"]; near = []
            for i, (x, y, z) in enumerate(e["ca"], 1):
                if e["plddt"][i - 1] >= 70 and (x - c[0]) ** 2 + (y - c[1]) ** 2 + (z - c[2]) ** 2 < 100: near.append(i)
            res = {"found": True, "center": c, "cavity_points": pk["points"], "buriedness": pk["buriedness"], "residues_near": near[:60],
                   "note": "A geometric guess at the most enclosed cavity in the confident part of the model. It is not a known drug-binding site. To test it, request drug docking: the known-binder controls show whether the guess was useful."}
        else:
            res = {"found": False, "why": "no clear enclosed cavity was found in the confident part of the model"}
    e["pocket"] = res
    with open(os.path.join(AFDB_DIR, f"{e['acc']}.json"), "w") as f: json.dump(e, f, separators=(",", ":"))
    return res

@app.get("/get/structure/{gene}.pdb")
def structure_pdb(gene: str):
    e = afdb_entry(gene)
    return FileResponse(os.path.join(AFDB_DIR, f"{e['acc']}.pdb"), media_type="chemical/x-pdb", filename=f"{e['entry']}.pdb")

@app.get("/api/jobs/{job_id}/afdb-check")
def afdb_check(job_id: int):
    """For a protein-folding job: does its input match the human reference, and (once finished) does our predicted shape agree with the AlphaFold Database?"""
    c = db()
    j = c.execute("SELECT id,name,gene,engine,yaml,status,result FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not j or j["engine"] != "boltz":
        raise HTTPException(404, "no such protein-folding job")
    if not j["gene"] or not discover.GENE_RE.fullmatch(j["gene"].upper()):
        raise HTTPException(400, "this job has no gene symbol, so it cannot be matched to a reference")
    e = afdb_entry(j["gene"])
    jseq = structure.seq_from_yaml(j["yaml"])
    out = {"job": j["id"], "name": j["name"], "gene": e["gene"], "reference": e["entry"], "input_check": structure.input_check(jseq, e["sequence"]), "comparison": None, "credit": e["credit"]}
    if j["status"] == "done" and j["result"] and os.path.exists(j["result"]):
        ca = analysis._struct_from_zip(j["result"])
        if ca:
            out["comparison"] = structure.compare_structures(ca, e["ca"], e["plddt"], e["summary"], analysis.kabsch)
            if not out["input_check"]["ok"]:
                out["comparison"]["warning"] = "The job's sequence does not match the reference, so this comparison may mean little."
        else:
            out["comparison"] = {"status": "the result file could not be read"}
    else:
        out["comparison"] = {"status": "no verified result yet"}
    return out

# ---------------- points, names and the top 100 ----------------
NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{1,23}")

class Profile(BaseModel):
    worker: str
    name: str = ""

@app.post("/api/profile")
def set_profile(p: Profile):
    """Optional public display name. The worker id acts as the password, and it is never shown on the board."""
    check_worker(p.worker)
    c = db(); name = " ".join(p.name.split())
    if not c.execute("SELECT 1 FROM runs WHERE worker=? LIMIT 1", (p.worker,)).fetchone():
        raise HTTPException(400, "finish or start one job first")
    if not name:
        c.execute("DELETE FROM profiles WHERE worker=? AND hidden=0", (p.worker,)); return {"name": ""}
    if not NAME_OK.fullmatch(name):
        raise HTTPException(400, "name: 2 to 24 letters, digits, spaces . _ -")
    old = c.execute("SELECT hidden FROM profiles WHERE worker=?", (p.worker,)).fetchone()
    if old and old["hidden"]:
        raise HTTPException(403, "this name was hidden by the site owner")
    try:
        c.execute("INSERT INTO profiles(worker,name,name_lc,created) VALUES(?,?,?,?) ON CONFLICT(worker) DO UPDATE SET name=excluded.name,name_lc=excluded.name_lc",
                  (p.worker, name, name.lower(), time.time()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "that name is taken")
    return {"name": name}

BOARD = """SELECT r.worker, SUM(r.points) pts, COUNT(*) n, MAX(r.finished) last, p.name
           FROM runs r JOIN jobs j ON j.id=r.job_id AND j.status='done'
           LEFT JOIN profiles p ON p.worker=r.worker
           WHERE r.points>0 AND COALESCE(p.hidden,0)=0 AND r.finished>? AND (?='' OR j.syndrome=?)
           GROUP BY r.worker ORDER BY pts DESC, last ASC"""

def board(c, syndrome, week):
    since = time.time() - 7 * 86400 if week else 0
    return c.execute(BOARD, (since, syndrome, syndrome)).fetchall()

def label(r):
    return r["name"] or "Anonymous " + hashlib.sha256(r["worker"].encode()).hexdigest()[:4]

@app.get("/api/leaderboard")
def leaderboard(syndrome: str = "", period: str = "all"):
    rows = board(db(), syndrome, period == "week")[:100]
    return [{"rank": i + 1, "name": label(r), "points": r["pts"], "results": r["n"], "named": bool(r["name"]),
             "last_active": r["last"]} for i, r in enumerate(rows)]

@app.post("/api/me")
def me(w: Worker):
    check_worker(w.worker)
    c = db()
    rows = board(c, "", False)
    for i, r in enumerate(rows):
        if r["worker"] == w.worker:
            return {"points": r["pts"], "results": r["n"], "rank": i + 1, "of": len(rows), "name": r["name"] or ""}
    return {"points": 0, "results": 0, "rank": None, "of": len(rows), "name": ""}

# ---------------- public reads ----------------
@app.get("/api/jobs")
def list_jobs(q: str = "", status: str = "", syndrome: str = "", kind: str = "", engine: str = "", limit: int = Query(50, le=200), offset: int = 0):
    sql, a = "FROM jobs WHERE 1=1", []
    if q:
        sql += " AND (name LIKE ? OR gene LIKE ? OR syndrome LIKE ?)"; a += [f"%{q}%"] * 3
    for col, v in (("status", status), ("syndrome", syndrome), ("kind", kind), ("engine", engine)):
        if v:
            sql += f" AND {col}=?"; a.append(v)
    c = db()
    total = c.execute("SELECT COUNT(*) " + sql, a).fetchone()[0]
    rows = c.execute("SELECT id,name,syndrome,gene,kind,engine,batch,status,min_vram,created,finished,metrics,error,quality,spread " + sql + " ORDER BY id DESC LIMIT ? OFFSET ?", a + [limit, offset]).fetchall()
    return {"total": total, "jobs": [dict(r) for r in rows]}

@app.get("/api/stats")
def stats():
    rows = db().execute("SELECT syndrome,status,COUNT(*) n FROM jobs GROUP BY syndrome,status").fetchall()
    return {"rows": [dict(r) for r in rows]}

@app.get("/api/jobs/{job_id}/result")
def result(job_id: int):
    r = db().execute("SELECT result FROM jobs WHERE id=? AND status='done'", (job_id,)).fetchone()
    if not r or not r["result"] or not os.path.exists(r["result"]):
        raise HTTPException(404, "no verified result yet")
    return FileResponse(r["result"], filename=f"job_{job_id}.zip")

# ---------------- researcher keys and submissions ----------------
SYN_CSV = os.path.join(ROOT, "data", "syndromes.csv")

@app.get("/api/syndromes")
def syndromes():
    try:
        with open(SYN_CSV, encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []

def sha(s):
    return hashlib.sha256((s or "").encode()).hexdigest()

class KeyIn(BaseModel):
    name: str

@app.post("/api/keys")
def new_key(request: Request, k: KeyIn, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    key = secrets.token_urlsafe(24)
    db().execute("INSERT INTO keys(key,name,created) VALUES(?,?,?)", (sha(key), k.name[:80], time.time()))
    return {"key": key, "name": k.name, "note": "shown once; only a hash is stored"}

def clean(n):
    return re.sub(r"[^A-Za-z0-9_.+\-]", "_", n)[:60] or "seq"

def parse_fasta(text):
    out, name = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(">"):
            parts = line[1:].split()
            name = clean(parts[0] if parts else "seq")
            if name in out:
                name += f"_{len(out)}"
            out[name] = ""
        elif line:
            if name is None:
                name = "seq1"; out[name] = ""
            out[name] += re.sub(r"\s", "", line).upper()
    return out

def build_yaml(seqs, smiles=None):
    s = [{"protein": {"id": chr(65 + i), "sequence": q}} for i, q in enumerate(seqs)]
    d = {"version": 1, "sequences": s}
    if smiles:
        s.append({"ligand": {"id": "L", "smiles": smiles}})
        d["properties"] = [{"affinity": {"binder": "L"}}]
    return yaml.safe_dump(d, sort_keys=False)

class Submit(BaseModel):
    syndrome: str
    gene: str = ""
    kind: str = "fold"
    fasta: str
    partner: str = ""
    ligands: str = ""
    dry_run: bool = False

@app.post("/api/submit")
def submit(s: Submit, x_researcher_key: Optional[str] = Header(None)):
    c = db()
    k = c.execute("SELECT name FROM keys WHERE key=? AND active=1", (sha(x_researcher_key),)).fetchone()
    if not k:
        raise HTTPException(401, "unknown researcher key")
    if s.kind not in ("fold", "variant", "docking", "control"):
        raise HTTPException(400, "bad job type")
    known = {r["name"] for r in syndromes()}
    if known and s.syndrome not in known:
        raise HTTPException(400, "choose a condition from the list")
    targets = parse_fasta(s.fasta)
    if not targets:
        raise HTTPException(400, "no sequences found")
    partner = None
    if s.partner.strip():
        p = parse_fasta(s.partner)
        partner = next(iter(p.values())) if p else None
    lig = []
    for line in s.ligands.strip().splitlines():
        if line.strip():
            n, _, sm = line.partition(",")
            lig.append((clean(n.strip()), sm.strip()))
    if s.kind == "docking" and not lig:
        raise HTTPException(400, "drug docking jobs need at least one ligand (name,SMILES)")
    jobs = []
    for name, seq in targets.items():
        base = [seq] + ([partner] if partner else [])
        if lig and s.kind in ("docking", "control"):
            jobs += [(f"{name}+{ln}", build_yaml(base, sm)) for ln, sm in lig]
        else:
            jobs.append((name, build_yaml(base)))
    if len(jobs) > 200:
        raise HTTPException(400, "at most 200 jobs per submission")
    open_jobs = c.execute("SELECT COUNT(*) FROM jobs WHERE submitter=? AND status IN ('queued','running')", (k["name"],)).fetchone()[0]
    if open_jobs + len(jobs) > 1000:
        raise HTTPException(429, "too many open jobs for this key")
    try:
        sizes = [validate(y) for _, y in jobs]
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s.dry_run:
        return {"jobs": len(jobs), "example": jobs[0][0], "largest_min_vram_gb": max(8 if z <= 500 else 16 if z <= 1000 else 24 for z in sizes)}
    batch = on_done = None
    if s.kind == "variant" and any(re.search(r"_wildtype$", n) for n, _ in jobs):       # chain: finish all, then compare with the wild type
        batch, on_done = "variants-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2), "compare_variants"
    elif s.kind in ("control", "docking") and sum(bool(re.search(r"(^|\+)pos_", n, re.I)) for n, _ in jobs) and sum(bool(re.search(r"(^|\+)neg_", n, re.I)) for n, _ in jobs):
        batch, on_done = "controls-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2), "check_controls"   # chain: judge the screen
    insert_jobs(c, [(n, s.syndrome, s.gene, s.kind, y, 0) for n, y in jobs], k["name"], "boltz", batch, on_done)
    return {"added": len(jobs), "batch": batch}

class VarIn(BaseModel):
    sequence: str
    changes: str
    name: str = "protein"

@app.post("/api/variants")
def variants(v: VarIn):
    seq = next(iter(parse_fasta(v.sequence).values()), "")
    if not re.fullmatch(r"[A-Z]{10,3000}", seq):
        raise HTTPException(400, "reference must be a protein sequence of 10 to 3000 letters")
    base = clean(v.name)
    out, errs = [f">{base}_wildtype\n{seq}"], []
    for ch in v.changes.replace(",", "\n").splitlines()[:200]:
        ch = ch.strip()
        if not ch:
            continue
        c2 = ch[:-1] + "*" if ch.endswith("X") else ch
        m = re.fullmatch(r"(?:p\.)?([A-Z])(\d+)([A-Z*])", c2)
        t = re.fullmatch(r"trunc:?(\d+)", ch, re.I)
        if t:
            n = int(t.group(1))
            if 1 <= n < len(seq):
                out.append(f">{base}_trunc{n}\n{seq[:n]}")
            else:
                errs.append(f"{ch}: position is outside the protein")
        elif m:
            ref, pos, new = m.group(1), int(m.group(2)), m.group(3)
            if not 1 <= pos <= len(seq):
                errs.append(f"{ch}: position is outside the protein")
            elif seq[pos - 1] != ref:
                errs.append(f"{ch}: position {pos} is {seq[pos - 1]} in your sequence, not {ref}")
            elif new == "*" and pos > 1:
                out.append(f">{base}_{ref}{pos}stop\n{seq[:pos - 1]}")
            elif new == ref or new == "*":
                errs.append(f"{ch}: not a valid change")
            else:
                out.append(f">{base}_{ref}{pos}{new}\n{seq[:pos - 1]}{new}{seq[pos:]}")
        else:
            errs.append(f"{ch}: use a form like R100W, Q200* or trunc:500")
    return {"fasta": "\n".join(out), "errors": errs}

# ---------------- admin moderation (local network only) ----------------
class NameIn(BaseModel):
    name: str
    hidden: bool = True
class Ids(BaseModel):
    ids: List[int]

@app.post("/api/admin/delete")
def admin_delete(request: Request, b: Ids, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    c = db()
    for i in b.ids[:500]:
        for r in c.execute("SELECT path FROM runs WHERE job_id=?", (i,)).fetchall():
            if r["path"] and os.path.exists(r["path"]):
                os.remove(r["path"])
        c.execute("DELETE FROM runs WHERE job_id=?", (i,)); c.execute("DELETE FROM jobs WHERE id=?", (i,))
    return {"deleted": len(b.ids[:500])}

class ControlIn(BaseModel):
    job_id: int

@app.post("/api/admin/controls")
def make_control(request: Request, b: ControlIn, x_admin_token: Optional[str] = Header(None)):
    """Re-submit a finished, verified job as a hidden check. If its new result differs from the old one, something changed (a worker, a tool version, the data)."""
    need_admin(request, x_admin_token)
    job_id = b.job_id
    c = db()
    j = c.execute("SELECT * FROM jobs WHERE id=? AND status='done' AND metrics IS NOT NULL", (job_id,)).fetchone()
    if not j:
        raise HTTPException(404, "that job is not finished")
    if j["control"] is not None or j["expected"]:
        raise HTTPException(409, "that job is already a check job")
    c.execute("INSERT INTO jobs(name,syndrome,gene,kind,yaml,min_vram,priority,created,need,submitter,engine,batch,on_done,expected,min_ram) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (j["name"], j["syndrome"], j["gene"], j["kind"], j["yaml"], j["min_vram"], j["priority"], time.time(), REPLICAS, j["submitter"], j["engine"], None, None, j["metrics"], j["min_ram"]))
    return {"check_job_id": c.execute("SELECT last_insert_rowid()").fetchone()[0], "copy_of": job_id}

@app.get("/api/admin/controls")
def list_controls(request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    c = db()
    rows = c.execute("SELECT id,name,engine,status,control,quality,spread,error FROM jobs WHERE expected IS NOT NULL ORDER BY id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["workers"] = [w["worker"] for w in c.execute("SELECT worker FROM runs WHERE job_id=? AND status='done'", (r["id"],)).fetchall()]
        out.append(d)
    return {"total": len(out), "ok": sum(1 for d in out if d["control"] == "ok"), "failed": sum(1 for d in out if d["control"] == "fail"), "jobs": out}

@app.post("/api/admin/requeue")
def admin_requeue(request: Request, b: Ids, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    c = db()
    for i in b.ids[:500]:
        c.execute("DELETE FROM runs WHERE job_id=? AND status IN ('failed','running')", (i,))
        c.execute("UPDATE jobs SET status='queued',error=NULL,need=? WHERE id=? AND status IN ('failed','disputed')", (REPLICAS, i))
    return {"requeued": len(b.ids[:500])}

@app.post("/api/admin/revoke")
def admin_revoke(request: Request, k: KeyIn, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    db().execute("UPDATE keys SET active=0 WHERE name=?", (k.name,))
    return {"revoked": k.name}

# ---------------- one-click downloads ----------------
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
FAH_TEAM = os.environ.get("FAH_TEAM", "").strip()                       # Folding@home team number, set in .env once the team exists
FAH_TEAM_NAME = os.environ.get("FAH_TEAM_NAME", "Folding Hub Rare Syndromes").strip()
DL_DIR = os.environ.get("DOWNLOADS_DIR", os.path.join(os.path.dirname(DB), "downloads"))   # drop built programs here
DOWNLOADS = {   # name -> (path, insert the site address)
    "install.sh": (os.path.join(HERE, "installers", "install.sh"), True),
    "install.bat": (os.path.join(HERE, "installers", "install.bat"), True),
    "worker.py": (os.path.join(HERE, "static", "worker.py"), False),
    "make_jobs.py": (os.path.join(ROOT, "tools", "make_jobs.py"), False),
    "syndromes.csv": (os.path.join(ROOT, "data", "syndromes.csv"), False),
}

@app.get("/api/downloads")
def downloads_list():
    try:
        return sorted(n for n in os.listdir(DL_DIR) if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", n) and not n.startswith(".") and os.path.isfile(os.path.join(DL_DIR, n)))
    except FileNotFoundError:
        return []

_HASHES = {}
@app.get("/api/download-hashes")
def download_hashes():
    """SHA-256 of each file in the downloads folder, so people can check what they downloaded. Cached until the file changes."""
    out = {}
    for n in downloads_list():
        p = os.path.join(DL_DIR, n); st = os.stat(p); key = (st.st_mtime, st.st_size)
        if _HASHES.get(n, (None,))[0] != key:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
            _HASHES[n] = (key, h.hexdigest())
        out[n] = {"sha256": _HASHES[n][1], "bytes": st.st_size}
    return out

@app.get("/get/{name}")
def download(name: str, request: Request, syndrome: str = "", work: str = "auto"):
    if name not in DOWNLOADS:                     # built programs the owner dropped into the downloads folder
        f = os.path.join(DL_DIR, name)
        if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", name) and not name.startswith(".") and os.path.isfile(f):
            return FileResponse(f, filename=name)
        raise HTTPException(404, "no such download")
    if not os.path.exists(DOWNLOADS[name][0]):
        raise HTTPException(404, "no such download")
    path, fill = DOWNLOADS[name]
    data = open(path, "rb").read()
    if fill:
        origin = PUBLIC_URL
        if not origin:
            host = request.headers.get("host", "")
            scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
            if scheme not in ("http", "https") or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,100}", host):
                raise HTTPException(400, "cannot work out the site address; set PUBLIC_URL")
            origin = f"{scheme}://{host}"
        if syndrome and (syndrome not in {r["name"] for r in syndromes()} or re.search(r'["`$\\%!^&|<>\r\n]', syndrome)):
            raise HTTPException(400, "choose a condition from the list")
        if work not in ("auto", "boltz", "crispr", "vina"):
            raise HTTPException(400, "work must be auto, boltz, crispr or vina")
        text = data.decode().replace("__SERVER__", origin).replace("__SYNDROME__", syndrome).replace("__WORK__", work)
        if name.endswith(".bat"):
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        data = text.encode()
    return Response(data, media_type="application/octet-stream" if name.endswith((".bat", ".sh")) else "text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})

# ---------------- result datasets by condition ----------------
SCORE_COLS = ("iptm", "confidence_score", "ptm", "complex_plddt", "affinity_pred_value", "affinity_probability_binary")
MAX_BUNDLE = 3 * 1024 ** 3
LICENSE = os.environ.get("DATA_LICENSE", "not yet chosen by the site owner")

@app.get("/api/datasets")
def datasets():
    rows = db().execute("SELECT syndrome, COUNT(*) total, SUM(status='done') done FROM jobs WHERE COALESCE(engine,'boltz')='boltz' GROUP BY syndrome ORDER BY syndrome").fetchall()
    return [{"syndrome": r["syndrome"], "jobs": r["total"], "done": r["done"] or 0} for r in rows]

@app.get("/get/dataset/{name}")
def dataset(name: str, scores: int = 0):
    """All verified results for one condition ('all' for everything): a zip of structures and scores, or just the scores as CSV."""
    every = name == "all"
    rows = db().execute("SELECT id,name,syndrome,gene,kind,finished,metrics,result FROM jobs WHERE status='done' AND COALESCE(engine,'boltz')='boltz'" + ("" if every else " AND syndrome=?") + " ORDER BY id",
                        [] if every else [name]).fetchall()
    if not rows:
        raise HTTPException(404, "no finished results for that condition yet")
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["id", "name", "condition", "gene", "kind", "finished_utc", *SCORE_COLS])
    for r in rows:
        m = json.loads(r["metrics"] or "{}")
        w.writerow([r["id"], r["name"], r["syndrome"], r["gene"], r["kind"], time.strftime("%Y-%m-%d %H:%M", time.gmtime(r["finished"] or 0)), *[m.get(k, "") for k in SCORE_COLS]])
    fname = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:60]
    if scores:
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{fname}_scores.csv"'})
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip"); tmp.close()
    total = skipped = 0
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_STORED) as z:
        for r in rows:
            p = r["result"]
            if not p or not os.path.exists(p):
                continue
            if total + os.path.getsize(p) > MAX_BUNDLE:
                skipped += 1; continue
            z.write(p, f"jobs/{r['id']}_{clean(r['name'])}.zip"); total += os.path.getsize(p)
        z.writestr("scores.csv", buf.getvalue())
        z.writestr("README.txt", f"Folding Hub results for: {'all conditions' if every else name}\nExported {time.strftime('%Y-%m-%d', time.gmtime())}. Jobs: {len(rows)}"
                   + (f" ({skipped} left out to keep this file under 3 GB; download scores.csv or ask for the rest)" if skipped else "") + "\n\n"
                   "Each job folder entry is a zip with the predicted structure (.cif) and score files from Boltz.\n"
                   "Every result was produced by independent volunteer computers and kept only where the runs agreed.\n"
                   "These are computer predictions. They are ideas for a lab to test, not medical information.\n"
                   f"License: {LICENSE}\n")
    return FileResponse(tmp.name, filename=f"{fname}_results.zip", background=BackgroundTask(os.remove, tmp.name))

@app.post("/api/admin/hide-name")
def admin_hide_name(request: Request, b: NameIn, x_admin_token: Optional[str] = Header(None)):
    """Takes a participant (found by their display name, or 'Anonymous xxxx') off the board, for abuse or a bad name."""
    need_admin(request, x_admin_token)
    c = db()
    row = c.execute("SELECT worker FROM profiles WHERE name_lc=?", (b.name.lower(),)).fetchone()
    if not row and b.name.startswith("Anonymous "):
        for (w,) in c.execute("SELECT DISTINCT worker FROM runs"):
            if hashlib.sha256(w.encode()).hexdigest()[:4] == b.name[10:]:
                c.execute("INSERT OR IGNORE INTO profiles(worker,name,name_lc,created) VALUES(?,NULL,NULL,?)", (w, time.time()))
                row = {"worker": w}; break
    if not row:
        raise HTTPException(404, "no such participant")
    c.execute("UPDATE profiles SET hidden=? WHERE worker=?", (int(b.hidden), row["worker"]))
    return {"ok": True}

# ---------------- server resource monitor (admin only, from the server's own network) ----------------
try:
    import psutil
except ImportError:
    psutil = None
import shutil, subprocess, threading
_T0 = time.time()
_NET = {"t": 0.0, "sent": 0, "recv": 0, "up": 0.0, "down": 0.0}
_DIRSZ = {"t": 0.0, "v": 0}

def _dir_size(path):
    total = 0
    for root, _d, files in os.walk(path):
        for f in files:
            try: total += os.path.getsize(os.path.join(root, f))
            except OSError: pass
    return total

def _gpus():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    res = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 6:
            def num(v):
                try: return float(v)
                except ValueError: return None
            res.append({"name": p[0], "util": num(p[1]), "mem_used_mb": num(p[2]), "mem_total_mb": num(p[3]), "temp_c": num(p[4]), "power_w": num(p[5])})
    return res

@app.get("/api/site")
def site_info():
    """Public settings the pages and the helper app read, so nothing has to be rebuilt when they change."""
    return {"fah_team": FAH_TEAM if FAH_TEAM.isdigit() else "", "fah_team_name": FAH_TEAM_NAME, "license": LICENSE, "dataset_date": _date((campaign_meta() or {}).get("generated_ts"))}

@app.get("/api/admin/monitor")
def admin_monitor(request: Request, x_admin_token: Optional[str] = Header(None)):
    need_admin(request, x_admin_token)
    now = time.time()
    out = {"time": now, "psutil": psutil is not None, "uptime_s": now - _T0, "gpus": _gpus()}
    data_dir = os.path.dirname(DB) or "."
    du = shutil.disk_usage(data_dir)
    out["disk"] = {"path": data_dir, "total": du.total, "used": du.used, "free": du.free}
    if now - _DIRSZ["t"] > 60:
        _DIRSZ.update(t=now, v=_dir_size(RESULTS) if os.path.isdir(RESULTS) else 0)
    out["hub"] = {"db_bytes": os.path.getsize(DB) if os.path.exists(DB) else 0, "results_bytes": _DIRSZ["v"]}
    c = db()
    out["hub"]["jobs"] = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
    out["hub"]["runs_running"] = c.execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0]
    out["hub"]["helpers_15min"] = c.execute("SELECT COUNT(DISTINCT worker) FROM runs WHERE claimed>?", (now - 900,)).fetchone()[0]
    if psutil:
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        out["cpu"] = {"percent": psutil.cpu_percent(interval=None), "per_core": psutil.cpu_percent(interval=None, percpu=True), "cores": psutil.cpu_count(logical=True)}
        out["ram"] = {"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent}
        out["swap"] = {"total": sw.total, "used": sw.used}
        nio = psutil.net_io_counters()
        if _NET["t"] and now > _NET["t"]:
            dt = now - _NET["t"]
            _NET.update(up=(nio.bytes_sent - _NET["sent"]) / dt, down=(nio.bytes_recv - _NET["recv"]) / dt)
        _NET.update(t=now, sent=nio.bytes_sent, recv=nio.bytes_recv)
        out["net"] = {"up_bps": _NET["up"], "down_bps": _NET["down"]}
        pr = psutil.Process()
        out["proc"] = {"rss": pr.memory_info().rss, "cpu_percent": pr.cpu_percent(interval=None), "threads": pr.num_threads()}
        out["boot_s"] = now - psutil.boot_time()
    return out


_SITE = "https://foldinghub.org"
_SITEMAP_PAGES = ["/", "/about.html", "/scientists.html", "/guides.html", "/downloads.html", "/summary.html", "/analysis.html", "/drugs.html", "/leaderboard.html", "/request.html", "/structure.html", "/privacy.html"]

@app.get("/robots.txt", include_in_schema=False)
def robots_txt():
    return PlainTextResponse("User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /admin-requests.html\nDisallow: /monitor.html\nDisallow: /submit.html\n\nSitemap: " + _SITE + "/sitemap.xml\n")

@app.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml():
    body = "".join(f"<url><loc>{_SITE}{p}</loc></url>" for p in _SITEMAP_PAGES)
    return Response('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + body + "</urlset>", media_type="application/xml")

app.mount("/", StaticFiles(directory=os.path.join(HERE, "static"), html=True), name="static")

