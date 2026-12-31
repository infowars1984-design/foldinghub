import os, json, urllib.request as u
t = os.environ["ADMIN_TOKEN"]; b = "http://localhost:8000"; H = {"x-admin-token": t, "content-type": "application/json"}
def g(p, d=None): return json.load(u.urlopen(u.Request(b + p, data=d, headers=H)))
print(g("/api/admin/analyze", json.dumps({"batch": "pws-20261231-crispr", "analyzer": "rank_guides"}).encode()))
a = [x for x in g("/api/analyses") if x["batch"] == "pws-20261231-crispr"][0]
print(a["status"], json.dumps(a["summary"])[:600])
r = u.urlopen(u.Request(b + "/get/analysis/%d" % a["id"])).read()
open("pws-ranked-guides.csv", "wb").write(r); print(len(r), "bytes saved")
