import os, json, urllib.request as u
t = os.environ["ADMIN_TOKEN"]; b = "http://localhost:8000"
def g(p, d=None):
    return json.load(u.urlopen(u.Request(b + p, data=d, headers={"x-admin-token": t, "content-type": "application/json"})))
ids = [j["id"] for j in g("/api/jobs?engine=vina&limit=200")["jobs"]]
print(len(ids), "docking jobs")
print(g("/api/admin/requeue", json.dumps({"ids": ids}).encode()))
