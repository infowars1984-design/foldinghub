#!/usr/bin/env python3
"""Starter set for every listed condition: one CRISPR off-target check per gene (first 3 exons, 20 guides, SpCas9), public data only.

Run on the server PC while the server is running (needs the internet for Ensembl). Each gene goes through the same request-and-approve
path a researcher's request uses, so it shows up as its own summary page. Safe to stop and run again: it remembers what it queued.

  python all_conditions.py --plan        list what would be queued, queue nothing
  python all_conditions.py               queue everything not yet queued
  options: --server URL  --env PATH  --max N (stop after N genes)  --state PATH

Genes already covered by the Prader-Willi / Schaaf-Yang campaign (SNRPN, SNORD116, MAGEL2, SMCHD1, ZNF274) are skipped. A gene that appears under
several conditions is queued once, under the first condition. The gene lists have not been reviewed by a geneticist yet."""
import re, sys, csv, json, time, argparse, pathlib, urllib.request, urllib.error

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
GENE_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,14}")
SKIP = {"SNRPN", "SNORD116", "MAGEL2", "SMCHD1", "ZNF274"}

def plan(csv_path):
    seen, out = set(SKIP), []
    for r in csv.DictReader(open(csv_path, encoding="utf-8")):
        for g in (x.strip().upper() for x in (r.get("genes") or "").split(";")):
            if g and GENE_RE.fullmatch(g) and g not in seen:
                seen.add(g); out.append((r["name"], g))
    return out

def call(base, path, payload=None, token=None):
    h = {"Content-Type": "application/json", "User-Agent": "FoldingHub-allconditions/1.0"}
    if token: h["X-Admin-Token"] = token
    req = urllib.request.Request(base + path, data=json.dumps(payload).encode() if payload is not None else None, headers=h, method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=300) as r: return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {e.read().decode('utf-8', 'replace')[:200]}")

def token(env):
    for ln in pathlib.Path(env).read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="): return ln.split("=", 1)[1].strip().strip('"')
    raise SystemExit("ADMIN_TOKEN not found in " + str(env))

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--plan", action="store_true"); ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--env", default=str(ROOT / ".env")); ap.add_argument("--max", type=int, default=0)
    ap.add_argument("--state", default=str(ROOT / "campaign" / "all-conditions-state.json")); a = ap.parse_args()
    items = plan(ROOT / "data" / "syndromes.csv")
    print(f"{len(items)} genes across {len({c for c, _ in items})} conditions (about {len(items) * 24} jobs, each run by two workers)")
    if a.plan:
        for c, g in items: print(f"  {c}: {g}")
        return
    sp = pathlib.Path(a.state); sp.parent.mkdir(parents=True, exist_ok=True)
    st = json.loads(sp.read_text()) if sp.exists() else {"done": {}, "failed": {}}
    tok = token(a.env); n = 0
    for cond, gene in items:
        if gene in st["done"]: continue
        if a.max and n >= a.max: break
        n += 1
        try:
            rid = call(a.server, "/api/requests", {"syndrome": cond, "gene": gene, "task": "guides", "region": "exons", "contact": "", "note": "[bulk] starter set for every listed condition"})["id"]
            res = call(a.server, f"/api/admin/requests/{rid}/approve", {}, tok)
            st["done"][gene] = {"condition": cond, "request": rid, "message": res.get("message", "")}; st["failed"].pop(gene, None)
            print(f"[{n}] {gene} ({cond}): {res.get('message', '')[:100]}", flush=True)
        except Exception as e:
            st["failed"][gene] = {"condition": cond, "error": str(e)[:200]}
            print(f"[{n}] {gene} ({cond}): SKIPPED {str(e)[:160]}", flush=True)
        sp.write_text(json.dumps(st, indent=1)); time.sleep(2.2)          # stays under the request rate limit
    print(f"queued so far: {len(st['done'])} genes, skipped: {len(st['failed'])}")
    for g, v in st["failed"].items(): print(f"  skipped {g} ({v['condition']}): {v['error']}")

if __name__ == "__main__":
    main()
