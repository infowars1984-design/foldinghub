#!/usr/bin/env python3
"""Repeat a finished CRISPR batch with the weaker NAG and NGA PAMs counted too.
  python altpam_campaign.py --queue      copy every CRISPR job of the source batch into a new batch with alt_pams switched on
  python altpam_campaign.py --analyze    rank the new batch (whatever has finished) and save pws-ranked-guides-altpam.csv
Only helpers updated to the version that understands alt_pams will pick these jobs up; older helpers are never given them.
Needs the local server, and the admin token from ..\\.env. Uses public guide sequences only."""
import sys, json, sqlite3, argparse, pathlib, urllib.request as U

def token(env):
    for ln in pathlib.Path(env).read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"')
    raise SystemExit("ADMIN_TOKEN not found in " + str(env))

def call(server, tok, path, payload=None):
    req = U.Request(server + path, data=None if payload is None else json.dumps(payload).encode(), headers={"x-admin-token": tok, "content-type": "application/json"})
    return json.load(U.urlopen(req, timeout=600))

def build(db, src, new):
    """src is one batch name, or ALL for every SpCas9 CRISPR job outside the alt-PAM batches that has no alt-PAM twin yet."""
    c = sqlite3.connect("file:" + pathlib.Path(db).as_posix() + "?mode=ro", uri=True); c.row_factory = sqlite3.Row
    have = set()
    for r in c.execute("SELECT name,gene,yaml FROM jobs WHERE engine='crispr' AND caps='altpam'"):
        have.add((r["name"], r["gene"], json.dumps({k: v for k, v in json.loads(r["yaml"]).items() if k != "alt_pams"}, sort_keys=True)))
    if src == "ALL":
        q, args = "SELECT name,syndrome,gene,kind,yaml FROM jobs WHERE engine='crispr' AND COALESCE(caps,'')='' ORDER BY id", ()
    else:
        q, args = "SELECT name,syndrome,gene,kind,yaml FROM jobs WHERE batch=? AND engine='crispr' ORDER BY id", (src,)
    jobs = []
    for r in c.execute(q, args):
        spec = json.loads(r["yaml"])
        if spec.get("system") != "SpCas9" or spec.get("alt_pams"):
            continue
        key = (r["name"], r["gene"], json.dumps(spec, sort_keys=True))
        if key in have:
            continue
        have.add(key)
        spec["alt_pams"] = True
        jobs.append({"name": r["name"], "syndrome": r["syndrome"], "gene": r["gene"], "kind": r["kind"], "yaml": json.dumps(spec, separators=(",", ":")),
                     "priority": 1, "engine": "crispr", "batch": new, "on_done": "rank_guides"})
    return jobs

def main():
    here = pathlib.Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", action="store_true"); ap.add_argument("--analyze", action="store_true")
    ap.add_argument("--src", default="pws-20261231-crispr", help="a batch name, or ALL"); ap.add_argument("--new", default="pws-20261231-altpam")
    ap.add_argument("--server", default="http://localhost:8000"); ap.add_argument("--env", default=str(here / ".env"))
    ap.add_argument("--db", default=str(here / "server" / "data" / "jobs.db")); ap.add_argument("--out", default=str(here / "pws-ranked-guides-altpam.csv"))
    a = ap.parse_args()
    if a.queue:
        jobs = build(a.db, a.src, a.new)
        print(len(jobs), "jobs to queue in batch", a.new)
        if not jobs: return
        tok = token(a.env)
        for i in range(0, len(jobs), 100):
            print(call(a.server, tok, "/api/jobs", jobs[i:i + 100]))
    elif a.analyze:
        tok = token(a.env)
        print(call(a.server, tok, "/api/admin/analyze", {"batch": a.new, "analyzer": "rank_guides"}))
        an = [x for x in call(a.server, tok, "/api/analyses") if x["batch"] == a.new][0]
        print(an["status"], json.dumps(an["summary"])[:500])
        open(a.out, "wb").write(U.urlopen(U.Request(a.server + "/get/analysis/%d" % an["id"]), timeout=600).read()); print("saved", a.out)
    else:
        ap.print_help()

if __name__ == "__main__":
    main()
