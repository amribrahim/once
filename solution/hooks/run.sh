#!/bin/sh
# once: run one hook. Never fails a session: any problem ends in exit 0.
root=$(cd "$(dirname "$0")/.." 2>/dev/null && pwd) || exit 0
. "$root/hooks/python.sh"
if [ -n "$ONCE_PY" ]; then
  "$ONCE_PY" "$root/lib/main.py" hook "$1"
  exit 0
fi
# No Python on this machine: still bring the memory back at session start.
if [ "$1" = "SessionStart" ]; then
  dir=${CLAUDE_PROJECT_DIR:-$PWD}
  if [ -f "$dir/.once/memory.md" ]; then
    echo "once (limited: python3 was not found, so nothing new is saved or checked). Agreed in this project:"
    cat "$dir/.once/memory.md"
  fi
fi
exit 0
