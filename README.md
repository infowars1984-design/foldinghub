# Folding Hub

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25878469.svg)](https://doi.org/10.5281/zenodo.25878469)

Self-hosted job tracker for volunteer protein-structure predictions (Boltz-2), CRISPR off-target scans and drug docking (AutoDock Vina).

Live site: https://foldinghub.org. Software MIT, data CC BY 4.0. Open to volunteers: download the helper and donate spare computer time to rare-syndrome research (Prader-Willi, Schaaf-Yang/MAGEL2 and more).

## How to cite
Eriksen, D. *Folding Hub: volunteer computing for rare-syndrome research*, version 1.1.9 (2027). https://foldinghub.org. Citation details are in `CITATION.cff`; tagged releases are archived on Zenodo. The DOI [10.5281/zenodo.25878469](https://doi.org/10.5281/zenodo.25878469) always points to the latest version; each archived version also has its own DOI. All results are computer predictions, not laboratory results.

## Run the server (on your NAS-side PC)
```
cd server
pip install -r requirements.txt
ADMIN_TOKEN=pick-a-long-random-string uvicorn app:app --host 0.0.0.0 --port 8000
```
Open http://SERVER:8000. Data lives in `server/data/` (back it up; put it on the ZFS mirror).

## Add jobs
```
pip install requests pyyaml
python tools/make_jobs.py --server http://SERVER:8000 --token YOUR_TOKEN \
  --syndrome PWS --gene MAGEL2 --fasta variants.fasta --kind variant
```
Use `--partner usp7.fasta` for complexes, `--smiles drugs.csv --kind docking` for ligand jobs
(csv columns `name,smiles`), and always include `--kind control` jobs (known binders, decoys).

## Let parents join
Share the page. They check their computer, install Boltz, and run `worker.py`.
Computers too old for Boltz are sent to Folding@home. That is a separate project and cannot
run our jobs. If you want, create a Folding@home team so volunteers can group under your name.

## Before exposing it to the internet
Step-by-step for the tunnel, offsite backup and the Windows build: **docs/GO-LIVE.md**.
- Use a Cloudflare Tunnel or Tailscale Funnel instead of opening router ports. Add HTTPS.
- Keep ADMIN_TOKEN secret. Workers need no login, but the server only accepts strictly validated
  Boltz YAML (letters-only sequences, SMILES, no file paths), and workers only run `boltz predict`.
- Results come from untrusted machines. Every job is run by independent volunteers and compared (see Security).
- Boltz with `--use_msa_server` sends sequences to a public ColabFold server. Use only public
  sequences. Never put your son's genetic data or any patient data in a job.

## Researcher access
Issue a key to each researcher (the key is shown once, so send it to them privately):
```
curl -X POST http://SERVER:8000/api/keys -H "X-Admin-Token: YOUR_TOKEN" -H "Content-Type: application/json" -d '{"name":"Dr Example, University"}'
```
Researchers open `/submit.html`, paste the key, and submit. Limits: 200 jobs per submission, 1000 open jobs per key.
Revoke a key with `POST /api/admin/revoke {"name": "..."}` (same admin header). Conditions come from `data/syndromes.csv`.

## Run it with Docker (recommended on the NAS)
```
cp .env.example .env     # set ADMIN_TOKEN, and DATA_DIR to a folder on your ZFS mirror
docker compose up -d --build
docker compose --profile tunnel up -d   # optional: Cloudflare Tunnel, set TUNNEL_TOKEN in .env
```
## Volunteer-friendly worker
`python worker.py --server URL --hours 22-7` runs only at night. By default the worker waits while the GPU is busy
(for example while a game is running). It checks between jobs, so a job already started will finish.

## MRS starter (`mrs/`)
`make_dataset.py` writes TOY edited-MRS spectra (drift, phase errors, motion-hit transients) so you can build and test the
data loader and a denoiser. Replace its peak model with basis spectra from FSL-MRS before drawing any scientific conclusion.

## Security
- **Duplicate runs:** every job is run by `REPLICAS` different volunteers (default 2). Scores are read from inside the uploaded zip,
  never from what the worker claims. If two runs agree, the job is done and the averaged scores are shown. If they disagree, one
  tie-break run is requested. Still no agreement: the job is marked `disputed`. Boltz is random, so a few real jobs will disagree.
  Tolerances are in `TOL` and `agree()` in `app.py`. Set `REPLICAS=1` for jobs you do not need checked.
- **Uploads:** zip files only, containing only .cif/.pdb/.json/.npz, with size and file-count limits. Workers also re-check every
  job file before running it.
- **Rate limits** per IP, and request-size limits. Set `TRUST_PROXY=1` only when the server is reachable solely through the tunnel
  (the compose file does this).
- **Researcher keys** are stored as hashes and shown once. A lost key means issuing a new one.
- **Admin actions** (adding jobs with the admin token, creating or revoking keys, deleting or re-queuing jobs) are refused when the
  request arrives through the tunnel. The compose file listens on 127.0.0.1 only, so run `make_jobs.py` and the `curl` commands on the
  server itself, or reach it through an SSH tunnel. `ADMIN_PUBLIC=1` removes this protection (not recommended).
- **Moderation:** `POST /api/admin/delete {"ids":[...]}` removes jobs and their files. `POST /api/admin/requeue` retries failed or disputed jobs.
- **Still your job:** keep `worker.py` in a public repository and tell volunteers to read it, turn on two-factor sign-in for Cloudflare
  and GitHub, keep the admin token out of chat and code, back up `data/` offsite, and never allow patient data in jobs.

## One-click setup
- **Server:** run `bash start-server.sh` (Linux/Mac) or `start-server.bat` (Windows). The first run creates its own Python environment,
  installs the packages and writes `.env` with a random admin token. Set `PUBLIC_URL=https://your-site` in `.env` once the site
  is reachable from outside, then restart. (Docker still works too.)
- **Volunteers:** the site's Downloads page (`/downloads.html`) offers `install.bat` and `install.sh`. They are served with your
  site address filled in, check the computer, install Boltz with GPU PyTorch in a private folder, and start the worker.
  Tier C computers are sent to Folding@home.
- **Researchers:** `make_jobs.py` and `syndromes.csv` are on the same page.
- Put your Folding@home team number into the "Our team page" link in `server/static/downloads.html` after you create the team.
- The installers have not been tested on a real Windows PC or with a real GPU install. Try them on one machine first.

## Programs: one file for the server, an app for parents
- **Server as one file:** `FoldingHubServer.exe` (Windows) or `foldinghub-server-linux`. Run it and the site starts on port 8000.
  It creates `folding-hub.env` (admin token, optional PUBLIC_URL) and a `hubdata/` folder (database, results, downloads) next to itself.
  Back up `hubdata/` and keep the env file private.
- **Parents' app:** `FoldingHubHelper-Setup.exe` (installs for the current user, adds Start Menu and desktop shortcuts, uninstalls from
  Windows Settings) or the single `FoldingHubHelper.exe`. It checks the computer, does the one-time setup (its own private Python through `uv`,
  GPU PyTorch, Boltz), then Start and Stop. Computers that cannot run jobs get a Folding@home button.
- **Where the programs come from:** Windows programs must be built on Windows. Free route: put this project in a GitHub repository, add a
  variable `SITE_URL`, open the Actions tab and run "Build programs" (`.github/workflows/build.yml`). Download the artifacts. Or on a
  Windows PC with Python: `pip install pyinstaller -r server/requirements.txt requests psutil pyyaml`, then `python packaging/build_local.py`
  (and Inno Setup with `packaging/installer.iss` for the installer).
- **Hand them out:** copy the built files into `hubdata/downloads/`. They appear on the Downloads page by themselves.
- **Not signed:** Windows shows an "unknown publisher" warning for unsigned programs. A code-signing certificate costs money. Until then,
  tell volunteers to expect the warning and download only from your site.
- Test the helper without a window: `foldinghub-helper-linux --cli scan` (or `python packaging/helper_app.py --cli scan`).

## Choosing a condition and downloading data
- **Volunteers** pick a condition on the Downloads page before downloading the installer (or inside the helper app). The choice is built
  into `run.sh` / `run.bat` and only decides which jobs the computer receives. Nothing condition-specific needs to be installed:
  every job file contains its own sequences, and alignments come from the public ColabFold server.
- **Datasets:** `/get/dataset/<condition>` (or `all`) returns a zip of every verified result plus `scores.csv` and a README; add `?scores=1`
  for the CSV alone. Zips stop at 3 GB. The list of conditions with results is at `/api/datasets`. Set `DATA_LICENSE` in the env file
  (for example `CC BY 4.0`) so the README in each bundle states the license.
- The helper app's "Save finished results" button downloads the bundle for the chosen condition into the Downloads folder.

## Points and the top 100
- Each **verified** result (two independent computers agreed) earns 10 points, plus 1 per 100 residues (max +30), plus 10 for an affinity job. A computer earns at most 1000 points a day.
  Results that disagree, fail or are deleted earn nothing. Tune the numbers at the top of `award()` in `app.py`.
- `/leaderboard.html` shows the top 100, all-time or last 7 days, optionally for one condition. A name is shown only if the volunteer set one
  (`--name "..."` or the helper app); otherwise they appear as "Anonymous xxxx". Worker ids are never shown or returned by any public endpoint.
- Moderation (from the local network): `POST /api/admin/hide-name {"name": "Bad Name"}` removes a participant from the board; `{"hidden": false}` restores them.
- Honest limit: someone who runs two worker ids and sends the same forged result twice would agree with themselves. The daily cap limits the gain, and you can hide them and
  delete the affected jobs. Never rely on points to decide that a result is true; the structures are hypotheses that researchers still check.

## The server window
Double-click `FoldingHubServer.exe` (or run `foldinghub-server-linux`) and a window opens with buttons. The site starts by itself.
Tabs: **Overview** (counts, open data folder, back up now), **Jobs** (search, add jobs from a FASTA file, run again, delete),
**Participants** (top helpers, hide someone), **Researchers** (create and revoke keys), **Settings** (public address, port, replicas, data license,
admin token), **Log**. Closing the window stops the site. The admin buttons work only on that computer.
On a computer with no screen (or with `--headless`, or `FOLDING_HUB_HEADLESS=1`) it runs without a window and prints to the console, as before.
Docker runs the site directly with uvicorn, so it is unaffected.

## Guide finder (`/guides.html`)
A browser-only tool for epigenome-editing work. Paste a public reference sequence, pick SpCas9, SaCas9 or Cas12a, and it lists every candidate guide on both
strands (position, spacer, PAM, GC %, cut position, warnings) and finds CpG islands. It can download a CSV. It does **no off-target search**, so any shortlist
must still go through CRISPOR or Cas-OFFinder. Nothing pasted is sent to the server. Logic is in `server/static/guides.js` (tested in Node).

## CRISPR jobs, auto mode, chaining and the analysis layer
**Two kinds of work, one queue.** A job has an engine: `boltz` (protein structure), `crispr` (genome-wide off-target scan) or `vina` (drug docking, see below). Volunteers choose what their computer does:
`--work auto|boltz|crispr|vina` (Downloads page, the helper app, or the command line).
- **auto** (default): the server hands a computer with a graphics card (8 GB or more) structure jobs first, and anything else CRISPR jobs first. When the preferred kind has nothing waiting, it takes the other kind.
- **crispr** needs only Python and numpy (small download, 4 GB of memory or more, no graphics card). This means computers that could not run Boltz can now help.
- Older workers that do not send an engine list only ever get structure jobs.

**CRISPR jobs.** A researcher pastes guides (or sends them from the Guide finder) on the Add jobs page. The site makes one job per chromosome (and per group of 20 guides), all in one
*batch*. A volunteer downloads that chromosome of hg38 once (from UCSC, about 1 GB for the whole genome, cached in `~/.folding_hub_genomes`; set `FOLDINGHUB_GENOME_DIR` to use your own copy),
finds every place the guides match with up to 0 to 4 mismatches next to a valid PAM on both strands, and uploads `hits.tsv`.
The job is a strict JSON spec, never code. The worker re-checks it, uses only the genome address written into `worker.py`, and the server re-reads every row of `hits.tsv`
(guide, chromosome, mismatch count against the sequence) and computes the totals itself. Two independent computers must produce the identical list, otherwise a third breaks the tie.
Points: 15 plus one per guide.

**Chaining and the second layer (`server/analysis.py`).** Jobs in a batch carry the name of an analysis to run. When every job in the batch has ended, the server runs it by itself and stores the table
(Analyses page, `/api/analyses`, CSV download, "Analyses" tab in the server window). Built in:
- `rank_guides`: merges the per-chromosome scans into one row per guide (counts of sites with 0 to 4 mismatches) and a simple triage: better, caution, avoid. It also says if any chromosome is missing.
- `compare_variants`: when a researcher submits a *variant* batch containing a `..._wildtype` sequence, each variant structure is superposed on the wild type (alpha carbons, first chain, Kabsch fit)
  and the RMSD, the biggest-moving residues and the pLDDT change are reported. The two verified wild-type runs are compared with each other to measure run-to-run noise, and only differences above 2x that
  noise (at least 1 A) are marked "larger than noise".
Admin can run or re-run one now: `POST /api/admin/analyze {"batch": "...", "analyzer": "rank_guides"}`. New analyses go in `ANALYZERS` in `analysis.py`; they read verified results only.

**Honest limits.** The off-target scan counts sequence matches. It does not weigh where mismatches sit, bulges, or genes, so it is a first screen; confirm shortlists with CRISPOR or Cas-OFFinder.
The genome download from UCSC was not tested from the build machine (it only reaches a few hosts); the scanner itself was tested against an independent brute-force search on synthetic chromosomes.
Structure comparisons were tested on synthetic structures, not on real Boltz files. Much of MAGEL2 is disordered, so structural differences there should be read with caution.

## Drug docking (AutoDock Vina) and the compound library tool
A third kind of job, for computers with no graphics card. On the researcher page, **Drug docking** takes a protein structure (PDB file), a place to dock (a ligand code in the file, residues, or a box centre) and a list of `name,SMILES` compounds. The site stores the protein once, splits the compounds into jobs of 10, and each job is run by two independent volunteers using AutoDock Vina 1.2.5. The server re-reads each result and checks every pose file carries the score that was claimed; two runs must agree within 0.5 kcal/mol. When the batch ends, the **Analyses** page ranks the compounds.
- The protein is cleaned on the server: only standard amino-acid atoms of the first model are kept (no hydrogens, water, ligands or ions). Vina and its checksum are fixed in `worker.py`; volunteers download the program from the official GitHub release and it is refused unless the checksum matches.
- **Always include controls.** Name known binders `pos_...` and known non-binders `neg_...`. The analysis reports the AUC (1.0 perfect, 0.5 a coin flip) **and** the AUC you would get from molecule size alone. Vina favours big molecules, so a screen whose decoys are smaller than its binders can look perfect while measuring nothing. In our test run (Abl kinase, imatinib, nilotinib and dasatinib against caffeine, glucose and aspirin) the site correctly raised this warning.
- `tools/compound_library.py` turns a public compound list (.smi, .ism, .csv, .tsv, .sdf) into submission files: keeps the biggest piece of a salt, drops unreadable or huge molecules and repeats, adds your controls, can choose size-matched decoys from the list itself (assumed inactive, not tested), and splits long lists into files of at most 2000 compounds with the controls repeated in each.
- `tools/benchmark_dude.py` runs a public benchmark target (known actives and property-matched decoys, for example from DUD-E) through the site, so you learn how well the screen works before a scientist relies on it.

### Honest limits of docking
- Vina scores are rough. They rank real binders above random compounds only modestly, and say nothing about whether a compound reaches the brain, is safe, or works in a body.
- It needs a structure with a real pocket. MAGEL2 is largely disordered, so it is a poor docking target; proteins in its pathway with known inhibitor-bound structures are better.
- Tested: a real Vina run re-docked imatinib into the structure it came from (pose within 0.34 A of the crystal pose, score -12.9 kcal/mol), two worker programs agreed exactly, and the server rejected every tampered upload in the test suite. Not tested: Windows or macOS workers, other processors, a real public library, or any real PWS target.

## While you wait for scientists: what to run, and what the server needs
**Does the server need gene datasets imported?** No. Jobs carry what they need: structure jobs hold a sequence, docking jobs hold a protein file and compounds, CRISPR jobs use the reference genome, which each volunteer's computer downloads once from UCSC and caches. The server only stores job definitions and small result files. Typical sizes: a structure result is a few to tens of MB (two copies per job), a docking or CRISPR result is well under a few MB, so 22 TB is far more than this needs for years. Do **not** mirror the genome from home to volunteers: your internet uplink is slower than UCSC.
Worth keeping on the big disk, in a folder such as `data/public/` with the date written down: the ClinVar file, the hg38 chromosome files (so your own workers can use them: set `FOLDINGHUB_GENOME_DIR`), AlphaFold structures of the proteins you care about (MAGEL2 is UniProt Q9UJ55), any compound lists, benchmark folders, and the **backup** of `data/`.
**Is it worth running published datasets with no scientist asking?** Only if each run answers a question. Reasonable "seed" work, in order:
1. **Benchmark the docking pipeline** with `tools/benchmark_dude.py` on one or two public targets. It costs a few hours of volunteer time and tells you whether docking results can be trusted at all.
2. **ClinVar variants of MAGEL2** (`tools/clinvar_variants.py`) as a variant batch, so the first scientist finds a worked example. Remember MAGEL2 is mostly disordered, so differences mean little.
3. **Guides for the regions people are editing**, from the Guide finder, as an off-target batch.
Avoid running huge public libraries against a target nobody has chosen: it produces thousands of rankings nobody asked for, uses volunteers' electricity, and gives numbers that look more meaningful than they are.

## What to do outside the software (checklist)
1. **Send the intro email to Dr. Wevrick** (draft in the chat) and ask whether the variant tables, guide rankings and controls would be useful, and which of her group's questions to run first.
2. **Geneticist review:** give `data/syndrome_review_sheet.csv` to a clinical geneticist or genetic counsellor. It lists all 114 conditions with the genes, clusters and the "neuro" flag, which were written from memory and are not verified.
   They mark each row correct or give corrections; copy the corrections back into `data/syndromes.csv`.
3. **Fill in `/privacy.html`** (your contact, a data license) and set `DATA_LICENSE` in `folding-hub.env`.
4. **Run the real-world checks that could not be done on the build machine:** one real Boltz job end to end, the Windows build (GitHub Actions), the first CRISPR job with the real UCSC download, and the Cloudflare Tunnel set-up.
5. **Run controls before trusting any screen:** make a batch of known binders named `pos_...` and known non-binders named `neg_...`; the Analyses page then says whether the screen separates them.
6. **Keep your son's information off the public queue.** Use `tools/local_run.py` (with `--private`) for anything personal. His diagnosis (Prader-Willi or Schaaf-Yang) comes from his clinical genetics team, not from this site.

## Tools for researchers
- `tools/clinvar_variants.py` turns the public ClinVar download into a changes list for the variant builder (missense, nonsense, frameshift-as-truncation), checked against your reference protein.
- `tools/local_run.py variants|crispr` does the same analyses entirely on your own computers. `--private` skips the public alignment server (lower quality, fully private).
- Condition reports: `/reports.html`, printable and downloadable as text.
- Controls: name jobs `pos_` / `neg_` in a control or docking batch and the site judges whether the screen can be trusted.
- `tools/compound_library.py` and `tools/benchmark_dude.py`: see the docking section above.
- **Checking predictions against ClinVar:** `tools/validate_variants.py` compares predicted structure change (and optionally an ESM-2 score) with ClinVar pathogenic and benign labels, and reports each predictor's AUC with a 95% interval, which pathogenic variants the structure method missed, and the caveats. `tools/esm_score.py` produces the ESM-2 scores (`pip install torch transformers`; long proteins are scored in windows). Steps: `clinvar_variants.py --classes pathogenic,benign` -> submit the changes as a variant batch -> download the analysis CSV -> `esm_score.py` -> `validate_variants.py`. The validation logic and the scoring code path were tested with stand-ins; the real ESM-2 model was not run.
