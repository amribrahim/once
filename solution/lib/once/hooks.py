"""The hook side of once: when to say what to Claude, and when to stop an action.

Each handler takes the hook's JSON input and returns the JSON to print (or
None for "nothing to say"). Handlers never raise to Claude Code: main.py
catches everything and exits 0, so a bug here can never break a session.
"""

import hashlib
import os
import re

from . import core, guards, instructions, lifetime, match
from .store import Store, describe, find_root, now_ts

CONTRACT = """once is this project's memory (a Claude Code plugin). It keeps what the person and you agree on in `.once/memory.md` and brings each agreement back where it applies. Lines starting with "once:" come from it. The `once` command runs from Bash as is, with no permission prompt.

Saved in the same turn it comes up, before the rest of the work and without asking first:
- a decision, rule or preference the person states, even in passing or in the middle of another task, with their reason
- a correction of how something was done ("not like that", "I told you")
- how this project really works, when a command failed and another way worked
Not saved: details that only matter for the current task, anything already listed below or in CLAUDE.md, and secret values (name the variable, never its value).

  once remember <<'ONCE'
  {"rule": "one sentence saying what holds now (not what it replaces)", "why": "their reason", "said": "their own words"}
  ONCE

Optional keys, only for what was actually said or is plain from the context:
  "who": "name"                      someone other than the person decided it
  "where": ["web/**"]                it holds only in these folders or files
  "when": ["release", "migration"]   it holds only for this kind of task (words the request or command would contain)
  "until": "merged:<branch>" | "date:YYYY-MM-DD" | "exists:<path>" | "missing:<path>" | "tag:<name>" | "lacks:<path>::<text>" | "<plain words>"
  "guard": {"cmd": "npm install"} | {"path": "generated/**"} | {"text": "console.log("}   the action that would break it; it is then stopped before it happens
  "replaces": "<id or file:line>"    it updates or reverses an existing line (that line is replaced, never contradicted)

Also: `once learn` with {"fails": "<command>", "works": "<command>", "why": "..."} · `once end <id> --because "..."` when the person says something no longer applies · `once block` with {"id" or "rule", "cmd" or "path" or "text", "what"} when the person says a rule was broken again · `once why <words>` for who, when, why and history · `once skip` when a flagged message held nothing durable · `once help`.
A `once` call is always sent alone in its own Bash call, never chained with another command.
After saving, the person is told in one short line what was kept."""

READ_TOOLS = ("Read", "Glob", "Grep", "NotebookRead", "LS")
ONCE_RE = re.compile(
    r"^\s*once\s+([a-z][a-z-]*)((?:\s+(?:\"[^\"$`\\\n]*\"|'[^'\n]*'|[\w./:@,=+%\[\]-]+))*)\s*"
    r"(?:<<-?\s*(['\"])(\w+)\3|<\s*[\w./@+-]+)?\s*$")
ASK_FIRST = ("guard", "unblock", "allow", "forget")
RECORDING = ("remember", "learn", "end", "block", "skip", "keep", "tidy", "repair", "rewrite", "strike")
PROBES = set("ls cat head tail grep rg find test [ which type stat file wc cd echo pwd diff once".split())


def out(event, **fields):
    return {"hookSpecificOutput": dict(fields, hookEventName=event)}


def bullet(lines):
    return "\n".join("- " + l for l in lines)


def applies_here(r, relpath=None, when_hit=False):
    """Is a scoped agreement in play for this path / task?"""
    has_where, has_when = bool(r.get("where")), bool(r.get("when"))
    where_ok = has_where and relpath is not None and match.path_matches(relpath, r["where"])
    if has_where and has_when:
        return where_ok and when_hit
    if has_where:
        return where_ok
    return has_when and when_hit


def scoped(records):
    return [r for r in records if (r.get("where") or r.get("when")) and r.get("kind") != "guard"]


def everywhere(records):
    return [r for r in records if not r.get("where") and not r.get("when") and r.get("kind") != "guard"]


# ---- notices ------------------------------------------------------------------

def notice_lines(store, notes, records):
    done, todo = [], []
    for r, evidence in notes["ended"]:
        done.append("Ended: [%s] \"%s\": %s. It no longer applies and is no longer followed."
                    % (r["id"], r["title"], evidence))
    for r, old, new, evidence in notes["moved"]:
        done.append("Updated: [%s] `%s` is now `%s` (%s)." % (r["id"], old, new, evidence))
    for it in notes["repaired"]:
        done.append("Repaired %s line %d: `%s` is now `%s` (%s)."
                    % (it["file"], it["line"], it["old"], it["new"], it["evidence"]))
    for gone, kept in notes.get("dropped", []):
        done.append("Tidied %s: line %d repeated line %d word for word (\"%s\"); the repeat was removed."
                    % (gone[0], gone[1], kept[1], gone[2][:80]))
    for r, why in notes["stale"]:
        todo.append("Stale: [%s] \"%s\": %s. If it moved, save the corrected rule with \"replaces\": \"%s\"; "
                    "if it is obsolete, `once end %s --because \"...\"`." % (r["id"], r["title"], why, r["id"], r["id"]))
    for it in notes["stale_lines"]:
        todo.append("Stale: %s line %d says \"%s\", but %s. That line is out of date: correct it in place "
                    "(or remove it) the first time it matters." % (it["file"], it["line"], it["text"][:140],
                                                                 ("`%s` was %s" % (it["old"], it["evidence"]))
                                                                 if "/" in it["old"] or "." in it["old"] else it["evidence"]))
    for r, evidence in notes["unsure"]:
        todo.append("Cannot tell: [%s] \"%s\" holds until %s, but %s. Ask the person when it comes up."
                    % (r["id"], r["title"], core.describe_until(r["until"]), evidence))
    return done, todo


def housekeeping_lines(store, records):
    todo = []
    for r, sessions, days in core.unused(store, records)[:2]:
        todo.append("Unused: [%s] \"%s\" has not mattered once in %d sessions (%d days). Ask the person whether it "
                    "still earns its place: `once end %s --because \"never needed\"` or `once keep %s`."
                    % (r["id"], r["title"], sessions, days, r["id"], r["id"]))
    root = store.root
    for a, b, _ in [d for d in instructions.duplicates(root) if not d[2]][:2]:
        todo.append("Repeat: %s line %d (\"%s\") says the same as %s line %d. One of them is enough: remove the "
                    "other with `once rewrite` and {\"file\", \"line\", \"new\": \"\", \"because\"}."
                    % (b[0], b[1], b[2][:90], a[0], a[1]))
    for a, b in instructions.conflicts(root)[:2]:
        da, db = instructions.written_on(root, a[0], a[1]), instructions.written_on(root, b[0], b[1])
        dated = (" (git: the first was written %s, the second %s)" % (da, db)) if da and db and da != db else ""
        todo.append("Possible contradiction: %s line %d \"%s\" and %s line %d \"%s\"%s. When it matters, the person "
                    "says which one holds and the other is replaced in place with `once rewrite`."
                    % (a[0], a[1], a[2][:90], b[0], b[1], b[2][:90], dated))
    for f, n in instructions.too_long(store.root):
        todo.append("Long: %s is %d lines; instruction files work best under 200." % (f, n))
    return todo


# ---- SessionStart -------------------------------------------------------------

def session_start(inp):
    store = Store(find_root(inp.get("cwd")))
    source = inp.get("source") or "startup"
    s = store.session(inp.get("session_id"))
    if source != "resume":
        s["surfaced"], s["reminded"] = [], []
    if source == "startup" and store.exists():
        usage = store.load_local("usage.json")
        usage["sessions"] = usage.get("sessions", 0) + 1
        store.save_local("usage.json", usage)
        store.prune_sessions()

    instructions.set_budget(8)
    notes = core.upkeep(store)
    records = store.load()
    done, todo = notice_lines(store, notes, records)
    todo += housekeeping_lines(store, records)

    relcwd = match.rel(store.root, inp.get("cwd") or store.root)
    here = everywhere(records)
    local = [r for r in scoped(records) if r.get("where") and not r.get("when")
             and relcwd not in (None, ".") and match.path_matches(relcwd, r["where"])]
    rest = len(scoped(records)) - len(local)

    parts = [CONTRACT, ""]
    if here or local:
        parts.append("In force in this project (%d):" % (len(here) + len(local)))
        parts.append(bullet([describe(r) for r in here + local]))
    else:
        parts.append("Nothing is in memory for the whole project yet.")
    if rest:
        parts.append("%d more agreement%s tied to a folder or a kind of task; each one is shown the moment its "
                     "folder or task comes up, and does not apply before that." % (rest, " is" if rest == 1 else "s are"))
    if done:
        parts.append("\nChanged since the last session (the person has not been told yet; one line is enough):")
        parts.append(bullet(done))
    if todo:
        parts.append("\nNeeds attention when it becomes relevant:")
        parts.append(bullet(todo))
    s["surfaced"] = sorted(set(s["surfaced"]) | set(r["id"] for r in here + local))
    s["checked"] = now_ts()
    if store.exists() or os.path.isdir(store.dir):
        store.save_session(s)

    result = out("SessionStart", additionalContext="\n".join(parts)[:9500])
    seen = "once: %d agreement%s in force" % (len(here) + len(local), "" if len(here) + len(local) == 1 else "s")
    if rest:
        seen += ", %d scoped" % rest
    for label, n in (("ended", len(notes["ended"])), ("updated", len(notes["moved"])),
                     ("repaired in the instruction files", len(notes["repaired"])),
                     ("repeated lines removed", len(notes.get("dropped", []))), ("needing attention", len(todo))):
        if n:
            seen += " \u00b7 %d %s" % (n, label)
    for r, evidence in notes["ended"][:3]:
        seen += "\n  ended [%s] \"%s\": %s" % (r["id"], r["title"][:80], evidence)
    for it in notes["repaired"][:3]:
        seen += "\n  %s line %d: `%s` is now `%s`" % (it["file"], it["line"], it["old"], it["new"])
    for gone, kept in notes.get("dropped", [])[:3]:
        seen += "\n  %s line %d repeated line %d and was removed" % (gone[0], gone[1], kept[1])
    if records or done or todo:
        result["systemMessage"] = seen
    return result


def subagent_start(inp):
    store = Store(find_root(inp.get("cwd")))
    muted = set(store.load_local("mute.json").get("ids", []))
    records = [r for r in store.load() if r["id"] not in muted]
    here = everywhere(records)
    if not here:
        return None
    text = ("once (this project's memory): agreed earlier with the person and in force for this work:\n"
            + bullet([describe(r) for r in here]))
    if scoped(records):
        text += "\nMore agreements are tied to a folder or a kind of task; each is shown when its folder or task comes up."
    return out("SubagentStart", additionalContext=text[:9500])


# ---- UserPromptSubmit ---------------------------------------------------------

def user_prompt(inp):
    store = Store(find_root(inp.get("cwd")))
    prompt = inp.get("prompt") or ""
    if prompt.lstrip().startswith("/") and not prompt.lstrip().startswith("/once"):
        return None
    s = store.session(inp.get("session_id"))
    say = []
    records = store.load()

    # lifetimes can come true in the middle of a session
    if records and now_ts() - s.get("checked", 0) > 90:
        s["checked"] = now_ts()
        instructions.set_budget(4)
        notes = core.upkeep(store, repair_files=False)
        done, _ = notice_lines(store, notes, records)
        if done:
            say.append("once: " + " ".join(done) + " The person is told in one line.")
            records = store.load()

    c = match.cues(prompt)
    turn = {"n": s.get("turn", {}).get("n", 0) + 1, "strong": c["sure"] or "", "handled": False,
            "nudged": False, "when": []}

    # agreements tied to a task or a folder named in the request
    relcwd = match.rel(store.root, inp.get("cwd") or store.root)
    named = instructions.path_tokens(prompt) + [w.strip("`'\"(),.") for w in prompt.split() if "/" in w]
    due = []
    for r in scoped(records):
        hit = bool(r.get("when")) and bool(match.mentions(prompt, r["when"]))
        if hit:
            turn["when"].append(r["id"])
        if r["id"] in s["surfaced"]:
            continue
        paths = [p for p in named if p] + ([relcwd] if relcwd not in (None, ".") else [])
        where_hit = any(match.path_matches(p.rstrip("/"), r.get("where")) for p in paths)
        if r.get("where") and r.get("when"):
            ok = hit and where_hit
        elif r.get("where"):
            ok = where_hit
        else:
            ok = hit
        if ok:
            due.append(r)
    if due:
        s["surfaced"] = sorted(set(s["surfaced"]) | set(r["id"] for r in due))
        core.touch(store, [r["id"] for r in due])
        say.append("once: agreed earlier for exactly this kind of request:\n" + bullet([describe(r) for r in due]))

    # a plain-words condition the person may just have declared met
    if c["done"]:
        ending = [r for r in records if r.get("until") and lifetime.check(store.root, r["until"])[0] == "manual"
                  and lifetime.said_done(prompt, r["until"])]
        if ending:
            say.append("once: this may be the end of an agreement that holds \"until %s\":\n%s\nIf the person just said "
                       "that condition is met, it is ended now: `once end %s --because \"<what they said>\"`."
                       % (ending[0]["until"], bullet([describe(r) for r in ending]), ending[0]["id"]))

    if c["complaint"]:
        cands = [("mem:" + r["id"], core.subject(r)) for r in records]
        cands += [("%s:%d" % (f, n), t) for f, n, t in instructions.all_lines(store.root)]
        hits = match.related(prompt, cands, limit=3)
        listing = bullet(["%s  %s" % ("[%s]" % k[4:] if k.startswith("mem:") else k, t) for _, k, t, _ in hits])
        say.append("once: \"%s\" sounds like a rule was broken again. A rule that keeps getting broken is blocked, "
                   "not reminded again: `once block` with {\"id\" or \"rule\" (and \"file\"), plus the action that "
                   "breaks it as \"cmd\", \"path\" or \"text\", and \"what\" happened}. From then on the action is "
                   "stopped before it runs.%s" % (c["complaint"], ("\nClosest written rules:\n" + listing) if hits else ""))

    if c["asks_why"]:
        past = [(str(i), l) for i, l in enumerate(store.history_lines())]
        hits = match.related(prompt, past, limit=3)
        if hits:
            say.append("once: from this project's history (ended or changed, not in force):\n"
                       + bullet([t for _, _, t, _ in hits]))

    relevant = [r["id"] for r in everywhere(records) if len(match.words(prompt) & match.words(core.subject(r))) >= 2]
    core.touch(store, relevant)

    if c["sure"] and not c["complaint"]:
        say.append("once: \"%s\" in this message may be something that should still hold next session (a decision, "
                   "rule, preference, correction, or a condition ending one). If so it is saved now with `once remember` "
                   "(or `once end`), before the rest of the work; if it is only about this task, `once skip`." % c["sure"])
    elif c["strong"] and not c["complaint"]:
        say.append("once: \"%s\" in this message may be something that should still hold next session (a decision, "
                   "rule, preference, a fact about how this project works, or somebody's request). If so it is saved "
                   "now with `once remember`, before the rest of the work; if it is only about this task, nothing is "
                   "needed." % c["strong"])
    elif c["weak"] and not c["complaint"] and len(prompt) > 25:
        say.append("once: if this message settles something beyond the current task (a decision, preference or "
                   "correction with a reason), it is saved with `once remember`; otherwise nothing is needed.")

    s["turn"] = turn
    if store.exists() or say or c["strong"]:
        store.save_session(s)
    if not say:
        return None
    return out("UserPromptSubmit", additionalContext="\n\n".join(say)[:9500])


# ---- PreToolUse ---------------------------------------------------------------

def once_command(command):
    """(subcommand, safe) when a Bash command is a lone call of the once CLI."""
    first, _, rest = (command or "").partition("\n")
    m = ONCE_RE.match(first)
    if not m:
        return None
    if m.group(4):
        lines = rest.rstrip("\n").split("\n")
        if not lines or lines[-1].strip() != m.group(4) or m.group(4) in [l.strip() for l in lines[:-1]]:
            return None
    elif rest.strip():
        return None
    return m.group(1)


def deny(reason, context=None):
    fields = {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if context:
        fields["additionalContext"] = context
    return out("PreToolUse", **fields)


def pre_tool(inp):
    tool, tin = inp.get("tool_name") or "", inp.get("tool_input") or {}
    root = find_root(inp.get("cwd"))
    store = Store(root)

    if tool == "Bash":
        sub = once_command(tin.get("command"))
        if sub:
            plugin = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            cli = os.path.join(plugin, "bin", "once")
            sid = re.sub(r"[^A-Za-z0-9_-]", "", inp.get("session_id") or "")
            new = dict(tin)
            new["command"] = re.sub(r"^\s*once\b", "ONCE_SESSION=%s ONCE_PROJECT=%s sh %s"
                                    % (sid or "none", _q(root), _q(cli)), tin["command"], count=1)
            return out("PreToolUse", permissionDecision="ask" if sub in ASK_FIRST else "allow",
                       permissionDecisionReason="once: the project memory's own command", updatedInput=new)
        if re.match(r"^\s*once\s+[a-z]", tin.get("command") or ""):
            return deny("once: a `once` call goes in a Bash call of its own, with nothing before or after it (no `&&`, "
                        "`;`, pipes or extra lines after the closing ONCE). Send the same `once` call again by itself, "
                        "then run the other command separately.")

    if tool != "Bash" and tool not in guards.WRITE_TOOLS and tool not in READ_TOOLS:
        return None
    records = store.load()
    s = store.session(inp.get("session_id"))
    muted = set(store.load_local("mute.json").get("ids", []))
    cwd = inp.get("cwd") or root

    # 1. guards: the part of a rule that can be checked before the action
    for r in records:
        if r["id"] in muted:
            continue
        for g in r.get("guards", []):
            what = guards.evaluate(root, g, tool, tin, r.get("where"), cwd)
            if not what:
                continue
            line = describe(r, scope=False)
            if r.get("kind") == "lesson":
                key = "lesson:" + r["id"]
                if key in s["reminded"]:
                    continue
                s["reminded"].append(key)
                store.save_session(s)
                core.touch(store, [r["id"]])
                return deny("once stopped %s once: it is known to fail in this project. %s. Use the way that works. "
                            "(If there is a real reason to run it anyway, run it again.)" % (what, line))
            if g["mode"] == "block":
                core.touch(store, [r["id"]])
                return deny("once blocked %s. %s. This rule was reminded before and broken again, so the action is "
                            "blocked instead of reminded. Do it the agreed way. Only the person can lift the block "
                            "(`once guard %s off`)." % (what, line, r["id"]))
            escalated = core.strike(store, records, r, g, what)
            if escalated:
                return deny("once blocked %s. %s. This is the second time, so it is now blocked for good instead of "
                            "reminded again. Do it the agreed way. Only the person can lift the block "
                            "(`once guard %s off`)." % (what, line, r["id"]))
            return deny("once stopped %s: it goes against an agreement. %s. Do it the agreed way instead. This was the "
                        "reminder; a second attempt turns it into a permanent block." % (what, line))

    # 2. bare prohibitions written in CLAUDE.md and the like, watched without anyone asking
    if tool == "Bash" or tool in guards.WRITE_TOOLS:
        adopted = set((r.get("for"), r.get("title")) for r in records if r.get("kind") == "guard")
        for w in instructions.written_prohibitions(root):
            if (w["file"], w["text"]) in adopted:
                continue
            g = {"type": w["type"], "pattern": w["pattern"], "mode": "remind", "strikes": 0}
            what = guards.evaluate(root, g, tool, tin, w.get("where"), cwd)
            if not what:
                continue
            watch = store.load_local("watch.json")
            key = hashlib.sha1(("%s|%s" % (w["file"], w["text"])).encode("utf-8")).hexdigest()[:12]
            watch[key] = watch.get(key, 0) + 1
            store.save_local("watch.json", watch)
            if watch[key] >= guards.STRIKES_TO_BLOCK:
                status, _ = core.block(store, {"file": w["file"], "rule": w["text"], w["type"]: w["pattern"],
                                               "where": w.get("where"), "what": "tried again after the reminder"})
                return deny("once blocked %s. %s line %d says: \"%s\". It was reminded before and tried again, so it is "
                            "now blocked for good (kept in .once/memory.md) instead of reminded again. Only the person "
                            "can lift the block." % (what, w["file"], w["line"], w["text"]))
            return deny("once stopped %s: %s line %d says \"%s\". Do it the written way instead. This was the reminder; "
                        "a second attempt turns it into a permanent block." % (what, w["file"], w["line"], w["text"]))

    # 3. agreements that belong to this folder or this kind of action, shown at first touch
    targets, writes, when_text = [], tool in guards.WRITE_TOOLS, ""
    if tool == "Bash":
        command = tin.get("command") or ""
        for relpath, w in match.command_paths(root, command, cwd):
            targets.append(relpath)
            writes = writes or w
        heads = [" ".join(match.argv(x)[:3]) for x in match.split_commands(command)]
        when_text = " ; ".join(heads)
    else:
        p = guards.tool_path(root, tool, tin)
        if p:
            targets.append(p)
    turn_when = set(s.get("turn", {}).get("when", []))
    due, by_command = [], False
    for r in scoped(records):
        if r["id"] in s["surfaced"] or r["id"] in muted:
            continue
        cmd_hit = bool(when_text) and bool(r.get("when")) and bool(match.mentions(when_text, r["when"]))
        when_hit = cmd_hit or r["id"] in turn_when
        if r.get("where"):
            ok = any(applies_here(r, t, when_hit) for t in targets)
        else:
            ok = cmd_hit
        if ok:
            due.append(r)
            by_command = by_command or cmd_hit
    if not due:
        return None
    s["surfaced"] = sorted(set(s["surfaced"]) | set(r["id"] for r in due))
    store.save_session(s)
    core.touch(store, [r["id"] for r in due])
    listing = bullet([describe(r) for r in due])
    if writes or by_command:
        return deny("once paused this once, so that what was agreed for %s is seen before the first action there:\n%s\n"
                    "If the action already fits, run it again unchanged; otherwise adjust it first."
                    % ("this kind of task" if by_command and not targets else "this part of the project", listing))
    return out("PreToolUse", additionalContext="once: agreed earlier for this part of the project (it applies here, "
                                               "not elsewhere):\n" + listing)


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


# ---- PostToolUse / PostToolUseFailure -------------------------------------------

FILTERS = set("tail head grep rg tee cat sed awk sort uniq cut wc less more tr column nl".split())
# what a failing program prints, for a failure whose exit code a pipe swallowed
FAILED_OUTPUT = re.compile(
    r"(?m)^\s*(?:npm ERR!|npm error\b|(?:[A-Za-z]*Error|ERROR|error|fatal|FATAL|panic)\s*:|FAILED\b|FAIL\b"
    r"|Traceback \(most recent call last\)|make(?:\[\d+\])?: \*\*\*|# fail [1-9]|\d+ (?:failed|failing)\b"
    r"|.*: command not found\s*$|.*: No such file or directory\s*$|.*\bELIFECYCLE\b|.*exited with (?:code|status) [1-9])")


def _work(command):
    """The command without the filters its output is piped through: `npm test 2>&1 | tail -5` is `npm test`.

    The shell reports the last stage's exit code, so `tail` would otherwise hide both what ran and whether it failed.
    """
    text, simples = command or "", match.split_commands(command)
    piped = False
    while len(simples) > 1:
        toks = match.argv(simples[-1])
        if not toks or toks[0] not in FILTERS:
            break
        at = text.rfind(simples[-1])
        if at <= 0:
            break
        text, simples, piped = text[:at].rstrip().rstrip("|;&").rstrip(), simples[:-1], True
    return re.sub(r"\s+2>&1\s*$", "", text).strip(), piped


def _trackable(command):
    simples = match.split_commands(_work(command)[0])
    toks = match.argv(simples[-1]) if simples else []
    return bool(toks) and toks[0] not in PROBES and not match.is_read_only(toks)


def _output(inp):
    r = inp.get("tool_response")
    if isinstance(r, dict):
        return "\n".join(str(r.get(k) or "") for k in ("stdout", "stderr"))
    return str(r or "")


def post_tool(inp):
    if inp.get("tool_name") != "Bash":
        return None
    command = (inp.get("tool_input") or {}).get("command") or ""
    store = Store(find_root(inp.get("cwd")))
    s = store.session(inp.get("session_id"))

    m = re.search(r"\bsh '[^']*/bin/once' ([a-z-]+)", command) or re.match(r"^\s*once\s+([a-z-]+)", command)
    if m:
        if m.group(1) in RECORDING:
            s.setdefault("turn", {})["handled"] = True
            for p in s["pairs"]:
                p["handled"] = True
            store.save_session(s)
        return None

    work, piped = _work(command)
    if piped and _trackable(command):
        shown = _output(inp)
        if FAILED_OUTPUT.search(shown):
            return _failed(store, s, work, shown, "PostToolUse")
    sig = match.cmd_signature(work)
    if sig:
        # a lesson mattered when the way it taught is the way that was taken
        core.touch(store, [r["id"] for r in store.load() if r.get("works") and match.cmd_signature(r["works"]) == sig])
    open_failures = [f for f in s["failures"] if not f.get("paired")]
    if not open_failures or not _trackable(command):
        return None
    clean = store.scrub(work)[:200]
    for f in reversed(open_failures):
        same = f["cmd"] == clean
        alike = same or bool(match.topic(work) & match.topic(f["cmd"]))
        if not alike:
            continue
        f["paired"] = True
        s["pairs"].append({"fails": f["cmd"], "works": clean, "handled": False, "stopped": False})
        store.save_session(s)
        fl = store.load_local("failures.json")
        if f["sig"] in fl:
            fl[f["sig"]]["works"], fl[f["sig"]]["fixed"] = clean, f["err"]
            store.save_local("failures.json", fl)
        if same:
            text = ("once: `%s` failed earlier in this session (%s) and now works. Whatever had to happen in between "
                    "is how this project really works." % (f["cmd"], f["err"]))
        else:
            text = ("once: `%s` failed earlier in this session (%s) and `%s` now worked."
                    % (f["cmd"], f["err"], clean))
        return out("PostToolUse", additionalContext=text + " If the next session would trip over the same thing, it is "
                   "saved now: `once learn` with {\"fails\", \"works\", \"why\"}. If it was a one-off (a typo, a "
                   "missing argument), `once skip`.")
    return None


def post_tool_failure(inp):
    if inp.get("tool_name") != "Bash" or inp.get("is_interrupt"):
        return None
    command = (inp.get("tool_input") or {}).get("command") or ""
    if not _trackable(command) or once_command(command) or "/bin/once' " in command:
        return None
    store = Store(find_root(inp.get("cwd")))
    s = store.session(inp.get("session_id"))
    return _failed(store, s, _work(command)[0], str(inp.get("error") or ""), "PostToolUseFailure")


def _failed(store, s, command, shown, event):
    """Record one failed command; say something only when it is already known or keeps happening."""
    err = _error_line(store.scrub(shown))
    sig = match.cmd_signature(command)
    clean = store.scrub(command)[:200]
    s["failures"].append({"cmd": clean, "sig": sig, "err": err})
    s["failures"] = s["failures"][-12:]
    store.save_session(s)

    fl = store.load_local("failures.json")
    e = fl.setdefault(sig, {"sessions": [], "count": 0})
    e["count"] += 1
    e["cmd"], e["err"] = clean, err
    sid = s["_sid"][:8]
    seen_before = [k for k, v in (e.get("errs") or {}).items() if k != sid and v == err]
    e["errs"] = dict(list((e.get("errs") or {}).items())[-9:], **{sid: err})
    if sid not in e["sessions"]:
        e["sessions"] = (e["sessions"] + [sid])[-10:]
    store.save_local("failures.json", fl)

    records = store.load()
    known = [r for r in records if r.get("fails") and match.cmd_signature(r["fails"]) == sig]
    if known:
        return out(event, additionalContext="once: this failure is already known here:\n"
                   + bullet([describe(r) for r in known]))
    # The same command, the same error, in a second session, and what worked last time was seen: nobody has
    # to decide anything any more. The lesson writes itself; the reason stays what was observed, not a guess.
    if seen_before and e.get("works") and e.get("fixed") == err and e["works"] != clean:
        status, _ = core.remember(store, {
            "kind": "lesson", "fails": clean, "works": e["works"], "distinct": True,
            "who": "once, from a command that failed the same way in two sessions",
            "why": "seen, not explained: it failed with \"%s\" in %d sessions and `%s` ran clean right after"
                   % (err, len(e["sessions"]), e["works"])})
        if status == "saved":
            return out(event, additionalContext=(
                "once: `%s` failed the same way in an earlier session (%s), and `%s` worked then. That is now a lesson "
                "in .once/memory.md, written without being asked, so the next session starts with it. Use `%s` now. "
                "If you know the real reason, say it: `once learn` with {\"fails\", \"works\", \"why\"} replaces "
                "the observed one." % (clean, err, e["works"], e["works"])))
    if len(e["sessions"]) >= 2:
        works = (" Last time `%s` worked." % e["works"]) if e.get("works") else ""
        return out(event, additionalContext=(
            "once: `%s` has now failed in %d sessions of this project (%d times; same kind of error: %s).%s A command "
            "that keeps failing becomes an instruction: when the working way is clear, `once learn` with {\"fails\", "
            "\"works\", \"why\"} so no later session repeats it." % (sig, len(e["sessions"]), e["count"], err, works)))
    return None


def _error_line(text):
    lines = [l.strip() for l in text.splitlines() if l.strip() and not re.match(r"^Exit code \d+$", l.strip())]
    keyed = [l for l in lines if re.search(r"error|not found|no such|cannot|failed|denied|missing|unknown|invalid", l, re.I)]
    pick = (keyed or lines or ["exit code %s" % (re.findall(r"Exit code (\d+)", text) or ["?"])[0]])[0]
    return pick[:160]


# ---- Stop ---------------------------------------------------------------------

def stop(inp):
    if inp.get("stop_hook_active"):
        return None
    store = Store(find_root(inp.get("cwd")))
    if not os.path.isdir(store.local):
        return None
    s = store.session(inp.get("session_id"))
    turn = s.get("turn", {})
    owed = []
    if turn.get("strong") and not turn.get("handled") and not turn.get("nudged"):
        turn["nudged"] = True
        owed.append("the person's last message contained \"%s\", which usually marks something that should still hold "
                    "next session" % turn["strong"])
    for p in s["pairs"]:
        if not p.get("handled") and not p.get("stopped"):
            p["stopped"] = True
            owed.append("`%s` failed and `%s` worked in this session" % (p["fails"], p["works"]))
    if not owed:
        return None
    store.save_session(s)
    return {"decision": "block",
            "reason": "once: one thing before finishing: " + "; and ".join(owed) + ". If it should be remembered, save it "
                      "now (`once remember` / `once learn`) and tell the person in one line; if it is only about this "
                      "task, run `once skip`. Then finish as you were."}


HANDLERS = {
    "SessionStart": session_start,
    "SubagentStart": subagent_start,
    "UserPromptSubmit": user_prompt,
    "PreToolUse": pre_tool,
    "PostToolUse": post_tool,
    "PostToolUseFailure": post_tool_failure,
    "Stop": stop,
}
