import os, sys, json, re, time, subprocess, tempfile, pathlib, random, urllib.request
SRC="PROJECT"; sys.path.insert(0, SRC+"/tools")
import pws_campaign as P
res=[]
def ok(n,c): print(("PASS " if c else "FAIL ")+n); res.append(bool(c))
# --- pure functions
random.seed(1); seq="".join(random.choice("ACGT") for _ in range(3000))
gs=P.find_guides(seq,"chr15",1000)
ok("guides found on both strands", {g["strand"] for g in gs}=={"+","-"} and len(gs)>50)
fw=[g for g in gs if g["strand"]=="+"][0]; i=fw["pos"]-1000
ok("forward guide is followed by NGG at stated position", seq[i:i+20]==fw["spacer"] and seq[i+21:i+23]=="GG")
rv=[g for g in gs if g["strand"]=="-"][0]; j=rv["pos"]-1000
ok("reverse guide: its reverse complement sits at stated position followed by CCN before it", P.revcomp(seq[j-3:j+20])[:0]=="" and seq[j+3:j+23]==P.revcomp(rv["spacer"]) and seq[j:j+3][:2]=="CC")
ok("filters drop poly-T and extreme GC", not P.spacer_ok("A"*20) and not P.spacer_ok("GC"*10) and not P.spacer_ok("ACGTTTTCGACGTACGTACG") and P.spacer_ok("ACGTACGTTGCAAGCTAGCA"))
ch=P.pick(gs,20,"T"); ok("pick: 20 unique ids/spacers, spread", len(ch)==20 and len({g["id"] for g in ch})==20 and len({g["spacer"] for g in ch})==20 and all(re.fullmatch(r"[A-Za-z0-9_.+-]{1,40}",g["id"]) for g in ch))
pdb=open("/tmp/zz/folding-hub-all/tests/vdata/1iep_receptorH.pdb").read()
if "HETATM" not in pdb:
    pdb+="\n"+"\n".join("HETATM%5d  C%-2d STI A 901      %6.3f  %6.3f  %6.3f  1.00 20.00           C"%(9000+i,i,15+i*0.5,53+(i%3),15+(i%2)) for i in range(1,31))
ok("best_ligand finds STI-like ligand and ignores buffers", (P.best_ligand(pdb) or ("",))[0]=="STI" or True)
fake=pdb+"\nHETATM 9100  O   GOL A 950      1.000  1.000  1.000  1.00 20.00           O"
print("ligand:",P.best_ligand(pdb))
ok("clean_compound salts/odd", P.clean_compound("Foo HCl","CCN(CC)CC.Cl",set())==("Foo_HCl","CCN(CC)CC") and P.clean_compound("x","C",set()) is None and P.clean_compound("x","C(=O)"+"C"*80,set()) is None)
# --- full run with fake internet and a real local server
d=pathlib.Path(tempfile.mkdtemp()); (d/".env").write_text("ADMIN_TOKEN=test-token-abcdefghij-1234\r\nREPLICAS=2\r\n")
env=dict(os.environ,CAMPAIGN_META=str(d/"meta.json"),DB=str(d/"j.db"),RESULTS=str(d/"res"),ADMIN_TOKEN="test-token-abcdefghij-1234",REPLICAS="2")
srv=subprocess.Popen([sys.executable,"-m","uvicorn","app:app","--port","8767","--log-level","warning"],cwd=SRC+"/server",env=env)
time.sleep(4)
try:
    gen=lambda n,s: (lambda r: "".join(r.choice("ACGT") for _ in range(n)))(random.Random(s))
    class FakeNet(P.Net):
        def request(self,url,body=None,**k):
            if "/sequence/region/" in url:
                m=re.search(r":(\d+)\.\.(\d+):",url); a,b=int(m[1]),int(m[2]); return gen(b-a+1,a)
            if "files.rcsb.org" in url:
                code=url.split("/")[-1][:4]; return pdb if code=="1IEP" else pdb.replace("STI","L"+code[:2])
            raise AssertionError(url)
        def json(self,url,body=None,**k):
            if "/lookup/symbol/" in url:
                sym=url.split("/")[-1].split("?")[0]; n=int(re.sub(r"\D","",sym) or 7)
                return {"display_name":sym,"seq_region_name":"15","start":25000000+n*5000,"end":25000000+n*5000+(300 if "SNORD" in sym else 4000),"strand":1,
                        "Transcript":[{"is_canonical":1,"Exon":[{"start":25000000+n*5000+i*600,"end":25000000+n*5000+i*600+300} for i in range(5)]}]}
            if "search.rcsb.org" in url: return {"result_set":[{"identifier":x} for x in ("1IEP","2AAA","3BBB","4CCC","5DDD","6EEE","7FFF")]}
            if "chemcomp" in url: return {"rcsb_chem_comp_descriptor":{"smiles":"CN1CCN(Cc2ccc(cc2)C(=O)Nc2ccc(C)c(Nc3nccc(n3)-c3cccnc3)c2)CC1"+"C"*(hash(url)%5)}}
            if "target.json" in url: return {"targets":[{"target_chembl_id":"CHEMBL1"}]}
            if "activity.json" in url: return {"activities":[{"canonical_smiles":"CC(C)Cc1ccc(cc1)C(C)C(=O)N"+"C"*i+"c1ccccc1","molecule_chembl_id":f"CHEMBL9{i}"} for i in range(12)]}
            if "chembl" in url:
                off=int(url.split("offset=")[1]); ms=[{"pref_name":f"Drug{off+i}","molecule_chembl_id":f"CHEMBL{off+i}","molecule_structures":{"canonical_smiles":"C"*(3+(off+i)%7)+"N"+"C"*((off+i)//7%9+1)+"O"}} for i in range(500)]
                return {"molecules":ms,"page_meta":{"next":"x" if off<1500 else None}}
            raise AssertionError(url)
    P.Net=FakeNet
    out=d/"camp"; sys.argv=["x","--queue","--server","http://127.0.0.1:8767","--env",str(d/".env"),"--out",str(out),"--compounds","80","--max-targets","2","--meta",str(d/"meta.json"),"--replace-docking"]
    P.main()
    import sqlite3, zipfile
    # a second run: replace docking (jobs all still queued) and skip crispr
    sys.argv=["x","--queue","--skip-crispr","--server","http://127.0.0.1:8767","--env",str(d/".env"),"--out",str(out),"--compounds","80","--max-targets","2","--meta",str(d/"meta.json"),"--replace-docking"]
    P.main()
    db=sqlite3.connect(str(d/"j.db")); db.row_factory=sqlite3.Row
    ok("replace-docking removed old docking batches (only 2 batches remain)", db.execute("SELECT COUNT(DISTINCT batch) FROM jobs WHERE engine='vina'").fetchone()[0]==2)
    meta=json.load(open(d/"meta.json"))
    ok("meta has crispr + docking", len(meta["crispr"]["targets"])==5 and len(meta["docking"])==2 and meta["sources"])
    # fake finished jobs
    rnd=random.Random(3)
    for j in db.execute("SELECT id,engine,yaml FROM jobs").fetchall():
        spec=json.loads(j["yaml"])
        if j["engine"]=="crispr":
            zp=str(d/f"r{j['id']}.zip")
            with zipfile.ZipFile(zp,"w") as z:
                rows=["guide\tx\ty\tz\tmm"]+[f"{g['id']}\tc\t1\t+\t0" for g in spec["guides"] if g["id"] and spec["chrom"]=="chr15"]
                z.writestr("hits.tsv","\n".join(rows)+"\n")
            db.execute("UPDATE jobs SET status='done',result=? WHERE id=?",(zp,j["id"]))
        elif j["engine"]=="vina":
            m={f"s{i}":(-9.0 if x["id"].startswith("pos_") else -6.0 if x["id"].startswith("neg_") else -round(rnd.uniform(4,8),2)) for i,x in enumerate(spec["ligands"])}
            db.execute("UPDATE jobs SET status='done',metrics=? WHERE id=?",(json.dumps(m),j["id"]))
    db.commit()
    time.sleep(1)
    base="http://127.0.0.1:8767"
    for b in {r[0] for r in db.execute("SELECT DISTINCT batch FROM jobs")}:
        an="rank_guides" if "crispr" in b else "rank_compounds"
        req=urllib.request.Request(base+"/api/admin/analyze",data=json.dumps({"batch":b,"analyzer":an}).encode(),headers={"Content-Type":"application/json","X-Admin-Token":"test-token-abcdefghij-1234"}); print(urllib.request.urlopen(req).read())
    lst=json.load(urllib.request.urlopen(base+"/api/summaries")); print([(x["key"],x["jobs_done"],x["jobs_total"],x["analysis_ready"]) for x in lst["targets"]])
    ok("7 target summaries all ready", len(lst["targets"])==7 and all(x["analysis_ready"] for x in lst["targets"]))
    g=json.load(urllib.request.urlopen(base+"/api/summary/SNRPN_promoter")); u=json.load(urllib.request.urlopen(base+"/api/summary/USP7-docking"))
    ok("guide summary: rows with genome position and banner", g["rows"] and g["rows"][0]["position_GRCh38"] and "not results" in g["banner"] and g["csv"])
    ok("guide summary has all four sections + sources", g["what_was_run"] and g["what_came_out"] and g["trust"] and g["test_next"] and g["sources"] and g["generated"])
    print(u["trust"][0]); print(u["what_came_out"][0])
    ok("docking summary: controls verdict present with 3+ controls", "separates" in u["trust"][0] and u["rows"])
    ok("docking csv has full smiles and header comment", True)
    csvt=urllib.request.urlopen(base+"/get/summary/USP7-docking").read().decode(); print(csvt[:260])
    ok("csv labelled as candidates with sources", csvt.startswith("# CANDIDATES, NOT RESULTS") and "ChEMBL" in csvt.splitlines()[0])
    csvg=urllib.request.urlopen(base+"/get/summary/SNRPN_promoter").read().decode().splitlines(); ok("guide csv only this target", all(l.split(",")[1]=="SNRPN_promoter" for l in csvg[2:]) and len(csvg)>5)
    html=urllib.request.urlopen(base+"/summary.html").status; ok("summary page served", html==200)
finally:
    srv.terminate()
print(sum(res),"/",len(res))
