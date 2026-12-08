"""Deterministic matching: paths, task words, shell commands, similar lines, cues.

No model is called anywhere in once. The session's own Claude does the
reading and judging; this module only decides when to put which facts in
front of it.
"""

import os
import re
import shlex

# ---- paths ---------------------------------------------------------------


def rel(root, path):
    """Path relative to the project root, posix style. None if outside."""
    if not path:
        return None
    p = path if os.path.isabs(path) else os.path.join(root, path)
    p = os.path.normpath(p)
    root = os.path.normpath(root)
    for a, b in ((p, root), (os.path.realpath(p), os.path.realpath(root))):
        if a == b:
            return "."
        if a.startswith(b + os.sep):
            return a[len(b) + 1:].replace(os.sep, "/")
    return None


def glob_re(pattern):
    pattern = pattern.strip().replace("\\", "/")
    while pattern.startswith("./"):
        pattern = pattern[2:]
    if pattern in ("", ".", "/", "**", "*"):
        return re.compile(r".*")
    bare = pattern.rstrip("/")
    wild = any(c in bare for c in "*?[")
    out, i = [], 0
    while i < len(bare):
        c = bare[i]
        if bare.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif bare.startswith("**", i):
            out.append(r".*")
            i += 2
        elif c == "*":
            out.append(r"[^/]*")
            i += 1
        elif c == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    body = "".join(out)
    if "/" not in bare and wild:
        body = r"(?:.*/)?" + body  # `*.sql` matches at any depth, like gitignore
    # a plain name or a directory also covers everything under it
    tail = r"(?:/.*)?" if (not wild or pattern.endswith("/")) else ""
    return re.compile("^" + body + tail + "$")


def path_matches(relpath, patterns):
    if relpath is None:
        return False
    for p in patterns or []:
        try:
            if glob_re(p).match(relpath):
                return True
        except re.error:
            continue
    return False


# ---- words ---------------------------------------------------------------

STOP = set("""a an the and or but if then else for to of in on at by with from into
is are was were be been being it its this that these those there here as not no
do does did done doing have has had having will would can could should shall may
might must we you i they he she our your my their me us them so than too very
just also only any all some each every when where which who whom what why how
use using used uses make makes made run runs running get gets want need needs
please let lets now new one two about over under out up down off again still
always never dont don't doesnt cant won't wont isnt aren't arent etc via per
because since until while unless instead rather before after during like thing
things way ways stuff ok okay yes no sure thanks thank""".split())


def stem(w):
    for suf in ("ations", "ation", "ingly", "ings", "ing", "ies", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[:-len(suf)]
            if suf == "ies":
                w += "y"
            break
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    return w


def words(text):
    """Distinctive stemmed words of a text."""
    out = set()
    for w in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.+#/\-]*", (text or "").lower()):
        w = w.strip(".-/")
        if len(w) < 2 or w in STOP:
            continue
        out.add(stem(w))
        for part in re.split(r"[/._\-]", w):
            if len(part) >= 3 and part not in STOP:
                out.add(stem(part))
    return out


def similarity(a, b):
    """0..1. How much two instruction lines talk about the same thing."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 0.0
    inter = len(wa & wb)
    return 0.5 * inter / float(min(len(wa), len(wb))) + 0.5 * inter / float(len(wa | wb))


GENERIC = set("""src lib app test tests spec js ts jsx tsx py md json yml yaml index main file
files folder dir directory code project repo line lines function class module add fix change
update check work thing name value data""".split())


def related(new, candidates, limit=3):
    """Candidates that may be the same subject as `new`.

    candidates: list of (key, text). Returns [(score, key, text, same)] where
    same=True means it says (nearly) the same thing already.
    A single shared word counts when that word is rare among the candidates.
    """
    wn = words(new)
    if not wn:
        return []
    cw = [(k, t, words(t)) for k, t in candidates]
    df = {}
    for _, _, ws in cw:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    n = max(len(cw), 1)
    hits = []
    for k, t, ws in cw:
        shared = (wn & ws) - GENERIC
        if not shared:
            continue
        rare = [w for w in shared if df.get(w, 0) <= max(2, n // 5)]
        score = similarity(new, t)
        if wn == ws and negative(new) == negative(t):
            hits.append((score, k, t, True))  # the same words, the same way round
        elif (len(shared) >= 2 and score >= 0.45) or (rare and len(shared) == 1 and score >= 0.4) \
                or negative(new) != negative(t) and len(shared) >= 2 and score >= 0.35:
            hits.append((score, k, t, False))
    hits.sort(key=lambda h: -h[0])
    return hits[:limit]


def negative(text):
    return bool(re.search(r"\b(never|not|no|don'?t|doesn'?t|mustn'?t|shouldn'?t|cannot|can'?t|stop|avoid|without)\b",
                          text or "", re.I))


def mentions(text, triggers):
    """Which task words (`when`) a prompt or command brings up."""
    if not text or not triggers:
        return []
    low = text.lower()
    tw = words(text)
    hit = []
    for trig in triggers:
        t = trig.strip().lower()
        if not t:
            continue
        if " " in t or not re.match(r"^[a-z0-9]+$", t):
            if t in low:
                hit.append(trig)
                continue
            parts = words(t)
            if parts and parts <= tw:
                hit.append(trig)
        elif stem(t) in tw or re.search(r"\b%s" % re.escape(t), low):
            hit.append(trig)
    return hit


# ---- shell ---------------------------------------------------------------

WRAPPERS = set(["sudo", "command", "time", "env", "nohup", "exec", "nice", "builtin", "then", "do", "!"])
READ_ONLY = set("""cat ls head tail less more grep rg ag find fd wc file stat du df tree
diff cmp which whereis type echo printf pwd test [ cd git-diff git-log git-show git-status
git-blame git-grep git-ls-files bat jq yq sort uniq cut awk nl od xxd strings md5 md5sum
shasum sha256sum realpath dirname basename open code""".split())


def split_commands(cmd):
    """Best-effort list of the simple commands inside a shell line."""
    out, buf, q, i, n = [], [], None, 0, len(cmd or "")
    cmd = cmd or ""

    def flush():
        s = "".join(buf).strip()
        if s:
            out.append(s)
        del buf[:]

    while i < n:
        c = cmd[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                buf.append(cmd[i:i + 2])
                i += 2
                continue
            if c == q:
                q = None
            buf.append(c)
        elif c in "'\"":
            q = c
            buf.append(c)
        elif c == "\\" and i + 1 < n:
            buf.append(cmd[i:i + 2])
            i += 1
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            flush()
            i += 1
        elif c == "&" and ((buf and buf[-1][-1:] in "<>") or cmd.startswith("&>", i)):
            buf.append(c)          # part of a redirection (2>&1, &>file), not a separator
        elif c in ";|&\n":
            flush()
        elif cmd.startswith("$(", i):
            flush()
            i += 1
        elif c in "()`{}":
            flush()
        else:
            buf.append(c)
        i += 1
    flush()
    more = []
    for s in out:
        m = re.match(r"^(?:\S*/)?(?:ba|z|da)?sh\s+(?:-\w+\s+)*-\w*c\s+(['\"])(.*)\1\s*$", s, re.S)
        if m:
            more.extend(split_commands(m.group(2)))
    return out + more


def argv(simple):
    """Tokens of a simple command with env assignments and wrappers dropped."""
    try:
        toks = shlex.split(simple, posix=True)
    except ValueError:
        toks = simple.split()
    while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in WRAPPERS):
        toks = toks[1:]
    if toks:
        toks[0] = os.path.basename(toks[0]) or toks[0]
    return toks


def without_redirects(toks):
    """Tokens of a command with its redirections (and their targets) left out."""
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        m = re.match(r"^(?:\d*|&)(?:>>?|<)(.*)$", t)
        if m:
            skip = m.group(1) in ("", "&")    # the target is the next token
            continue
        out.append(t)
    return out


def is_read_only(toks):
    if not toks:
        return True
    if toks[0] == "git" and len(toks) > 1:
        return ("git-" + toks[1]) in READ_ONLY
    if toks[0] == "sed":
        return not any(t.startswith("-i") or t == "--in-place" for t in toks)
    return toks[0] in READ_ONLY


WRITES_ALL = set("rm rmdir unlink shred truncate touch chmod chown chgrp mkdir mv tee patch".split())
WRITES_LAST = set("cp install ln rsync scp".split())
GIT_WRITES = set("checkout restore rm mv clean apply stash reset revert".split())
IN_PLACE = set("sed perl ruby gsed".split())
INLINE = set("python python3 node ruby perl deno bun php".split())
WRITE_FLAGS = set(["--write", "--fix", "--in-place", "--inplace", "-w"])
WRITE_CALL = re.compile(r"open\([^)]*['\"][wax+]|write|unlink|remove|rmSync|rmtree|rename|truncate|>")


def command_paths(root, cmd, cwd=None):
    """(relpath, writes) for path-like arguments of a shell command.

    `writes` is true only where the command itself changes that path: a redirect target, the files of
    rm / mv / sed -i / tee, the destination of cp, the paths of git checkout. A path that is only named
    (git add, pytest, cat, a build script's --out) is a mention, not a change.
    """
    found = []
    base = cwd or root

    def note(tok, writes):
        tok = tok.strip("\"'")
        if not tok or len(tok) > 300 or "\n" in tok or tok.startswith("/dev/"):
            return
        if "/" in tok or "." in tok or os.path.exists(os.path.join(base, tok)):
            r = rel(root, os.path.join(base, tok))
            if r:
                found.append((r, writes))

    for simple in split_commands(cmd):
        # joining stderr to stdout, or throwing output away, writes no file
        simple = re.sub(r"\d*[<>]&\d+|&?\d*>{1,2}\s*/dev/null|\d*>&-", " ", simple)
        for m in re.finditer(r"(?:^|[^<])&?\d?>{1,2}\s*(\"[^\"]+\"|'[^']+'|[^\s;|&<>]+)", simple):
            note(m.group(1), True)
        simple = re.sub(r"&?\d?>{1,2}\s*(\"[^\"]+\"|'[^']+'|[^\s;|&<>]+)", " ", simple)
        for m in re.finditer(r"<\s*(\"[^\"]+\"|'[^']+'|[^\s;|&<>]+)", simple):
            note(m.group(1), False)          # read from, not written to
        toks = argv(re.sub(r"<+\s*(\"[^\"]+\"|'[^']+'|[^\s;|&<>]+)?", " ", simple))
        if not toks:
            continue
        prog, rest = toks[0], toks[1:]
        flags = [t for t in rest if t.startswith("-")]
        args = []
        for t in rest:
            if t.startswith("-"):
                if "=" in t:
                    args.append(t.split("=", 1)[1])
                continue
            args.append(t)
        if prog == "dd":
            for t in rest:
                if t.startswith("of="):
                    note(t[3:], True)
            continue
        if prog in INLINE and any(f in ("-c", "-e", "--eval", "-p") for f in flags):
            code = " ".join(args)
            changes = bool(WRITE_CALL.search(code))
            for q in re.findall(r"['\"]([\w./\-]{2,200})['\"]", code):
                note(q, changes)
            continue
        if prog == "git":
            sub = next((a for a in args), "")
            for a in args[1:]:
                note(a, sub in GIT_WRITES)
            continue
        if prog in WRITES_ALL:
            which = [True] * len(args)
        elif prog in WRITES_LAST:
            which = [False] * (len(args) - 1) + [True] if args else []
        elif prog in IN_PLACE and any(re.match(r"^-[a-zA-Z]*i", f) or f.startswith("--in-place") for f in flags):
            which = [True] * len(args)
        elif any(f in WRITE_FLAGS or f.startswith("--fix") for f in flags) and prog not in ("grep", "rg", "git"):
            which = [True] * len(args)
        else:
            which = [False] * len(args)
        for a, w in zip(args, which):
            note(a, w)
    return found


def cmd_signature(cmd):
    """A stable, value-free name for 'the same command': program plus subcommand words."""
    simples = split_commands(cmd)
    if not simples:
        return ""
    toks = argv(simples[-1] if simples[0].startswith("cd ") and len(simples) > 1 else simples[0])
    sig = []
    for t in toks[:4]:
        if t.startswith("-") or "/" in t or "=" in t or len(t) > 30:
            break
        sig.append(t)
    return " ".join(sig) or (toks[0] if toks else "")


GENERIC = set("""npm pnpm yarn npx bun bunx run exec node python python3 bash sh zsh make poetry uv pipx pip pip3
    cargo go docker compose bundle rake gradle gradlew mvn dotnet php composer ruby deno tox nox just task sudo env time
    script scripts bin src js ts mjs cjs py rb""".split())


def topic(command):
    """What a command is about, apart from the program that runs it: `npm test` and `yarn run test:ci` share "test".

    Two commands with nothing in common here are not one being the working form of the other.
    """
    def parts(tok):
        return set(stem(p) for p in re.split(r"[^a-z0-9]+", tok.lower())
                   if len(p) >= 2 and not p.isdigit() and p not in GENERIC)

    out, programs = set(), set()
    for simple in split_commands(command or ""):
        toks = [t for t in without_redirects(argv(simple)) if not t.startswith("-") and "=" not in t]
        if not toks or toks[0] == "cd":
            continue
        programs |= parts(toks[0])
        for t in toks[1:7]:
            out |= parts(t)
    return out or programs


# ---- cues in what the person says -----------------------------------------

# SURE: said this way, it is meant to outlive the task. Followed up once at the end of the turn if nothing was saved.
SURE = [
    r"\bfrom now on\b", r"\bgoing forward\b", r"\bfrom here on\b", r"\bin (?:the )?future\b",
    r"\bremember (?:that|this|to|we|i)\b", r"\bkeep in mind\b", r"\bdon'?t forget\b",
    r"\bfor future reference\b",
    r"\bwe(?:'ve| have)? (?:decided|agreed|settled|standardi[sz]ed|switched|moved|migrated|changed our mind)\b",
    r"\bwe(?:'re| are) (?:going with|switching|moving|migrating|sticking)\b",
    r"\bwe (?:always|never|only|no longer)\b",
    r"\blet'?s (?:go with|stick|always|never|switch|standardi[sz]e|agree)\b",
    r"\b(?:the|our|a) (?:rule|convention|policy|standard|agreement|decision) (?:is|here|for)\b",
    r"\bdon'?t ever\b",
    r"\bstop (?:using|doing|adding|writing|running|putting|calling|creating|making)\b",
    r"\bi (?:told|asked) you\b", r"\bas i said\b", r"\bi(?:'ve| have) (?:said|told|asked)\b",
    r"\bhow many times\b", r"\byou keep\b", r"\bnot again\b", r"\byet again\b",
    # something held back until a condition: the words of a rule with an end
    r"\b(?:frozen|freeze|on hold|hold off|off limits|nothing|no (?:one|changes?|edits?|deploys?|releases?|merges?)|"
    r"don'?t|do not|not|never|leave|keep|stay|wait|avoid|skip|only)\b[^.!?\n]{0,90}\buntil\b",
    r"\buntil\b[^.!?\n]{0,60}\b(?:frozen|on hold|off limits|don'?t|do not|nothing|no (?:one|changes?|edits?)|leave|keep|stay|avoid|only)\b",
]
# LIKELY: often a rule, as often just the task. Pointed out when the message arrives, never chased afterwards.
LIKELY = [
    r"\bnote (?:that|for)\b", r"\bfyi\b", r"\bbtw\b", r"\bby the way\b",
    r"\bwe(?:'re| are) using\b", r"\bwe (?:don'?t|do not|use|prefer|ship|deploy|release)\b",
    r"\blet'?s (?:use|keep|not)\b",
    r"(?:^|[.!?;:,]\s+|\b(?:you|we|i|must|should|please|to|and|but)\s+)(?:always|never)\b",
    r"\bno longer\b", r"\bnot? .{0,30}any ?more\b",
    r"\buntil (?:we|the|it|i|that|then|further|after|v?\d)\b", r"\bfor now\b", r"\bas long as\b",
    r"\bfor the time being\b", r"\btemporar(?:y|ily)\b",
    r"\bonce (?:the|we|it) .{2,40} (?:is|are|has|have|lands?|ships?|merges?)\b",
    r"\bin this (?:folder|directory|package|module|repo|project|codebase)\b.{0,40}\b(?:use|always|never|must|should|don'?t)\b",
]
# The same, but only when the sentence is a statement: as a question these are a request to look something up.
STATED = [
    # how things are here: "Timestamps are UTC in this project"
    r"\b(?:is|are|use[sd]?|lives?|goes|go|stays?|must|gets?|means?)\b[^.!?\n]{0,70}\b(?:in|across|throughout|for) "
    r"(?:this|the|our) (?:whole |entire )?(?:project|repo|repository|codebase|code base|team|company)\b",
    r"\b(?:in|across|throughout) (?:this|our) (?:whole |entire )?(?:project|repo|repository|codebase|code base|team)\b"
    r"[^.!?\n]{0,70}\b(?:is|are|use[sd]?|lives?|goes|go|stays?|must|gets?|means?)\b",
    # somebody else's wish, passed on: "Sara asked to keep the old checkout page for the audit"
    r"(?-i:\b[A-Z][a-z]{2,}) (?:asked|wants|said|insists|requested|decided|needs us|told (?:us|me))\b",
    r"\b(?:the )?(?:client|customer|legal|security|design|qa|ops|product|compliance|finance|support|"
    r"(?:\w+ )?team|team lead|cto|ceo|boss|manager|auditors?) (?:asked|wants?|said|insists?|requested|decided|needs?)\b",
]
WEAK = [
    r"\bshould(?:n'?t)?\b", r"\bmust(?:n'?t)?\b", r"\bprefer(?:s|red)?\b", r"\binstead\b",
    r"\brather than\b", r"\bmake sure\b", r"\bdon'?t\b", r"\bdo not\b", r"\bonly\b",
    r"\bactually\b", r"\bnot like that\b", r"\bthat'?s wrong\b", r"\bwrong\b", r"\bbecause\b",
    r"\bturns out\b", r"\bthe (?:real|actual|right|correct) (?:way|command|reason)\b",
    r"\bneeds? to be\b", r"\bhas to\b", r"\bhave to\b", r"\bsupposed to\b",
    r"\bdecid(?:e|ed|ing)\b", r"\bagree(?:d)?\b", r"\bevery time\b",
]
# "again" alone is a request ("run the tests again"). It is a complaint next to what went wrong, or to a "why".
WENT_WRONG = (r"did|done|broke|broken|ignored|forgot|forgotten|used|using|ran|edited|added|wrote|written|committed|"
              r"pushed|deleted|removed|changed|touched|skipped|missed|happened|happening|doing|made|failed|failing")
COMPLAINT = [
    r"\bi (?:told|asked) you\b", r"\bhow many times\b", r"\byou keep\b", r"\bnot again\b", r"\byet again\b",
    r"\b(?:%s)\b[^.!?\n]{0,50}\bagain\b" % WENT_WRONG, r"\bwhy\b[^.!?\n]{0,60}\bagain\b",
    r"\bevery (?:single |damn )?time (?:you|i ask|i tell|i say|we)\b",
    r"\bkeeps? (?:happening|doing|breaking|getting broken)\b", r"\bstop (?:doing|breaking|ignoring)\b",
    r"\bas i said\b", r"\bi(?:'ve| have) (?:said|told you|asked)\b", r"\bsecond time\b", r"\bthird time\b",
    r"\bbroke(?:n)? (?:the|that|this|our) rule\b",
]
DONE = (r"\b(?:is|are|has|have|was|were|got|just|now|finally|already)?\s*(?:done|finished|complete[d]?|"
        r"landed|merged|shipped|released|live|over|out|closed|resolved|fixed|deployed|gone|removed|"
        r"deleted|dropped|upgraded|migrated|ended|expired|lifted|approved|signed off)\b")
ASKS_WHY = r"\b(?:why|who|when)\b.{0,60}\b(?:did|do|does|are|is|was|were|decide[d]?|agree[d]?|choose|chose|pick(?:ed)?|use|using)\b|\bwhat did we (?:decide|agree|say)\b|\breason (?:for|behind|we)\b"


def _find(patterns, text):
    for p in patterns:
        m = re.search(p, text, re.I | re.M)
        if m:
            return m.group(0).strip(" \n.,;:!?")
    return None


def _stated(patterns, text):
    """Like _find, but a hit inside a question does not count."""
    for sentence in re.findall(r"[^.!?\n]+[.!?]*", text):
        if sentence.rstrip().endswith("?"):
            continue
        hit = _find(patterns, sentence)
        if hit:
            return hit
    return None


def cues(prompt):
    """What kind of durable thing a message might hold. Cheap, wide, never final."""
    text = (prompt or "")[:6000]
    sure = _find(SURE, text)
    return {
        "sure": sure,
        "strong": sure or _find(LIKELY, text) or _stated(STATED, text),
        "weak": _find(WEAK, text),
        "complaint": _find(COMPLAINT, text),
        "done": bool(re.search(DONE, text, re.I)),
        "asks_why": bool(re.search(ASKS_WHY, text, re.I)),
    }
