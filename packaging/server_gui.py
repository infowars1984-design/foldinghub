"""Window for the Folding Hub server: buttons instead of a command line.
Start/stop the site, see progress, manage jobs and participants, make researcher keys, back up, change settings.
Everything here calls the same tested server code (admin actions go through the local admin endpoints)."""
import os, sys, json, time, queue, shutil, sqlite3, zipfile, pathlib, secrets, threading, webbrowser, urllib.request, urllib.error
import tkinter as tk
import autostart
from tkinter import ttk, messagebox, filedialog, simpledialog


class LogStream:
    """Stands in for stdout/stderr (a windowed program has none) and feeds the Log tab."""
    def __init__(self, q, path):
        self.q, self.f = q, open(path, "a", buffering=1, encoding="utf-8")
    def write(self, s):
        if s and s.strip():
            self.q.put(s.rstrip()); self.f.write(s if s.endswith("\n") else s + "\n")
        return len(s or "")
    def flush(self): pass
    def isatty(self): return False


class ServerRunner:
    def __init__(self, hub, port):
        self.hub, self.port, self.server, self.thread = hub, port, None, None
    def running(self):
        return bool(self.thread and self.thread.is_alive() and self.server and self.server.started)
    def alive(self):
        return bool(self.thread and self.thread.is_alive())
    def start(self):
        import uvicorn
        if self.alive(): return
        cfg = uvicorn.Config(self.hub.app, host="0.0.0.0", port=self.port, log_level="warning", log_config=None)
        self.server = uvicorn.Server(cfg)
        def run():
            try: self.server.run()
            except BaseException as e: print("Server stopped:", e)
        self.thread = threading.Thread(target=run, daemon=True); self.thread.start()
    def stop(self):
        if self.server: self.server.should_exit = True
        if self.thread: self.thread.join(8)


def lan_address(port):
    """The address other computers on the home network can use (no data is sent anywhere)."""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("10.255.255.255", 1)); ip = s.getsockname()[0]; s.close()
        return f"http://{ip}:{port}"
    except OSError:
        return f"http://localhost:{port}"

def read_env(path):
    out = {}
    for line in pathlib.Path(path).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1); out[k.strip()] = v.strip()
    return out

def write_env(path, d):
    pathlib.Path(path).write_text("".join(f"{k}={v}\n" for k, v in d.items()))
    try: os.chmod(path, 0o600)
    except OSError: pass


def run_gui(base, envfile, data, hub, port):
    root = tk.Tk(); root.title("Folding Hub Server"); root.geometry("900x640"); root.minsize(760, 520)
    logq = queue.Queue()
    if sys.stdout is None or getattr(sys, "frozen", False):
        sys.stdout = sys.stderr = LogStream(logq, data / "server.log")
    runner = ServerRunner(hub, port)
    token = lambda: os.environ.get("ADMIN_TOKEN", "")
    url = f"http://localhost:{port}"
    pad = {"padx": 10, "pady": 4}

    def admin(path, body):
        """Calls the local admin endpoints. Needs the site to be running."""
        if not runner.running():
            raise RuntimeError("Start the site first (the Start button at the top).")
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Admin-Token": token()})
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try: detail = json.loads(e.read()).get("detail", e.code)
            except Exception: detail = e.code
            raise RuntimeError(str(detail))

    def guard(fn):
        def inner(*a):
            try: return fn(*a)
            except Exception as e: messagebox.showerror("Folding Hub", str(e))
        return inner

    def q(sql, args=()):
        c = hub.db()
        try: return c.execute(sql, args).fetchall()
        finally: c.close()

    # ---------- top bar ----------
    top = ttk.Frame(root); top.pack(fill="x", **pad)
    status = ttk.Label(top, text="Stopped", font=("TkDefaultFont", 12, "bold")); status.pack(side="left")
    btn_start = ttk.Button(top, text="Start site"); btn_start.pack(side="left", padx=10)
    btn_stop = ttk.Button(top, text="Stop site"); btn_stop.pack(side="left")
    ttk.Button(top, text="Open site", command=lambda: webbrowser.open(url)).pack(side="right")
    ttk.Button(top, text="Open Downloads page", command=lambda: webbrowser.open(url + "/downloads.html")).pack(side="right", padx=6)
    ttk.Button(top, text="Server monitor", command=lambda: webbrowser.open(url + "/monitor.html")).pack(side="right")

    nb = ttk.Notebook(root); nb.pack(fill="both", expand=True, **pad)

    # ---------- Overview ----------
    ov = ttk.Frame(nb); nb.add(ov, text="Overview")
    counts = ttk.Label(ov, text="", font=("TkDefaultFont", 11), justify="left"); counts.pack(anchor="w", **pad)
    info = ttk.Label(ov, text="", justify="left", foreground="#555", wraplength=820); info.pack(anchor="w", **pad)
    bf = ttk.Frame(ov); bf.pack(anchor="w", **pad)
    def open_data():
        p = str(data)
        (os.startfile(p) if os.name == "nt" else webbrowser.open("file://" + p))
    ttk.Button(bf, text="Open data folder", command=open_data).pack(side="left", padx=(0, 8))
    @guard
    def backup():
        dest = filedialog.askdirectory(title="Where should the backup go? (a different drive is best)")
        if not dest: return
        out = pathlib.Path(dest) / time.strftime("folding-hub-backup-%Y%m%d-%H%M%S.zip")
        tmp = data / "backup-copy.db"
        src = sqlite3.connect(hub.DB); dst = sqlite3.connect(tmp); src.backup(dst); dst.close(); src.close()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            z.write(tmp, "jobs.db"); tmp.unlink()
            for f in pathlib.Path(hub.RESULTS).glob("*.zip"): z.write(f, "results/" + f.name)
            z.write(envfile, "folding-hub.env")
        messagebox.showinfo("Backup done", f"Saved to {out}\n\nIt contains your admin token, so keep it somewhere private.")
    ttk.Button(bf, text="Back up now", command=backup).pack(side="left")

    # ---------- Jobs ----------
    jb = ttk.Frame(nb); nb.add(jb, text="Jobs")
    jt = ttk.Frame(jb); jt.pack(fill="x", **pad)
    fstat = tk.StringVar(value="all"); fsearch = tk.StringVar()
    ttk.Combobox(jt, textvariable=fstat, values=["all", "queued", "running", "done", "failed", "disputed"], width=10, state="readonly").pack(side="left")
    ttk.Entry(jt, textvariable=fsearch, width=24).pack(side="left", padx=6)
    cols = ("id", "name", "condition", "type", "status", "score")
    jtree = ttk.Treeview(jb, columns=cols, show="headings", selectmode="extended")
    for c_, w in zip(cols, (60, 220, 200, 70, 90, 150)): jtree.heading(c_, text=c_.title()); jtree.column(c_, width=w, anchor="w")
    jtree.pack(fill="both", expand=True, **pad)
    def load_jobs():
        sql, args = "SELECT id,name,syndrome,status,metrics,COALESCE(engine,'boltz') engine FROM jobs", []
        w = []
        if fstat.get() != "all": w.append("status=?"); args.append(fstat.get())
        if fsearch.get().strip(): w.append("(name LIKE ? OR syndrome LIKE ?)"); args += [f"%{fsearch.get().strip()}%"] * 2
        rows = q(sql + (" WHERE " + " AND ".join(w) if w else "") + " ORDER BY id DESC LIMIT 400", args)
        jtree.delete(*jtree.get_children())
        for r in rows:
            m = json.loads(r["metrics"]) if r["metrics"] else {}
            jtree.insert("", "end", values=(r["id"], r["name"], r["syndrome"], "CRISPR" if r["engine"] == "crispr" else "Boltz", r["status"], ", ".join(f"{k}={v}" for k, v in list(m.items())[:2] if k != "hits_hash")))
    def selected_ids(): return [int(jtree.item(i)["values"][0]) for i in jtree.selection()]
    @guard
    def requeue():
        ids = selected_ids()
        if ids: admin("/api/admin/requeue", {"ids": ids}); load_jobs()
    @guard
    def delete():
        ids = selected_ids()
        if ids and messagebox.askyesno("Delete jobs", f"Delete {len(ids)} job(s) and their results? This cannot be undone."):
            admin("/api/admin/delete", {"ids": ids}); load_jobs()
    ttk.Button(jt, text="Refresh", command=load_jobs).pack(side="left")
    ttk.Button(jt, text="Add jobs...", command=lambda: add_jobs_dialog()).pack(side="right")
    ttk.Button(jt, text="Delete selected", command=delete).pack(side="right", padx=6)
    ttk.Button(jt, text="Run again (requeue)", command=requeue).pack(side="right")
    fstat_cb = fstat.trace_add("write", lambda *a: load_jobs()); fsearch.trace_add("write", lambda *a: load_jobs())

    @guard
    def add_jobs_dialog():
        d = tk.Toplevel(root); d.title("Add jobs"); d.geometry("560x330"); d.transient(root); d.grab_set()
        import csv
        names, genes = [], {}
        try:
            for r in csv.DictReader(open(os.path.join(hub.ROOT, "data", "syndromes.csv"), encoding="utf-8")):
                names.append(r["name"]); genes[r["name"]] = [g for g in r.get("genes", "").split(";") if g]
        except OSError: pass
        cond, gene, kind, path = tk.StringVar(), tk.StringVar(), tk.StringVar(value="fold"), tk.StringVar()
        f = ttk.Frame(d); f.pack(fill="both", expand=True, padx=14, pady=10)
        ttk.Label(f, text="Condition").grid(row=0, column=0, sticky="w", pady=4)
        cb = ttk.Combobox(f, textvariable=cond, values=sorted(names), width=48, state="readonly"); cb.grid(row=0, column=1, sticky="we")
        ttk.Label(f, text="Gene").grid(row=1, column=0, sticky="w", pady=4)
        gcb = ttk.Combobox(f, textvariable=gene, width=20); gcb.grid(row=1, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: (gcb.configure(values=genes.get(cond.get(), [])), gene.set((genes.get(cond.get()) or [""])[0])))
        ttk.Label(f, text="Type").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=kind, values=["fold", "variant", "control"], width=12, state="readonly").grid(row=2, column=1, sticky="w")
        ttk.Label(f, text="FASTA file").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=path, width=40).grid(row=3, column=1, sticky="we")
        ttk.Button(f, text="Browse...", command=lambda: path.set(filedialog.askopenfilename(filetypes=[("FASTA", "*.fa *.fasta *.txt"), ("All", "*.*")]) or path.get())).grid(row=3, column=2, padx=6)
        ttk.Label(f, text="Use public protein sequences only. Never put your son's genetic data in a job: jobs and results are public.", foreground="#a33", wraplength=500).grid(row=4, column=0, columnspan=3, sticky="w", pady=10)
        f.columnconfigure(1, weight=1)
        @guard
        def go():
            if not cond.get() or not path.get(): raise RuntimeError("Choose a condition and a FASTA file.")
            seqs = hub.parse_fasta(open(path.get(), encoding="utf-8", errors="ignore").read())
            if not seqs: raise RuntimeError("No sequences found in that file.")
            if len(seqs) > 200: raise RuntimeError("At most 200 sequences at a time.")
            jobs = [{"name": n, "syndrome": cond.get(), "gene": gene.get(), "kind": kind.get(), "yaml": hub.build_yaml([s])} for n, s in seqs.items()]
            if kind.get() == "variant" and any(n.lower().endswith("_wildtype") for n in seqs):      # chain: when all finish, compare with the wild type
                b = "gui-" + time.strftime("%Y%m%d-%H%M%S")
                for j in jobs: j.update(batch=b, on_done="compare_variants")
            for j in jobs: hub.validate(j["yaml"])
            admin("/api/jobs", jobs); d.destroy(); load_jobs()
            messagebox.showinfo("Folding Hub", f"Added {len(jobs)} job(s).")
        ttk.Button(f, text="Add", command=go).grid(row=5, column=1, sticky="e", pady=10)

    # ---------- Analyses ----------
    an = ttk.Frame(nb); nb.add(an, text="Analyses")
    ttk.Label(an, text="Built automatically when every job in a batch has finished (CRISPR guide ranking, variant comparisons).", foreground="#555").pack(anchor="w", **pad)
    atree = ttk.Treeview(an, columns=("id", "analysis", "condition", "status", "date"), show="headings", selectmode="browse")
    for c_, w in zip(("id", "analysis", "condition", "status", "date"), (50, 220, 260, 80, 140)): atree.heading(c_, text=c_.title()); atree.column(c_, width=w)
    atree.pack(fill="both", expand=True, **pad)
    def load_an():
        atree.delete(*atree.get_children())
        for r in q("SELECT id,analyzer,syndrome,status,created FROM analyses ORDER BY id DESC LIMIT 200"):
            atree.insert("", "end", values=(r["id"], {"rank_guides": "CRISPR guide ranking", "compare_variants": "Variants vs wild type", "check_controls": "Controls check"}.get(r["analyzer"], r["analyzer"]), r["syndrome"], r["status"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"]))))
    def an_open():
        s = atree.selection()
        if s: webbrowser.open(f"{url}/analysis.html#a{atree.item(s[0])['values'][0]}")
    @guard
    def an_rerun():
        s = atree.selection()
        if not s: return
        r = q("SELECT batch,analyzer FROM analyses WHERE id=?", (atree.item(s[0])["values"][0],))[0]
        admin("/api/admin/analyze", {"batch": r["batch"], "analyzer": r["analyzer"]}); load_an()
    ab = ttk.Frame(an); ab.pack(anchor="e", **pad)
    ttk.Button(ab, text="Open in browser", command=an_open).pack(side="left", padx=6); ttk.Button(ab, text="Run again now", command=an_rerun).pack(side="left")

    # ---------- Participants ----------
    pt = ttk.Frame(nb); nb.add(pt, text="Participants")
    ttk.Label(pt, text="Top helpers by points. Hiding someone removes them from the public board.", foreground="#555").pack(anchor="w", **pad)
    ptree = ttk.Treeview(pt, columns=("rank", "name", "points", "results"), show="headings", selectmode="browse")
    for c_, w in zip(("rank", "name", "points", "results"), (60, 300, 100, 100)): ptree.heading(c_, text=c_.title()); ptree.column(c_, width=w)
    ptree.pack(fill="both", expand=True, **pad)
    def load_people():
        c = hub.db()
        try: rows = hub.board(c, "", False)[:100]
        finally: c.close()
        ptree.delete(*ptree.get_children())
        for i, r in enumerate(rows): ptree.insert("", "end", values=(i + 1, hub.label(r), r["pts"], r["n"]))
    @guard
    def hide():
        s = ptree.selection()
        if not s: return
        n = ptree.item(s[0])["values"][1]
        if messagebox.askyesno("Hide", f"Remove '{n}' from the board?"): admin("/api/admin/hide-name", {"name": str(n)}); load_people()
    ttk.Button(pt, text="Hide selected from the board", command=hide).pack(anchor="e", **pad)

    # ---------- Researchers ----------
    rs = ttk.Frame(nb); nb.add(rs, text="Researchers")
    ttk.Label(rs, text="A researcher key lets someone add jobs on the Researchers page. The key is shown once, then only a scrambled copy is kept.", wraplength=820).pack(anchor="w", **pad)
    rn = tk.StringVar()
    rf = ttk.Frame(rs); rf.pack(anchor="w", **pad)
    ttk.Label(rf, text="Name or lab").pack(side="left"); ttk.Entry(rf, textvariable=rn, width=34).pack(side="left", padx=8)
    @guard
    def mkkey():
        if not rn.get().strip(): raise RuntimeError("Type who the key is for.")
        k = admin("/api/keys", {"name": rn.get().strip()})["key"]
        root.clipboard_clear(); root.clipboard_append(k)
        messagebox.showinfo("New key", f"{k}\n\nCopied to the clipboard. Send it to {rn.get().strip()} privately. It will not be shown again.")
        rn.set(""); load_keys()
    ttk.Button(rf, text="Create key", command=mkkey).pack(side="left")
    ktree = ttk.Treeview(rs, columns=("name", "created", "active"), show="headings", height=8)
    for c_, w in zip(("name", "created", "active"), (300, 180, 80)): ktree.heading(c_, text=c_.title()); ktree.column(c_, width=w)
    ktree.pack(fill="both", expand=True, **pad)
    def load_keys():
        ktree.delete(*ktree.get_children())
        for r in q("SELECT name,created,active FROM keys ORDER BY created DESC"):
            ktree.insert("", "end", values=(r["name"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"])), "yes" if r["active"] else "revoked"))
    @guard
    def revoke():
        s = ktree.selection()
        if s and messagebox.askyesno("Revoke", "Stop this key from adding jobs?"): admin("/api/admin/revoke", {"name": str(ktree.item(s[0])["values"][0])}); load_keys()
    ttk.Button(rs, text="Revoke selected", command=revoke).pack(anchor="e", **pad)

    # ---------- Settings ----------
    st = ttk.Frame(nb); nb.add(st, text="Settings")
    env = read_env(envfile); vars_ = {}
    labels = [("PUBLIC_URL", "Public address (for example https://hub.example.org). Used in installers; leave empty on a home network."),
              ("PORT", "Port"), ("REPLICAS", "Independent computers that must agree on each job (2 is the safe choice)"),
              ("DATA_LICENSE", "License text printed in downloaded datasets (for example CC BY 4.0)")]
    for r_, (k, text) in enumerate(labels):
        ttk.Label(st, text=text, wraplength=420, justify="left").grid(row=r_, column=0, sticky="w", padx=10, pady=5)
        vars_[k] = tk.StringVar(value=env.get(k, "")); ttk.Entry(st, textvariable=vars_[k], width=34).grid(row=r_, column=1, sticky="w")
    def save():
        e = read_env(envfile)
        for k, v in vars_.items(): e[k] = v.get().strip()
        write_env(envfile, e); messagebox.showinfo("Saved", "Saved. Stop and start the site for the changes to apply.")
    ttk.Button(st, text="Save settings", command=save).grid(row=len(labels), column=1, sticky="w", pady=8)
    if autostart.supported():
        boot = tk.BooleanVar(value=autostart.is_enabled("Folding Hub Server"))
        def toggle_boot():
            ok = autostart.set_enabled("Folding Hub Server", boot.get(), "--minimized")
            boot.set(autostart.is_enabled("Folding Hub Server"))
            logq.put(("The server will start by itself, minimized, when you sign in to this computer." if boot.get() else "The server will not start by itself.") if ok else "Could not change the start-up setting.")
        ttk.Checkbutton(st, text="Start the server automatically when I sign in to this computer", variable=boot, command=toggle_boot).grid(row=len(labels), column=0, sticky="w", padx=10)
    tkv = tk.StringVar(value="hidden"); shown = {"v": False}
    ttk.Label(st, text="Admin token (keep it private)").grid(row=len(labels) + 1, column=0, sticky="w", padx=10, pady=5)
    ttk.Label(st, textvariable=tkv).grid(row=len(labels) + 1, column=1, sticky="w")
    def toggle():
        shown["v"] = not shown["v"]; tkv.set(token() if shown["v"] else "hidden")
    def copy_tok(): root.clipboard_clear(); root.clipboard_append(token())
    tf = ttk.Frame(st); tf.grid(row=len(labels) + 2, column=1, sticky="w")
    ttk.Button(tf, text="Show / hide", command=toggle).pack(side="left"); ttk.Button(tf, text="Copy", command=copy_tok).pack(side="left", padx=6)
    ttk.Label(st, text="The admin buttons here work only on this computer. They are refused when a request arrives through the public tunnel.", wraplength=420, foreground="#555").grid(row=len(labels) + 3, column=0, columnspan=2, sticky="w", padx=10, pady=10)

    # ---------- Log ----------
    lg = ttk.Frame(nb); nb.add(lg, text="Log")
    logbox = tk.Text(lg, height=10, state="disabled", wrap="word"); logbox.pack(fill="both", expand=True, **pad)

    # ---------- wiring ----------
    @guard
    def start():
        runner.start(); status.configure(text="Starting...")
    def stop():
        status.configure(text="Stopping..."); root.update_idletasks(); runner.stop()
    btn_start.configure(command=start); btn_stop.configure(command=stop)
    state = {"was_alive": False, "tick": 0}
    def tick():
        up = runner.running()
        if up: status.configure(text=f"Running at {url}", foreground="#1b6e2d")
        elif runner.alive(): status.configure(text="Starting...", foreground="#555")
        else:
            status.configure(text="Stopped", foreground="#a33")
            if state["was_alive"]: logq.put("The site stopped. If it never started, the port may be in use: change PORT in Settings.")
        state["was_alive"] = runner.alive()
        btn_start.state(["disabled"] if runner.alive() else ["!disabled"]); btn_stop.state(["!disabled"] if runner.alive() else ["disabled"])
        if state["tick"] % 5 == 0:
            try:
                c = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
                vol = q("SELECT COUNT(DISTINCT worker) n FROM runs WHERE claimed>?", (time.time() - 86400,))[0]["n"]
                tot = sum(c.values()); done = c.get("done", 0)
                counts.configure(text=f"Jobs: {tot}     Done: {done}     Running: {c.get('running', 0)}     Waiting: {c.get('queued', 0)}     Failed: {c.get('failed', 0)}     Disputed: {c.get('disputed', 0)}\n"
                                      f"Volunteer computers active in the last day: {vol}")
                info.configure(text=f"On this computer: {url}\nFrom other computers on your network: {lan_address(port)}\nData folder: {data}\nSettings file: {envfile}")
                if nb.index(nb.select()) == 1 and not jtree.selection(): load_jobs()
                if nb.index(nb.select()) == 2: load_an()
                if nb.index(nb.select()) == 3: load_people()
            except Exception: pass
        state["tick"] += 1
        while not logq.empty():
            line = logq.get()
            logbox.configure(state="normal"); logbox.insert("end", line + "\n"); logbox.see("end"); logbox.configure(state="disabled")
        root.after(1000, tick)
    nb.bind("<<NotebookTabChanged>>", lambda e: ({1: load_jobs, 2: load_an, 3: load_people, 4: load_keys}.get(nb.index(nb.select()), lambda: None)()))
    def on_close():
        if runner.alive() and not messagebox.askyesno("Close", "Closing this window stops the site for everyone. Close anyway?"): return
        runner.stop(); root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    start()                       # the site starts as soon as the window opens
    if "--minimized" in sys.argv: root.iconify()
    tick()
    root.mainloop()
