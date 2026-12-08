"""A guard is the part of a rule a hook can check before an action happens.

  cmd    a command, by its leading words:   npm install || npm ci
  cmd=   one exact command line:            npm test
  cmd~   a regular expression over a command
  path   files that must not be changed:    generated/**
  text   something that must not be added:  console.log(
  text~  a regular expression over added text

Modes: `remind` stops the action once and says why; `block` always stops it.
A rule's guard that is hit a second time becomes a block: the reminder did
not work, so it is not repeated.
"""

import re

from . import match

TYPES = ("cmd", "cmd=", "cmd~", "path", "text", "text~")
WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
STRIKES_TO_BLOCK = 2


def build(spec):
    """Turn what the model wrote into a guard dict, or raise ValueError saying what is wrong."""
    if isinstance(spec, str):
        spec = {"cmd": spec}
    if not isinstance(spec, dict):
        raise ValueError("guard must be an object like {\"cmd\": \"npm install\"}")
    gtype = pattern = None
    # "text" with a "path" next to it means: this text, in those files (see scope_of)
    for key in ("cmd", "text", "path"):
        if spec.get(key):
            gtype, pattern = key, spec[key]
            break
    if gtype is None:
        raise ValueError("guard needs one of: cmd (a command), path (files that must not change), "
                         "text (something that must not be added)")
    if isinstance(pattern, list):
        pattern = " || ".join(str(p) for p in pattern)
    pattern = str(pattern).strip()
    if spec.get("regex") and gtype in ("cmd", "text"):
        gtype += "~"
    elif spec.get("exact") and gtype == "cmd":
        gtype = "cmd="
    g = {"type": gtype, "pattern": pattern, "strikes": 0,
         "mode": "block" if spec.get("mode") == "block" or spec.get("block") else "remind"}
    problem = validate(g, spec.get("block_example"), spec.get("allow_example"))
    if problem:
        raise ValueError(problem)
    return g


def scope_of(spec):
    """Files a text guard is limited to, when the model wrote {"text": ..., "path": ...}."""
    if isinstance(spec, dict) and spec.get("text") and spec.get("path"):
        p = spec["path"]
        return [str(x) for x in p] if isinstance(p, list) else [str(p)]
    return []


def validate(g, block_example=None, allow_example=None):
    p = g["pattern"]
    if len(p) < 2:
        return "the guard pattern is too short to mean anything"
    if g["type"].endswith("~"):
        try:
            rx = re.compile(p)
        except re.error as e:
            return "the guard is not a valid regular expression: %s" % e
        for harmless in ("", "ls", "git status", "x"):
            if rx.search(harmless):
                return "the guard would stop almost everything (it matches %r)" % harmless
    if g["type"] == "path" and p.strip("/*. ") == "":
        return "the path guard would cover the whole project"
    for label, example, want in (("block_example", block_example, True), ("allow_example", allow_example, False)):
        for ex in ([example] if isinstance(example, str) else (example or [])):
            got = _matches_example(g, ex)
            if got != want:
                return ("%s %r is %s by this guard; fix the pattern"
                        % (label, ex, "not stopped" if want else "stopped"))
    return None


def _matches_example(g, ex):
    t = g["type"]
    if t.startswith("cmd"):
        return hit_command(g, ex) is not None
    if t == "path":
        return match.path_matches(ex.lstrip("./"), [g["pattern"]])
    return hit_text(g, ex) is not None


SHORT = {"--force": "f", "--recursive": "r"}


def _shape(toks):
    words, longs, shorts = [], set(), set()
    for t in toks:
        if t.startswith("--"):
            longs.add(t.split("=", 1)[0])
        elif t.startswith("-") and len(t) > 1 and not t[1].isdigit():
            shorts |= set(t[1:])
        else:
            words.append(t)
    return words, longs, shorts


def _same_action(want, toks):
    """`git push --force` is also `git push -f origin main` and `git push origin main --force`."""
    ww, wl, ws = _shape(want)
    gw, gl, gs = _shape(toks)
    if not (wl or ws) or gw[:len(ww)] != ww:
        return False
    for flag in wl:
        if flag not in gl and SHORT.get(flag) not in gs:
            return False
    for c in ws:
        if c not in gs and not any(l in gl for l, short in SHORT.items() if short == c):
            return False
    return True


def hit_command(g, command):
    t, p = g["type"], g["pattern"]
    simples = match.split_commands(command)
    if t == "cmd~":
        try:
            rx = re.compile(p)
        except re.error:
            return None
        for s in simples:
            if rx.search(s):
                return s
        return None
    alts = [a.strip() for a in p.split("||") if a.strip()]
    for s in simples:
        # redirections are not part of what ran: `npm test 2>&1 | tail` is still `npm test`
        toks = match.without_redirects(match.argv(s))
        for alt in alts:
            want = match.argv(alt)
            if not want:
                continue
            if t == "cmd=" and toks == want:
                return s
            if t == "cmd" and (toks[:len(want)] == want or _same_action(want, toks)):
                return s
    return None


def hit_text(g, text):
    if not text:
        return None
    if g["type"] == "text~":
        try:
            m = re.search(g["pattern"], text, re.M)
        except re.error:
            return None
        return m.group(0)[:80] if m else None
    for alt in [a.strip() for a in g["pattern"].split("||") if a.strip()]:
        if alt in text:
            return alt
    return None


def added_text(tool, tin):
    """(new text, text it replaces) for a write tool call."""
    if tool == "Write":
        return tin.get("content") or "", ""
    if tool == "Edit":
        return tin.get("new_string") or "", tin.get("old_string") or ""
    if tool == "MultiEdit":
        edits = tin.get("edits") or []
        return ("\n".join(e.get("new_string") or "" for e in edits),
                "\n".join(e.get("old_string") or "" for e in edits))
    if tool == "NotebookEdit":
        return tin.get("new_source") or "", ""
    return "", ""


def tool_path(root, tool, tin):
    p = tin.get("file_path") or tin.get("notebook_path") or tin.get("path")
    return match.rel(root, p) if p else None


def evaluate(root, g, tool, tin, where=None, cwd=None):
    """What this guard objects to in a tool call, or None."""
    if g.get("mode") == "off":
        return None
    t = g["type"]
    if tool == "Bash":
        command = tin.get("command") or ""
        if t.startswith("cmd"):
            s = hit_command(g, command)
            return "the command `%s`" % s[:120] if s else None
        if t == "path":
            for relpath, writes in match.command_paths(root, command, cwd):
                if writes and match.path_matches(relpath, [g["pattern"]]):
                    return "a command that changes `%s`" % relpath
        return None
    if tool in WRITE_TOOLS:
        relpath = tool_path(root, tool, tin)
        if t == "path":
            if relpath and match.path_matches(relpath, [g["pattern"]]):
                return "a change to `%s`" % relpath
            return None
        if t.startswith("text"):
            if where and not match.path_matches(relpath, where):
                return None
            new, old = added_text(tool, tin)
            found = hit_text(g, new)
            if found and not hit_text(g, old):
                return "adding `%s`%s" % (found, " to `%s`" % relpath if relpath else "")
    return None


def scan_text(g, text):
    """Lines of a file that a text guard objects to: [(lineno, line)]."""
    out = []
    if not g["type"].startswith("text"):
        return out
    for i, line in enumerate((text or "").split("\n"), 1):
        if hit_text(g, line):
            out.append((i, line.strip()[:160]))
    return out
