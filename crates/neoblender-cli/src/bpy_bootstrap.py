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

sys.stdin = io.TextIOWrapper(io.BytesIO(stream.read()), encoding="utf-8")
exec(code, {"__name__": "__main__"})
