#!/usr/bin/env python3
"""After building the helper (build-windows.bat), run this once: it writes release/latest.json (version + SHA-256 fingerprints)
and copies the programs into the server's downloads folder, so the fingerprint and the file the site serves always match.
Then commit release/latest.json to GitHub. Helpers read their update instructions from that file, not from the site.
  python tools/make_release.py [--notes "what changed"]"""
import sys, json, hashlib, shutil, pathlib, argparse, re
root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "packaging"))

def version():
    m = re.search(r'APP_VERSION = "([0-9.]+)"', (root / "packaging" / "helper_core.py").read_text(encoding="utf-8"))
    return m.group(1)

def entry(p):
    b = p.read_bytes()
    return {"file": p.name, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--notes", default="")
    ap.add_argument("--downloads", default=str(root / "server" / "data" / "downloads"))
    a = ap.parse_args()
    dist = root / "dist"; out = {"version": version(), "notes": a.notes}
    exe = dist / "FoldingHubHelper.exe"
    if not exe.exists(): raise SystemExit("dist\\\\FoldingHubHelper.exe not found: build first")
    out["windows"] = entry(exe)
    lin = dist / "foldinghub-helper-linux"
    if lin.exists(): out["linux"] = entry(lin)
    dl = pathlib.Path(a.downloads); dl.mkdir(parents=True, exist_ok=True)
    for f in ("FoldingHubHelper.exe", "FoldingHubHelper-Setup.exe", "foldinghub-helper-linux"):
        if (dist / f).exists(): shutil.copyfile(dist / f, dl / f)
    (root / "release").mkdir(exist_ok=True)
    (root / "release" / "latest.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))

if __name__ == "__main__":
    main()
