"""A failing boltz run must put boltz's own last lines into the log and into the error sent to the server."""
import sys, io, contextlib, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server/static"))
import worker as W
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
def run(code, timeout=20):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try: W.run_logged([sys.executable, "-c", code], timeout); err = None
        except Exception as e: err = str(e)
    return buf.getvalue(), err
out, err = run("print('hello from boltz'); print('50%|#####     | 5/10 [00:01<00:01, 4.0it/s]'); import sys; print('ValueError: bad thing', file=sys.stderr); sys.exit(1)")
ok("its normal and error output reaches the log", "hello from boltz" in out and "ValueError: bad thing" in out)
ok("progress bar lines are left out", "it/s" not in out)
ok("the error carries the exit code and the last lines", err and "code 1" in err and "ValueError: bad thing" in err and len(err) < 300)
out, err = run("print('fine')")
ok("a successful run raises nothing", err is None and "fine" in out)
out, err = run("import time; print('start', flush=True); time.sleep(30)", timeout=1)
ok("a run over the time limit is stopped", err is not None and "start" in out)
out, err = run("print('caf\\u00e9 \\u2713')")
ok("non-ASCII output does not crash it", err is None)
print(sum(res), "/", len(res), "passed")
