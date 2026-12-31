# Going live: public address, backups, Windows build

Three jobs, in this order. None of this has been run on your hardware yet, so each part ends with a check. If a check fails, stop and send the error text.

## Before you start
- A **domain name** (about 10 to 15 dollars a year). Any registrar works; the domain must be added to a free Cloudflare account.
- Free **Cloudflare** and **GitHub** accounts, both with two-factor login switched on.
- The server PC running Docker (`docker compose version` should print something).
- A **password manager** for the secrets below. Never paste them into a chat, an email or the code.

## Part 1. Public address with Cloudflare Tunnel
The tunnel makes an outbound connection from your server to Cloudflare, so you open no router ports and it works even if your internet provider shares one address between customers.

1. In the Cloudflare dashboard, add your domain (Add a site, free plan) and follow the instructions to point the domain's name servers at Cloudflare.
2. Open **Zero Trust** (also called Cloudflare One), then **Networks**, then **Tunnels**, then **Create a tunnel**, type **Cloudflared**, give it a name such as `folding-hub`.
3. On the next screen Cloudflare shows an install command that contains a long **token**. Copy only the token. It is a secret.
4. Add a **public hostname**: for example `hub.yourdomain.org`, service type **HTTP**, URL **`hub:8000`** (`hub` is the name of the site container in `docker-compose.yml`).
5. On the server, copy `.env.example` to `.env` and fill it in:
   - `ADMIN_TOKEN`: at least 24 random characters (the password manager can generate one).
   - `TUNNEL_TOKEN`: the token from step 3.
   - `PUBLIC_URL`: `https://hub.yourdomain.org`
   - `DATA_DIR`: a folder on the big disk, for example `/tank/folding-hub`.
6. Start everything: `docker compose --profile tunnel up -d --build`
7. In Cloudflare, under **SSL/TLS**, choose **Full**, and turn on **Always Use HTTPS**.
8. **Bot protection:** leave "Bot Fight Mode" off, or add a rule that skips it for paths starting with `/api/`. Volunteer programs are not browsers and a bot challenge would block them. Check this in the test below.

**Checks**
- From a phone on mobile data (not your wifi), open `https://hub.yourdomain.org`. The dashboard should load.
- On that phone, try the admin area or any admin action. It must be **refused**: admin actions only work from the server itself (`http://localhost:8000`), by design.
- From a computer outside your home, run the one-click installer from the Downloads page and confirm the worker says it is running and fetches a job. This is the test that catches a bot challenge.
- Look at the Cloudflare tunnel page: it should say **Healthy**.

## Part 2. Offsite backup
What matters: `jobs.db` (all jobs, runs, researcher keys, points), the `results` folder (the verified result files), and your `.env` file. Copying `jobs.db` while the site is running can give a broken copy, so the script below asks SQLite for a proper snapshot first.

1. Make a storage bucket at an offsite provider. Backblaze B2 is a common cheap choice; any S3-compatible service works. Create a key that can only access that bucket.
2. Install `restic` (`sudo apt install restic`) and set these in the backup user's environment (not in the code): `B2_ACCOUNT_ID`, `B2_ACCOUNT_KEY`, `RESTIC_PASSWORD` (store this password in your password manager too: **without it the backup cannot be opened**).
3. Create the repository once: `restic -r b2:YOUR-BUCKET:folding-hub init`
4. Save this as `/usr/local/bin/hub-backup.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
DATA_DIR=/tank/folding-hub                    # same as in .env
SNAP=/tmp/hub-snapshot.db
python3 - "$DATA_DIR/jobs.db" "$SNAP" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PY
restic -r b2:YOUR-BUCKET:folding-hub backup "$SNAP" "$DATA_DIR/results" /home/YOU/folding-hub/.env
restic -r b2:YOUR-BUCKET:folding-hub forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
rm -f "$SNAP"
```
5. Make it run every night: `sudo crontab -e` and add `30 3 * * * /usr/local/bin/hub-backup.sh >> /var/log/hub-backup.log 2>&1`
6. If you cannot pay for cloud storage, the same script works against a second disk kept at a friend's or relative's house (`restic -r /path/to/that/disk ...`), carried over now and then. A copy in the same room is not offsite.

**Checks**
- Run the script by hand once. Then `restic -r b2:YOUR-BUCKET:folding-hub snapshots` should list a snapshot.
- **Practice a restore** into an empty folder: `restic -r b2:YOUR-BUCKET:folding-hub restore latest --target /tmp/restore-test`, then open `/tmp/restore-test/tmp/hub-snapshot.db` with `sqlite3` and count the jobs. A backup nobody has restored is only a hope.

## Part 3. Windows programs
**Easiest: on any Windows PC**, unzip the project and double-click `build-windows.bat`. It makes a private build environment, builds `FoldingHubServer.exe` and `FoldingHubHelper.exe`, and builds the installer if Inno Setup is installed. The results are in the `dist` folder. This script has not been run either.

**Or let GitHub do it** (steps below).

## Part 3b. Windows programs from GitHub
The Windows installer cannot be built on Linux, so GitHub builds it for free. This build has **never been run**: expect to fix a problem or two.

1. On GitHub, create a new repository (private is fine). Upload the project files (the contents of the folder, including the hidden `.github` folder: on the web page use **Add file, Upload files** and drag the folder in; or use git on the command line).
2. In the repository, **Settings, Secrets and variables, Actions, Variables tab**, add a variable `SITE_URL` with your public address. This makes the helper app open already pointing at your site.
3. Open the **Actions** tab, choose **Build programs**, then **Run workflow**.
4. When it finishes (a few minutes), open the run and download the artifacts `programs-Windows` and `programs-Linux`.
5. Put the files you want to offer into `DATA_DIR/downloads` on the server (the folder is created next to `jobs.db`). The Downloads page then lists them.
6. The workflow assumes Inno Setup is already installed on GitHub's Windows machines. If the "Make the Windows installer" step fails with "file not found", that assumption is wrong: send me the log.

**Checks**
- On a Windows PC, run `FoldingHubHelper-Setup.exe`. Windows will show a blue **"Windows protected your PC"** screen because the program is not signed (signing certificates cost money). Tell volunteers to click **More info, then Run anyway**, and say so on the Downloads page. Do not ask people to turn off antivirus.
- Run the helper's setup and confirm it reaches "Start helping" and takes a job. This is also the first real test of the Windows worker.

## After all three
- Write your contact and data license on the privacy and For scientists pages.
- Put the site address in the email to Dr. Wevrick.
- Rotate `ADMIN_TOKEN` and the tunnel token if either was ever pasted somewhere it should not have been.
