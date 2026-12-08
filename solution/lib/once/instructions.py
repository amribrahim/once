"""The project's own instruction files: CLAUDE.md, .claude/rules, AGENTS.md.

once never appends to them. It only makes them cleaner: replaces a line that
is out of date, removes a line that moved or ended, repairs a path that was
renamed, drops an exact duplicate.
"""

import json
import os
import re
import time

from . import match
from .store import git

SKIP = set([".git", "node_modules", ".venv", "venv", "dist", "build", "target", "vendor",
            "__pycache__", ".next", ".once", ".idea", ".tox", "coverage", ".cache"])
EXT = (r"(?:py|js|jsx|ts|tsx|mjs|cjs|json|ya?ml|toml|md|sh|bash|zsh|rb|go|rs|java|kt|swift|c|h|cc|cpp|hpp|"
       r"cs|php|sql|css|scss|html|vue|svelte|txt|env|ini|cfg|conf|lock|xml|gradle|tf|proto|graphql|"
       r"dockerfile|mk|ipynb|csv)")


_FILES = {}


def files(root):
    """Instruction files Claude Code loads for this project, relative paths."""
    if root not in _FILES:
        _FILES[root] = _find_files(root)
    return _FILES[root]


def _find_files(root):
    out = []
    for name in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
        if os.path.isfile(os.path.join(root, name)):
            out.append(name)
    rules = os.path.join(root, ".claude", "rules")
    for base, dirs, names in os.walk(rules):
        for n in sorted(names):
            if n.endswith(".md"):
                out.append(os.path.relpath(os.path.join(base, n), root).replace(os.sep, "/"))
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        depth = base[len(root):].count(os.sep)
        if depth >= 4:
            dirs[:] = []
        if base != root and "CLAUDE.md" in names:
            out.append(os.path.relpath(os.path.join(base, "CLAUDE.md"), root).replace(os.sep, "/"))
    return out


def read_lines(root, relfile):
    try:
        with open(os.path.join(root, relfile), "r", encoding="utf-8", errors="replace") as f:
            return f.read().split("\n")
    except (IOError, OSError):
        return []


def write_lines(root, relfile, lines):
    path = os.path.join(root, relfile)
    tmp = path + ".once-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(tmp, path)


def strip_marker(line):
    return re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?", "", line).strip()


def marker(line):
    m = re.match(r"^(\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)", line)
    return m.group(1) if m else re.match(r"^\s*", line).group(0)


SECTIONS = {}


def section_of(relfile, lineno):
    """The heading a line sits under (filled in by instruction_lines)."""
    return SECTIONS.get((relfile, lineno), "")


def instruction_lines(root, relfile):
    """(lineno, text) for lines that state something: no headings, fences, comments."""
    out, fenced, protected, heading, parents = [], False, False, "", []
    for i, raw in enumerate(read_lines(root, relfile), 1):
        s = raw.strip()
        if s.startswith("#") and not fenced:
            heading = s.lstrip("#").strip()
            parents = []
        if s.startswith("```") or s.startswith("~~~"):
            fenced = not fenced
            continue
        if "<!-- DO NOT EDIT -->" in s:
            protected = not protected
            continue
        if fenced or protected or not s or s.startswith("#") or s.startswith("<") or s.startswith("|"):
            continue
        if s.startswith("---") or s.startswith("paths:") or s.startswith("@"):
            continue
        text = strip_marker(raw)
        indent = len(raw) - len(raw.lstrip())
        while parents and parents[-1][0] >= indent:
            parents.pop()
        # the same words under another parent bullet say something else ("Backend: run the linter")
        under = parents[-1][1] if parents else ""
        parents.append((indent, text))
        if len(text) >= 8:
            out.append((i, text))
            SECTIONS[(relfile, i)] = heading + "\x00" + under
    return out


def all_lines(root):
    """[(file, lineno, text)] across every instruction file."""
    out = []
    for f in files(root):
        for n, t in instruction_lines(root, f):
            out.append((f, n, t))
    return out


def locate(root, ref):
    """Resolve 'CLAUDE.md:12' or 'CLAUDE.md: some words of the line' to (file, lineno, text)."""
    ref = (ref or "").strip()
    m = re.match(r"^(.+?\.md)\s*[:#]\s*(.*)$", ref)
    if not m:
        return None
    relfile, rest = m.group(1).strip(), m.group(2).strip().strip('"')
    known = files(root)
    if relfile not in known:
        cands = [f for f in known if f.endswith("/" + relfile) or os.path.basename(f) == relfile]
        if len(cands) != 1:
            return None
        relfile = cands[0]
    lines = instruction_lines(root, relfile)
    if re.match(r"^\d+$", rest):
        for n, t in lines:
            if n == int(rest):
                return relfile, n, t
        return None
    best = None
    for n, t in lines:
        if rest and (rest in t or t in rest):
            return relfile, n, t
        s = match.similarity(rest, t)
        if s >= 0.6 and (best is None or s > best[0]):
            best = (s, n, t)
    return (relfile, best[1], best[2]) if best else None


def replace_line(root, relfile, lineno, new_text):
    lines = read_lines(root, relfile)
    if not (1 <= lineno <= len(lines)):
        return False
    lines[lineno - 1] = marker(lines[lineno - 1]) + new_text.strip()
    write_lines(root, relfile, lines)
    return True


def remove_line(root, relfile, lineno):
    lines = read_lines(root, relfile)
    if not (1 <= lineno <= len(lines)):
        return False
    del lines[lineno - 1]
    # do not leave two blank lines where one line used to be
    i = lineno - 1
    if 0 < i < len(lines) and not lines[i].strip() and not lines[i - 1].strip():
        del lines[i]
    write_lines(root, relfile, lines)
    return True


# ---- stale references ----------------------------------------------------

TOKEN_RE = re.compile(r"`([^`\n]{2,120})`")
PATHISH_RE = re.compile(r"^(?:\./)?(?:[\w.@+\-]+/)*[\w.@+\-]+(?:\.%s|/)?$" % EXT, re.I)


def path_tokens(text):
    """Things in a line that claim to be a path in this project."""
    out = []
    spans = TOKEN_RE.findall(text or "")
    bare = re.findall(r"(?<![\w/`.])((?:\.?[\w@+\-]+/)+[\w.@+\-]*\w|[\w\-]+\.%s)(?![\w/])" % EXT,
                      TOKEN_RE.sub(" ", text or ""), re.I)
    for tok in spans + bare:
        tok = tok.strip()
        first = tok.split()[-1] if " " in tok else tok
        for cand in ([tok] if " " not in tok else [w for w in tok.split() if "/" in w or "." in w]):
            cand = cand.strip("\"'(),;:")
            if not cand or "://" in cand or any(c in cand for c in "*?<>{}$|=#") or cand.startswith("-"):
                continue
            if cand.startswith(("~", "/")) or cand in (".", ".."):
                continue
            if PATHISH_RE.match(cand) and ("/" in cand or re.search(r"\.%s$" % EXT, cand, re.I)):
                if re.match(r"^\d+(\.\d+)+$", cand) or re.match(r"^[\w\-]+\.(com|org|io|dev|net|sa|ai)$", cand):
                    continue
                c = cand[2:] if cand.startswith("./") else cand
                if c not in out:
                    out.append(c)
        del first
    return out


_BUDGET = {"end": None, "lookups": 0}
MAX_LOOKUPS = 80


def set_budget(seconds):
    """Hooks have a timeout; asking git about hundreds of vanished paths must not use it up."""
    _BUDGET["end"] = (time.time() + seconds) if seconds else None
    _BUDGET["lookups"] = 0


def _spent():
    return (_BUDGET["end"] is not None and time.time() > _BUDGET["end"]) or _BUDGET["lookups"] >= MAX_LOOKUPS


def renamed_to(root, old):
    """Where git says a vanished path went. Returns (new_path, short_sha, date) or None."""
    old = old.rstrip("/")
    ok, out = git(root, "log", "-n", "1", "--format=%h %ad", "--date=short", "--", old)
    if not ok or not out:
        return None
    sha, _, date = out.partition(" ")
    ok, show = git(root, "show", "-M", "--name-status", "--format=", sha)
    if not ok:
        return (None, sha, date)
    new = None
    for line in show.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R"):
            a, b = parts[1], parts[2]
            if a == old:
                new = b
                break
            if a.startswith(old + "/"):
                # a folder moved: derive its new name from one moved file
                rest = a[len(old):]
                if b.endswith(rest):
                    new = b[:len(b) - len(rest)]
                    break
    return (new, sha, date)


def moved_uncommitted(root, old):
    """A path the last commit still has but the working tree does not: where it went, if it can be told.

    Returns None when the last commit does not have it, else (new_path_or_None,).
    """
    old = old.rstrip("/")
    ok, kind = git(root, "cat-file", "-t", "HEAD:" + old)
    if not ok or not kind:
        return None
    if kind.strip() == "tree":
        ok, inside = git(root, "ls-tree", "-r", "--name-only", "HEAD", "--", old)
        members = [l for l in inside.splitlines() if l][:400] if ok else []
    else:
        members = [old]
    ok, status = git(root, "status", "--porcelain", "-M", "--untracked-files=all")
    fresh = []
    for line in (status.splitlines() if ok else []):
        code, path = line[:2], line[3:]
        if " -> " in path and code[0] == "R":
            a, b = path.split(" -> ", 1)
            a, b = a.strip('"'), b.strip('"')
            if a == old:
                return (b,)
            if a.startswith(old + "/") and b.endswith(a[len(old):]):
                return (b[:len(b) - len(a[len(old):])],)
        elif code in ("??", "A ", "AM"):
            fresh.append(path.strip('"'))
    # a plain `mv`: the old files are gone and the same files turned up somewhere else
    for m in members[:20]:
        rest = m[len(old):]                       # "" for a file, "/x/y.js" inside a folder
        tail = rest if rest else "/" + os.path.basename(old)
        hits = [f for f in fresh if ("/" + f).endswith(tail)]
        if rest:
            places = set(f[:len(f) - len(rest)] for f in hits)
        else:
            places = set(hits)
        places.discard(old)
        if len(places) == 1:
            return (places.pop(),)
    # a file moved and renamed at once: the same content under a new name
    if members == [old] and fresh:
        ok, want = git(root, "rev-parse", "HEAD:" + old)
        cand = [f for f in fresh if os.path.isfile(os.path.join(root, f))][:60]
        ok2, got = git(root, "hash-object", "--", *cand) if ok and cand else (False, "")
        if ok2:
            same = [f for f, h in zip(cand, got.split()) if h == want.strip()]
            if len(same) == 1:
                return (same[0],)
    return (None,)


def stale_paths(root, text):
    """[(old, new_or_None, evidence)] for paths in a line that are no longer there."""
    out = []
    for tok in path_tokens(text):
        if os.path.exists(os.path.join(root, tok)):
            continue
        if _spent():
            break
        _BUDGET["lookups"] += 1
        local = moved_uncommitted(root, tok)
        if local is not None:
            new = local[0]
            if new and os.path.exists(os.path.join(root, new)):
                out.append((tok, new + ("/" if tok.endswith("/") else ""), "moved in the working tree, not committed yet"))
            else:
                out.append((tok, None, "missing from the working tree (the last commit still has it)"))
            continue
        hit = renamed_to(root, tok)
        if hit is None:
            continue  # git never knew it: an example, not a reference
        new, sha, date = hit
        if new and os.path.exists(os.path.join(root, new)):
            out.append((tok, new + ("/" if tok.endswith("/") else ""),
                        "renamed in %s on %s" % (sha, date)))
        else:
            out.append((tok, None, "removed in %s on %s" % (sha, date)))
    return out


def fingerprint(root):
    """Changes whenever the instruction files or the commit do: what an audit result depends on."""
    ok, head = git(root, "rev-parse", "HEAD")
    parts = [head.strip() if ok else ""]
    for f in files(root):
        try:
            st = os.stat(os.path.join(root, f))
            parts.append("%s:%d:%d" % (f, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return "|".join(parts)


def scripts(root):
    """Names runnable as `npm run X` / `make X` here."""
    names = {"npm": set(), "make": set()}
    try:
        with open(os.path.join(root, "package.json"), "r", encoding="utf-8") as f:
            names["npm"] = set((json.load(f).get("scripts") or {}).keys())
        names["has_npm"] = True
    except Exception:
        names["has_npm"] = False
    try:
        with open(os.path.join(root, "Makefile"), "r", encoding="utf-8", errors="replace") as f:
            names["make"] = set(re.findall(r"^([A-Za-z0-9_.\-]+)\s*:(?!=)", f.read(), re.M))
        names["has_make"] = True
    except Exception:
        names["has_make"] = False
    return names


def stale_scripts(root, text, known=None):
    known = known or scripts(root)
    out = []
    for m in re.finditer(r"\b(npm|pnpm|yarn|bun) run ([A-Za-z0-9:_.\-]+)|\bmake ([A-Za-z0-9_.\-]+)", text or ""):
        if m.group(1) and known.get("has_npm") and m.group(2) not in known["npm"]:
            out.append(("%s run %s" % (m.group(1), m.group(2)), "package.json has no script `%s`" % m.group(2)))
        elif m.group(3) and known.get("has_make") and m.group(3) not in known["make"]:
            out.append(("make " + m.group(3), "the Makefile has no target `%s`" % m.group(3)))
    return out


def audit(root):
    """Stale things in the instruction files.

    Returns [{file, line, text, old, new, evidence}] (new is None when there
    is nothing to repair it to).
    """
    found, known = [], scripts(root)
    for f, n, t in all_lines(root):
        for old, new, ev in stale_paths(root, t):
            found.append({"file": f, "line": n, "text": t, "old": old, "new": new, "evidence": ev})
        for old, ev in stale_scripts(root, t, known):
            found.append({"file": f, "line": n, "text": t, "old": old, "new": None, "evidence": ev})
    return found


def repair(root, findings):
    """Rewrite renamed paths in place. Returns the findings that were fixed."""
    fixed = []
    for it in findings:
        if not it.get("new"):
            continue
        lines = read_lines(root, it["file"])
        i = it["line"] - 1
        # a line that already names the new path is telling the story of the rename: leave it
        if 0 <= i < len(lines) and it["old"] in lines[i] and it["new"].rstrip("/") not in lines[i]:
            lines[i] = lines[i].replace(it["old"], it["new"])
            write_lines(root, it["file"], lines)
            fixed.append(it)
    return fixed


def duplicates(root):
    """Pairs of instruction lines that say the same thing: [(a, b, exact)].

    exact=True only for a word-for-word repeat in the same file under the same
    heading: that one can be dropped without losing anything. A repeat under
    another heading or in another file may mean something there, so it is
    reported for a judgement instead.
    """
    lines = all_lines(root)[:800]
    flat = [re.sub(r"\W+", "", l[2].lower()) for l in lines]
    sets = [match.words(l[2]) for l in lines]
    neg = [match.negative(l[2]) for l in lines]
    out = []
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            a, b = lines[i], lines[j]
            if flat[i] == flat[j]:
                safe = a[0] == b[0] and section_of(a[0], a[1]) == section_of(b[0], b[1])
                out.append((a, b, safe))
                continue
            na, nb = sets[i], sets[j]
            if len(na) < 3 or len(nb) < 3 or neg[i] != neg[j]:
                continue
            if len(na & nb) / float(len(na | nb)) >= 0.8:
                out.append((a, b, False))
    return out


def conflicts(root):
    """Pairs of lines about the same thing that point opposite ways: [(a, b)].

    Only a hint: the same distinctive words, one line negative and one not
    ("Commit to main" / "Never commit to main"). Claude and the person decide.
    """
    lines = all_lines(root)[:800]
    sets = [match.words(l[2]) - match.GENERIC for l in lines]
    neg = [match.negative(l[2]) for l in lines]
    out = []
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            a, b = lines[i], lines[j]
            na, nb = sets[i], sets[j]
            if len(na) < 2 or len(nb) < 2 or neg[i] == neg[j]:
                continue
            if len(na & nb) / float(min(len(na), len(nb))) >= 0.75 and len(na & nb) >= 2:
                out.append((a, b))
    return out


def written_on(root, relfile, lineno):
    """The day git says a line was last written, or ''."""
    ok, out = git(root, "blame", "-L", "%d,%d" % (lineno, lineno), "--porcelain", "--", relfile)
    m = re.search(r"^author-time (\d+)", out, re.M) if ok else None
    if not m:
        return ""
    import datetime
    return datetime.date.fromtimestamp(int(m.group(1))).isoformat()


def drop_repeats(root):
    """Remove word-for-word repeats (same file, same heading). Returns [(removed, kept)]."""
    removed = []
    for _ in range(50):
        exact = [d for d in duplicates(root) if d[2]]
        if not exact:
            break
        a, b, _safe = exact[0]
        remove_line(root, b[0], b[1])
        removed.append((b, a))
    return removed


def too_long(root, limit=200):
    out = []
    for f in files(root):
        n = len(read_lines(root, f))
        if n > limit:
            out.append((f, n))
    return out


# ---- written prohibitions that can be watched ------------------------------

NEG_RE = re.compile(r"\b(never|do not|don't|dont|must not|mustn't|no longer|avoid|forbidden|not allowed|"
                    r"prohibited|stop)\b", re.I)
HEDGE_RE = re.compile(r"\b(unless|except|without|if|when|until|before|after|only|outside|inside|"
                      r"other than|but|locally|in ci|on ci|by hand|manually|directly)\b", re.I)
EDIT_RE = re.compile(r"\b(edit|modify|change|touch|write to|overwrite|update|alter|hand-edit)\b", re.I)
PROGRAMS = set("""npm npx pnpm yarn bun pip pip3 pipenv poetry uv python python3 node deno git gh
docker docker-compose kubectl helm terraform make cargo go mvn gradle rm mv cp chmod chown curl
wget brew apt apt-get dnf yum composer bundle gem rake dotnet sudo psql mysql redis-cli jest
vitest pytest tox ruff eslint prettier tsc sed awk sh bash""".split())


# tools whose bare name in a prohibition can only mean "do not run this"
SAFE_TOOLS = set("""npm npx pnpm yarn bun pip pip3 pipenv poetry uv conda docker-compose jest vitest mocha
pytest tox mvn gradle composer bundle brew apt apt-get sudo""".split())
USE_RE = re.compile(r"\b(use|run|call|invoke|install with|add|leave|write|commit|introduce|log with)\b", re.I)
SCOPE_RE = re.compile(r"\s+(?:in|under|inside|within)\s+`?((?:[\w.@\-]+/)+[\w.@\-*]*|src|lib|app|tests?)`?(?=[\s.,;:]|$)", re.I)
BARE_TOOL_RE = re.compile(r"\b(?:never|not|instead of|rather than)\s+(?:use\s+|run\s+)?`?([a-z][a-z0-9\-]+)`?"
                          r"(?=\s*(?:[.,;:!)]|$|\s(?:for|here|anymore|again|in this)\b))", re.I)


def written_prohibitions(root):
    """Bare prohibitions a hook can watch, read from the instruction files as they are written.

    "Never run `npm install`."            -> that command
    "Never use `npm`." / "Use pnpm, never npm."  -> any npm command
    "Do not edit `generated/`."           -> that path
    "Never use `console.log` in src/."     -> that text, in files under src/
    Lines with a condition (unless, except, in CI...) are left to judgement.
    """
    out = []
    for f, n, t in all_lines(root):
        if len(t) > 160:
            continue
        neg = NEG_RE.search(t)
        scope = SCOPE_RE.search(t)
        plain = (t[:scope.start()] + t[scope.end():]) if scope else t
        where = None
        if scope:
            where = [scope.group(1).rstrip(".").rstrip("/*") + "/**"]
        spans = TOKEN_RE.findall(plain)
        if HEDGE_RE.search(plain):
            continue
        if neg and not spans and scope and EDIT_RE.search(plain) and "`" in scope.group(0):
            # "Never edit files in `dist/`": the folder is the thing that must not change
            out.append({"file": f, "line": n, "text": t, "type": "path", "pattern": scope.group(1).rstrip(".")})
            continue
        if neg and len(spans) == 1 and plain.find("`" + spans[0] + "`") >= neg.start():
            tok = spans[0].strip()
            first = tok.split()[0] if tok.split() else ""
            after = plain[plain.find("`" + spans[0] + "`") + len(spans[0]) + 2:]
            qualified = len(re.split(r"[;,.:!?()]|\s[-\u2013\u2014]\s", after)[0].split()) >= 2
            if first in PROGRAMS and re.match(r"^[\w@.:/+=\- ]+$", tok):
                if qualified:
                    continue  # "do not run `rm -rf` on the data folder" forbids less than the bare command
                if len(tok.split()) >= 2 or first in SAFE_TOOLS:
                    out.append({"file": f, "line": n, "text": t, "type": "cmd", "pattern": tok})
                continue
            if EDIT_RE.search(plain) and re.match(r"^[\w@.+\-/*]+$", tok) and ("/" in tok or "." in tok) and not scope:
                out.append({"file": f, "line": n, "text": t, "type": "path", "pattern": tok})
                continue
            codey = re.match(r"^[\w.$#:@\-]+(?:\(\))?$", tok) and (re.search(r"[._(]", tok) or re.search(r"[a-z][A-Z]", tok))
            if USE_RE.search(plain) and codey and len(tok) >= 4 and not EDIT_RE.search(plain):
                out.append({"file": f, "line": n, "text": t, "type": "text",
                            "pattern": tok[:-1] if tok.endswith("()") else tok, "where": where})
            continue
        # "Use pnpm, never npm.": no backticks needed when the thing named is unmistakably a tool
        m = BARE_TOOL_RE.search(plain)
        if m and m.group(1).lower() in SAFE_TOOLS and len(spans) <= 1:
            tool = m.group(1).lower()
            if not spans or spans[0].strip().split()[0:1] != [tool]:
                out.append({"file": f, "line": n, "text": t, "type": "cmd", "pattern": tool})
    return out
