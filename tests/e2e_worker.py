"""End-to-end check on this computer (Windows or Linux): starts a private server, queues one real CRISPR job (chr21, hg38),
runs two independent worker programs against it, and confirms the job finishes and both runs agree.
Downloads chromosome 21 once (about 12 MB) unless --genome-dir already holds chr21.fa.gz.
Usage: python e2e_worker.py --project <path to the source folder> [--genome-dir DIR] [--timeout 900]"""
import argparse, json, os, sqlite3, subprocess, sys, tempfile, time, urllib.request, pathlib, shutil
ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True)
ap.add_argument("--genome-dir", default="")
ap.add_argument("--timeout", type=int, default=900)
ap.add_argument("--port", type=int, default=8771)
a = ap.parse_args()
proj = pathlib.Path(a.project)
tmp = pathlib.Path(tempfile.mkdtemp(prefix="hub-e2e-"))
token = "e2e-" + "x" * 30
base = f"http://127.0.0.1:{a.port}"
genome = pathlib.Path(a.genome_dir) if a.genome_dir else tmp / "genome"
genome.mkdir(parents=True, exist_ok=True)
procs, fails = [], 0
def ok(msg, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + msg, flush=True)
    fails += 0 if cond else 1
def call(path, data=None, hdr=None):
    req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json", **(hdr or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")
try:
    env = dict(os.environ, ADMIN_TOKEN=token, DB=str(tmp / "jobs.db"), RESULTS=str(tmp / "results"), DOWNLOADS_DIR=str(tmp / "dl"), REPLICAS="2")
    os.makedirs(env["RESULTS"], exist_ok=True)
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(a.port)], cwd=str(proj / "server"), env=env,
                           stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    procs.append(srv)
    for _ in range(60):
        try:
            call("/api/syndromes"); break
        except Exception:
            time.sleep(1)
    else:
        raise SystemExit("server did not start; see " + str(tmp / "server.log"))
    ok("server started", True)
    spec = {"task": "offtarget", "system": "SpCas9", "guides": [{"id": "g1", "spacer": "GACGTTAGCTAGCTAGCTAA"}], "max_mismatches": 3, "genome": "hg38", "chrom": "chr21"}
    r = call("/api/jobs", [{"name": "e2e-chr21", "syndrome": "Down syndrome", "kind": "crispr", "yaml": json.dumps(spec), "engine": "crispr"}], {"X-Admin-Token": token})
    ok("job accepted", r.get("added") == 1)
    for n in (1, 2):
        home = tmp / f"home{n}"; home.mkdir()
        wenv = dict(os.environ, HOME=str(home), USERPROFILE=str(home), FOLDINGHUB_GENOME_DIR=str(genome), PYTHONIOENCODING="utf-8")
        w = subprocess.Popen([sys.executable, str(proj / "server" / "static" / "worker.py"), "--server", base, "--work", "crispr"],
                             env=wenv, stdout=open(tmp / f"worker{n}.log", "w"), stderr=subprocess.STDOUT)
        procs.append(w)
    t0 = time.time(); status = None
    while time.time() - t0 < a.timeout:
        c = sqlite3.connect(str(tmp / "jobs.db")); status = c.execute("SELECT status FROM jobs").fetchone(); c.close()
        if status and status[0] in ("done", "disputed", "failed"):
            break
        time.sleep(5)
    status = status[0] if status else None
    ok(f"job finished (status {status}) in {int(time.time() - t0)} s", status == "done")
    c = sqlite3.connect(str(tmp / "jobs.db"))
    runs = c.execute("SELECT status, worker FROM runs").fetchall(); c.close()
    ok("two independent workers each completed a run", sum(1 for s, w in runs if s == "done") >= 2 and len({w for s, w in runs}) >= 2)
    lb = call("/api/leaderboard") if True else []
    ok("points were awarded", bool(lb))
finally:
    for p in procs:
        try: p.terminate()
        except Exception: pass
    time.sleep(2)
    print(f"{'ALL PASSED' if fails == 0 else str(fails) + ' FAILED'}  (logs in {tmp})", flush=True)
sys.exit(1 if fails else 0)
