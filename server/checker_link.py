"""Optional link to the separate Folding Hub Checker (a GPLv3 program that runs CRISPOR on this computer).
Folding Hub only sends it public guide sequences over a local network call and reads back counts. It contains no CRISPOR code.
If CHECKER_URL is not set, or the checker is off, guide tables are built exactly as before."""
import os, json, urllib.request, urllib.error

BATCH = 50

def configured():
    return bool(os.environ.get("CHECKER_URL"))

def _post(url, body, token, timeout=1800):
    req = urllib.request.Request(url.rstrip("/") + "/check", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Checker-Token": token or ""})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def triage(perfect, m1, m2):
    if perfect > 1 or m1 > 0: return "avoid"
    if m2 > 0 or perfect == 0: return "caution"
    return "better"

def add_crispor_check(rows, context_for, post=None):
    """Adds crispor_* columns to guide rows that the genome check confirmed. Never raises: on any problem the rows say 'not checked'."""
    post = post or _post
    url, token = os.environ.get("CHECKER_URL", ""), os.environ.get("CHECKER_TOKEN", "")
    todo = [r for r in rows if str(r.get("genome_check", "")).startswith("confirmed") and r.get("spacer")]
    for r in rows:
        r.update({"crispor_perfect": "", "crispor_sites_1to3_mismatch": "", "crispor_triage": "", "crispor_agreement": "not checked"})
    done = 0
    try:
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            guides = []
            for r in chunk:
                g = {"id": r["guide"], "spacer": r["spacer"]}
                ctx = context_for(r)
                if ctx: g["context"] = ctx
                guides.append(g)
            res = post(url, {"genome": "hg38", "guides": guides}, token).get("results", {})
            for r in chunk:
                x = res.get(r["guide"]) or {}
                if not x.get("found"):
                    r["crispor_agreement"] = "not checked: CRISPOR did not list this guide"
                    continue
                r["crispor_perfect"] = x["perfect"]
                r["crispor_sites_1to3_mismatch"] = x["mm1"] + x["mm2"] + x["mm3"]
                r["crispor_triage"] = triage(x["perfect"], x["mm1"], x["mm2"])
                ours = str(r.get("triage", "")).split(" (")[0]
                r["crispor_agreement"] = "agrees" if ours == r["crispor_triage"] else "differs"
                done += 1
    except Exception as e:
        for r in todo:
            if r["crispor_agreement"] == "not checked":
                r["crispor_agreement"] = "not checked: checker unavailable (" + str(e)[:40] + ")"
    return {"checked": done, "agree": sum(r["crispor_agreement"] == "agrees" for r in rows), "differ": sum(r["crispor_agreement"] == "differs" for r in rows)}
