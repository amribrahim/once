"""When does an agreement stop applying?

`until` holds either a condition once can check by itself, or plain words:

  date:2027-01-31            the day arrives
  merged:<branch>            the branch is merged into the main line
  exists:<path>              the file or folder appears
  missing:<path>             the file or folder is gone
  tag:<name>                 the git tag exists
  has:<path>::<text>         the file contains the text
  lacks:<path>::<text>       the file no longer contains the text
  <plain words>              only the person can say (once listens for it)

check() answers ("met" | "open" | "manual" | "unknown", evidence).
"""

import datetime
import os
import re

from .store import git

FORMS = ("date", "merged", "exists", "missing", "tag", "has", "lacks")


def normalise(root, until):
    """Tidy what the model wrote; pin a `merged:` condition to today's main line."""
    u = (until or "").strip()
    if not u:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", u):
        return "date:" + u
    m = re.match(r"^(%s)\s*:\s*(.+)$" % "|".join(FORMS), u)
    if not m:
        return u
    kind, arg = m.group(1), m.group(2).strip().strip("`")
    if kind == "merged" and "@" not in arg:
        ok, head = git(root, "rev-parse", "--short", main_line(root))
        if ok and head:
            arg += "@" + head
    return "%s:%s" % (kind, arg)


def main_line(root):
    ok, ref = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if ok and ref:
        return ref
    for name in ("main", "master", "trunk", "develop"):
        ok, _ = git(root, "rev-parse", "--verify", "--quiet", name + "^{commit}")
        if ok:
            return name
    return "HEAD"


def _safe(root, path):
    p = os.path.normpath(os.path.join(root, path))
    return p if p == root or p.startswith(os.path.normpath(root) + os.sep) else None


def check(root, until):
    u = (until or "").strip()
    m = re.match(r"^(%s):(.+)$" % "|".join(FORMS), u)
    if not m:
        return ("manual", "") if u else ("open", "")
    kind, arg = m.group(1), m.group(2)

    if kind == "date":
        try:
            day = datetime.date(*[int(x) for x in arg.strip().split("-")])
        except Exception:
            return "unknown", "date `%s` is not YYYY-MM-DD" % arg
        return ("met", "%s has arrived" % arg) if datetime.date.today() >= day else ("open", "")

    if kind in ("exists", "missing"):
        p = _safe(root, arg)
        if p is None:
            return "unknown", "`%s` is outside the project" % arg
        there = os.path.exists(p)
        if kind == "exists":
            return ("met", "`%s` now exists" % arg) if there else ("open", "")
        return ("met", "`%s` is gone" % arg) if not there else ("open", "")

    if kind in ("has", "lacks"):
        path, _, needle = arg.partition("::")
        p = _safe(root, path)
        if p is None or not needle:
            return "unknown", "needs `%s:<path>::<text>`" % kind
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                found = needle in f.read(2000000)
        except (IOError, OSError):
            found = False
        if kind == "has":
            return ("met", "`%s` now contains `%s`" % (path, needle)) if found else ("open", "")
        return ("met", "`%s` no longer contains `%s`" % (path, needle)) if not found else ("open", "")

    if kind == "tag":
        ok, _ = git(root, "rev-parse", "--verify", "--quiet", "refs/tags/" + arg)
        return ("met", "tag `%s` exists" % arg) if ok else ("open", "")

    if kind == "merged":
        branch, _, base = arg.partition("@")
        target = main_line(root)
        for ref in (branch, "origin/" + branch):
            ok, tip = git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
            if not ok:
                continue
            merged, _ = git(root, "merge-base", "--is-ancestor", tip, target)
            if not merged:
                return "open", ""
            # a branch with no work of its own yet is an ancestor too: that is not "merged"
            if not _has_landed(root, ref, tip, target, base):
                return "open", ""
            ok, short = git(root, "rev-parse", "--short", tip)
            return "met", "branch `%s` is merged into %s (%s)" % (branch, target, short)
        # branch is gone: look for the merge on the main line
        rng = (base + ".." + target) if base else target
        ok, out = git(root, "log", rng, "-n", "1", "--format=%h %s", "-i",
                      "--grep", re.escape(branch), "--extended-regexp")
        if ok and out:
            return "met", "branch `%s` was merged into %s (%s)" % (branch, target, out.split(" ")[0])
        return "open", ""  # not created yet, as far as this clone can see

    return "unknown", ""


def _has_landed(root, ref, tip, target, base):
    """Did real work from this branch reach the main line?"""
    ok, parents = git(root, "log", "--merges", "-n", "400", "--format=%P", target)
    for line in parents.splitlines() if ok else []:
        if tip in line.split()[1:]:
            return True  # merged with a merge commit
    if not ref.startswith("origin/"):
        ok, log = git(root, "reflog", "show", "--format=%gs", ref)
        if ok and log:
            return len(log.splitlines()) > 1  # fast-forwarded after commits of its own
    if base:
        old, _ = git(root, "merge-base", "--is-ancestor", tip, base)
        return not old
    return True


def said_done(prompt, until_text):
    """Does the person's message sound like a plain-words condition came true?"""
    from . import match
    if not until_text or not prompt:
        return False
    need = match.words(until_text)
    if not need:
        return False
    got = match.words(prompt)
    shared = need & got
    enough = len(shared) >= max(1, min(2, len(need)))
    return enough and bool(re.search(match.DONE, prompt, re.I))
