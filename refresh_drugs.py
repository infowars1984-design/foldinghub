import os, json, time, urllib.request as u
t = os.environ["ADMIN_TOKEN"]; b = "http://localhost:8000"
def call(p, post=False):
    return json.load(u.urlopen(u.Request(b + p, data=b"{}" if post else None, method="POST" if post else "GET", headers={"x-admin-token": t, "content-type": "application/json"})))
print(call("/api/admin/drugs/refresh", True))
for _ in range(60):
    time.sleep(5); d = call("/api/drugs?limit=1"); print(d["total"], d["note"], flush=True)
    if not d["refreshing"]: break
