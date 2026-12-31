# Running the server on Windows

The server is a Python program, so on Windows it runs the same as on Linux. Everything below is untested on Windows: I only have Linux to test on. If a step fails, send me the exact message.

## 1. First start
1. Install Python 3: open Command Prompt and run `winget install -e --id Python.Python.3.12`, then close and reopen it.
2. Keep the `windows`, `linux` and `source` folders together. Double-click `windows\start-server.bat`.
3. The first run creates a private environment, installs the packages, and writes `source\.env` with a new admin token. Open `.env` in Notepad to see the token. Keep it private.
4. Windows Defender Firewall asks whether to allow Python. Choose **Private networks** only.
5. Open `http://localhost:8000`.

## 2. Put the data on the big drive
Edit `source\.env` and add one line (use your own drive and folder):
```
DATA_DIR=D:\folding-hub
```
Restart the server. The database, results and the downloads folder now live there. Move any existing `source\server\data` files first if you want to keep them.

## 3. Add the programs to the Downloads page
Copy the files from `linux\` (and the `.exe` files once you have built them with `build-windows.bat`) into `D:\folding-hub\downloads`. They appear on the Downloads page after a refresh.

## 4. Keep it running
- Stop Windows sleeping: `powercfg /change standby-timeout-ac 0` and `powercfg /change hibernate-timeout-ac 0` (in an Administrator Command Prompt).
- Turn off automatic restarts for updates, or schedule them for a time you choose (Settings, Windows Update, Advanced options, Active hours).
- Start at login: `schtasks /Create /SC ONLOGON /TN FoldingHub /TR "\"C:\full\path\to\windows\start-server.bat\""` (use the real path). It starts when you log in. For a server that must come back after a power cut with nobody logged in, set Windows to log in automatically, or ask me for a service-based setup.

## 5. Public address (Cloudflare Tunnel on Windows)
Follow Part 1 of `GO-LIVE.md` for the Cloudflare side. Instead of Docker:
1. `winget install -e --id Cloudflare.cloudflared`
2. In Cloudflare, create the tunnel and set the public hostname's service to `http://localhost:8000`.
3. In an Administrator Command Prompt run `cloudflared service install YOUR-TUNNEL-TOKEN`. It then runs in the background and starts with Windows. (Don't paste the token anywhere else.)
4. In `source\.env` add:
```
TRUST_PROXY=1
PUBLIC_URL=https://your-site.example.org
```
5. Restart the server and do the checks in `GO-LIVE.md` (phone on mobile data; admin actions refused from outside).

## 6. Backup (Windows)
1. `winget install -e --id restic.restic`
2. Make a Backblaze B2 bucket (or any other storage, or a second disk kept offsite) as in Part 2 of `GO-LIVE.md`.
3. Create a file `backup.bat` next to the others, with your own values (keep this file private):
```
@echo off
set RESTIC_REPOSITORY=b2:YOUR-BUCKET:folding-hub
set RESTIC_PASSWORD=your-long-backup-password
set B2_ACCOUNT_ID=...
set B2_ACCOUNT_KEY=...
"C:\full\path\to\build-venv-or-system\python.exe" "C:\full\path\to\source\tools\backup_hub.py" --data D:\folding-hub --env "C:\full\path\to\source\.env"
```
4. One time: `restic init` with the same four variables set.
5. Run it by hand, check with `restic snapshots`, then **practise a restore** (`restic restore latest --target C:\restore-test`).
6. Run it nightly: `schtasks /Create /SC DAILY /ST 03:30 /TN FoldingHubBackup /TR "C:\full\path\to\backup.bat"`

## 7. Or use the window program
`FoldingHubServer.exe` (built by `build-windows.bat`) is the same server in one file with buttons, no Python needed. It does **not** use `source\.env`. On first run it creates `folding-hub.env` next to the program with its own admin token, and keeps data in a `hubdata` folder beside it. To put the data on another drive, add `DATA_DIR=D:\folding-hub` to `folding-hub.env` and restart. `TRUST_PROXY=1` and `PUBLIC_URL=...` go in that same file. Do not run both the .exe and `start-server.bat` at once; they would both want port 8000.

## Server monitor

Open `http://localhost:8000/monitor.html` on the server computer to watch processor, memory, disk, network, graphics cards and the job queue live. Sign in with the admin token from `.env`. It is refused through the public website on purpose, so only someone at the server can see it. The window program has a "Server monitor" button for the same page. The first start after an update installs one more package (psutil) automatically.
