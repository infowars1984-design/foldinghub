import os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(DB=d+"/j.db", RESULTS=d+"/res", ADMIN_TOKEN="a-long-test-token-1234")
sys.path.insert(0, "PROJECT/server")
from fastapi.testclient import TestClient
import app as A
c = TestClient(A.app)
res = []
def ok(n, cond): print(("PASS " if cond else "FAIL ")+n); res.append(bool(cond))
r = c.get("/get/install.sh", headers={"host": "hub.example.org", "x-forwarded-proto": "https"})
ok("install.sh has site address", r.status_code == 200 and b'SERVER="https://hub.example.org"' in r.content and b"__SERVER__" not in r.content)
r = c.get("/get/install.bat", headers={"host": "hub.example.org", "x-forwarded-proto": "https"})
ok("install.bat has address and Windows line endings", b"https://hub.example.org" in r.content and b"\r\n" in r.content and b"\n" not in r.content.replace(b"\r\n", b""))
ok("download header", "attachment" in r.headers.get("content-disposition", ""))
ok("bad host header refused", c.get("/get/install.sh", headers={"host": "x;rm -rf ~"}).status_code == 400)
ok("worker.py downloads", c.get("/get/worker.py").status_code == 200)
ok("make_jobs.py downloads", c.get("/get/make_jobs.py").status_code == 200)
ok("syndromes.csv downloads", c.get("/get/syndromes.csv").content.startswith(b"name,genes"))
for bad in ("app.py", "../app.py", "..%2fapp.py", "install.sh/../../app.py", ".env"):
    ok("blocked: "+bad, c.get("/get/"+bad).status_code in (404, 400))
ok("downloads page served", c.get("/downloads.html").status_code == 200 and b"install.bat" in c.get("/downloads.html").content)
ok("dashboard links downloads", b"downloads.html" in c.get("/").content)
os.environ["PUBLIC_URL"] = ""
A.PUBLIC_URL = "https://fixed.example.org"
ok("PUBLIC_URL wins", b"https://fixed.example.org" in c.get("/get/install.sh", headers={"host": "other"}).content)
print(f"{sum(res)}/{len(res)} passed")
