"""The worker must find `boltz` beside its own python (the helper's venv), even when that folder is not on PATH."""
import os, sys, tempfile, subprocess, pathlib, shutil
root = pathlib.Path(__file__).resolve().parent.parent
d = pathlib.Path(tempfile.mkdtemp()); (d / "venv").mkdir(); (d / "bin").mkdir()
py = d / "venv" / "python"; shutil.copy(sys.executable, py) if False else os.symlink(sys.executable, py)
for sub, name, body in (("venv", "boltz", "#!/bin/sh\nexit 0\n"), ("bin", "nvidia-smi", "#!/bin/sh\necho 'NVIDIA GeForce RTX 3090, 24576'\n")):
    f = d / sub / name; f.write_text(body); f.chmod(0o755)
def run(with_boltz):
    if not with_boltz: (d / "venv" / "boltz").unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "PATH"}; env["PATH"] = str(d / "bin") + ":/usr/bin:/bin"
    env["PYTHONPATH"] = ":".join(p for p in sys.path if p)      # so the symlinked python finds the same packages
    try:
        r = subprocess.run([str(py), str(root / "server/static/worker.py"), "--server", "http://127.0.0.1:9", "--work", "boltz"], env=env, capture_output=True, text=True, timeout=8)
        return r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode() + (e.stderr or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "") + (e.stderr or "")
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
out = run(True)
ok("boltz next to the venv python is found without being on PATH", "not installed" not in out)
out = run(False)
ok("without boltz it still says so", "not installed" in out)
print(sum(res), "/", len(res), "passed")
