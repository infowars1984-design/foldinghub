"""A finished result is kept and the upload is retried when the connection stalls or the site answers with a server error."""
import sys, pathlib, tempfile, types
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "server/static"))
import worker as W, requests
res = []
def ok(n, c): print(("PASS " if c else "FAIL ") + n); res.append(bool(c))
class R:
    def __init__(s, code): s.status_code = code
    def raise_for_status(s):
        if s.status_code >= 400: raise requests.HTTPError(f"{s.status_code} Server Error", response=s)
def run(seq):
    """seq: list of status codes or exceptions returned by successive posts. Returns (raised, calls, waits)."""
    calls, waits = [], []
    def fake_post(url, **kw):
        assert "file" in kw["files"]; calls.append(url)
        x = seq[len(calls) - 1]
        if isinstance(x, Exception): raise x
        return R(x)
    orig = requests.post; requests.post = fake_post
    z = tempfile.NamedTemporaryFile(delete=False); z.write(b"zip"); z.close()
    try:
        W.post_complete(types.SimpleNamespace(server="https://x"), {"id": 1}, "w", "{}", z.name, _sleep=waits.append)
        return None, len(calls), waits
    except Exception as e:
        return e, len(calls), waits
    finally:
        requests.post = orig
e, n, w = run([200]);                           ok("success on the first try, no waiting", e is None and n == 1 and w == [])
e, n, w = run([524, 524, 200]);                 ok("two 524s then success", e is None and n == 3 and w == [20, 40])
e, n, w = run([requests.ConnectionError("x"), requests.Timeout("y"), 200]); ok("connection errors are retried", e is None and n == 3 and len(w) == 2)
e, n, w = run([502, 200]);                      ok("502 is retried", e is None and n == 2)
e, n, w = run([524] * 6);                       ok("gives up after six tries with the error", isinstance(e, requests.HTTPError) and n == 6 and len(w) == 5)
e, n, w = run([requests.ConnectionError("x")] * 6); ok("six connection errors raise the last one", isinstance(e, requests.ConnectionError) and n == 6)
e, n, w = run([400]);                           ok("400 is final, no retry", isinstance(e, requests.HTTPError) and n == 1 and w == [])
e, n, w = run([409]);                           ok("409 on the first try is an error", isinstance(e, requests.HTTPError) and n == 1)
e, n, w = run([524, 409]);                      ok("409 after an earlier try counts as already received", e is None and n == 2)
e, n, w = run([429, 429, 200]);                 ok("429 still waits and retries", e is None and n == 3 and w == [15, 20])
print(sum(res), "/", len(res), "passed")
