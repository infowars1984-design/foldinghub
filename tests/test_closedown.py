"""Boltz that runs out of the computer's memory only while closing down, after writing a complete result, must not throw the result away.
Any other failure, or an incomplete result, must still count as a failure."""
import sys, json, pathlib, tempfile, io, contextlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server/static"))
import worker as W
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
def make(d, cif=True, conf=True, plddt=True, aff=False, bad_json=False):
    d = pathlib.Path(d); (d / "p").mkdir(parents=True, exist_ok=True)
    if cif: (d / "p/job_model_0.cif").write_text("data_x\n")
    if conf: (d / "p/confidence_job_model_0.json").write_text("{not json" if bad_json else json.dumps({"confidence_score": .7, "complex_plddt": .8, "iptm": .3}))
    if plddt: (d / "p/plddt_job_model_0.npz").write_bytes(b"x")
    if aff: (d / "p/affinity_job.json").write_text(json.dumps({"affinity_pred_value": 1.2}))
    return d
Y = "version: 1\nsequences:\n- protein:\n    id: A\n    sequence: MKLV\n"
with tempfile.TemporaryDirectory() as t:
    ok("complete result is complete", W.boltz_result_complete(make(t + "/a"), Y))
    ok("no structure file", not W.boltz_result_complete(make(t + "/b", cif=False), Y))
    ok("no confidence file", not W.boltz_result_complete(make(t + "/c", conf=False), Y))
    ok("unreadable confidence file", not W.boltz_result_complete(make(t + "/d", bad_json=True), Y))
    ok("no per-residue confidence", not W.boltz_result_complete(make(t + "/e", plddt=False), Y))
    YA = Y + "properties:\n- affinity:\n    binder: B\n"
    ok("affinity job needs its affinity file", not W.boltz_result_complete(make(t + "/f"), YA) and W.boltz_result_complete(make(t + "/g", aff=True), YA))
    full = make(t + "/h")
    def err(text):
        e = RuntimeError("boltz exited with code 1: ..."); e.tail = text; return e
    tear = "self._teardown()\n  self.strategy.teardown()\nRuntimeError: [enforce fail at alloc_cpu.cpp:117] data. DefaultCPUAllocator: not enough memory"
    ok("memory error while closing down with a complete result is kept", W.boltz_closedown_only(err(tear), full, Y))
    ok("same error with an incomplete result is a failure", not W.boltz_closedown_only(err(tear), make(t + "/i", conf=False), Y))
    ok("memory error during the prediction itself is a failure", not W.boltz_closedown_only(err("File model.py line 3 in forward\ntorch.OutOfMemoryError: CUDA out of memory"), full, Y))
    ok("an ordinary crash is a failure", not W.boltz_closedown_only(err("ValueError: bad input"), full, Y))
    ok("no tail at all is a failure", not W.boltz_closedown_only(RuntimeError("boom"), full, Y))
# run_logged keeps the whole tail on the error
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    try: W.run_logged([sys.executable, "-c", "import sys\nfor i in range(30): print('line', i)\nsys.exit(1)"], 20)
    except RuntimeError as e: e2 = e
ok("error carries the last lines", hasattr(e2, "tail") and "line 29" in e2.tail and "line 0" in e2.tail)
print(sum(res), "/", len(res), "passed")
