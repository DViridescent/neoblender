"""Run the embedded bpy adapter in a fresh isolated interpreter."""
import io
import sys

# Only the first two fields come from the CLI build. The remainder is
# always user source text, never input to marshal.
stream = sys.stdin.buffer
cache_len = int.from_bytes(stream.read(4), "little")
source_len = int.from_bytes(stream.read(4), "little")
cache = stream.read(cache_len)
source = stream.read(source_len)
code = None
# Skip even the importlib setup when falling back on another Python.
if cache[:2] == bytes(sys.version_info[:2]) and sys.implementation.name == "cpython":
    import importlib.util
    import marshal

    if cache[2:6] == importlib.util.MAGIC_NUMBER:
        try:
            code = marshal.loads(cache[6:])
        except (EOFError, ValueError, TypeError):
            pass
if code is None:
    code = compile(source.decode("utf-8"), "compat.py", "exec")

def batch():
    # This isolated, single-threaded interpreter has no renderer, UI or
    # user state. Load the adapter once. Only the child runs user code,
    # so imports, globals, module mutations and registries die with it.
    import os

    adapter = {"__name__": "neoblender_capture"}
    exec(code, adapter)
    while True:
        header = stream.read(8)
        if not header:
            return
        size = int.from_bytes(header, "little")
        src = stream.read(size)
        if len(header) != 8 or len(src) != size:
            raise EOFError("short batch request")
        pid = os.fork()
        if not pid:
            try:
                sys.stdin = io.StringIO()
                answer = adapter["response"](src.decode("utf-8"))
                sys.stdout.buffer.write(answer.encode("utf-8"))
                sys.stdout.buffer.flush()
            except BaseException:
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(pid, 0)
        if status:
            raise RuntimeError("bpy batch job exited unexpectedly")
        # Only a successfully reaped job completes the JSON line.
        sys.stdout.buffer.write(b"\n")
        sys.stdout.buffer.flush()


if sys.argv[1:] == ["--batch"]:
    batch()
else:
    sys.stdin = io.TextIOWrapper(io.BytesIO(stream.read()), encoding="utf-8")
    exec(code, {"__name__": "__main__"})
