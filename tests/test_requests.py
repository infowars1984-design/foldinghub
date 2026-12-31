import os, sys, json, re, tempfile, random, pathlib
SRC="PROJECT"; d=pathlib.Path(tempfile.mkdtemp())
os.environ.update(DB=str(d/"j.db"),RESULTS=str(d/"res"),ADMIN_TOKEN="test-token-abcdefghij-1234",REPLICAS="2",REQUESTS_META=str(d/"req.json"),CAMPAIGN_META=str(d/"none.json"),DATA_LICENSE="CC-BY-4.0")
sys.path.insert(0,SRC+"/server")
from fastapi.testclient import TestClient
import discover, app as A
res=[]
def ok(n,c): print(("PASS " if c else "FAIL ")+n); res.append(bool(c))
pdb=open(SRC+"/../tests/vdata/1iep_receptorH.pdb").read() if os.path.exists(SRC+"/../tests/vdata/1iep_receptorH.pdb") else open(os.environ.get("TESTPACK","/tmp/zz/folding-hub-all/tests")+"/vdata/1iep_receptorH.pdb").read()
if "HETATM" not in pdb:
    pdb+="\n"+"\n".join("HETATM%5d  C%-2d STI A 901      %6.3f  %6.3f  %6.3f  1.00 20.00           C"%(9000+i,i,15+i*0.5,53+(i%3),15+(i%2)) for i in range(1,31))
afpdb="\n".join(l for l in pdb.splitlines() if l.startswith('ATOM'))
gen=lambda n,s:(lambda r:"".join(r.choice("ACGT") for _ in range(n)))(random.Random(s))
class FakeNet(discover.Net):
    def request(self,url,body=None,**k):
        if "/sequence/region/" in url:
            m=re.search(r":(\d+)\.\.(\d+):",url); a,b=int(m[1]),int(m[2]); return gen(b-a+1,a)
        if "files.rcsb.org" in url:
            code=url.split("/")[-1][:4]; return pdb if code=="1IEP" else pdb.replace("STI","L"+code[:2])
        if "alphafold.ebi.ac.uk/files/" in url:
            return "\n".join(l[:60]+"%6.2f"%(85.0 if int(l[22:26])%10 else 40.0)+l[66:] for l in afpdb.splitlines())
        if "uniprot" in url and url.endswith(".fasta"): return ">sp|Q9UJ55|MAGEL_HUMAN MAGE-like protein 2 OS=Homo sapiens OX=9606 GN=MAGEL2\n"+"M"+"ACDEFGHIK"*20+"\n"
        raise AssertionError(url)
    def json(self,url,body=None,**k):
        if "rest.uniprot.org/uniprotkb/search" in url:
            if "NOSUCH" in url: return {"results":[]}
            if "NOPDB" in url: return {"results":[{"primaryAccession":"P99999"}]}
            if "NOBIND" in url: return {"results":[{"primaryAccession":"P88888"}]}
            return {"results":[{"primaryAccession":"P12345"}]}
        if "alphafold.ebi.ac.uk/api/prediction/P99999" in url or "alphafold.ebi.ac.uk/api/prediction/P88888" in url:
            return [{"entryId":"AF-"+url.split("/")[-1]+"-F1","pdbUrl":"https://alphafold.ebi.ac.uk/files/AF-"+url.split("/")[-1]+"-F1-model_v4.pdb"}]
        if "/lookup/symbol/" in url:
            sym=url.split("/")[-1].split("?")[0]
            return {"display_name":sym,"seq_region_name":"15","start":25000000,"end":25004000,"strand":1,"Transcript":[{"is_canonical":1,"Exon":[{"start":25000000+i*600,"end":25000000+i*600+300} for i in range(5)]}]}
        if "search.rcsb.org" in url and ("P99999" in str(body) or "P88888" in str(body)): return {"result_set":[]}
        if "search.rcsb.org" in url: return {"result_set":[{"identifier":x} for x in ("1IEP","2AAA","3BBB","4CCC","5DDD","6EEE","7FFF")]}
        if "chemcomp" in url: return {"rcsb_chem_comp_descriptor":{"smiles":"CN1CCN(Cc2ccc(cc2)C(=O)Nc2ccc(C)c(Nc3nccc(n3)-c3cccnc3)c2)CC1"+"C"*(hash(url)%5)}}
        if "target.json" in url and "P88888" in url: return {"targets":[]}
        if "target.json" in url: return {"targets":[{"target_chembl_id":"CHEMBL1"}]}
        if "activity.json" in url: return {"activities":[{"canonical_smiles":"CC(C)Cc1ccc(cc1)C(C)C(=O)N"+"C"*i+"c1ccccc1","molecule_chembl_id":f"CHEMBL9{i}"} for i in range(12)]}
        if "chembl" in url:
            off=int(url.split("offset=")[1]); ms=[{"pref_name":f"Drug{off+i}","molecule_chembl_id":f"CHEMBL{off+i}","molecule_structures":{"canonical_smiles":"C"*(3+(off+i)%7)+"N"+"C"*((off+i)//7%9+1)+"O"}} for i in range(500)]
            return {"molecules":ms,"page_meta":{"next":"x" if off<1500 else None}}
        raise AssertionError(url)
discover.Net=FakeNet
class _C(TestClient):
    def request(self,*a,**k):
        A.HITS.clear(); return super().request(*a,**k)
c=_C(A.app); H={"X-Admin-Token":"test-token-abcdefghij-1234"}
syn=c.get("/api/syndromes").json(); S=syn[0]["name"] if syn else ""
ok("syndrome list available", bool(S))
def post(**k):
    b=dict(syndrome=S,gene="MAGEL2",task="guides",region="promoter"); b.update(k); return c.post("/api/requests",json=b)
r=post(); ok("request accepted", r.status_code==200 and r.json()["id"]==1)
ok("duplicate pending refused", post().status_code==409)
ok("bad gene refused", post(gene="MAGEL2; DROP").status_code==400 and post(gene="").status_code==400)
ok("bad task / region / syndrome refused", post(task="x").status_code==400 and post(region="x",gene="A1").status_code==400 and post(syndrome="Nope",gene="A2").status_code==400)
ok("note too long refused", post(gene="A3",note="x"*1001).status_code==400)
ok("status shows pending", c.get("/api/requests/1").json()["status"]=="pending")
ok("status for missing id is 404", c.get("/api/requests/99").status_code==404)
ok("public status hides contact/note", "contact" not in c.get("/api/requests/1").json())
ok("admin list needs token", c.get("/api/admin/requests").status_code==401 and c.post("/api/admin/requests/1/approve").status_code==401)
ok("admin refused through the public tunnel headers", c.get("/api/admin/requests",headers={**H,"cf-connecting-ip":"1.2.3.4"}).status_code in (401,403))
lst=c.get("/api/admin/requests",headers=H).json(); ok("admin list shows contact fields", lst and "contact" in lst[0])
a=c.post("/api/admin/requests/1/approve",headers=H); print(a.status_code,a.text[:200])
ok("approve guides", a.status_code==200)
st=c.get("/api/requests/1").json(); ok("status approved with summary key", st["status"]=="approved" and st["summary_key"]=="req1-guides" and st["jobs"]>=24)
ok("cannot approve twice", c.post("/api/admin/requests/1/approve",headers=H).status_code==404)
sm=c.get("/api/summary/req1-guides"); ok("summary page data exists", sm.status_code==200 and sm.json()["kind"]=="crispr" and sm.json()["jobs"]["total"]>=24)
ok("summary uses request sources, license shown", sm.json()["sources"] and sm.json()["license"]=="CC-BY-4.0")
ok("listed in summaries", any(t["key"]=="req1-guides" for t in c.get("/api/summaries").json()["targets"]))
j=c.get("/get/summary/req1-guides?format=jobs"); jj=j.json()
ok("job definitions export", j.status_code==200 and len(jj["jobs"])>=24 and jj["jobs"][0]["spec"]["guides"])
ok("site info has license/date", c.get("/api/site").json()["license"]=="CC-BY-4.0")
# docking
post(gene="ABL1",task="dock"); a=c.post("/api/admin/requests/2/approve",headers=H); print(a.text[:200])
ok("approve docking", a.status_code==200 and c.get("/api/requests/2").json()["summary_key"]=="req2-docking")
jd0=c.get("/get/summary/req2-docking?format=jobs").json()["jobs"]
sd=c.get("/api/summary/req2-docking").json(); ok("docking summary has controls", sd["kind"]=="docking" and sd["jobs"]["total"]>=5 and "neg_" in str(jd0))
jd=c.get("/get/summary/req2-docking?format=jobs").json(); ok("docking export includes receptor text", "receptor_pdb_text" in jd["jobs"][0]["spec"] and jd["jobs"][0]["spec"]["receptor_pdb_text"])
# fold
post(gene="NDN",task="fold"); a=c.post("/api/admin/requests/3/approve",headers=H); print(a.text[:200])
ok("approve fold queues a boltz job", a.status_code==200 and A.db().execute("SELECT COUNT(*) FROM jobs WHERE engine='boltz' AND batch='fold-req3'").fetchone()[0]==1)
# AlphaFold fallback
post(gene="NOPDB",task="dock"); a=c.post("/api/admin/requests/4/approve",headers=H); print(a.text[:260])
ok("docking falls back to AlphaFold Database", a.status_code==200 and "AlphaFold" in a.json()["message"])
sa=c.get("/api/summary/req4-docking").json()
ok("predicted-structure summary says so and warns", any("AlphaFold" in x for x in sa["what_was_run"]) and any("PREDICTED" in x for x in sa["trust"]) and any("AlphaFold" in x["name"] for x in sa["sources"]))
ja=c.get("/get/summary/req4-docking?format=jobs").json()["jobs"][0]["spec"]
ok("low-confidence residues were dropped from the receptor", 0 < ja["receptor_pdb_text"].count(" CA ") < afpdb.count(" CA "))
post(gene="NOBIND",task="dock"); a=c.post("/api/admin/requests/5/approve",headers=H)
ok("no structure and no known binders is refused clearly", a.status_code==400 and "controls" in a.text)
# unknown gene -> error status, not crash
post(gene="NOSUCH",task="dock"); a=c.post("/api/admin/requests/6/approve",headers=H)
ok("unknown gene gives a clear error and error status", a.status_code==400 and c.get("/api/requests/6").json()["status"]=="error" and "UniProt" in c.get("/api/requests/6").json()["message"])
# reject
post(gene="SNRPN"); ok("decline works", c.post("/api/admin/requests/7/reject",headers=H,json={"message":"Out of scope"}).status_code==200 and c.get("/api/requests/7").json()["status"]=="declined")
ok("pages are served", all(c.get(f"/{p}.html").status_code==200 for p in ("request","about","admin-requests","summary")))

# ---- bulk starter-set: wording says so and does not claim a researcher asked
b=c.post("/api/requests",json={"syndrome":"Prader-Willi syndrome","gene":"NDN","task":"guides","region":"exons","note":"[bulk] starter set"}).json()["id"]
ok("bulk approve", c.post(f"/api/admin/requests/{b}/approve",headers=H).status_code==200)
sm=c.get("/api/summaries").json()["targets"]; bt=[t for t in sm if t["key"]==f"req{b}-guides"][0]
ok("bulk title has no 'requested'", "requested" not in bt["title"] and "NDN" in bt["title"])
ok("bulk why says starter set", "starter set" in c.get(f"/api/summary/req{b}-guides").json()["why"] and "Requested by a researcher" not in c.get(f"/api/summary/req{b}-guides").json()["why"])
print(sum(res),"/",len(res)); sys.exit(0 if all(res) else 1)
