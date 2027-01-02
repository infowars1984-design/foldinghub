import sys, os, io, json, hashlib, tempfile, pathlib
sys.path.insert(0, "PROJECT/packaging")
import helper_core as C
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
logs = []; log = logs.append
sha = lambda b: hashlib.sha256(b).hexdigest()
DATA = os.urandom(1_500_000)
good = {"version": "9.0.0", "notes": "n", "windows": {"file": "FoldingHubHelper.exe", "sha256": sha(DATA), "size": len(DATA)}}
chk = lambda d, key="windows": C.check_update(lambda: json.dumps(d).encode(), key)
ok("version compare", C.version_tuple("1.10.0") > C.version_tuple("1.9.9") and C.version_tuple("1.1.0") == (1, 1, 0))
ok("newer release is offered", chk(good)["version"] == "9.0.0")
ok("same version: no update", chk({**good, "version": C.APP_VERSION}) is None)
ok("older version: no update", chk({**good, "version": "0.1"}) is None)
ok("no entry for this platform: no update", chk(good, "linux") is None)
for name, bad in (("other file name", {**good, "windows": {**good["windows"], "file": "..\\evil.exe"}}),
                  ("short fingerprint", {**good, "windows": {**good["windows"], "sha256": "abc"}}),
                  ("uppercase/odd fingerprint", {**good, "windows": {**good["windows"], "sha256": "G" * 64}}),
                  ("huge size", {**good, "windows": {**good["windows"], "size": 10**10}}),
                  ("tiny size", {**good, "windows": {**good["windows"], "size": 10}}),
                  ("bad version text", {**good, "version": "9.0.0; rm -rf"})):
    ok("refused: " + name, chk(bad) is None)
ok("garbage release file: no update, no crash", C.check_update(lambda: b"<html>nope") is None)
ok("network failure: no update, no crash", C.check_update(lambda: (_ for _ in ()).throw(OSError("offline"))) is None)
info = chk(good)
def opener(data, calls=[]):
    def o(url, timeout=0):
        calls.append(url); return io.BytesIO(data)
    return o
d = tempfile.mkdtemp(); calls = []
p = C.download_update(info, log, d, opener(DATA, calls))
ok("good download passes and comes from the official address", p and p.read_bytes() == DATA and calls == ["https://foldinghub.org/get/FoldingHubHelper.exe"])
p2 = C.download_update(info, log, d, opener(DATA[:-1] + b"X"))
ok("tampered file is refused and deleted", p2 is None and not list(pathlib.Path(d).glob("*.download")) or (p2 is None and not (pathlib.Path(d) / "FoldingHubHelper.exe.download").exists()))
p3 = C.download_update(info, log, d, opener(DATA + b"extra"))
ok("file longer than announced is refused", p3 is None and not (pathlib.Path(d) / "FoldingHubHelper.exe.download").exists())
p4 = C.download_update(info, log, d, opener(DATA[:-10]))
ok("short file is refused", p4 is None)
# apply: never runs anything here

# ---- new in 1.1.6: what reaches the disk is checked too, and the swap is checked and can be rolled back
import builtins
class BadDisk:                      # a file object that silently writes zeros into the middle of what it is given
    def __init__(self, f): self.f = f; self.n = 0
    def write(self, b):
        self.n += len(b)
        if self.n > 1024: b = b"\0" * len(b)
        return self.f.write(b)
    def __enter__(self): return self
    def __exit__(self, *a): self.f.close()
real_open = builtins.open
def bad_open(path, mode="r", *a, **k):
    f = real_open(path, mode, *a, **k)
    return BadDisk(f) if "w" in mode and str(path).endswith(".download") else f
C.open = bad_open
big = bytes(range(256)) * 20000
info_big = {"version": "9", "file": "FoldingHubHelper.exe", "size": len(big), "sha256": hashlib.sha256(big).hexdigest()}
d3 = tempfile.mkdtemp()
pb = C.download_update(info_big, lambda m: None, d3, opener(big, []))
del C.open
ok("a file damaged while being saved is refused, and nothing is left behind", pb is None and not list(pathlib.Path(d3).iterdir()))
pg = C.download_update(info_big, lambda m: None, tempfile.mkdtemp(), opener(big, []))
ok("the same file saved normally is accepted", pg is not None and pg.read_bytes() == big)
sc = C.update_script("C:/u/new.exe", "C:/Folding Hub/App.exe", 77, "C:/t/log.txt", "ab" * 32)
L = sc.split("\r\n")
ix = lambda t: next(i for i, l in enumerate(L) if t in l)
ok("script renames the old program aside before moving the new one in", ix('move /y "C:/Folding Hub/App.exe" "C:/Folding Hub/App.exe.old"') < ix('move /y "C:/u/new.exe"'))
ok("script checks the new file's fingerprint before starting it", ix("certutil") < ix(':done') < ix('start ""'))
ok("script puts the old program back if the check fails", "goto rollback" in L[ix("certutil") + 1] and ix(":rollback") < ix('move /y "C:/Folding Hub/App.exe.old"'))
ok("script starts the new copy with a clean packaging environment", ix("PYINSTALLER_RESET_ENVIRONMENT=1") < ix('start ""'))
ok("without a fingerprint the script still swaps (no check line)", "certutil" not in C.update_script("a", "b", 1, "l"))

# ---- RNA add-on button support
msgs = []
os.environ["FOLDING_HUB_HOME"] = tempfile.mkdtemp()
ok("no private Python yet: the RNA add-on says to run setup first and does not crash", C.install_rna(msgs.append) is False and any("main setup" in m for m in msgs) and C.rna_installed() is False)
ok("ViennaRNA is in the list of extra packages", C.RNA_PACKAGES == ["ViennaRNA"])

# ---- GPU structure-job add-on
msgs = []
_scan = C.scan
C.scan = lambda: {"gpu": "none", "vram_gb": 0, "tier": "C", "message": "", "driver": "", "driver_note": "", "disk_gb": 100}
ok("no NVIDIA card: the structure add-on refuses and says so", C.install_boltz(msgs.append) is False and any("NVIDIA" in m for m in msgs) and C.boltz_installed() is False)
msgs = []
C.scan = lambda: {"gpu": "RTX 3090", "vram_gb": 24, "tier": "A", "message": "", "driver": "560.1", "driver_note": "Your NVIDIA driver (560.1) is older than 570.", "disk_gb": 100}
ok("old driver: the structure add-on refuses and names the driver", C.install_boltz(msgs.append) is False and any("570" in m for m in msgs))
msgs = []
C.scan = lambda: {"gpu": "RTX 3090", "vram_gb": 24, "tier": "A", "message": "", "driver": "575.1", "driver_note": "", "disk_gb": 5}
ok("not enough disk space: the structure add-on refuses", C.install_boltz(msgs.append) is False and any("disk" in m for m in msgs))
calls = []
C.scan = lambda: {"gpu": "RTX 3090", "vram_gb": 24, "tier": "A", "message": "", "driver": "575.1", "driver_note": "", "disk_gb": 100}
_ic = C.install_components; C.install_components = lambda log, **k: (calls.append(k), True)[1]
_bi = C.boltz_problem; C.boltz_problem = lambda: ""
msgs = []
ok("Microsoft runtime link points at Microsoft", C.VC_REDIST_URL.startswith("https://aka.ms/") and C.VC_REDIST_URL.endswith("vc_redist.x64.exe"))
ok("good card and driver: it runs the full (not light) setup and reports success", C.install_boltz(msgs.append) is True and calls == [{"light": False}] and any("installed" in m for m in msgs))
C.install_components = _ic; C.boltz_problem = _bi; C.scan = _scan

class _P:
    def __init__(s, rc, so="", se=""): s.returncode, s.stdout, s.stderr = rc, so, se
_run = C.subprocess.run
_vp = C.venv_python
class _Py:
    def exists(s): return True
    def __str__(s): return "py"
C.venv_python = lambda: _Py()
C.subprocess.run = lambda *a, **k: _P(1, "", "Traceback\nOSError: [WinError 1114] A dynamic link library (DLL) initialization routine failed. Error loading c10.dll")
ok("PyTorch DLL error 1114 gets a plain hint about the Windows runtime", "Visual C++" in C.boltz_problem() and "Fix Windows runtime" in C.boltz_problem())
C.subprocess.run = lambda *a, **k: _P(1, "", "ModuleNotFoundError: No module named 'boltz'")
ok("any other import error is shown as it is", "No module named 'boltz'" in C.boltz_problem())
C.subprocess.run = lambda *a, **k: _P(0)
ok("both import: no problem reported", C.boltz_problem() == "")
C.subprocess.run = _run; C.venv_python = _vp

ok("the missing-runtime message is recognised, other problems are not", C.needs_vc_runtime("PyTorch cannot start: x  On Windows this usually means the Microsoft Visual C++ runtime is missing or old.") and not C.needs_vc_runtime("Boltz or PyTorch could not be loaded: boom") and not C.needs_vc_runtime(""))
ok("speed-up is only offered on 64-bit Linux", (lambda f: f("Linux", "x86_64") and not f("Windows", "AMD64") and not f("Darwin", "arm64"))(lambda sysn, mach: (setattr(C.platform, "system", lambda: sysn), setattr(C.platform, "machine", lambda: mach), C.kernels_supported())[2]))
msgs = []
C.platform.system = lambda: "Windows"
ok("on Windows the speed-up install refuses with a plain message and changes nothing", C.install_kernels(msgs.append) is False and any("only available for Linux" in m for m in msgs))
# ---- log upload
os.environ["FOLDING_HUB_HOME"] = tempfile.mkdtemp()
_home = pathlib.Path.home; fake_home = pathlib.Path(tempfile.mkdtemp()) / "davidsmith"; (fake_home / "FoldingHub").mkdir(parents=True)
pathlib.Path.home = classmethod(lambda cls: fake_home) if False else (lambda: fake_home)
(fake_home / "FoldingHub" / "helper.log").write_text("start C:\\Users\\davidsmith\\AppData\\Local\\x.py and /home/davidsmith/y\nGPU: RTX 3090\n" + "z" * 200_000, encoding="utf-8")
(fake_home / ".folding_hub_id").write_text("0123456789ab")
red = C.redact_log((fake_home / "FoldingHub" / "helper.log").read_text())
ok("log is cut to the last 120 KB", len(red) <= 120_000 + 50)
red2 = C.redact_log("start C:\\Users\\davidsmith\\AppData\\x.py and /home/davidsmith/y and davidsmith again")
ok("user name is removed from Windows paths, Linux paths and free text", "davidsmith" not in red2 and "C:\\Users\\<user>" in red2 and "/home/<user>" in red2)
sent = {}
class _R:
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def read(s): return b'{"id": "20270101-000000-0123456789ab.log"}'
def _open(req, timeout=0): sent["url"] = req.full_url; sent["body"] = json.loads(req.data); return _R()
msgs = []
ok("log upload succeeds and says so", C.upload_log("foldinghub.org", msgs.append, "test", opener=_open) is True and any("Log sent" in m for m in msgs))
ok("it posts to the site's log address with version, worker id and a cleaned text", sent["url"] == "https://foldinghub.org/api/helper-log" and sent["body"]["worker"] == "0123456789ab" and sent["body"]["version"] == C.APP_VERSION and "davidsmith" not in sent["body"]["text"])
def _fail(req, timeout=0): raise OSError("no network")
msgs = []
ok("a network error is reported, not raised", C.upload_log("foldinghub.org", msgs.append, opener=_fail) is False and any("Could not send" in m for m in msgs))
(fake_home / "FoldingHub" / "helper.log").unlink()
msgs = []
ok("no log file yet: says so", C.upload_log("foldinghub.org", msgs.append, opener=_open) is False and any("no log file" in m for m in msgs))
pathlib.Path.home = _home

# ---- site links and restart
ok("site address with no scheme gets https", C.site_url("foldinghub.org", "/leaderboard.html") == "https://foldinghub.org/leaderboard.html")
ok("trailing slash and spaces are tidied", C.site_url("  https://foldinghub.org/ ", "/leaderboard.html") == "https://foldinghub.org/leaderboard.html")
ok("empty address falls back to the official site", C.site_url("") == "https://foldinghub.org")
rs = C.restart_script("C:/Folding Hub/App.exe", 55, "C:/t/r.log").split("\r\n")
ok("restart script waits for this program, resets the packaging environment, then starts it", any("PID eq 55" in l for l in rs) and [i for i, l in enumerate(rs) if "PYINSTALLER_RESET_ENVIRONMENT=1" in l][0] < [i for i, l in enumerate(rs) if l.startswith('start ""')][0])
seen = []
class P:
    def __init__(self, cmd, **kw): seen.append((cmd, kw))
ok("restart from source starts a new copy of this program", C.restart_app(lambda m: None, popen=P) is True and seen and seen[0][0][0] == sys.executable)

launched = []
class FakePopen:
    def __init__(self, cmd, **kw): launched.append(cmd)
target = pathlib.Path(d) / "FoldingHubHelper.exe"; target.write_bytes(b"old")
newf = pathlib.Path(d) / "new.exe"; newf.write_bytes(b"new")
if os.name == "nt":
    r = C.apply_update(newf, log, target=target, pid=4242, popen=FakePopen)
    bat = pathlib.Path(tempfile.gettempdir()) / "foldinghub-update.bat"
    ok("windows: restart script written, waits for this program, swaps, restarts", r == "restart" and launched and 'PID eq 4242' in bat.read_text() and "move /y" in bat.read_text() and str(target) in bat.read_text())
else:
    home = tempfile.mkdtemp(); os.environ["HOME"] = home; (pathlib.Path(home) / "Downloads").mkdir()
    r = C.apply_update(newf, log, target=target, popen=FakePopen)
    ok("non-Windows: file is saved to Downloads, nothing launched", r == "saved" and not launched and (pathlib.Path(home) / "Downloads" / "new.exe").read_bytes() == b"new")
ok("the running program is never overwritten directly", target.read_bytes() == b"old" or os.name == "nt")
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
