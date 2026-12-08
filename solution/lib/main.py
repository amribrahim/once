"""Entry point for both sides of once.

  main.py hook <Event>   reads the hook's JSON on stdin, prints the reply
  main.py cli <args>     the `once` command

A hook must never get in the way of a session: whatever goes wrong here, the
process prints nothing and exits 0.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# keep the plugin folder clean: compiled files go to the temp folder, or nowhere
if hasattr(sys, "pycache_prefix"):
    import tempfile
    sys.pycache_prefix = os.path.join(tempfile.gettempdir(), "once-pycache")
else:
    sys.dont_write_bytecode = True


def run_hook(event):
    try:
        raw = sys.stdin.read()
        inp = json.loads(raw) if raw.strip() else {}
        from once import hooks
        handler = hooks.HANDLERS.get(event)
        if handler is None:
            return 0
        reply = handler(inp)
        if reply:
            sys.stdout.write(json.dumps(reply))
    except Exception:
        if os.environ.get("ONCE_DEBUG"):
            import traceback
            traceback.print_exc()
    return 0


def main():
    if sys.version_info < (3, 6):
        return 0
    args = sys.argv[1:]
    if args[:1] == ["hook"]:
        return run_hook(args[1] if len(args) > 1 else "")
    if args[:1] == ["cli"]:
        from once import cli
        try:
            return cli.main(args[2:] if len(args) > 1 and args[1] == "--" else args[1:])
        except BrokenPipeError:
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
