"""Nightly offsite backup (works on Windows and Linux). Needs restic installed and these set in the environment:
RESTIC_REPOSITORY (for example b2:YOUR-BUCKET:folding-hub or D:\\hub-backup), RESTIC_PASSWORD, and for B2 also B2_ACCOUNT_ID and B2_ACCOUNT_KEY.
Usage: python backup_hub.py --data D:\\folding-hub --env C:\\path\\source\\.env
It asks SQLite for a safe snapshot of jobs.db first (copying a live database file can give a broken copy)."""
import argparse, os, shutil, sqlite3, subprocess, sys, tempfile
ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True, help="the DATA_DIR folder")
ap.add_argument("--env", default="", help="path to .env to include in the backup")
a = ap.parse_args()
if not shutil.which("restic"): sys.exit("restic is not installed or not on PATH")
for k in ("RESTIC_REPOSITORY", "RESTIC_PASSWORD"):
    if not os.environ.get(k): sys.exit(f"{k} is not set")
db = os.path.join(a.data, "jobs.db")
if not os.path.isfile(db): sys.exit(f"no database at {db}")
tmp = tempfile.mkdtemp(prefix="hub-snap-")
try:
    snap = os.path.join(tmp, "jobs.db")
    src = sqlite3.connect(db); dst = sqlite3.connect(snap); src.backup(dst); dst.close(); src.close()
    paths = [snap]
    res = os.path.join(a.data, "results")
    if os.path.isdir(res): paths.append(res)
    if a.env and os.path.isfile(a.env): paths.append(a.env)
    subprocess.check_call(["restic", "backup", *paths])
    subprocess.check_call(["restic", "forget", "--keep-daily", "7", "--keep-weekly", "4", "--keep-monthly", "6", "--prune"])
    print("Backup finished.")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
