"""Folding Hub Helper: a small program that lends your computer to rare disease research.
Window version by default. `--cli scan | install | run` works without a window."""
import os, sys, queue, webbrowser, threading
import helper_core as core
import autostart
APP_NAME = "Folding Hub Helper"

def cli(argv):
    cfg = core.load_config()
    if "--server" in argv: cfg["server"] = argv[argv.index("--server") + 1]
    if "--work" in argv: cfg["work"] = argv[argv.index("--work") + 1]
    cmd = argv[argv.index("--cli") + 1] if len(argv) > argv.index("--cli") + 1 else "scan"
    log = print
    s = core.scan()
    print(f"GPU: {s['gpu']} ({s['vram_gb']} GB). Tier {s['tier']}. {s['message']}")
    if cmd == "scan": return 3 if s["tier"] == "C" else 0
    light = s["tier"] == "C" or cfg.get("work") in ("crispr", "vina")
    dock = cfg.get("work", "auto") in ("auto", "vina")
    if s["tier"] == "C" and cfg.get("work") == "boltz": print("Structure jobs need a graphics card. Use --work crispr or --work vina, or Folding@home: https://foldingathome.org/start-folding/"); return 3
    if cmd == "install": return 0 if core.install_components(log, light=light, dock=dock) else 1
    if cmd == "run":
        if not core.installed(): print("Run with 'install' first."); return 1
        r = core.Runner(log); r.start(cfg)
        try: r.proc.wait()
        except KeyboardInterrupt: r.stop()
        return 0
    return 2

def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk(); root.title("Folding Hub Helper " + core.APP_VERSION); root.geometry("680x720")
    q = queue.Queue(); log = q.put
    cfg = core.load_config(); runner = core.Runner(log); info = core.scan()
    pad = {"padx": 12, "pady": 4}
    ttk.Label(root, text="Folding Hub Helper", font=("TkDefaultFont", 16, "bold")).pack(anchor="w", **pad)
    ttk.Label(root, text="Lend your computer to rare disease research. You can stop at any time.").pack(anchor="w", **pad)
    ttk.Label(root, text="Setup downloads a private Python and, for structure jobs, GPU PyTorch and Boltz (about 10 GB). CRISPR checks need only a small download, and drug docking about 150 MB. Your condition choice only decides which jobs you get. There is nothing extra to download for it.", wraplength=600, foreground="#555").pack(anchor="w", **pad)
    status = ttk.Label(root, text=f"Your computer: {info['gpu']} ({info['vram_gb']} GB). {info['message']}", wraplength=600); status.pack(anchor="w", **pad)
    if info.get("driver_note"): ttk.Label(root, text="Driver check: " + info["driver_note"], wraplength=600, foreground="#b00020").pack(anchor="w", **pad)

    f = ttk.Frame(root); f.pack(fill="x", **pad)
    ttk.Label(f, text="Site address").grid(row=0, column=0, sticky="w")
    server = tk.StringVar(value=cfg["server"]); ttk.Entry(f, textvariable=server, width=48).grid(row=0, column=1, sticky="we", padx=8)
    ttk.Label(f, text="Condition").grid(row=1, column=0, sticky="w")
    cond = tk.StringVar(value=cfg["syndrome"] or "Any condition")
    cb = ttk.Combobox(f, textvariable=cond, values=["Any condition"], width=45, state="readonly"); cb.grid(row=1, column=1, sticky="we", padx=8, pady=4)
    ttk.Label(f, text="Work on").grid(row=6, column=0, sticky="w")
    WORKS = {"Automatic": "auto", "Protein structure jobs only": "boltz", "CRISPR checks only (no graphics card needed)": "crispr", "Drug docking only (no graphics card needed)": "vina"}
    work = tk.StringVar(value=next((k for k, v in WORKS.items() if v == cfg.get("work", "auto")), "Automatic"))
    ttk.Combobox(f, textvariable=work, values=list(WORKS), width=45, state="readonly").grid(row=6, column=1, sticky="we", padx=8, pady=4)
    ttk.Label(f, text="Display name (optional)").grid(row=4, column=0, sticky="w")
    nm = tk.StringVar(value=cfg.get("name", "")); ttk.Entry(f, textvariable=nm, width=28).grid(row=4, column=1, sticky="w", padx=8)
    ttk.Label(f, text="Shown on the top-100 board. Leave empty to stay anonymous.", foreground="#555").grid(row=5, column=1, sticky="w", padx=8)
    night = tk.BooleanVar(value=cfg["night_only"]); ttk.Checkbutton(f, text="Only run at night (10 pm to 7 am)", variable=night).grid(row=2, column=1, sticky="w", padx=8)
    yld = tk.BooleanVar(value=cfg["yield_gpu"]); ttk.Checkbutton(f, text="Wait while my graphics card is busy (games, video)", variable=yld).grid(row=3, column=1, sticky="w", padx=8)
    boot = tk.BooleanVar(value=autostart.is_enabled(APP_NAME))
    if autostart.supported():
        def toggle_boot():
            ok = autostart.set_enabled(APP_NAME, boot.get(), "--auto")
            boot.set(autostart.is_enabled(APP_NAME))
            log(("Will start by itself when you sign in and begin helping (it stays minimized). Untick to turn off." if boot.get() else "Will not start by itself.") if ok else "Could not change the start-up setting on this computer.")
        ttk.Checkbutton(f, text="Start automatically when I sign in, and begin helping", variable=boot, command=toggle_boot).grid(row=7, column=1, sticky="w", padx=8)
    f.columnconfigure(1, weight=1)

    def refresh_conditions():
        if server.get().strip():
            names = core.fetch_conditions(server.get())
            if names: cb["values"] = ["Any condition"] + names
    def collect():
        cfg.update(server=server.get().strip(), syndrome="" if cond.get() == "Any condition" else cond.get(), name=nm.get().strip(), work=WORKS[work.get()], night_only=night.get(), yield_gpu=yld.get())
        core.save_config(cfg)

    bar = ttk.Frame(root); bar.pack(fill="x", **pad)
    bar2 = ttk.Frame(root); bar2.pack(fill="x", padx=12, pady=(0, 6))       # second row: links, restart, add-ons
    btn = ttk.Button(bar); btn.pack(side="left")
    def do_results():
        collect(); s = server.get().strip()
        if s: threading.Thread(target=lambda: core.download_dataset(s, cfg["syndrome"], log), daemon=True).start()
    ttk.Button(bar, text="Save finished results", command=do_results).pack(side="left", padx=8)
    def do_fah():
        def go():
            d = core.fetch_site(server.get()) if server.get().strip() else {}
            if d.get("fah_team"): log(f"Folding@home: when you set it up, enter Team {d['fah_team']} ({d.get('fah_team_name', '')}) so your work counts for us.")
            webbrowser.open("https://foldingathome.org/start-folding/")
        threading.Thread(target=go, daemon=True).start()
    fah = ttk.Button(bar, text="Get Folding@home", command=do_fah); fah.pack(side="left", padx=8)
    def do_test():
        collect(); w = WORKS[work.get()]
        threading.Thread(target=lambda: core.self_test(server.get().strip(), w, log), daemon=True).start()
    ttk.Button(bar, text="Test my setup", command=do_test).pack(side="left", padx=8)
    ttk.Button(bar2, text="Start page", command=lambda: webbrowser.open(core.site_url(server.get()))).pack(side="left", padx=8)
    ttk.Button(bar2, text="Top 100", command=lambda: webbrowser.open(core.site_url(server.get(), "/leaderboard.html"))).pack(side="left", padx=8)
    def do_restart():
        if not messagebox.askyesno("Restart Folding Hub Helper", "Restart the app now? Any job in progress goes back in the queue."): return
        runner.stop()
        if core.restart_app(log): root.after(500, root.destroy)
    ttk.Button(bar2, text="Restart app", command=do_restart).pack(side="left", padx=8)
    rna_btn = ttk.Button(bar2, text="Add RNA folding (2 MB)"); rna_btn.pack(side="left", padx=8)
    def do_rna():
        rna_btn.config(state="disabled", text="Installing...")
        def go():
            ok = core.install_rna(log)
            root.after(0, lambda: rna_btn.config(state="disabled" if ok else "normal", text="RNA folding: installed" if ok else "Add RNA folding (2 MB)"))
        threading.Thread(target=go, daemon=True).start()
    rna_btn.config(command=do_rna)
    def rna_check():
        if core.rna_installed(): root.after(0, lambda: rna_btn.config(state="disabled", text="RNA folding: installed"))
    threading.Thread(target=rna_check, daemon=True).start()
    boltz_btn = ttk.Button(bar2, text="Add GPU structure jobs (10 GB)"); boltz_btn.pack(side="left", padx=8)
    def do_boltz():
        if not messagebox.askyesno("Add GPU structure jobs", "This downloads GPU PyTorch and Boltz (about 10 GB, 10 to 30 minutes) into the app's own folder. It needs an NVIDIA graphics card. Continue?"): return
        boltz_btn.config(state="disabled", text="Installing (large download)...")
        def go():
            ok = core.install_boltz(log)
            if not ok: show_vc_if_needed(core.boltz_problem())
            root.after(0, lambda: boltz_btn.config(state="disabled" if ok else "normal", text="GPU structure jobs: installed" if ok else "Add GPU structure jobs (10 GB)"))
        threading.Thread(target=go, daemon=True).start()
    boltz_btn.config(command=do_boltz)
    kern_btn = ttk.Button(bar2, text="Add GPU speed-up"); kern_btn.pack(side="left", padx=8)
    def do_kern():
        if not core.kernels_supported():
            messagebox.showinfo("GPU speed-up", "NVIDIA only publishes the GPU speed-up for Linux, not for Windows or Mac. Structure jobs still work here in Boltz's standard mode, just somewhat slower. Nothing needs to be done."); return
        if not messagebox.askyesno("Add GPU speed-up", "This adds NVIDIA's optional fast GPU code for structure jobs (a few hundred MB) to the app's own folder. If it does not work on this computer it is removed again. Continue?"): return
        kern_btn.config(state="disabled", text="Installing...")
        def go():
            ok = core.install_kernels(log)
            root.after(0, lambda: kern_btn.config(state="disabled" if ok else "normal", text="GPU speed-up: installed" if ok else "Add GPU speed-up"))
        threading.Thread(target=go, daemon=True).start()
    kern_btn.config(command=do_kern)
    def kern_check():
        if core.kernels_installed(): root.after(0, lambda: kern_btn.config(state="disabled", text="GPU speed-up: installed"))
    threading.Thread(target=kern_check, daemon=True).start()
    def do_sendlog():
        if not messagebox.askyesno("Send log", "This sends the helper's log file (what this program has printed, with your user name removed from file paths) to the person running this site, to help fix a problem. It does not include your files or any personal data. Send it now?"): return
        threading.Thread(target=lambda: core.upload_log(server.get().strip(), log), daemon=True).start()
    ttk.Button(bar2, text="Send log", command=do_sendlog).pack(side="left", padx=8)
    vc_btn = None
    if os.name == "nt":
        def do_vc():
            if not messagebox.askyesno("Fix Windows runtime", "Structure jobs need Microsoft's free Visual C++ runtime. This opens Microsoft's own download page (vc_redist.x64.exe, about 25 MB). Run the file it downloads, then restart this app.\n\nOpen the download now?"): return
            webbrowser.open(core.VC_REDIST_URL); log("Opened Microsoft's Visual C++ runtime download. Run it, then restart this app.")
        vc_btn = ttk.Button(bar2, text="Fix Windows runtime", command=do_vc)       # only shown when PyTorch fails with the missing-runtime error
    def show_vc_if_needed(problem):
        if vc_btn is not None and core.needs_vc_runtime(problem):
            root.after(0, lambda: vc_btn.pack(side="left", padx=8))
    def boltz_check():
        problem = core.boltz_problem()
        if not problem: root.after(0, lambda: boltz_btn.config(state="disabled", text="GPU structure jobs: installed"))
        else: show_vc_if_needed(problem)
    threading.Thread(target=boltz_check, daemon=True).start()
    upd = {"info": None}
    def do_update():
        info = upd["info"]
        if not info: return
        if not messagebox.askyesno("Update Folding Hub Helper", f"Version {info['version']} is available (you have {core.APP_VERSION}).\n\nThe new program is downloaded from foldinghub.org and checked against a fingerprint published on GitHub before anything is installed. The app will close and open again.\n\nUpdate now?"):
            return
        def go():
            path = core.download_update(info, log)
            if not path: return
            runner.stop()
            res = core.apply_update(path, log, sha256=info["sha256"])
            if res == "restart": root.after(500, root.destroy)
        threading.Thread(target=go, daemon=True).start()
    upd_bar = ttk.Frame(root)
    upd_lbl = ttk.Label(upd_bar, text="", foreground="#8a5a00"); upd_lbl.pack(side="left")
    ttk.Button(upd_bar, text="Update now", command=do_update).pack(side="left", padx=8)
    def do_check(quiet=False):
        def go():
            info = core.check_update(); upd["info"] = info
            if info:
                def show_bar():
                    upd_lbl.config(text=f"A new version ({info['version']}) is available. You have {core.APP_VERSION}.")
                    upd_bar.pack(fill="x", padx=12, before=prog)
                root.after(0, show_bar)                          # window changes only from the window's own thread
                log(f"Update available: {info['version']}." + (" " + info["notes"] if info["notes"] else ""))
            elif not quiet:
                log(f"You have the newest version ({core.APP_VERSION}), or the update check could not be reached.")
        threading.Thread(target=go, daemon=True).start()
    ttk.Button(bar2, text="Check for updates", command=lambda: do_check()).pack(side="left", padx=8)
    state = ttk.Label(bar, text=""); state.pack(side="left", padx=8)
    prog = ttk.Frame(root); prog.pack(fill="x", padx=12)
    pbar = ttk.Progressbar(prog, mode="indeterminate"); stage = ttk.Label(prog, text="", foreground="#555")
    box = tk.Text(root, height=16, state="disabled", wrap="word"); box.pack(fill="both", expand=True, **pad)

    STAGES = [("Downloading the setup tool", "Step 1: downloading the setup tool"), ("Installing GPU PyTorch", "Step 2: downloading GPU PyTorch (largest part, 5 to 15 minutes)"),
              ("Installing Boltz", "Step 3: installing Boltz and helpers"), ("Installing helpers", "Step 2: installing helpers")]
    def show(line):
        for key, txt in STAGES:
            if line.startswith(key): stage.config(text=txt)
        if line.startswith("Setup finished"): stage.config(text="Setup finished.")
        box.config(state="normal"); box.insert("end", line + "\n"); box.see("end"); box.config(state="disabled")
    def pump():
        try:
            while True: show(q.get_nowait())
        except queue.Empty: pass
        state.config(text="Helping now" if runner.running() else "")
        light = is_light()
        if busy["v"]:
            if not pbar.winfo_ismapped(): pbar.pack(fill="x", pady=2); stage.pack(anchor="w"); pbar.start(12)
        elif pbar.winfo_ismapped(): pbar.stop(); pbar.pack_forget()
        if busy["v"]: pass
        elif info["tier"] == "C" and WORKS[work.get()] == "boltz": btn.config(text="Pick CRISPR checks or drug docking above (no graphics card)", state="disabled")
        elif not core.installed(): btn.config(text="Set up (small download)" if light else "Set up (one time, large download)", command=do_setup, state="normal")
        elif runner.running(): btn.config(text="Stop", command=do_stop, state="normal")
        else: btn.config(text="Start helping", command=do_start, state="normal")
        root.after(300, pump)
    busy = {"v": False}
    need = {"boltz": True, "t": 0.0}
    def is_light():
        if info["tier"] == "C" or WORKS[work.get()] in ("crispr", "vina"): return True
        if WORKS[work.get()] == "auto" and server.get().strip():
            import time as _t
            if _t.time() - need["t"] > 30:          # ask the site at most every 30 s, off the window thread
                need["t"] = _t.time()
                threading.Thread(target=lambda: need.update(boltz=core.server_needs_boltz(server.get())), daemon=True).start()
            return not need["boltz"]
        return False
    def do_setup():
        light = is_light()
        need = 4 if light else 16
        if info["disk_gb"] < need: messagebox.showwarning("Not enough space", f"About {need} GB of free disk space is needed."); return
        busy["v"] = True; stage.config(text="Starting setup..."); btn.config(state="disabled", text="Setting up...")
        dock = WORKS[work.get()] in ("auto", "vina")      # read the setting here, on the window thread
        def job():
            try:
                ok = core.install_components(log, light=light, dock=dock)
                if not ok: log("Setup did not finish. Copy the messages above and send them to the site owner.")
            except Exception as e:
                log(f"Setup failed: {e}")
            finally:
                busy["v"] = False
        threading.Thread(target=job, daemon=True).start()
    def do_start():
        if not server.get().strip(): messagebox.showinfo("Site address needed", "Type the site address you were given."); return
        collect(); runner.start(cfg)
    def do_stop():
        runner.stop(); log("Stopped. Any job in progress goes back in the queue.")
    def quit_():
        runner.stop(); root.destroy()
    root.protocol("WM_DELETE_WINDOW", quit_)
    log("How it works: 1) click Set up (first time only), 2) when it says Setup finished, click Start helping. Messages appear in this box.")
    if not server.get().strip(): log("The site address box is empty. Type the address you were given, for example https://foldinghub.org")
    if info["tier"] == "C": log("This computer has no graphics card for protein structure jobs. It can run CRISPR checks and drug docking, or you can use Folding@home (button above).")
    threading.Thread(target=refresh_conditions, daemon=True).start()
    do_check(quiet=True)                         # only tells you; it never installs anything by itself, not even when started at sign-in
    if "--auto" in sys.argv:                     # started by Windows at sign-in: stay out of the way and start working
        root.iconify()
        if core.installed() and server.get().strip():
            collect(); runner.start(cfg); log("Started automatically at sign-in.")
        else: log("Automatic start: setup is not finished yet, so nothing was started. Open this window and click Set up.")
    pump(); root.mainloop()

if __name__ == "__main__":
    if "--cli" in sys.argv: sys.exit(cli(sys.argv))
    try: gui()
    except Exception as e:
        print("No window available:", e); print("Use: helper --cli scan | install | run"); sys.exit(1)
