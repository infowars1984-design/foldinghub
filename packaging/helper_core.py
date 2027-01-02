"""Logic for the Folding Hub Helper (no window code here, so it can be tested without a screen)."""
import re, os, sys, json, shutil, subprocess, platform, tarfile, zipfile, tempfile, urllib.request, pathlib, time

CUDA_INDEX = "https://download.pytorch.org/whl/cu128"
PACKAGES = ["boltz", "requests", "psutil", "pyyaml", "numpy"]
LIGHT_PACKAGES = ["requests", "psutil", "pyyaml", "numpy"]
RNA_PACKAGES = ["ViennaRNA"]                                 # RNA structure prediction, about 2 MB
DOCK_PACKAGES = ["rdkit", "meeko", "gemmi", "scipy"]      # drug docking; AutoDock Vina itself is fetched by the worker, checksum verified
UV_BASE = "https://github.com/astral-sh/uv/releases/latest/download/"
UV_FILES = {("Windows", "AMD64"): "uv-x86_64-pc-windows-msvc.zip", ("Linux", "x86_64"): "uv-x86_64-unknown-linux-gnu.tar.gz",
            ("Linux", "aarch64"): "uv-aarch64-unknown-linux-gnu.tar.gz"}
APP_VERSION = "1.1.18"
UA = f"FoldingHubHelper/{APP_VERSION} (+https://foldinghub.org)"     # Cloudflare's Browser Integrity Check blocks the stock Python agent
urllib.request.install_opener(urllib.request.build_opener())
urllib.request._opener.addheaders = [("User-Agent", UA)]
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def data_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(pathlib.Path.home() / ".local" / "share")
    d = pathlib.Path(os.environ.get("FOLDING_HUB_HOME") or (pathlib.Path(base) / "FoldingHub"))
    d.mkdir(parents=True, exist_ok=True)
    return d

def resource(name):
    here = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).parent))
    for p in (here / name, here.parent / "server" / "static" / name):     # second spot: running from the source folder
        if p.exists():
            return p
    return here / name

def default_server():
    try:
        t = resource("default_server.txt").read_text().strip()
        return "" if t.startswith("__") else t
    except OSError:
        return ""

def load_config():
    cfg = {"server": default_server(), "syndrome": "", "work": "auto", "name": "", "night_only": False, "start_hour": 22, "end_hour": 7, "yield_gpu": True}
    try:
        cfg.update(json.loads((data_dir() / "config.json").read_text()))
    except (OSError, ValueError):
        pass
    return cfg

def save_config(cfg):
    (data_dir() / "config.json").write_text(json.dumps(cfg, indent=1))

def scan():
    gpu, vram, driver = "none", 0, ""
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                                          text=True, creationflags=NOWIN).splitlines()[0]
            name, mem, driver = [x.strip() for x in out.split(",")][:3]
            gpu, vram = name, round(float(mem) / 1024)
        except Exception:
            pass
    if vram >= 24: tier, msg = "A", "Your computer can run large and small structure jobs, CRISPR checks and drug docking."
    elif vram >= 8: tier, msg = "B", "Your computer can run small structure jobs, CRISPR checks and drug docking."
    else: tier, msg = "C", "No graphics card for protein structure jobs. This computer can run CRISPR checks and drug docking (no graphics card needed), or you can use Folding@home."
    return {"gpu": gpu, "vram_gb": vram, "tier": tier, "message": msg, "driver": driver, "driver_note": driver_note(gpu, driver),
            "disk_gb": round(shutil.disk_usage(str(data_dir())).free / 2**30)}

MIN_DRIVER = 570      # the PyTorch build used here (CUDA 12.8) needs NVIDIA driver 570 or newer

def other_nvidia_card():
    """Name of an NVIDIA card Windows or Linux can see even though nvidia-smi is missing (driver not installed)."""
    try:
        if os.name == "nt":
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
                                          text=True, timeout=15, creationflags=NOWIN)
        elif shutil.which("lspci"):
            out = subprocess.check_output(["lspci"], text=True, timeout=15)
        else:
            return ""
        for line in out.splitlines():
            if "nvidia" in line.lower() or "geforce" in line.lower() or "rtx" in line.lower(): return line.strip()
    except Exception:
        pass
    return ""

def driver_note(gpu, driver):
    """One sentence about the graphics driver, or '' when everything looks fine."""
    if gpu == "none":
        card = other_nvidia_card()
        if card: return "An NVIDIA card was found but its driver is not working or not installed. Install the driver from https://www.nvidia.com/drivers then restart this app."
        return ""
    try: major = int(driver.split(".")[0])
    except ValueError: return ""
    if major < MIN_DRIVER: return f"Your NVIDIA driver ({driver}) is older than {MIN_DRIVER}. Update it from https://www.nvidia.com/drivers before running structure jobs."
    return ""

def venv_python():
    d = data_dir() / "venv"
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

def installed():
    return venv_python().exists() and (data_dir() / "installed.json").exists()

def run_logged(cmd, log):
    log("$ " + " ".join(str(c) for c in cmd))
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=NOWIN)
    for line in p.stdout:
        line = line.rstrip()
        if line: log(line)
    return p.wait()

def rna_installed():
    """True when the app's private Python can import ViennaRNA."""
    try:
        py = venv_python()
        return py.exists() and subprocess.run([str(py), "-c", "import RNA"], capture_output=True, creationflags=NOWIN, timeout=60).returncode == 0
    except Exception:
        return False

def install_rna(log):
    """Adds RNA structure prediction (ViennaRNA, about 2 MB) to the app's private Python. Returns True on success."""
    try:
        if not venv_python().exists():
            log("Run the main setup first (the big button), then add this.")
            return False
        uv = ensure_uv(log)
        if run_logged([uv, "pip", "install", "--python", venv_python()] + RNA_PACKAGES, log):
            log("The RNA add-on did not install. Copy the messages above and send them to the site owner.")
            return False
        if not rna_installed():
            log("Installed, but it could not be loaded. Copy the messages above and send them to the site owner.")
            return False
        f = data_dir() / "installed.json"
        try:
            d = json.loads(f.read_text())
            d["packages"] = sorted(set(d.get("packages", [])) | set(RNA_PACKAGES)); f.write_text(json.dumps(d))
        except Exception:
            pass
        log("RNA folding is installed. If the helper is running, press Stop and then Start so it can take RNA folding jobs.")
        return True
    except Exception as e:
        log(f"RNA add-on failed: {e}")
        return False

VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"     # Microsoft's own download for the Visual C++ runtime PyTorch needs on Windows

def boltz_problem():
    """'' when Boltz and PyTorch both load in the app's private Python, otherwise one line saying what is wrong."""
    try:
        py = venv_python()
        if not py.exists(): return "Setup has not been done yet."
        p = subprocess.run([str(py), "-c", "import boltz, torch"], capture_output=True, text=True, creationflags=NOWIN, timeout=180)
        if p.returncode == 0: return ""
        err = (p.stdout + p.stderr).strip().splitlines()
        last = err[-1] if err else "unknown error"
        if "1114" in last or "c10.dll" in last or "DLL load failed" in last:
            return f"PyTorch cannot start: {last}  On Windows this usually means the Microsoft Visual C++ runtime is missing or old. Click 'Fix Windows runtime', install it, then restart this app."
        return f"Boltz or PyTorch could not be loaded: {last}"
    except Exception as e:
        return f"Could not check Boltz and PyTorch: {e}"

def needs_vc_runtime(problem):
    """True when a boltz_problem() message is the missing Visual C++ runtime case (so the app can offer its 'Fix Windows runtime' button)."""
    return "Visual C++" in (problem or "")

def boltz_installed():
    """True when the app's private Python can import Boltz and PyTorch."""
    return boltz_problem() == ""

def install_boltz(log):
    """Adds GPU structure jobs (GPU PyTorch + Boltz, about 10 GB) to the app's private Python, creating it if needed. Returns True on success."""
    try:
        s = scan()
        if s["gpu"] == "none" or s["tier"] == "C":
            log(s["driver_note"] or "No NVIDIA graphics card with enough memory was found, so structure jobs cannot run here. CRISPR checks and drug docking still work without one.")
            return False
        if s["driver_note"]:
            log(s["driver_note"]); return False
        if s["disk_gb"] < 16:
            log(f"Only {s['disk_gb']} GB of disk space is free. Structure jobs need about 16 GB. Free some space and try again.")
            return False
        log("Adding GPU structure jobs. This is a large download (about 10 GB) and can take 10 to 30 minutes.")
        if not install_components(log, light=False):
            log("The structure-job add-on did not install. Copy the messages above and send them to the site owner.")
            return False
        prob = boltz_problem()
        if prob:
            log("Installed, but it does not work yet. " + prob)
            return False
        log("GPU structure jobs are installed. If the helper is running, press Stop and then Start (with the work type set to Automatic or Structures) so it can take them.")
        return True
    except Exception as e:
        log(f"Structure-job add-on failed: {e}")
        return False

KERNEL_PACKAGES = ["cuequivariance-torch", "cuequivariance-ops-torch-cu12"]      # NVIDIA's optional fast GPU code for Boltz (Linux only)

def kernels_supported():
    """NVIDIA only publishes the fast-kernel package for Linux on 64-bit Intel/AMD."""
    return platform.system() == "Linux" and platform.machine() in ("x86_64", "AMD64")

def kernels_installed():
    """True when the app's private Python can import both parts of the fast-kernel package."""
    try:
        py = venv_python()
        if not py.exists(): return False
        p = subprocess.run([str(py), "-c", "import cuequivariance_torch, cuequivariance_ops_torch"], capture_output=True, text=True, creationflags=NOWIN, timeout=120)
        return p.returncode == 0
    except Exception:
        return False

def install_kernels(log):
    """Adds NVIDIA's fast GPU code for structure jobs (Linux only). If it installs but does not import, it is removed again, so jobs keep using the standard code. Returns True on success."""
    try:
        if not kernels_supported():
            log("The GPU speed-up is only available for Linux. NVIDIA does not publish it for Windows or Mac. Structure jobs still work here in Boltz's standard mode, just somewhat slower. Nothing was changed.")
            return False
        if not boltz_installed():
            log("Add GPU structure jobs first, then add the speed-up.")
            return False
        uv = ensure_uv(log)
        log("Adding the GPU speed-up (a few hundred MB)...")
        if run_logged([uv, "pip", "install", "--python", venv_python()] + KERNEL_PACKAGES, log):
            log("The speed-up did not install. Structure jobs keep using the standard mode. Copy the messages above and send them to the site owner.")
            run_logged([uv, "pip", "uninstall", "--python", venv_python()] + KERNEL_PACKAGES, lambda m: None)
            return False
        if not kernels_installed():
            log("The speed-up installed but could not be loaded on this computer, so it was removed again. Structure jobs keep using the standard mode.")
            run_logged([uv, "pip", "uninstall", "--python", venv_python()] + KERNEL_PACKAGES, lambda m: None)
            return False
        log("GPU speed-up installed. Press Stop and then Start so the next structure job uses it.")
        return True
    except Exception as e:
        log(f"GPU speed-up failed: {e}")
        return False

def log_path():
    return pathlib.Path.home() / "FoldingHub" / "helper.log"

def redact_log(text):
    """Takes the computer's user name out of file paths before a log is sent, and keeps at most the last 120 KB."""
    names = {pathlib.Path.home().name}
    try: names.add(os.environ.get("USERNAME") or os.environ.get("USER") or "")
    except Exception: pass
    text = text[-120_000:]
    text = re.sub(r"(?i)([A-Z]:[\\/]+Users[\\/]+)[^\\/\s\"']+", r"\1<user>", text)
    text = re.sub(r"(/(?:home|Users)/)[^/\s\"']+", r"\1<user>", text)
    for n in sorted((n for n in names if len(n) >= 3), key=len, reverse=True):
        text = re.sub(re.escape(n), "<user>", text, flags=re.I)
    return text

def upload_log(server, log, note="", opener=None):
    """Sends the helper log (user name removed from paths) to the site owner. Returns True on success."""
    try:
        f = log_path()
        if not f.exists():
            log("There is no log file yet. Start helping for a minute, then try again."); return False
        text = redact_log(f.read_text(encoding="utf-8", errors="replace"))
        wid = ""
        try: wid = (pathlib.Path.home() / ".folding_hub_id").read_text().strip()
        except Exception: pass
        body = json.dumps({"text": text, "worker": wid, "version": APP_VERSION, "note": note}).encode()
        req = urllib.request.Request(site_url(server, "/api/helper-log"), data=body, headers={"Content-Type": "application/json"})
        with (opener or urllib.request.urlopen)(req, timeout=30) as r:
            d = json.load(r)
        log(f"Log sent to the site owner (reference {d.get('id', '?')}). Thank you.")
        return True
    except Exception as e:
        log(f"Could not send the log: {e}")
        return False

def ensure_uv(log):
    exe = data_dir() / "bin" / ("uv.exe" if os.name == "nt" else "uv")
    if exe.exists():
        return exe
    name = UV_FILES.get((platform.system(), platform.machine()))
    if not name:
        raise RuntimeError(f"No installer for {platform.system()} {platform.machine()}. Folding@home is the better fit here.")
    log("Downloading the setup tool (uv)...")
    exe.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        arc = pathlib.Path(td) / name
        urllib.request.urlretrieve(UV_BASE + name, arc)
        if name.endswith(".zip"):
            with zipfile.ZipFile(arc) as z:
                member = next(m for m in z.namelist() if os.path.basename(m) == exe.name)
                exe.write_bytes(z.read(member))
        else:
            with tarfile.open(arc) as t:
                member = next(m for m in t.getmembers() if os.path.basename(m.name) == exe.name and m.isfile())
                exe.write_bytes(t.extractfile(member).read())
    exe.chmod(0o755)
    return exe

def install_components(log, packages=None, with_torch=True, light=False, dock=False):
    """One-time setup in the app's own folder: a private Python, GPU PyTorch and Boltz. Returns True on success."""
    try:
        uv = ensure_uv(log)
        venv = data_dir() / "venv"
        if not venv_python().exists():
            if run_logged([uv, "venv", "--python", "3.12", venv], log): return False
        py = venv_python()
        if light:                                   # CPU work only (CRISPR checks, docking): no PyTorch, no Boltz
            packages = LIGHT_PACKAGES; with_torch = False
        if dock:
            packages = (packages or PACKAGES) + DOCK_PACKAGES
        packages = list(packages or PACKAGES) + [x for x in RNA_PACKAGES if x not in (packages or PACKAGES)]
        if with_torch:
            log("Installing GPU PyTorch (large download, 5 to 15 minutes)...")
            if run_logged([uv, "pip", "install", "--python", py, "torch", "--extra-index-url", CUDA_INDEX], log): return False
        log("Installing helpers..." if light else "Installing Boltz and helpers...")
        if run_logged([uv, "pip", "install", "--python", py] + (packages or PACKAGES), log): return False
        (data_dir() / "installed.json").write_text(json.dumps({"time": time.time(), "packages": packages or PACKAGES}))
        log("Setup finished.")
        return True
    except Exception as e:
        log(f"Setup failed: {e}")
        return False

def worker_command(cfg):
    w = data_dir() / "worker.py"
    shutil.copyfile(resource("worker.py"), w)          # always run the copy that shipped with this app
    cmd = [venv_python(), w, "--server", cfg["server"].rstrip("/")]
    if cfg.get("syndrome"): cmd += ["--syndrome", cfg["syndrome"]]
    if cfg.get("work") in ("boltz", "crispr", "vina"): cmd += ["--work", cfg["work"]]
    if cfg.get("name"): cmd += ["--name", cfg["name"]]
    if cfg.get("night_only"): cmd += ["--hours", f"{int(cfg['start_hour'])}-{int(cfg['end_hour'])}"]
    if not cfg.get("yield_gpu", True): cmd += ["--no-yield"]
    return cmd

class Runner:
    """Runs the worker in the background and streams its messages to log()."""
    def __init__(self, log):
        self.log, self.proc = log, None
    def running(self):
        return self.proc is not None and self.proc.poll() is None
    def start(self, cfg):
        if self.running(): return
        cmd = [str(c) for c in worker_command(cfg)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, creationflags=NOWIN,
                                     env={**os.environ, "PYTHONUNBUFFERED": "1"})
        import threading
        def pump():
            for line in self.proc.stdout:
                self.log(line.rstrip())
            self.log("Stopped.")
        threading.Thread(target=pump, daemon=True).start()
    def stop(self):
        if self.running():
            self.proc.terminate()
            try: self.proc.wait(10)
            except subprocess.TimeoutExpired: self.proc.kill()

def download_dataset(server, condition, log, scores_only=False):
    """Save the finished results for one condition (or 'all') into the user's Downloads folder."""
    import urllib.parse
    name = condition or "all"
    url = f"{server.rstrip('/')}/get/dataset/{urllib.parse.quote(name, safe='')}" + ("?scores=1" if scores_only else "")
    dest = pathlib.Path.home() / "Downloads"
    dest = dest if dest.is_dir() else data_dir()
    out = dest / (("".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)[:60]) + ("_scores.csv" if scores_only else "_results.zip"))
    try:
        log(f"Downloading results for {name}...")
        urllib.request.urlretrieve(url, out)
        log(f"Saved to {out}")
        return out
    except Exception as e:
        log(f"No results to download yet ({e}).")
        return None

def server_needs_boltz(server):
    """True if the site has waiting structure (Boltz) jobs. Used so a first-time helper does not download 10 GB for CRISPR-only work."""
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/jobs?status=queued&engine=boltz&limit=1", timeout=10) as r:
            return json.load(r).get("total", 0) > 0
    except Exception:
        return True          # cannot tell: be safe and install everything

def self_test(server, work, log):
    """Check everything a helper needs and say what is wrong in plain words. Returns True if all good."""
    ok = True
    def good(m): log("  OK: " + m)
    def bad(m):
        nonlocal ok; ok = False; log("  PROBLEM: " + m)
    log("Testing your setup...")
    sc = scan()
    if sc["driver_note"]: bad(sc["driver_note"])
    elif sc["gpu"] != "none": good(f"graphics card {sc['gpu']} ({sc['vram_gb']} GB), driver {sc['driver']}")
    else: log("  Note: no graphics card, so only CRISPR checks and drug docking will run here.")
    if sc["disk_gb"] < 3: bad(f"only {sc['disk_gb']} GB free disk space")
    else: good(f"{sc['disk_gb']} GB free disk space")
    if not server.strip(): bad("the site address box is empty"); return False
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/jobs?limit=1", timeout=15) as r:
            n = json.load(r).get("total", 0)
        good(f"the site {server.rstrip('/')} answers ({n} jobs listed)")
    except Exception as e:
        bad(f"cannot reach {server} ({e}). Check your internet connection and the address.")
    if not installed():
        bad("setup has not been done yet. Click Set up first.")
        log("Test finished with problems." if not ok else "Test finished."); return False
    py = str(venv_python())
    def probe(code, timeout=180):
        try:
            p = subprocess.run([py, "-c", code], capture_output=True, text=True, timeout=timeout, creationflags=NOWIN)
            return p.returncode == 0, (p.stdout + p.stderr).strip().splitlines()[-1:] or [""]
        except Exception as e:
            return False, [str(e)]
    r, o = probe("import requests, psutil, yaml, numpy")
    good("helper packages load") if r else bad("helper packages are broken: " + o[0] + ". Click Set up again.")
    if work in ("auto", "vina"):
        r, o = probe("import rdkit, meeko, gemmi, scipy")
        good("drug docking packages load") if r else log("  Note: drug docking packages are not installed (only needed for docking jobs).")
    if work in ("auto", "boltz") and sc["tier"] != "C":
        r, o = probe("import boltz")
        if not r: log("  Note: Boltz is not installed. Structure jobs need the full setup (click Set up).")
        else:
            good("Boltz loads")
            r, o = probe("import torch;assert torch.cuda.is_available(),'PyTorch cannot see the graphics card'")
            good("PyTorch can use the graphics card") if r else bad(o[0] + ". Update the NVIDIA driver, then restart this app.")
    try:
        w = data_dir() / "worker.py"; shutil.copyfile(resource("worker.py"), w)
        r, o = probe(f"import ast;ast.parse(open(r'{w}',encoding='utf-8').read())", 30)
        good("worker program is in place") if r else bad("worker program is damaged")
    except Exception as e:
        bad(f"worker program missing ({e})")
    log("Everything looks good. Click Start helping." if ok else "Test finished with problems. Fix the PROBLEM lines above, then test again.")
    return ok

def fetch_site(server):
    """Public settings from the site (currently the Folding@home team number). Empty values if the site is unreachable."""
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/site", timeout=10) as r:
            return json.load(r)
    except Exception:
        return {}

def fetch_conditions(server):
    try:
        with urllib.request.urlopen(server.rstrip("/") + "/api/syndromes", timeout=10) as r:
            return sorted(x["name"] for x in json.load(r))
    except Exception:
        return []


# ---------------------------------------------------------------- updates
# The update check never takes its instructions from the site the helper works for. The version and the SHA-256 fingerprint
# of each official program come from the project's GitHub repository; the program itself comes from the official site.
# If either one is tampered with alone, the fingerprints no longer match and nothing is installed.
RELEASE_URL = "https://raw.githubusercontent.com/infowars1984-design/foldinghub/main/release/latest.json"
DOWNLOAD_BASE = "https://foldinghub.org/get/"
UPDATE_FILES = {"windows": "FoldingHubHelper.exe", "linux": "foldinghub-helper-linux"}
MAX_UPDATE_BYTES = 200 * 1024 * 1024

def version_tuple(v):
    import re
    if not isinstance(v, str) or not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", v):
        raise ValueError("bad version")
    return tuple(int(x) for x in v.split("."))

def platform_key():
    return "windows" if os.name == "nt" else "linux" if sys.platform.startswith("linux") else ""

def check_update(fetch=None, key=None):
    """Returns None when up to date or when nothing can be decided, or {'version','file','sha256','size','notes'} for a newer official program.
    Anything odd in the release file (bad version, wrong file name, bad fingerprint, huge size) is treated as 'no update'."""
    import re
    try:
        if fetch is None:
            with urllib.request.urlopen(RELEASE_URL, timeout=10) as r:
                raw = r.read(100_000)
        else:
            raw = fetch()
        d = json.loads(raw)
        key = key or platform_key()
        ent = d.get(key)
        if not ent or version_tuple(d["version"]) <= version_tuple(APP_VERSION):
            return None
        if ent.get("file") != UPDATE_FILES.get(key) or not re.fullmatch(r"[0-9a-f]{64}", str(ent.get("sha256", ""))):
            return None
        size = ent.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or not 1_000_000 <= size <= MAX_UPDATE_BYTES:
            return None
        return {"version": d["version"], "file": ent["file"], "sha256": ent["sha256"], "size": size, "notes": str(d.get("notes", ""))[:300]}
    except Exception:
        return None

def download_update(info, log, dest_dir=None, opener=None):
    """Downloads the official program and checks its size and SHA-256 against the fingerprint from GitHub. Returns the file path, or None (nothing left behind)."""
    import hashlib
    dest_dir = pathlib.Path(dest_dir) if dest_dir else data_dir() / "update"
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / (info["file"] + ".download")
    try:
        log(f"Downloading version {info['version']} ({round(info['size'] / 2**20, 1)} MB)...")
        h, n = hashlib.sha256(), 0
        with (opener or urllib.request.urlopen)(DOWNLOAD_BASE + info["file"], timeout=60) as r, open(out, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b: break
                n += len(b)
                if n > info["size"]:
                    raise ValueError("the file is larger than announced")
                h.update(b); f.write(b)
        if n != info["size"] or h.hexdigest() != info["sha256"]:
            raise ValueError("the downloaded file does not match its official fingerprint")
        # The bytes were fine in memory; check what actually reached the disk too (a disk or sync problem can leave a full-size file with holes).
        h2 = hashlib.sha256()
        with open(out, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h2.update(b)
        if out.stat().st_size != info["size"] or h2.hexdigest() != info["sha256"]:
            raise ValueError("the file was damaged while saving it to disk")
        log("Checked: the file matches its official fingerprint, also as saved on disk.")
        return out
    except Exception as e:
        log(f"Update NOT installed: {e}")
        try: out.unlink()
        except OSError: pass
        return None

def update_script(new_file, target, pid, logf, sha256=None):
    """The Windows batch file that waits for this program to exit, swaps the new file in, checks it, restarts (or puts the old program back)."""
    return "\r\n".join([
        "@echo off",
        f'echo %date% %time% waiting for pid {pid} > "{logf}"',
        "set N=0",
        ":wait",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (ping -n 2 127.0.0.1 >nul & goto wait)",
        ":move",
        f'move /y "{target}" "{target}.old" >nul 2>>"{logf}"',
        "if errorlevel 1 goto retry",
        f'move /y "{new_file}" "{target}" >nul 2>>"{logf}"',
        "if errorlevel 1 goto rollback",
    ] + ([
        f'certutil -hashfile "{target}" SHA256 2>nul | findstr /i "{sha256}" >nul',
        "if errorlevel 1 goto rollback",
    ] if sha256 else []) + [
        ":done",
        f'echo %date% %time% swapped and checked >> "{logf}"',
        f'del "{target}.old" >nul 2>&1',
        "set PYINSTALLER_RESET_ENVIRONMENT=1",      # the new copy must not reuse this copy's unpacked files (they are gone once it exits)
        "set _MEIPASS2=",
        f'start "" "{target}"',
        '(goto) 2>nul & del "%~f0"',
        ":retry",
        "set /a N+=1",
        "if %N% GEQ 30 goto fail",
        "ping -n 2 127.0.0.1 >nul",
        "goto move",
        ":rollback",
        f'echo %date% %time% the new file did not check out, putting the old program back >> "{logf}"',
        f'if exist "{target}" del "{target}" >nul 2>&1',
        f'move /y "{target}.old" "{target}" >nul 2>>"{logf}"',
        f'start "" "{target}"',
        '(goto) 2>nul & del "%~f0"',
        ":fail",
        f'echo %date% %time% could not replace the program >> "{logf}"',
""])


def site_url(address, page=""):
    """The site address typed in the app (with or without https://), plus a page path. Falls back to the official site."""
    a = (address or "").strip().rstrip("/") or "https://foldinghub.org"
    if not re.match(r"^https?://", a, re.I): a = "https://" + a
    return a + page

def restart_script(target, pid, logf):
    """Windows batch file: wait for this program to exit, then start it again with a clean packaging environment."""
    return "\r\n".join([
        "@echo off",
        f'echo %date% %time% restart: waiting for pid {pid} > "{logf}"',
        "set N=0",
        ":wait",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (set /a N+=1 & if %N% LSS 60 (ping -n 2 127.0.0.1 >nul & goto wait))",
        "set PYINSTALLER_RESET_ENVIRONMENT=1",
        "set _MEIPASS2=",
        f'start "" "{target}"',
        '(goto) 2>nul & del "%~f0"',
        ""])

def restart_app(log, popen=None):
    """Closes nothing itself: arranges for a fresh copy of this app to start once this one exits. Returns True when that is arranged."""
    try:
        if getattr(sys, "frozen", False) and os.name == "nt":
            bat = pathlib.Path(tempfile.gettempdir()) / "foldinghub-restart.bat"
            bat.write_text(restart_script(pathlib.Path(sys.executable), os.getpid(), pathlib.Path(tempfile.gettempdir()) / "foldinghub-restart.log"))
            run = popen or subprocess.Popen
            flags = NOWIN | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                run(["cmd", "/c", str(bat)], creationflags=flags | 0x01000000, close_fds=True)
            except OSError:
                run(["cmd", "/c", str(bat)], creationflags=flags, close_fds=True)
            return True
        if not getattr(sys, "frozen", False):
            env = dict(os.environ)
            (popen or subprocess.Popen)([sys.executable] + sys.argv, env=env, close_fds=True)
            return True
        log("Restart is only set up for Windows. Close the app and open it again.")
        return False
    except Exception as e:
        log(f"Could not restart: {e}")
        return False

def apply_update(new_file, log, target=None, pid=None, popen=None, sha256=None):
    """Windows, running as the packaged program: swap the new file in after this program exits, then start it again.
    Anywhere else (or if the folder cannot be written): save the file in Downloads and say so. Returns 'restart', 'saved' or 'failed'."""
    new_file = pathlib.Path(new_file)
    target = pathlib.Path(target) if target else (pathlib.Path(sys.executable) if getattr(sys, "frozen", False) else None)
    if os.name == "nt" and target is not None and target.suffix.lower() == ".exe":
        try:
            probe = target.parent / ".fh-write-test"
            probe.write_text("x"); probe.unlink()
            bat = pathlib.Path(tempfile.gettempdir()) / "foldinghub-update.bat"
            pid = pid or os.getpid()
            tmpdir = pathlib.Path(tempfile.gettempdir())
            logf = tmpdir / "foldinghub-update.log"
            bat.write_text(update_script(new_file, target, pid, logf, sha256))
            run = popen or subprocess.Popen
            flags = NOWIN | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                run(["cmd", "/c", str(bat)], creationflags=flags | 0x01000000, close_fds=True)  # 0x01000000 = break away from the parent's job
            except OSError:
                run(["cmd", "/c", str(bat)], creationflags=flags, close_fds=True)
            log("The update will be installed as soon as this window closes, and the app will open again.")
            return "restart"
        except Exception as e:
            log(f"Could not replace the program in place ({e}).")
    try:
        dl = pathlib.Path.home() / "Downloads"
        dl = dl if dl.is_dir() else data_dir()
        final = dl / new_file.name
        if final.exists(): final = dl / (new_file.stem + "-new" + new_file.suffix)
        shutil.move(str(new_file), str(final))
        log(f"The new version is saved as {final}. Close this app and open that file instead.")
        return "saved"
    except Exception as e:
        log(f"Could not save the update: {e}")
        return "failed"
