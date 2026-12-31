"""Folding Hub server as one program. Double-click it and a window opens with buttons; the site starts on port 8000.
On a computer with no screen (or with --headless) it runs without a window and prints to the console.
First run: creates folding-hub.env next to the program with a random admin token, and a hubdata folder for the database and results.
Keep both. Back up hubdata/."""
import os, sys, secrets, pathlib
try: sys.stdout.reconfigure(line_buffering=True)
except Exception: pass

base = pathlib.Path(sys.executable).parent if getattr(sys, "frozen", False) else pathlib.Path.cwd()
envfile = base / "folding-hub.env"
first = not envfile.exists()
if first:
    envfile.write_text(f"ADMIN_TOKEN={secrets.token_urlsafe(24)}\nREPLICAS=2\nPUBLIC_URL=\nPORT=8000\n")
    try: envfile.chmod(0o600)
    except OSError: pass
for line in envfile.read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        if v.strip(): os.environ.setdefault(k.strip(), v.strip())
data = pathlib.Path(os.environ["DATA_DIR"]) if os.environ.get("DATA_DIR") else base / "hubdata"     # DATA_DIR in folding-hub.env moves it to another drive
(data / "results").mkdir(parents=True, exist_ok=True)
(data / "downloads").mkdir(parents=True, exist_ok=True)
os.environ.setdefault("DB", str(data / "jobs.db"))
os.environ.setdefault("RESULTS", str(data / "results"))
os.environ.setdefault("DOWNLOADS_DIR", str(data / "downloads"))

def main():
    import app as hub
    port = int(os.environ.get("PORT", "8000"))
    if "--headless" not in sys.argv and not os.environ.get("FOLDING_HUB_HEADLESS"):
        try:
            import tkinter
            tkinter.Tk().destroy()          # fails on a server with no screen
            gui_ok = True
        except Exception:
            gui_ok = False
        if gui_ok:
            from server_gui import run_gui
            return run_gui(base, envfile, data, hub, port)
        print("No screen found, starting without a window.")
    import uvicorn
    print("Folding Hub is starting.")
    print(f"  Site:          http://localhost:{port}")
    print(f"  Settings file: {envfile}  (holds your admin token, keep it private)")
    print(f"  Data folder:   {data}  (back this up)")
    print(f"  Built apps for volunteers go in: {data / 'downloads'}")
    if first: print("  A new admin token was created in the settings file.")
    print("Close this window to stop the site.")
    uvicorn.run(hub.app, host="0.0.0.0", port=port, log_level="warning")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("The server could not start:", e)
        input("Press Enter to close.")
