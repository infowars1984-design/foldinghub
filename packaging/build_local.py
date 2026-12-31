"""Build the two programs for the computer you run this on (Windows makes .exe files, Linux makes Linux programs).
    pip install pyinstaller -r server/requirements.txt requests psutil pyyaml
    python packaging/build_local.py            # optional: SITE_URL=https://your-site python packaging/build_local.py
Results are in dist/. Put them in hubdata/downloads/ on your server and they appear on the Downloads page."""
import os, sys, subprocess, pathlib
root = pathlib.Path(__file__).resolve().parent.parent
sep = os.pathsep
win = os.name == "nt"
suffix = ".exe" if win else "-linux"
site = os.environ.get("SITE_URL", "").rstrip("/")
(root / "packaging" / "default_server.txt").write_text(site or "__NOT_SET__")

def pyi(*args):
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", *args], cwd=root)

pyi("--name", "FoldingHubServer" if win else "foldinghub-server-linux", "--paths", "server", "--collect-submodules", "uvicorn",
    "--hidden-import", "multipart", "--hidden-import", "python_multipart", "--hidden-import", "server_gui",
    *(["--windowed"] if win else []),
    "--add-data", f"server/static{sep}static", "--add-data", f"server/installers{sep}installers",
    "--add-data", f"data{sep}data", "--add-data", f"tools{sep}tools", "packaging/server_main.py")
pyi("--name", "FoldingHubHelper" if win else "foldinghub-helper-linux", "--paths", "packaging",
    *(["--windowed"] if win else []),
    "--add-data", f"server/static/worker.py{sep}.", "--add-data", f"packaging/default_server.txt{sep}.", "--add-data", f"LICENSE{sep}.", "packaging/helper_app.py")
print("Built:", *sorted(p.name for p in (root / "dist").iterdir()))
