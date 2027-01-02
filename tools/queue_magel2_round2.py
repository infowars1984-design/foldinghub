#!/usr/bin/env python3
"""MAGEL2 round 2 (public sequences only). Fixes round 1: the published MAGEL2-USP7 contact is MAGEL2 residues 968-980 (PDB 12ZJ, a
USP7 TRAF domain with a MAGEL2 peptide; MAGEL2 USP7-binding site ~949-1004). Round 1 used MAGEL2 1000-1249 and truncations before 949,
which do not contain it, so its low USP7 scores said nothing about whether they bind.
Job 1 is a VALIDATION of the crystal structure 12ZJ. Jobs 2 and 7 are expected-negative controls.
Run on the server PC. Reads ADMIN_TOKEN from .env (never printed). Skips jobs already queued."""
import json, csv, sys, pathlib, urllib.request
HERE = pathlib.Path(__file__).resolve().parent
SERVER, BATCH = "http://localhost:8000", "magel2-round2-20270102"
CSV = next(p for p in (HERE / "data" / "magel2_constructs.csv", HERE.parent / "data" / "magel2_constructs.csv") if p.exists())
S = {r["id"]: r["sequence"] for r in csv.DictReader(open(CSV, encoding="utf-8"))}
M = S["MAGEL2_1-1019"] + S["MAGEL2_MAGE_1000-1249"][20:]
assert len(M) == 1249 and M[967:980] == "SAWEGPSTSRALG"
TRAF = "GDTSWRSEATFQFTVERFSRLSESVLSPPCFVRNLPWKIMVMPRFYPDRPHQKSVGFFLQCNAESDSTSWSCHAQAVLKIINYRDDEKSFSRRISHLFFHKENDWGFSNFMAWSEVTDPEKGFIDDDKVTFEVFVQADAPHGVAW"   # PDB 12ZJ chain A (USP7 TRAF domain)
PEP = M[967:980]
JOBS = [
 ("val12ZJ_USP7TRAF_MAGEL2pep968-980", TRAF, PEP, 6),
 ("neg_USP7TRAF_reversedpep", TRAF, PEP[::-1], 5),
 ("USP7TRAF_MAGEL2_949-1004", TRAF, M[948:1004], 6),
 ("USP7MATH53-208_MAGEL2_949-1004", S["USP7_MATH_53-208"], M[948:1004], 5),
 ("USP7_1-560_MAGEL2_949-1004", S["USP7_1-560"], M[948:1004], 5),
 ("USP7TRAF_MAGEL2_900-1100", TRAF, M[899:1100], 5),
 ("neg_USP7TRAF_MAGEL2_MHD1020-1219", TRAF, M[1019:1219], 5),
 ("TRIM27_1-240_MAGEL2_1000-1249", S["TRIM27_full"][:240], M[999:1249], 5),
]
def token():
    env = next((e for e in (HERE / ".env", HERE.parent / ".env") if e.exists()), HERE / ".env")
    for ln in env.read_text(encoding="utf-8").splitlines():
        if ln.startswith("ADMIN_TOKEN="):
            return ln.split("=", 1)[1].strip().strip('"')
    sys.exit("ADMIN_TOKEN not found in .env")
def yml(a, b):
    return "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: %s\n- protein:\n    id: B\n    sequence: %s\n" % (a, b)
def main():
    jobs = []
    for name, a, b, prio in JOBS:
        assert a.isalpha() and a.isupper() and b.isalpha() and b.isupper() and len(a) + len(b) <= 1000, name
        jobs.append({"name": "m2r2_" + name, "syndrome": "Schaaf-Yang syndrome", "gene": "MAGEL2", "kind": "complex", "yaml": yml(a, b), "priority": prio, "engine": "boltz", "batch": BATCH})
        print(f"  m2r2_{name:40s} {len(a)}+{len(b)} = {len(a)+len(b)} residues  priority {prio}")
    r = urllib.request.urlopen(urllib.request.Request(SERVER + "/api/jobs?q=m2r2_&limit=200", headers={"User-Agent": "fh-magel2"}), timeout=60)
    have = {j["name"] for j in json.loads(r.read())["jobs"]}
    new = [j for j in jobs if j["name"] not in have]
    print("already queued:", len(jobs) - len(new), "  to add:", len(new))
    if not new:
        return
    req = urllib.request.Request(SERVER + "/api/jobs", data=json.dumps(new).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "fh-magel2", "X-Admin-Token": token()})
    print("result:", urllib.request.urlopen(req, timeout=120).read().decode())
main()
