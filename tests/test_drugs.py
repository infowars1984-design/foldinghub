import os, sys, tempfile
PROJECT = "/tmp/zz/folding-hub-all/source"
sys.path[:0] = [PROJECT + "/server"]
t = tempfile.mkdtemp(); os.environ["DB"] = t + "/jobs.db"; os.environ["DRUGS_FILE"] = t + "/drugs.json"; os.environ["ADMIN_TOKEN"] = "tok"
import drugs
ok = bad = 0
def chk(n, c):
    global ok, bad
    if c: ok += 1
    else: bad += 1; print("FAIL", n)
class FakeNet:
    def json(self, url, **k):
        off = int(url.split("offset=")[1])
        if off >= 1000: return {"molecules": [], "page_meta": {"next": None}}
        ms = [{"molecule_chembl_id": f"CHEMBL{off+i}", "pref_name": f"drug {off+i}" if i % 7 else None,
               "molecule_structures": {"canonical_smiles": "CC(=O)Oc1ccccc1C(=O)O" if i % 11 else None},
               "molecule_properties": {"full_mwt": "180.16"}, "first_approval": 1950, "molecule_type": "Small molecule"} for i in range(500)]
        return {"molecules": ms, "page_meta": {"next": "x"}}
rows = drugs.fetch(FakeNet(), log=lambda m: None)
chk("fetched", 800 < len(rows) < 1000); chk("no dup", len({r["chembl_id"] for r in rows}) == len(rows))
chk("unnamed falls back to id", any(r["name"].startswith("CHEMBL") for r in rows)); chk("weight", rows[0]["mol_weight"] == 180.16)
drugs.save(t + "/d.json", rows); d = drugs.load(t + "/d.json")
chk("roundtrip", len(d["drugs"]) == len(rows) and "CC BY-SA" in d["license"] and d["fetched"])
chk("missing file ok", drugs.load(t + "/nope.json")["drugs"] == [])
n, hit = drugs.search(rows, "DRUG 3", 5); chk("search case-insens", n > 0 and len(hit) <= 5 and all("drug 3" in h["name"].lower() for h in hit))
chk("search by id", drugs.search(rows, "chembl5")[0] >= 1); chk("limit cap", len(drugs.search(rows, "", 9999)[1]) == 200)
chk("csv header", drugs.to_csv(rows[:2]).startswith("chembl_id,name,smiles"))
chk("ligands", len(drugs.as_ligands(rows, 10).splitlines()) == 10 and "," in drugs.as_ligands(rows, 1))
class FailNet:
    def json(self, *a, **k): return {"molecules": []}
try: drugs.fetch(FailNet(), log=lambda m: None); chk("empty raises", False)
except ValueError: chk("empty raises", True)
from fastapi.testclient import TestClient
import app as A
cl = TestClient(A.app)
r = cl.get("/api/drugs").json(); chk("empty api", r["total"] == 0 and "ChEMBL" in r["credit"])
drugs.save(os.environ["DRUGS_FILE"], rows)
r = cl.get("/api/drugs?q=chembl5&limit=3").json(); chk("api search", r["total"] == len(rows) and r["matches"] >= 1 and r["license"] == "CC BY-SA 3.0")
c = cl.get("/get/drugs.csv"); chk("csv credit", c.status_code == 200 and c.text.startswith("# Drug records come from ChEMBL"))
chk("smi", cl.get("/get/drugs.smi").text.count("\n") > 100)
chk("page", cl.get("/drugs.html").status_code == 200)
chk("refresh needs admin", cl.post("/api/admin/drugs/refresh").status_code in (401, 403))
chk("refresh refused via tunnel", cl.post("/api/admin/drugs/refresh", headers={"x-admin-token": "tok", "cf-connecting-ip": "1.2.3.4"}).status_code in (401, 403))
print(f"{ok} passed, {bad} failed"); sys.exit(1 if bad else 0)
