"""fix_boltz_cache must unpack Boltz's chemistry archive, leaving out files Windows cannot store, and repair a half-filled folder."""
import sys, io, os, tarfile, tempfile, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server/static"))
import worker as W
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
def make_tar(path):
    with tarfile.open(path, "w") as t:
        for n in ("mols/ALA.pkl", "mols/AUX.pkl", "mols/COM1.pkl", "mols/HEM.pkl", "mols/ZN.pkl"):
            b = b"x"; i = tarfile.TarInfo(n); i.size = 1; t.addfile(i, io.BytesIO(b))
d = pathlib.Path(tempfile.mkdtemp()); cache = d / ".boltz"; cache.mkdir(); make_tar(cache / "mols.tar")
(cache / "mols").mkdir(); (cache / "mols" / "junk.pkl").write_text("half-filled folder")
msgs = []
r = W.fix_boltz_cache(msgs.append, cache=cache, windows=True)
names = sorted(p.name for p in (cache / "mols").iterdir())
ok("returns True and unpacks the normal files", r is True and names == ["ALA.pkl", "HEM.pkl", "ZN.pkl"])
ok("reserved Windows names are left out and reported", any("AUX.pkl" in m for m in msgs))
ok("the old half-filled content was cleared", "junk.pkl" not in names)
msgs = []
ok("a complete folder is left alone", W.fix_boltz_cache(msgs.append, cache=cache, windows=True) is True and msgs == [])
d2 = pathlib.Path(tempfile.mkdtemp()) / ".boltz"; d2.mkdir(); make_tar(d2 / "mols.tar")
ok("on other systems every file is unpacked", W.fix_boltz_cache(lambda m: None, cache=d2, windows=False) and (d2 / "mols" / "AUX.pkl").exists())
d3 = pathlib.Path(tempfile.mkdtemp()) / ".boltz"; d3.mkdir(); (d3 / "mols.tar").write_bytes(b"not a tar")
msgs = []
ok("a broken archive with no network is reported, not raised", W.fix_boltz_cache(msgs.append, cache=d3, windows=True, url="http://127.0.0.1:9/x") is False and any("Could not repair" in m for m in msgs))
ok("no kernels package and a Boltz that has the flag: --no_kernels is added", W.boltz_extra_args("  --no_kernels  Whether to disable", has_kernels=False) == ["--no_kernels"])
ok("kernels installed: nothing added", W.boltz_extra_args("  --no_kernels", has_kernels=True) == [])
ok("an older Boltz without the flag: nothing added", W.boltz_extra_args("  --use_msa_server", has_kernels=False) == [])
print(sum(res), "/", len(res), "passed")
