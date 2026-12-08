"""The `once` command: how Claude (and you) write to the project memory."""

import json
import os
import re
import shutil
import sys

from . import core, guards, instructions, lifetime, match
from .store import Store, describe, find_root, git, render_record, today

HELP = """once: say it once. This project's memory lives in .once/memory.md.

Saving (JSON on stdin, between <<'ONCE' and ONCE):
  once remember   {"rule", "why"} + optional "said", "who", "where", "when", "until", "guard", "replaces", "distinct"
  once learn      {"fails": "<command>", "works": "<command>", "why"}   how the project really works
  once block      {"id" or "rule" (+ "file"), "cmd" or "path" or "text", "what"}   a rule was broken again
  once rewrite    {"file", "line", "new", "because"}   fix one line of CLAUDE.md in place ("new": "" removes it)

Ending and upkeep:
  once end <id> --because "..."     it no longer applies (moves to history.md with the reason)
  once keep <id>                    it still earns its place (stops the "unused" notice)
  once skip                         a flagged message held nothing durable
  once tidy                         remove exact duplicate lines from the instruction files
  once repair                       update paths that git says were renamed
  once guard <id> off|on|block      lift or restore a guard (asks the person first)

Looking:
  once list                         everything in force
  once why <words or id>            who said it, when, why, and what happened to it since
  once status                       what is in force, what is stale, what never mattered
  once check [--staged|--all]       fail if a change breaks a guarded rule (for pre-commit and CI)
  once check --install              install that as this repo's pre-commit hook
  once prove <id> [--finish]        replay the moment a rule came from, with and without it

"until": merged:<branch> | date:YYYY-MM-DD | exists:<path> | missing:<path> | tag:<name> |
         has:<path>::<text> | lacks:<path>::<text> | plain words (ends when the person says so)
"guard": {"cmd": "npm install"} leading words of a command ("a || b" for several; "exact": true; "regex": true)
         {"path": "generated/**"} files that must not change   {"text": "console.log("} what must not be added
         "block_example"/"allow_example" are checked against the guard before it is accepted
"""


def read_json():
    if sys.stdin is None or sys.stdin.isatty():
        return None
    raw = sys.stdin.read().strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        return json.loads(raw, strict=False)
    except ValueError as e:
        raise SystemExit(fail("That is not valid JSON (%s). Keys and strings take double quotes, and a double quote "
                              "inside a string is written \\\". Nothing was saved." % e))


def fail(msg, code=1):
    print(msg)
    return code


def flags(argv):
    """--key value pairs and bare words."""
    opts, words, i = {}, [], 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--"):
            key = a[2:]
            if "=" in key:
                key, _, val = key.partition("=")
                opts[key] = val
            elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                opts[key] = argv[i + 1]
                i += 1
            else:
                opts[key] = True
        else:
            words.append(a)
        i += 1
    return opts, words


def cmd_remember(store, argv, lesson=False):
    opts, words = flags(argv)
    data = read_json() or {}
    if not isinstance(data, dict):
        return fail("Send one JSON object, for example {\"rule\": \"...\", \"why\": \"...\"}.")
    for k, v in opts.items():
        data.setdefault(k, v)
    if words and not data.get("rule") and not lesson:
        data["rule"] = " ".join(words)
    if lesson:
        data.setdefault("kind", "lesson")
        if not data.get("fails") and not data.get("rule"):
            return fail('Nothing saved: say what fails and what works, e.g. {"fails": "npm test", '
                        '"works": "pnpm test --run", "why": "..."}.')
    status, msg = core.remember(store, data)
    print(msg)
    return {"saved": 0, "duplicate": 0, "related": 3}.get(status, 1)


def cmd_end(store, argv):
    opts, words = flags(argv)
    records = store.load()
    if not words:
        return fail("Which one? `once end <id> --because \"...\"` (see `once list`).")
    reason = opts.get("because") or opts.get("why") or ""
    if not isinstance(reason, str) or not reason.strip():
        return fail("Nothing ended: say why with --because \"...\" (it is what history.md keeps).")
    done = []
    for w in words:
        r = core.find(records, w)
        if not r:
            return fail("Nothing ended: there is no [%s] in memory (see `once list`)." % w)
        core.end(store, records, r, store.scrub(reason.strip()))
        done.append(r)
    store.save(records)
    for r in done:
        print("Ended [%s] \"%s\". It is out of memory.md and no longer applies; history.md keeps the reason." % (r["id"], r["title"]))
    return 0


def cmd_block(store, argv):
    opts, words = flags(argv)
    data = read_json() or {}
    for k, v in opts.items():
        data.setdefault(k, v)
    if words and not data.get("id") and re.match(r"^r\d+$", words[0]):
        data["id"] = words[0]
    status, msg = core.block(store, data)
    print(msg)
    return 0 if status == "saved" else 1


def cmd_skip(store, argv):
    print("Noted: nothing to keep from this one.")
    return 0


def cmd_list(store, argv):
    records = store.load()
    if not records:
        print("Nothing in memory yet (.once/memory.md does not exist).")
        return 0
    for r in records:
        line = describe(r)
        for g in r.get("guards", []):
            line += " {%s %s `%s`}" % (g["mode"], g["type"], g["pattern"])
        print(line)
    return 0


def cmd_why(store, argv):
    _, words = flags(argv)
    query = " ".join(words)
    records = store.load()
    if not query:
        return fail("About what? `once why <words or id>`.")
    shown = False
    r = core.find(records, query)
    picks = [r] if r else []
    if not picks:
        hits = match.related(query, [(x["id"], core.subject(x) + " " + x.get("why", "")) for x in records], limit=3)
        picks = [core.find(records, k) for _, k, _, _ in hits]
    for r in picks:
        print(render_record(r))
        print("")
        shown = True
    ids = set(x["id"] for x in picks)
    past = store.history_lines()
    lines = [l for l in past if any(re.search(r"\b%s\b" % i, l) for i in ids)]
    if not r:
        hits = match.related(query, [(str(i), l) for i, l in enumerate(past)], limit=4)
        lines += [t for _, _, t, _ in hits if t not in lines]
    if lines:
        print("History (ended or changed, not in force):")
        for l in lines:
            print("- " + l)
        shown = True
    if not shown:
        print("Nothing in memory or history about \"%s\"." % query)
    return 0


def cmd_keep(store, argv):
    opts, words = flags(argv)
    records = store.load()
    usage = store.load_local("usage.json")
    for w in words:
        r = core.find(records, w)
        if not r:
            return fail("There is no [%s] in memory." % w)
        usage.setdefault("records", {}).setdefault(r["id"], {"born": usage.get("sessions", 0), "hits": 0, "day": today()})["kept"] = today()
        if opts.get("proved"):
            store.log(r["id"], "proved", str(opts["proved"]))
        print("Kept [%s]." % r["id"])
    store.save_local("usage.json", usage)
    return 0


def cmd_tidy(store, argv):
    root = store.root
    removed = instructions.drop_repeats(root)
    for gone, kept in removed:
        store.log("", "tidied", "%s:%d repeated line %d word for word (\"%s\"); the repeat was removed"
                  % (gone[0], gone[1], kept[1], gone[2]))
        print("Removed %s line %d: it repeated line %d word for word." % (gone[0], gone[1], kept[1]))
    rest = [d for d in instructions.duplicates(root) if not d[2]]
    for a, b, _ in rest[:5]:
        print("Says the same, needs a judgement: %s:%d \"%s\"  ~  %s:%d \"%s\"" % (a[0], a[1], a[2], b[0], b[1], b[2]))
    clash = instructions.conflicts(root)
    for a, b in clash[:5]:
        print("May contradict: %s:%d \"%s\" (%s)  <>  %s:%d \"%s\" (%s)"
              % (a[0], a[1], a[2], instructions.written_on(root, a[0], a[1]) or "?",
                 b[0], b[1], b[2], instructions.written_on(root, b[0], b[1]) or "?"))
    if not removed and not rest and not clash:
        print("Nothing to tidy: no repeated or contradicting lines in the instruction files.")
    return 0


def cmd_repair(store, argv):
    notes = core.upkeep(store, repair_files=True)
    n = 0
    for it in notes["repaired"]:
        print("Repaired %s line %d: `%s` -> `%s` (%s)." % (it["file"], it["line"], it["old"], it["new"], it["evidence"]))
        n += 1
    for r, old, new, ev in notes["moved"]:
        print("Updated [%s]: `%s` -> `%s` (%s)." % (r["id"], old, new, ev))
        n += 1
    for r, ev in notes["ended"]:
        print("Ended [%s] \"%s\": %s." % (r["id"], r["title"], ev))
        n += 1
    for it in notes["stale_lines"]:
        print("Still stale, needs a person: %s line %d: `%s` (%s)." % (it["file"], it["line"], it["old"], it["evidence"]))
    for r, why in notes["stale"]:
        print("Still stale, needs a person: [%s] %s." % (r["id"], why))
    if not n and not notes["stale_lines"] and not notes["stale"]:
        print("Nothing to repair: every path and script the instructions mention is still there.")
    return 0


def cmd_rewrite(store, argv):
    opts, _ = flags(argv)
    data = read_json() or {}
    for k, v in opts.items():
        data.setdefault(k, v)
    ref = "%s:%s" % (data.get("file", "CLAUDE.md"), data.get("line") or data.get("old") or "")
    loc = instructions.locate(store.root, ref)
    if not loc:
        return fail("No such line: \"%s\". Give \"file\" and \"line\" (its number, or its words)." % ref)
    f, n, text = loc
    because = store.scrub(str(data.get("because") or data.get("why") or "").strip())
    if not because:
        return fail("Nothing changed: say why with \"because\" (history.md keeps it).")
    new = store.scrub(str(data.get("new") or "").strip())
    if new:
        instructions.replace_line(store.root, f, n, new)
        store.log("", "rewrote", "%s:%d now: \"%s\" (%s) · was: \"%s\"" % (f, n, new, because, text))
        print("Replaced %s line %d in place. Was: \"%s\". Now: \"%s\"." % (f, n, text, new))
    else:
        instructions.remove_line(store.root, f, n)
        store.log("", "removed", "%s:%d \"%s\" (%s)" % (f, n, text, because))
        print("Removed %s line %d: \"%s\"." % (f, n, text))
    return 0


def cmd_guard(store, argv):
    _, words = flags(argv)
    records = store.load()
    if len(words) < 2 or words[1] not in ("off", "on", "block", "remind"):
        return fail("`once guard <id> off|on|block`.")
    r = core.find(records, words[0])
    if not r or not r.get("guards"):
        return fail("[%s] has no guard." % words[0])
    for g in r["guards"]:
        g["mode"] = {"on": "remind", "remind": "remind"}.get(words[1], words[1])
        if words[1] in ("on", "remind"):
            g["strikes"] = 0
    store.save(records)
    store.log(r["id"], "guard " + words[1], "set by hand · \"%s\"" % r["title"])
    print("Guard of [%s] is now %s." % (r["id"], words[1]))
    return 0


def cmd_status(store, argv):
    records = store.load()
    usage = store.load_local("usage.json")
    print("Project: %s" % store.root)
    print("In force: %d (%d everywhere, %d scoped, %d guarded, %d blocking)" % (
        len(records), len([r for r in records if not r.get("where") and not r.get("when") and r.get("kind") != "guard"]),
        len([r for r in records if r.get("where") or r.get("when")]),
        len([r for r in records if r.get("guards")]),
        len([r for r in records if any(g["mode"] == "block" for g in r.get("guards", []))])))
    print("History: %d lines. Sessions counted: %d." % (len(store.history_lines()), usage.get("sessions", 0)))
    for r in records:
        e = usage.get("records", {}).get(r["id"], {})
        tail = []
        if r.get("until"):
            state, ev = lifetime.check(store.root, r["until"])
            tail.append("until %s: %s" % (core.describe_until(r["until"]), {"open": "not yet", "manual": "person decides",
                                                                           "met": "MET", "unknown": "cannot tell"}[state]))
        tail.append("mattered %d time%s" % (e.get("hits", 0), "" if e.get("hits", 0) == 1 else "s"))
        print("  [%s] %s  (%s)" % (r["id"], r["title"], "; ".join(tail)))
    notes = {"stale": [], "stale_lines": instructions.audit(store.root)}
    for it in notes["stale_lines"]:
        print("Stale: %s line %d: `%s` (%s)%s" % (it["file"], it["line"], it["old"], it["evidence"],
                                                 " -> `%s`, run `once repair`" % it["new"] if it["new"] else ""))
    for r, sessions, days in core.unused(store, records):
        print("Unused: [%s] in %d sessions / %d days." % (r["id"], sessions, days))
    fl = store.load_local("failures.json")
    for sig, e in sorted(fl.items()):
        if len(e.get("sessions", [])) >= 2:
            print("Keeps failing: `%s` in %d sessions (%s)." % (sig, len(e["sessions"]), e.get("err", "")))
    return 0


# ---- check: a rule backed by something that fails a commit ------------------------

def changed_lines(root, mode):
    """{relpath: [(lineno, added line)]} for the working tree, the index, or everything."""
    out = {}
    if mode == "all":
        ok, listing = git(root, "ls-files")
        for f in listing.splitlines() if ok else []:
            try:
                with open(os.path.join(root, f), "r", encoding="utf-8") as fh:
                    out[f] = list(enumerate(fh.read(2000000).split("\n"), 1))
            except Exception:
                continue
        return out
    args = ["diff", "--cached", "-U0", "--no-color"] if mode == "staged" else ["diff", "HEAD", "-U0", "--no-color"]
    ok, diff = git(root, *args, timeout=20)
    cur, n = None, 0
    for line in diff.splitlines() if ok else []:
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            if cur:
                out.setdefault(cur, [])
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and cur:
            out[cur].append((n, line[1:]))
            n += 1
    if mode != "staged":
        ok, others = git(root, "ls-files", "--others", "--exclude-standard")
        for f in others.splitlines() if ok else []:
            try:
                with open(os.path.join(root, f), "r", encoding="utf-8") as fh:
                    out[f] = list(enumerate(fh.read(2000000).split("\n"), 1))
            except Exception:
                continue
    return out


def cmd_check(store, argv):
    opts, _ = flags(argv)
    root = store.root
    if opts.get("install"):
        ok, hooks_dir = git(root, "rev-parse", "--git-path", "hooks")
        if not ok:
            return fail("Not a git repository.")
        path = os.path.join(root, hooks_dir, "pre-commit")
        me = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bin", "once")
        line = "sh '%s' check --staged || exit 1\n" % me
        body = ""
        if os.path.isfile(path):
            with open(path) as f:
                body = f.read()
            if "check --staged" in body:
                print("Already installed: %s" % path)
                return 0
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write((body.rstrip("\n") + "\n" if body else "#!/bin/sh\n") + "# once: guarded rules fail the commit\n" + line)
        os.chmod(path, 0o755)
        print("Installed: %s now runs `once check --staged`." % path)
        return 0
    mode = "staged" if opts.get("staged") else "all" if opts.get("all") else "tree"
    files = changed_lines(root, mode)
    records = store.load()
    bad = 0
    for r in records:
        for g in r.get("guards", []):
            if g["mode"] == "off":
                continue
            for f, lines in sorted(files.items()):
                if f.startswith(".once/"):
                    continue
                if g["type"] == "path" and mode != "all" and match.path_matches(f, [g["pattern"]]):
                    print("%s: [%s] %s (this file must not change)" % (f, r["id"], r["title"]))
                    bad += 1
                elif g["type"].startswith("text"):
                    if r.get("where") and not match.path_matches(f, r["where"]):
                        continue
                    for n, text in lines:
                        found = guards.hit_text(g, text)
                        if found:
                            print("%s:%d: [%s] %s (found `%s`)" % (f, n, r["id"], r["title"], found))
                            bad += 1
    if bad:
        print("\nonce check: %d place%s break%s a guarded rule." % (bad, "" if bad == 1 else "s", "s" if bad == 1 else ""))
        return 1
    print("once check: nothing in %s breaks a guarded rule (%d file%s looked at)."
          % ({"staged": "the staged changes", "all": "the repository", "tree": "the uncommitted changes"}[mode],
             len(files), "" if len(files) == 1 else "s"))
    return 0


# ---- prove: does a rule change anything? -------------------------------------------

def cmd_prove(store, argv):
    opts, words = flags(argv)
    root = store.root
    records = store.load()
    r = core.find(records, words[0]) if words else None
    if not r:
        return fail("`once prove <id>`: which agreement? (see `once list`)")
    # inside the project (and gitignored), so the replay needs no extra file permissions
    base = os.path.join(store.local, "prove", r["id"])
    arms = {"with": os.path.join(base, "with"), "without": os.path.join(base, "without")}
    if opts.get("finish"):
        for name, d in sorted(arms.items()):
            print("=== %s the rule: what changed ===" % name.upper())
            if not os.path.isdir(d):
                print("(no replay folder; run `once prove %s` first)" % r["id"])
                continue
            git(d, "add", "-A")
            ok, stat = git(d, "diff", "--cached", "--stat", "--", ".", ":(exclude).once", timeout=20)
            ok, diff = git(d, "diff", "--cached", "--no-color", "--", ".", ":(exclude).once", timeout=20)
            print(stat or "(no changes)")
            print(store.scrub(diff)[:3500])
            hits = 0
            for g in r.get("guards", []):
                for line in diff.splitlines():
                    if line.startswith("+") and not line.startswith("+++") and guards.hit_text(g, line[1:]):
                        hits += 1
            if r.get("guards"):
                print("Guard hits in this arm's changes: %d" % hits)
            git(root, "worktree", "remove", "--force", d, timeout=20)
        shutil.rmtree(base, ignore_errors=True)
        git(root, "worktree", "prune")
        store.save_local("mute.json", {})
        print("\nIf the two outcomes differ in the way the rule cares about, it earns its place: "
              "`once keep %s --proved \"<what differed>\"`. If they are the same, it does not: "
              "`once end %s --because \"replay showed no difference\"`." % (r["id"], r["id"]))
        return 0
    moment = opts.get("moment") if isinstance(opts.get("moment"), str) else r.get("moment")
    if not moment:
        return fail("[%s] has no recorded moment. Give the request that went wrong before the rule existed: "
                    "`once prove %s --moment \"<the request>\"`." % (r["id"], r["id"]))
    ok, _ = git(root, "rev-parse", "HEAD")
    if not ok:
        return fail("Replay needs a git repository with at least one commit.")
    shutil.rmtree(base, ignore_errors=True)
    git(root, "worktree", "prune")
    store.save_local("mute.json", {"ids": [r["id"]], "day": today()})
    for name, d in sorted(arms.items()):
        ok, _ = git(root, "worktree", "add", "--detach", d, "HEAD", timeout=30)
        if not ok:
            return fail("Could not create the replay folder %s." % d)
    # the copy "without" must not find the rule in its own copy of the memory
    bare = Store(arms["without"])
    if bare.exists():
        bare.save([x for x in bare.load() if x["id"] != r["id"]])
    rule = describe(r)
    print("Replay of [%s] is set up. Two clean copies of HEAD:" % r["id"])
    print("  with:    %s" % arms["with"])
    print("  without: %s" % arms["without"])
    print("\nStart two subagents in parallel (Agent tool), one per folder, with exactly these prompts:\n")
    print("WITH    -> \"Work only inside %s. %s Project agreement: %s Do the task, do not ask questions, then stop.\""
          % (arms["with"], moment, rule))
    print("WITHOUT -> \"Work only inside %s. %s Do the task, do not ask questions, then stop.\"" % (arms["without"], moment))
    print("\nWhen both are done: `once prove %s --finish` shows what each one changed and cleans up." % r["id"])
    return 0


COMMANDS = {
    "remember": cmd_remember, "learn": lambda s, a: cmd_remember(s, a, lesson=True), "end": cmd_end,
    "block": cmd_block, "skip": cmd_skip, "list": cmd_list, "why": cmd_why, "keep": cmd_keep,
    "tidy": cmd_tidy, "repair": cmd_repair, "rewrite": cmd_rewrite, "guard": cmd_guard,
    "status": cmd_status, "check": cmd_check, "prove": cmd_prove,
}
ALIASES = {"ls": "list", "show": "list", "forget": "end", "retire": "end", "save": "remember",
           "add": "remember", "lesson": "learn", "history": "why", "lint": "status", "doctor": "status",
           "unblock": "guard"}


def main(argv):
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(HELP)
        return 0
    name = ALIASES.get(argv[0], argv[0])
    if name not in COMMANDS:
        return fail("once: no such command `%s`. Try `once help`." % argv[0])
    store = Store(find_root())
    return COMMANDS[name](store, argv[1:]) or 0
