import os, sys, json, re, tempfile, pathlib, zipfile, io
SRC="PROJECT"; d=pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d/"j.db"),RESULTS=str(d/"res"),ADMIN_TOKEN="test-token-abcdefghij-1234",REPLICAS="2",REQUESTS_META=str(d/"req.json"),CAMPAIGN_META=str(d/"none.json"))
sys.path.insert(0,SRC+"/server")
from fastapi.testclient import TestClient
import discover, structure as ST, analysis, app as A
res=[]
def ok(n,c): print(("PASS " if c else "FAIL ")+n); res.append(bool(c))
pack=os.environ.get("TESTPACK","/tmp/zz/folding-hub-all/tests")
raw=open(pack+"/vdata/1iep_receptorH.pdb").read()
atoms=[l for l in raw.splitlines() if l.startswith("ATOM") and l[21]=="A"]
# renumber residues 1..N and set pLDDT: 1-30 very low, 31-120 very high, 121-135 low, 136-N confident
keys=[]
for l in atoms:
    k=l[22:27]
    if l[12:16].strip()=="CA" and k not in keys: keys.append(k)
N=min(len(keys),260); idx={k:i+1 for i,k in enumerate(keys)}
def b(i): return 35.0 if i<=30 else 95.0 if i<=120 else 60.0 if i<=135 else 80.0
af=[]
for l in atoms:
    if l[22:27] not in idx or l[76:78].strip()=="H": continue
    i=idx[l[22:27]]
    if i>N: continue
    af.append(l[:22]+"%4d "%i+l[27:60]+"%6.2f"%b(i)+l[66:])
afpdb="\n".join(af)+"\nEND\n"
seq,ca,pl=ST.parse_model(afpdb)
ok("parse_model reads residues, CA and pLDDT", len(seq)==N and len(ca)==N and pl[0]==35.0 and pl[50]==95.0)
desc=ST.describe(seq,pl)
ok("describe finds the folded and disordered regions", desc["domains"] and len(desc["domains"])==2 and desc["domains"][0]["start"]==31 and desc["domains"][0]["end"]==120 and desc["domains"][1]["end"]==N and desc["disordered"][0]["end"]==30)
ok("region merge: gap of 4 bridged, gap of 15 not", len(ST._runs([True]*40+[False]*4+[True]*40,30,5))==1 and len(ST._runs([True]*40+[False]*15+[True]*40,30,5))==2)
ok("levels", ST.level(95)=="very high" and ST.level(75)=="confident" and ST.level(55)=="low" and ST.level(10)=="very low")
ref=seq[59]
m=ST.map_change(f"{ref}60W",seq,pl,ca,desc); ok("substitution in folded region", m["region"]=="folded" and m["plddt"]==95.0 and m["burial"] and "Residue 60" in m["note"])
m=ST.map_change(f"{seq[4]}5A",seq,pl,ca,desc); ok("substitution in disordered region", m["region"]=="disordered" and "unreliable" in m["note"])
ok("wrong reference letter refused", "error" in ST.map_change("W60R" if seq[59]!="W" else "A60R",seq,pl,ca,desc))
ok("position outside protein refused", "error" in ST.map_change("A9999C",seq,pl,ca,desc))
m=ST.map_change("trunc:100",seq,pl,ca,desc); ok("truncation reports lost confident residues", m["kind"]=="truncation" and m["confident_residues_lost"]>0)
m=ST.map_change(f"{seq[199]}200*",seq,pl,ca,desc); ok("stop gained explained", m["kind"]=="stop" and "ends the protein" in m["note"])
ok("nonsense change refused", "error" in ST.map_change("banana",seq,pl,ca,desc))
ic=ST.input_check(seq,seq); ok("input check identical", ic["ok"] and "identical" in ic["verdict"])
ic=ST.input_check(seq[:100],seq); ok("input check truncation", ic["ok"] and "prefix" in ic["verdict"])
mut=seq[:49]+("A" if seq[49]!="A" else "G")+seq[50:]; ic=ST.input_check(mut,seq); ok("input check point change", ic["ok"] and ic["differences_at"]==[50])
ic=ST.input_check("M"+"ACDEFGHIK"*30,seq); ok("input check wrong protein", not ic["ok"] and "does not match" in ic["verdict"])
import numpy as np
job={i+1:(ca[i][0],ca[i][1],ca[i][2],80.0) for i in range(N)}
r=ST.compare_structures(job,ca,pl,desc,analysis.kabsch); ok("identical structures: rmsd ~0, agree", r["rmsd_A"]<0.05 and r["verdict"]=="agree")
# rotated and shifted copy still agrees
th=0.7; R=np.array([[np.cos(th),-np.sin(th),0],[np.sin(th),np.cos(th),0],[0,0,1]]); job2={i+1:tuple(np.array(ca[i])@R.T+[10,-5,3])+(80.0,) for i in range(N)}
r=ST.compare_structures(job2,ca,pl,desc,analysis.kabsch); ok("rotated copy agrees", r["rmsd_A"]<0.05)
# bend: second half displaced -> global disagree but domain fits are fine only if domains split; just require a clearly worse value
job3={i+1:(ca[i][0]+(25 if i>N//2 else 0),ca[i][1],ca[i][2],80.0) for i in range(N)}
r=ST.compare_structures(job3,ca,pl,desc,analysis.kabsch); ok("displaced half is not called agree", r["verdict"]!="agree" and r["rmsd_A"]>4)
ok("too few residues handled", ST.compare_structures({1:(0,0,0,0)},ca,pl,desc,analysis.kabsch)["status"].startswith("too few"))
# ---- endpoints with fake network
class FakeNet(discover.Net):
    def request(self,url,body=None,**k):
        if "alphafold.ebi.ac.uk/files/" in url: return afpdb
        raise AssertionError(url)
    def json(self,url,body=None,**k):
        if "rest.uniprot.org/uniprotkb/search" in url:
            if "NOSUCH" in url: return {"results":[]}
            if "NOAF" in url: return {"results":[{"primaryAccession":"P00001"}]}
            return {"results":[{"primaryAccession":"P12345"}]}
        if "api/prediction/P12345" in url: return [{"entryId":"AF-P12345-F1","pdbUrl":"https://alphafold.ebi.ac.uk/files/AF-P12345-F1-model_v4.pdb"}]
        if "api/prediction/P00001" in url: raise RuntimeError("404")
        raise AssertionError(url)
discover.Net=FakeNet
class _C(TestClient):
    def request(self,*a,**k): A.HITS.clear(); return super().request(*a,**k)
c=_C(A.app)
r=c.get("/api/structure/ABL1"); j=r.json(); ok("structure endpoint", r.status_code==200 and j["entry"]=="AF-P12345-F1" and len(j["ca"])==N and j["summary"]["domains"])
ok("second call served from cache", c.get("/api/structure/ABL1").status_code==200 and os.path.exists(os.path.join(A.AFDB_DIR,"P12345.pdb")))
ok("bad gene refused", c.get("/api/structure/AB%3BC").status_code in (400,404) and c.get("/api/structure/WAYTOOLONGGENESYMBOL1").status_code==400)
ok("unknown gene is 404", c.get("/api/structure/NOSUCH").status_code==404)
r=c.get("/api/structure/NOAF"); ok("gene without a model is 404 with a reason", r.status_code==404 and "no model" in r.text)
v=c.get("/api/structure/ABL1/variants",params={"changes":f"{ref}60W, trunc:100, bad"}).json()
ok("variants endpoint", len(v["results"])==3 and v["results"][0].get("region")=="folded" and "error" in v["results"][2] and "disease" in v["caution"])
ok("pdb download", c.get("/get/structure/ABL1.pdb").status_code==200 and b"ATOM" in c.get("/get/structure/ABL1.pdb").content)
p=c.get("/api/structure/ABL1/pocket").json(); ok("pocket endpoint finds a cavity and caches it", p.get("found") and len(p["center"])==3 and "guess" in p["note"])
ok("pocket cached in the entry", c.get("/api/structure/ABL1").json()["pocket"]["found"])
# job check: make a boltz job and a finished result
cx=A.db(); import yaml
y=A.build_yaml([seq]); A.insert_jobs(cx,[("ABL1 test","Prader-Willi syndrome","ABL1","fold",y,5)],"admin","boltz","t1",None)
jid=cx.execute("SELECT id FROM jobs WHERE batch='t1'").fetchone()[0]
o=c.get(f"/api/jobs/{jid}/afdb-check").json(); ok("job check without result", o["input_check"]["ok"] and o["comparison"]["status"]=="no verified result yet")
zp=d/"r.zip"
with zipfile.ZipFile(zp,"w") as z: z.writestr("x_model_0.pdb",afpdb)
cx.execute("UPDATE jobs SET status='done', result=? WHERE id=?",(str(zp),jid))
o=c.get(f"/api/jobs/{jid}/afdb-check").json(); ok("job check with result agrees with itself", o["comparison"]["status"]=="compared" and o["comparison"]["verdict"]=="agree")
A.insert_jobs(cx,[("odd","Prader-Willi syndrome","ABL1","fold",A.build_yaml(["M"+"ACDEFGHIK"*30]),5)],"admin","boltz","t2",None)
j2=cx.execute("SELECT id FROM jobs WHERE batch='t2'").fetchone()[0]
o=c.get(f"/api/jobs/{j2}/afdb-check").json(); ok("job with wrong sequence is flagged", not o["input_check"]["ok"])
ok("non-fold job refused", c.get("/api/jobs/99999/afdb-check").status_code==404)
ok("structure page served", c.get("/structure.html").status_code==200)
print(sum(res),"/",len(res)); sys.exit(0 if all(res) else 1)
