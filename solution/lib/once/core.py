"""What once does to the memory: save, replace, end, re-anchor, escalate."""

import os
import re

from . import guards, instructions, lifetime, match
from .store import brief, describe, person_name, today

UNUSED_SESSIONS = 15
UNUSED_DAYS = 30


def as_list(v):
    if not v:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r",|\n", v) if x.strip()]
    return [str(x).strip() for x in v if str(x).strip()]


def find(records, rid):
    rid = (rid or "").strip().strip("[]").lower()
    for r in records:
        if r["id"] == rid:
            return r
    return None


def subject(r):
    """The text that says what a record is about, for comparing."""
    return " ".join(x for x in (r.get("title"), r.get("fails"), r.get("works")) if x)


# ---- ending ----------------------------------------------------------------

def end(store, records, r, reason, event="ended"):
    records[:] = [x for x in records if x["id"] != r["id"]]
    store.log(r["id"], event, "%s%swas: %s" % (reason, " · ", brief(r)))


# ---- upkeep: run at session start and now and then during a session ----------

def upkeep(store, repair_files=True):
    """Check every lifetime and every reference. Returns what changed, for the notice."""
    root = store.root
    out = {"ended": [], "unsure": [], "moved": [], "stale": [], "repaired": [], "stale_lines": [], "dropped": []}
    if not store.exists() and not instructions.files(root):
        return out
    records = store.load()
    changed = False

    for r in list(records):
        if not r.get("until"):
            continue
        state, evidence = lifetime.check(root, r["until"])
        if state == "met":
            end(store, records, r, evidence)
            out["ended"].append((r, evidence))
            changed = True
        elif state == "unknown":
            out["unsure"].append((r, evidence))

    known = instructions.scripts(root)
    for r in records:
        text = " ".join([subject(r), r.get("why", ""), " ".join(r.get("anchors", [])),
                         " ".join(_bases(r.get("where", []))),
                         " ".join(_bases([g["pattern"] for g in r.get("guards", []) if g["type"] == "path"]))])
        for old, new, evidence in instructions.stale_paths(root, text):
            if new:
                _repath(r, old, new)
                store.log(r["id"], "re-anchored", "`%s` is now `%s` (%s)" % (old, new, evidence))
                out["moved"].append((r, old, new, evidence))
                changed = True
            else:
                out["stale"].append((r, "`%s` was %s" % (old, evidence)))
        for old, evidence in instructions.stale_scripts(root, subject(r), known):
            out["stale"].append((r, "`%s`: %s" % (old, evidence)))
    if changed:
        store.save(records)

    # between two prompts nothing the audit reads has usually changed: ask git again only when it has
    key = instructions.fingerprint(root)
    cached = store.load_local("audit.json") if not repair_files else {}
    if cached.get("key") == key and not repair_files:
        findings = cached.get("findings", [])
    else:
        findings = instructions.audit(root)
        if not repair_files:
            store.save_local("audit.json", {"key": key, "findings": findings})
    if repair_files:
        for it in instructions.repair(root, findings):
            store.log("", "repaired", "%s:%d `%s` is now `%s` (%s)"
                      % (it["file"], it["line"], it["old"], it["new"], it["evidence"]))
            out["repaired"].append(it)
        findings = [f for f in findings if not f.get("new")]
        for gone, kept in instructions.drop_repeats(root):
            store.log("", "tidied", "%s:%d repeated line %d word for word (\"%s\"); the repeat was removed"
                      % (gone[0], gone[1], kept[1], gone[2]))
            out["dropped"].append((gone, kept))
    out["stale_lines"] = findings
    return out


def _bases(globs):
    out = []
    for g in globs:
        base = re.split(r"[*?\[]", g)[0].rstrip("/")
        if "/" in base or (base and "." not in base):
            out.append(base + "/")
    return out


def _repath(r, old, new):
    old_b, new_b = old.rstrip("/"), new.rstrip("/")

    def fix(s):
        return s.replace(old_b, new_b) if isinstance(s, str) else s
    for k in ("title", "why", "fails", "works", "until"):
        if r.get(k):
            r[k] = fix(r[k])
    for k in ("where", "anchors"):
        if r.get(k):
            r[k] = [fix(x) for x in r[k]]
    for g in r.get("guards", []):
        g["pattern"] = fix(g["pattern"])


# ---- saving -----------------------------------------------------------------

def auto_anchors(root, r):
    text = " ".join([subject(r), r.get("why", "")])
    out = []
    for tok in instructions.path_tokens(text):
        if os.path.exists(os.path.join(root, tok)) and tok not in out:
            out.append(tok)
    return out[:6]


def remember(store, data):
    """Save one agreement. Returns (status, message). Never adds a second copy."""
    root = store.root
    data = store.scrub_deep(dict(data or {}))
    title = (data.get("rule") or data.get("decision") or data.get("title") or data.get("lesson") or "").strip()
    fails, works = (data.get("fails") or "").strip(), (data.get("works") or "").strip()
    why = (data.get("why") or data.get("because") or "").strip()
    if not title and fails:
        title = "`%s` fails here" % fails + ("; use `%s`" % works if works else "")
    if not title:
        return "error", 'Nothing saved: "rule" is missing (one sentence that says what was agreed).'
    if not why:
        return "error", ('Nothing saved: "why" is missing. The reason is what makes this worth keeping; '
                         "use the person's own reason, or ask them for it.")
    if len(title) > 240:
        return "error", "Nothing saved: the rule is %d characters; say it in one sentence (the why goes in \"why\")." % len(title)

    kind = (data.get("kind") or "").strip().lower()
    if kind not in ("decision", "rule", "lesson"):
        kind = "lesson" if fails else ("rule" if data.get("guard") or instructions.NEG_RE.search(title) else "decision")

    rec = {"title": title, "kind": kind, "why": why, "guards": [], "extra": [],
           "who": (data.get("who") or ("Claude, from a failed command" if fails and not data.get("said")
                                       else person_name(root))).strip(), "on": today()}
    if data.get("said"):
        rec["said"] = str(data["said"]).strip().strip('"')[:300]
    if fails:
        rec["fails"] = fails
    if works:
        rec["works"] = works
    rec["where"] = as_list(data.get("where"))
    rec["when"] = as_list(data.get("when"))
    if data.get("moment"):
        rec["moment"] = str(data["moment"]).strip()[:300]

    if data.get("until"):
        rec["until"] = lifetime.normalise(root, str(data["until"]))
        state, evidence = lifetime.check(root, rec["until"])
        if state == "met":
            return "error", ("Nothing saved: the end condition is already true (%s), so this would end at once. "
                             "Fix \"until\" or leave it out." % evidence)

    spec = data.get("guard")
    if spec:
        try:
            for one in (spec if isinstance(spec, list) else [spec]):
                rec["guards"].append(guards.build(one))
                if not rec["where"]:
                    rec["where"] = guards.scope_of(one)
        except ValueError as e:
            return "error", "Nothing saved: %s." % e
    elif kind == "lesson" and fails and works and fails != works:
        rec["guards"].append({"type": "cmd=", "pattern": fails, "mode": "remind", "strikes": 0})

    records = store.load()
    replaces = as_list(data.get("replaces"))

    # the same failing command learned twice is one lesson, updated
    if fails and not replaces:
        for r in records:
            if r.get("fails") == fails:
                replaces = [r["id"]]

    if not replaces and not data.get("distinct"):
        cands = [("mem:" + r["id"], subject(r)) for r in records if r.get("kind") != "guard"]
        cands += [("%s:%d" % (f, n), t) for f, n, t in instructions.all_lines(root)]
        hits = match.related(subject(rec), cands)
        same = [h for h in hits if h[3]]
        if kind == "lesson":
            hits = same  # a lesson is only ever a repeat of itself, not an update of a rule
        if same:
            _, key, text, _ = same[0]
            where = "[%s]" % key[4:] if key.startswith("mem:") else key
            return "duplicate", ("Already known, nothing added: %s \"%s\". To change it, send this again with "
                                 "\"replaces\": \"%s\"." % (where, text, key[4:] if key.startswith("mem:") else key))
        if hits:
            lines = []
            for _, key, text, _ in hits:
                ref = key[4:] if key.startswith("mem:") else key
                lines.append('  "%s"  ->  %s' % (ref, text))
            return "related", ("Not saved yet. These existing lines are about the same subject:\n%s\n"
                               "If the new agreement updates or contradicts one of them, send it again with "
                               "\"replaces\": \"<that reference>\" so the old line is replaced, not contradicted. "
                               "If it is a separate matter, send it again with \"distinct\": true."
                               % "\n".join(lines))

    notes = []
    target = None
    for ref in replaces:
        old = find(records, ref)
        if old:
            if target is None:
                target = old
                store.log(old["id"], "revised", "now: \"%s\" (why: %s)%swas: %s"
                          % (title, why, " · ", brief(old)))
                rec["id"] = old["id"]
                for k in ("where", "when"):
                    if not rec.get(k) and data.get(k) is None and old.get(k):
                        rec[k] = old[k]
                notes.append("replaced [%s] in place" % old["id"])
            else:
                end(store, records, old, "replaced by [%s]" % rec.get("id", "new"), "replaced")
                notes.append("ended [%s]" % old["id"])
            continue
        loc = instructions.locate(root, ref)
        if not loc:
            return "error", ("Nothing saved: \"replaces\": \"%s\" is neither a memory id nor a line of an "
                             "instruction file (use the reference exactly as it was listed)." % ref)
        f, n, text = loc
        by_number = bool(re.search(r"[:#]\s*\d+\s*$", ref))
        if by_number and not (match.words(subject(rec)) & match.words(text)) - match.GENERIC:
            # a line number is easy to get wrong, and the wrong one would wipe an unrelated instruction
            near = match.related(subject(rec), [("%s:%d" % (f2, n2), t2) for f2, n2, t2 in instructions.all_lines(root)])
            hint = "".join('\n  "%s"  ->  %s' % (key, t) for _, key, t, _ in near)
            return "error", ("Nothing saved and nothing replaced: line %d of %s is \"%s\", which is about something else. "
                             "Name the old line by its own words (\"replaces\": \"%s: <the old line>\")%s"
                             % (n, f, text, f, (", or use one of these:" + hint) if hint else "."))
        plain = not (rec["where"] or rec["when"] or rec.get("until") or rec["guards"] or fails)
        if plain and target is None and len(replaces) == 1:
            new_line = title if why.lower() in title.lower() else "%s (%s)." % (title.rstrip("."), _mid_sentence(why))
            instructions.replace_line(root, f, n, new_line)
            store.log("", "rewrote", "%s:%d now: \"%s\" (who: %s; why: %s)%swas: \"%s\""
                      % (f, n, title, rec["who"], why, " · ", text))
            return "saved", ("Replaced line %d of %s in place: \"%s\". The old line is gone; who, when and why are "
                             "in .once/history.md. Nothing was added anywhere else." % (n, f, new_line))
        instructions.remove_line(root, f, n)
        store.log("", "moved", "%s:%d \"%s\" left the file: its replacement lives in memory.md" % (f, n, text))
        notes.append("removed the old line %d from %s" % (n, f))

    if "id" not in rec:
        rec["id"] = store.next_id(records)
    rec["anchors"] = auto_anchors(root, rec)
    if target is not None:
        records[records.index(target)] = rec
    else:
        records.append(rec)
    store.save(records)
    _born(store, rec["id"])
    sid = os.environ.get("ONCE_SESSION")
    if sid and sid != "none":
        # whoever just wrote it does not need it read back to them at first touch
        s = store.session(sid)
        s["surfaced"] = sorted(set(s["surfaced"]) | set([rec["id"]]))
        store.save_session(s)

    saved = find(store.load(), rec["id"]) or rec
    msg = "Saved %s -> .once/memory.md" % describe(saved)
    if notes:
        msg += "\n(" + "; ".join(notes) + ")"
    for g in saved.get("guards", []):
        how = ("blocked" if g["mode"] == "block" else
               "stopped once per session with this lesson" if saved.get("kind") == "lesson" else
               "stopped with this reminder the first time, blocked for good the second")
        msg += "\nGuard: %s `%s` (%s)." % (g["type"], g["pattern"], how)
    if saved.get("until"):
        state, evidence = lifetime.check(root, saved["until"])
        msg += ("\nIt ends by itself when %s." % describe_until(saved["until"]) if state != "manual"
                else "\nIt ends when the person says so: \"%s\"." % saved["until"])
    return "saved", msg


def _mid_sentence(why):
    """A reason, shaped to sit in brackets after its rule."""
    why = why.strip().rstrip(".")
    first = why.split(" ")[0]
    if first in ("The", "We", "It", "Our", "A", "An", "This", "That", "Because", "So", "They", "There", "Since"):
        why = first.lower() + why[len(first):]
    return why


def describe_until(u):
    from .store import until_words
    return until_words(u)


def _born(store, rid):
    usage = store.load_local("usage.json")
    usage.setdefault("records", {})[rid] = {"born": usage.get("sessions", 0), "hits": 0, "day": today()}
    store.save_local("usage.json", usage)


def touch(store, rids):
    """Count that these agreements mattered just now."""
    if not rids:
        return
    usage = store.load_local("usage.json")
    recs = usage.setdefault("records", {})
    for rid in rids:
        e = recs.setdefault(rid, {"born": usage.get("sessions", 0), "hits": 0, "day": today()})
        e["hits"] = e.get("hits", 0) + 1
        e["last"] = today()
    store.save_local("usage.json", usage)


def unused(store, records):
    """Agreements that have not mattered once in a long time."""
    import datetime
    usage = store.load_local("usage.json")
    sessions = usage.get("sessions", 0)
    out = []
    for r in records:
        e = usage.get("records", {}).get(r["id"])
        if not e or e.get("hits") or e.get("kept"):
            continue
        try:
            age = (datetime.date.today() - datetime.date(*[int(x) for x in e.get("day", today()).split("-")])).days
        except Exception:
            age = 0
        if sessions - e.get("born", sessions) >= UNUSED_SESSIONS and age >= UNUSED_DAYS:
            out.append((r, sessions - e.get("born", sessions), age))
    return out


# ---- strikes and blocks -------------------------------------------------------

def strike(store, records, r, g, what):
    """A guard was hit. Returns True when this turned it into a block."""
    g["strikes"] = g.get("strikes", 0) + 1
    escalated = False
    if g["mode"] == "remind" and r.get("kind") != "lesson" and g["strikes"] >= guards.STRIKES_TO_BLOCK:
        g["mode"] = "block"
        escalated = True
        store.log(r["id"], "escalated", "reminded, then tried again (%s; attempt %d): now blocked, not reminded"
                  % (what, g["strikes"]))
    store.save(records)
    touch(store, [r["id"]])
    return escalated


def block(store, data):
    """The person says a rule was broken again: make it a block. Returns (status, message)."""
    root = store.root
    data = store.scrub_deep(dict(data or {}))
    records = store.load()
    spec = data.get("guard") or dict((k, data[k]) for k in ("cmd", "path", "text", "regex", "exact",
                                                           "block_example", "allow_example") if data.get(k))
    g = None
    if spec:
        try:
            g = guards.build(spec)
        except ValueError as e:
            return "error", "Nothing changed: %s." % e
        g["mode"] = "block"

    r = find(records, data.get("id")) if data.get("id") else None
    line = None
    rule = (data.get("rule") or "").strip()
    if r is None and (data.get("file") or rule):
        if data.get("file"):
            line = instructions.locate(root, "%s: %s" % (data["file"], rule or data.get("line") or ""))
        if line is None and rule:
            cands = [("mem:" + x["id"], subject(x)) for x in records]
            cands += [("%s:%d" % (f, n), t) for f, n, t in instructions.all_lines(root)]
            hits = match.related(rule, cands, limit=1)
            if hits:
                key = hits[0][1]
                if key.startswith("mem:"):
                    r = find(records, key[4:])
                else:
                    line = instructions.locate(root, key)
    what = (data.get("what") or data.get("because") or "the person said it was broken again").strip()
    limit = core_where(data, spec)

    if r is None and line is not None:
        f, n, text = line
        for x in records:
            if x.get("for") == f and x.get("title") == text:
                r = x
        if r is None:
            if g is None:
                return "error", _need_pattern(text)
            r = {"id": store.next_id(records), "title": text, "kind": "guard", "for": f, "guards": [],
                 "extra": [], "who": person_name(root), "on": today(),
                 "why": "written in %s and still broken (%s), so it is blocked instead of repeated" % (f, what)}
            records.append(r)
    if r is None:
        if not rule or g is None:
            return "error", ("Nothing changed: say which rule (\"id\": \"r3\", or \"rule\": \"<its words>\" "
                             "and optionally \"file\": \"CLAUDE.md\") and what action breaks it "
                             "(\"cmd\", \"path\" or \"text\").")
        r = {"id": store.next_id(records), "title": rule, "kind": "rule", "guards": [], "extra": [],
             "who": person_name(root), "on": today(),
             "why": (data.get("why") or "broken more than once (%s)" % what)}
        records.append(r)
    if limit and not r.get("where") and r.get("kind") != "guard":
        r["where"] = limit

    if g is not None:
        r["guards"] = [x for x in r.get("guards", []) if not (x["type"] == g["type"] and x["pattern"] == g["pattern"])]
        g["strikes"] = max([guards.STRIKES_TO_BLOCK] + [x.get("strikes", 0) for x in r["guards"]])
        r["guards"].append(g)
    elif r.get("guards"):
        for x in r["guards"]:
            x["mode"] = "block"
            x["strikes"] = max(x.get("strikes", 0), guards.STRIKES_TO_BLOCK)
    else:
        return "error", _need_pattern(r["title"])
    store.save(records)
    store.log(r["id"], "blocked", "%s%s\"%s\"" % (what, " · ", r["title"]))
    touch(store, [r["id"]])
    shown = ", ".join("%s `%s`" % (x["type"], x["pattern"]) for x in r["guards"] if x["mode"] == "block")
    return "saved", ("Blocked from now on: [%s] %s\nGuard: %s. The action is stopped before it runs, in every "
                     "session; the reminder is not repeated." % (r["id"], r["title"], shown))


def core_where(data, spec):
    return as_list(data.get("where")) or guards.scope_of(spec)


def _need_pattern(text):
    return ("Nothing changed: to block \"%s\" once needs the action that breaks it. Add one of "
            "\"cmd\": \"<command>\", \"path\": \"<files that must not change>\", "
            "\"text\": \"<what must not be added>\"." % text)
