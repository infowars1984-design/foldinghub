import os, sys
sys.path.insert(0, "PROJECT/server")
import checker_link as L
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
def rows():
    return [{"guide": "g1", "spacer": "A" * 20, "triage": "better", "genome_check": "confirmed"},
            {"guide": "g2", "spacer": "C" * 20, "triage": "better", "genome_check": "confirmed"},
            {"guide": "g3", "spacer": "G" * 20, "triage": "caution", "genome_check": "MISMATCH: the guide is not at this position"},
            {"guide": "g4", "spacer": "T" * 20, "triage": "better (incomplete)", "genome_check": "confirmed"},
            {"guide": "g5", "spacer": "ACGT" * 5, "triage": "better", "genome_check": "confirmed"}]
sent = []
def post(url, body, token):
    sent.append((url, [g["id"] for g in body["guides"]], token))
    return {"results": {"g1": {"found": True, "perfect": 1, "mm1": 0, "mm2": 0, "mm3": 2},
                        "g2": {"found": True, "perfect": 1, "mm1": 1, "mm2": 0, "mm3": 0},
                        "g4": {"found": True, "perfect": 1, "mm1": 0, "mm2": 0, "mm3": 0}}}
os.environ.pop("CHECKER_URL", None)
ok("not configured when no CHECKER_URL", not L.configured())
os.environ.update(CHECKER_URL="http://127.0.0.1:9000", CHECKER_TOKEN="tok")
ok("configured", L.configured())
r = rows(); out = L.add_crispor_check(r, lambda x: "CTX", post)
ok("only confirmed guides are sent", sent[0][1] == ["g1", "g2", "g4", "g5"] and sent[0][2] == "tok")
ok("same class -> agrees", r[0]["crispor_agreement"] == "agrees" and r[0]["crispor_triage"] == "better" and r[0]["crispor_sites_1to3_mismatch"] == 2)
ok("1-mismatch site -> avoid -> differs", r[1]["crispor_triage"] == "avoid" and r[1]["crispor_agreement"] == "differs")
ok("'(incomplete)' label ignored when comparing", r[3]["crispor_agreement"] == "agrees")
ok("unconfirmed guide not sent, says not checked", r[2]["crispor_agreement"] == "not checked")
ok("guide CRISPOR did not list is flagged", r[4]["crispor_agreement"].startswith("not checked: CRISPOR did not list"))
ok("summary counts", out == {"checked": 3, "agree": 2, "differ": 1})
def down(*a): raise OSError("connection refused")
r = rows(); out = L.add_crispor_check(r, lambda x: None, down)
ok("checker down: never raises, all 'not checked'", out["checked"] == 0 and all(x["crispor_agreement"].startswith("not checked") for x in r))
many = [{"guide": f"g{i}", "spacer": "A" * 20, "triage": "better", "genome_check": "confirmed"} for i in range(120)]
sent.clear()
def post2(url, body, token): sent.append(len(body["guides"])); return {"results": {g["id"]: {"found": True, "perfect": 1, "mm1": 0, "mm2": 0, "mm3": 0} for g in body["guides"]}}
L.add_crispor_check(many, lambda x: None, post2)
ok("sent in batches of 50", sent == [50, 50, 20])
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
