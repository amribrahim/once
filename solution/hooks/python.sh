# once: find a Python 3 that actually runs. Sets ONCE_PY (empty if none).
ONCE_PY=
for once_c in python3 python; do
  once_p=$(command -v "$once_c" 2>/dev/null) || continue
  # macOS ships a /usr/bin/python3 stub that opens an install dialog when the
  # developer tools are missing: never run it in that state.
  if [ "$once_p" = "/usr/bin/python3" ] && [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
    xcode-select -p >/dev/null 2>&1 || continue
  fi
  if "$once_p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then
    ONCE_PY=$once_p
    break
  fi
done
