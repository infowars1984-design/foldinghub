#!/usr/bin/env bash
# Folding Hub volunteer setup for Linux and macOS. Read it first: it is short and does only what the comments say.
set -e
SERVER="__SERVER__"
SYNDROME="__SYNDROME__"      # the condition chosen on the Downloads page, or empty for any
WORK="__WORK__"              # auto (whatever this computer can do), boltz (structure jobs), crispr (CRISPR checks) or vina (drug docking); the last two need no graphics card
DIR="$HOME/folding-hub"
say() { printf '\n== %s\n' "$1"; }

PY=""
for c in python3.12 python3.13 python3.11 python3; do   # prefer a version the science packages are built for
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python 3 is needed. Install it (for example: sudo apt install python3 python3-venv) and run this again."; exit 1; }
PYMINOR=$("$PY" -c 'import sys;print(sys.version_info[1])')
[ "$PYMINOR" -ge 14 ] && echo "NOTE: this is a very new Python. Some packages used for drug docking may not be available for it yet; those jobs will be skipped. Python 3.12 works best."
command -v curl >/dev/null 2>&1 || { echo "curl is needed. Install it and run this again."; exit 1; }

say "Creating a private Python environment in $DIR"
mkdir -p "$DIR"
"$PY" -m venv "$DIR/venv" || { echo "On Debian or Ubuntu, run: sudo apt install python3-venv"; exit 1; }
"$DIR/venv/bin/pip" install -q --upgrade pip
"$DIR/venv/bin/pip" install -q requests psutil pyyaml numpy

say "Downloading the worker script from $SERVER (open $DIR/worker.py to read it)"
curl -fsSL "$SERVER/get/worker.py" -o "$DIR/worker.py"

[ -n "$SYNDROME" ] && echo "You will work on: $SYNDROME"
say "Checking your computer"
set +e; "$DIR/venv/bin/python" "$DIR/worker.py" --scan; rc=$?; set -e
LIGHT=0
if [ "$rc" -eq 3 ]; then          # no usable graphics card
  if [ "$WORK" = "boltz" ]; then
    echo
    echo "This computer cannot run our protein structure jobs. You can still help with Folding@home:"
    echo "  https://foldingathome.org/start-folding/"
    echo "Or run this setup again and choose CRISPR checks or drug docking, which need no graphics card."
    exit 0
  fi
  echo; echo "No graphics card for protein jobs here, so this computer will do the jobs that need none: CRISPR checks and drug docking (no big download)."
  LIGHT=1
fi
case "$WORK" in crispr|vina) LIGHT=1;; esac
case "$WORK" in auto|vina)       # drug docking needs a few small packages; AutoDock Vina itself is fetched on first use and its checksum is verified
  say "Installing the drug docking helpers (about 150 MB)"
  "$DIR/venv/bin/pip" install -q rdkit meeko gemmi scipy || echo "Drug docking helpers could not be installed here; this computer will skip docking jobs.";;
esac

if [ "$LIGHT" -eq 0 ]; then
  say "Installing Boltz and PyTorch with GPU support (large download, 5 to 15 minutes)"
  "$DIR/venv/bin/pip" install -q torch --index-url https://download.pytorch.org/whl/cu128
  "$DIR/venv/bin/pip" install -q boltz
fi

SYNARG=""
[ -n "$SYNDROME" ] && SYNARG="--syndrome \"$SYNDROME\""     # keeps the quotes so multi-word names stay whole
cat > "$DIR/run.sh" <<RUN
#!/usr/bin/env bash
# Start helping. Options: --hours 22-7 (night only), --syndrome "Prader-Willi syndrome" (one condition)
exec "$DIR/venv/bin/python" "$DIR/worker.py" --server "$SERVER" --work $WORK $SYNARG "\$@"
RUN
chmod +x "$DIR/run.sh"

say "Done. To start now and any time later, run: $DIR/run.sh"
echo "Stop with Ctrl+C. To remove everything, delete the folder $DIR."
exec "$DIR/run.sh"
