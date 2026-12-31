import os, sys, tempfile, subprocess, pathlib
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/r", ADMIN_TOKEN="a-long-test-token-1234")
sys.path.insert(0, "PROJECT/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app); H = {"host": "hub.example.org"}
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ") + n); res.append(bool(cond))
sh = c.get("/get/install.sh?work=crispr", headers=H).text
ok("install.sh: work baked in", 'WORK="crispr"' in sh and "__WORK__" not in sh)
ok("install.sh default is auto", 'WORK="auto"' in c.get("/get/install.sh", headers=H).text)
bat = c.get("/get/install.bat?work=boltz&syndrome=Rett%20syndrome", headers=H).text
ok("install.bat: work and syndrome baked in, CRLF", 'set "WORK=boltz"' in bat and 'set "SYNDROME=Rett syndrome"' in bat and "\r\n" in bat)
ok("bad work value refused", c.get("/get/install.sh?work=rm%20-rf", headers=H).status_code == 400)
ok("numpy installed by both", "numpy" in sh and "numpy" in bat)
ok("light path skips torch for crispr (sh)", 'if [ "$LIGHT" -eq 0 ]' in sh and sh.index('LIGHT" -eq 0') < sh.index("download.pytorch.org"))
ok("light path skips torch for crispr (bat)", "goto skipboltz" in bat and bat.index("goto skipboltz") < bat.index("download.pytorch.org"))
# render the run.sh the installer would write, for a tier-C style run and for a named condition
S = os.environ.get("S", ".")
def render(work, syn):
    src = c.get(f"/get/install.sh?work={work}" + (f"&syndrome={syn}" if syn else ""), headers=H).text
    body = src[src.index('SYNARG=""'):src.index("\nRUN\n")]
    pre = f'SERVER="http://h"\nSYNDROME="{syn.replace("%20"," ")}"\nWORK="{work}"\nDIR="{d}/ish"\nmkdir -p "$DIR"\n'
    open(d + "/mk.sh", "w").write(pre + body + "\nRUN\n"); subprocess.run(["bash", d + "/mk.sh"], check=True)
    line = open(d + "/ish/run.sh").read().splitlines()[-1]
    open(d + "/ish/echoargs.py", "w").write("import sys;print(sys.argv[1:])")
    cmd = line.replace(f'exec "{d}/ish/venv/bin/python"', "exec python3").replace(f'"{d}/ish/worker.py"', f"{d}/ish/echoargs.py")
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True).stdout.strip()
ok("run.sh passes --work crispr", render("crispr", "") == "['--server', 'http://h', '--work', 'crispr']")
ok("run.sh passes work and a multi-word condition", render("auto", "Rett%20syndrome") == "['--server', 'http://h', '--work', 'auto', '--syndrome', 'Rett syndrome']")
ok("downloads page has the work picker", b'id="work"' in c.get("/downloads.html").content)
print(f"{sum(res)}/{len(res)} passed")
