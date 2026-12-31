# Folding Hub: what you still need to do

Work top to bottom. Each stage should work before you start the next. Nothing here has been run on Windows, behind Cloudflare, or on the RTX 5090.

## Stage 1. Run it at home (safe, no internet exposure)
You plan to run the server on Windows: use `windows\SERVER-ON-WINDOWS.md`, which has the first start, data drive, keep-running, tunnel and backup steps for Windows.
1. Unzip `folding-hub-all.zip`. Keep `linux`, `windows` and `source` side by side.
2. On the server PC run `bash linux/start-server.sh` (Windows: `windows\start-server.bat`). The first run makes `source/.env` with your admin token. Keep that file private and never paste the token in chat.
3. Open `http://localhost:8000`. Click through every page.
4. Set `DATA_DIR` in `.env` to a folder on the big storage (the 22 TB), not the system SSD.
5. Run a worker on another PC on your network from the Downloads page. Check that a test job finishes and points appear.

## Stage 2. Build the Windows programs (and rebuild Linux ones if your Linux is older than Ubuntu 24.04)
The Linux programs in the bundle need glibc 2.39+. Use the GitHub build (it now uses Ubuntu 22.04), or run the server with `start-server.sh`.

1. On any Windows PC double-click `windows\build-windows.bat`. Takes 5 to 10 minutes.
2. For the installer, first run `winget install -e --id JRSoftware.InnoSetup`, then run the script again.
3. If it prints an error, send me the text. This is the first run, so expect a fix or two.
4. Copy the `.exe` files from `source\dist` and the two Linux programs from `linux\` into the server's `downloads` folder (inside `DATA_DIR`). They then appear on the Downloads page.
5. Test the Windows installer on a Windows PC that is not the build PC. Windows will warn about an unknown publisher (unsigned); that is expected.

## Stage 3. Test on a real GPU (when the 5090 arrives, about 6 weeks)
1. Run the app or `install.bat` on the GPU PC, choose Boltz, and let it finish one small job.
2. Check the result zip and the points on the site.
3. Until then, CRISPR and drug docking work without a GPU.

## Stage 4. Go public (follow `GO-LIVE.md`)
1. Cloudflare Tunnel: needs a domain (about 10 to 15 CAD a year). Turn on 2FA. Leave bot protection off for `/api/`.
2. Set `PUBLIC_URL` in `.env` to your public address.
3. Test from your phone on mobile data. Admin actions must be refused from outside.
4. Run a worker from outside your home network.
5. Offsite backup (restic to Backblaze B2 or similar). Practise a restore before relying on it.

## Stage 5. Fill in what only you can
- Replace `[your email]`, `[your name or group]`, `[choose a license]` on the Privacy and For scientists pages (files in `source/server/static`), and set `DATA_LICENSE`.
- Folding@home: the team "Folding Hub Rare Syndromes" is created on apps.foldingathome.org/team. Put its number in `.env` as `FAH_TEAM=1234567` and restart the server; the website and the helper app pick it up with no rebuild.
- Syndrome list: send `source/data/syndrome_review_sheet.csv` to a geneticist or genetic counsellor to check. It is my draft.
- Send the email to Dr. Wevrick (the draft is earlier in the chat) and the Northwestel letter. Do this before announcing the site.

## Stage 6. Before real volunteers
1. Invite 2 or 3 people you trust first. Watch for failures.
2. Check Privacy page wording is true for what the program sends.
3. Never put your son's genetic or medical data in any job, file or dataset. Only public sequences.
4. Ask me to pin the library versions so builds stay the same.

## Stage 7. Doing research with it
1. While waiting for scientists, run public data (ClinVar variants, public structures) through the pipeline to practise. See "While you wait for scientists" in `source/README.md`.
2. Always run controls (known binders and non-binders) before trusting any screen. The reports tell you if they separate.
3. Every result is a prediction for a lab to test. It is not medical information.
4. Diagnosis and genetic subtype questions go to your son's clinical genetics team.

## Deliberately on hold
- AI summaries and local LLM features (you said hold off).
- BoltzGen binder design (parked; needs a licence check).
- A Mac app (Mac users get `install.sh` only).
