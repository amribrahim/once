"""Where once keeps things, and how they are read and written.

Everything lives in the project, in `.once/`:

  memory.md    the live agreements, one short entry each (shared, commit it)
  history.md   one line per thing that ended or changed, and why (shared)
  local/       this machine's bookkeeping: strikes, failures, session notes
               (gitignored, never holds raw transcripts or tool output)

Every string passes through redact.scrub() on its way to disk.
"""

import datetime
import json
import os
import re
import subprocess
import tempfile

from . import redact

DIR = ".once"
LEDGER = "memory.md"
HISTORY = "history.md"
LOCAL = "local"

LEDGER_HEAD = (
    "# Project memory\n"
    "\n"
    "Kept by the once plugin. One entry per live agreement: nothing ended, nothing twice.\n"
    "Change it with the `once` command, or by hand if you keep the `- key: value` lines.\n"
    "What ended or changed, and why, is in history.md.\n"
)
HISTORY_HEAD = (
    "# Project memory: history\n"
    "\n"
    "One line per agreement that ended or changed. Nothing here is in force.\n"
    "\n"
)

KINDS = ("decision", "rule", "lesson", "guard")
LIST_KEYS = ("where", "when", "anchors")
ORDER = ("kind", "why", "who", "said", "fails", "works", "where", "when",
         "until", "guard", "anchors", "for", "moment")

SEP = " · "  # " · "


def today():
    return datetime.date.today().isoformat()


def now_ts():
    return int(datetime.datetime.now().timestamp())


def git(root, *args, **kw):
    """Run git quietly. Returns (ok, stdout)."""
    try:
        p = subprocess.run(["git", "-C", root] + list(args), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=kw.get("timeout", 5),
                           universal_newlines=True)
        return p.returncode == 0, p.stdout.strip()
    except Exception:
        return False, ""


def find_root(start=None):
    for var in ("ONCE_PROJECT", "CLAUDE_PROJECT_DIR"):
        v = os.environ.get(var)
        if v and os.path.isdir(v):
            return os.path.abspath(v)
    cur = os.path.abspath(start or os.getcwd())
    first_git = None
    probe = cur
    while True:
        if os.path.isdir(os.path.join(probe, DIR)):
            return probe
        if first_git is None and os.path.exists(os.path.join(probe, ".git")):
            first_git = probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return first_git or cur


def person_name(root):
    ok, name = git(root, "config", "user.name")
    return name if ok and name else "the person"


class Store(object):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.dir = os.path.join(self.root, DIR)
        self.ledger_path = os.path.join(self.dir, LEDGER)
        self.history_path = os.path.join(self.dir, HISTORY)
        self.local = os.path.join(self.dir, LOCAL)
        self._scrubber = None

    # ---- redaction -------------------------------------------------------

    def scrub(self, text):
        if self._scrubber is None:
            self._scrubber = redact.Scrubber(self.root)
        return self._scrubber.scrub(text)

    def scrub_deep(self, obj):
        if isinstance(obj, str):
            return self.scrub(obj)
        if isinstance(obj, list):
            return [self.scrub_deep(x) for x in obj]
        if isinstance(obj, dict):
            return dict((k, self.scrub_deep(v)) for k, v in obj.items())
        return obj

    # ---- low level -------------------------------------------------------

    def exists(self):
        return os.path.isfile(self.ledger_path)

    def _ensure_local(self):
        if not os.path.isdir(self.local):
            os.makedirs(self.local)
        gi = os.path.join(self.local, ".gitignore")
        if not os.path.isfile(gi):
            with open(gi, "w") as f:
                f.write("*\n")

    def _write(self, path, text):
        d = os.path.dirname(path)
        if not os.path.isdir(d):
            os.makedirs(d)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _read(self, path):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except (IOError, OSError):
            return ""

    # ---- local json state ------------------------------------------------

    def load_local(self, name, default=None):
        try:
            with open(os.path.join(self.local, name), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {} if default is None else default

    def save_local(self, name, data):
        self._ensure_local()
        path = os.path.join(self.local, name)
        d = os.path.dirname(path)
        if not os.path.isdir(d):
            os.makedirs(d)
        self._write(path, json.dumps(self.scrub_deep(data), indent=1, sort_keys=True))

    def session(self, sid):
        sid = re.sub(r"[^A-Za-z0-9_-]", "", sid or "") or "none"
        s = self.load_local(os.path.join("sessions", sid + ".json"))
        s.setdefault("surfaced", [])
        s.setdefault("reminded", [])
        s.setdefault("failures", [])
        s.setdefault("pairs", [])
        s.setdefault("turn", {})
        s["_sid"] = sid
        return s

    def save_session(self, s):
        sid = s.get("_sid", "none")
        data = dict((k, v) for k, v in s.items() if k != "_sid")
        data["at"] = now_ts()
        self.save_local(os.path.join("sessions", sid + ".json"), data)

    def prune_sessions(self, keep_days=14):
        d = os.path.join(self.local, "sessions")
        if not os.path.isdir(d):
            return
        cutoff = now_ts() - keep_days * 86400
        for name in os.listdir(d):
            p = os.path.join(d, name)
            try:
                if os.path.getmtime(p) < cutoff:
                    os.unlink(p)
            except OSError:
                pass

    # ---- ledger ----------------------------------------------------------

    def load(self):
        return parse_ledger(self._read(self.ledger_path))

    def save(self, records):
        records = [self._clean(r) for r in records]
        self._write(self.ledger_path, render_ledger(records))

    def _clean(self, r):
        out = {}
        for k, v in r.items():
            if isinstance(v, str):
                v = one_line(self.scrub(v))
            elif isinstance(v, list) and k != "guards":
                v = [one_line(self.scrub(str(x))) for x in v if str(x).strip()]
            elif k == "guards":
                v = [dict(g, pattern=one_line(self.scrub(g.get("pattern", "")))) for g in v]
            out[k] = v
        return out

    def next_id(self, records=None):
        text = self._read(self.ledger_path) + "\n" + self._read(self.history_path)
        nums = [int(n) for n in re.findall(r"\br(\d+)\b", text)]
        if records:
            nums += [int(r["id"][1:]) for r in records if re.match(r"r\d+$", r.get("id", ""))]
        return "r%d" % (max(nums) + 1 if nums else 1)

    def log(self, rid, event, detail):
        """Append one line to history.md."""
        head = "" if os.path.isfile(self.history_path) else HISTORY_HEAD
        line = "- %s%s%s %s%s%s\n" % (today(), SEP, rid or "-", event, SEP,
                                      one_line(self.scrub(detail)))
        text = self._read(self.history_path) or head
        self._write(self.history_path, text + line)

    def history_lines(self):
        return [l[2:] for l in self._read(self.history_path).splitlines() if l.startswith("- ")]


def one_line(s):
    return re.sub(r"\s+", " ", s or "").strip()


def brief(r):
    """One line that says what a record was, for history.md."""
    bits = ['"%s"' % r.get("title", "")]
    if r.get("why"):
        bits.append("why: " + r["why"])
    if r.get("who"):
        bits.append("who: " + r["who"])
    return " ".join([bits[0], "(" + "; ".join(bits[1:]) + ")"]) if len(bits) > 1 else bits[0]


# ---- guard lines --------------------------------------------------------

def guard_to_line(g):
    parts = [g.get("mode", "remind"), g.get("type", "cmd"), g.get("pattern", "")]
    if g.get("strikes"):
        parts.append("strikes %d" % g["strikes"])
    return SEP.join(parts)


def guard_from_line(v):
    parts = [p.strip() for p in v.split(SEP)]
    g = {"mode": "remind", "type": "cmd", "pattern": "", "strikes": 0}
    if len(parts) >= 3:
        g["mode"], g["type"] = parts[0], parts[1]
        rest = parts[2:]
        if rest and re.match(r"strikes \d+$", rest[-1]):
            g["strikes"] = int(rest[-1].split()[1])
            rest = rest[:-1]
        g["pattern"] = SEP.join(rest)
    else:
        g["pattern"] = v.strip()
    if g["mode"] not in ("remind", "block", "off"):
        g["mode"] = "remind"
    return g


# ---- parse / render -----------------------------------------------------

HEAD_RE = re.compile(r"^##\s+(r\d+)\s*(?:·|-|:)\s*(.*)$")
ITEM_RE = re.compile(r"^-\s+([A-Za-z-]+):\s*(.*)$")


def parse_ledger(text):
    records, cur = [], None
    for raw in text.splitlines():
        line = raw.rstrip()
        m = HEAD_RE.match(line)
        if m:
            cur = {"id": m.group(1), "title": m.group(2).strip(), "kind": "rule",
                   "guards": [], "extra": []}
            records.append(cur)
            continue
        if cur is None:
            continue
        m = ITEM_RE.match(line)
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2).strip()
        if key == "guard":
            cur["guards"].append(guard_from_line(val))
        elif key in LIST_KEYS:
            cur[key] = [x.strip() for x in val.split(",") if x.strip()]
        elif key == "who":
            bits = val.split(SEP)
            cur["who"] = bits[0].strip()
            if len(bits) > 1:
                cur["on"] = bits[1].strip()
        elif key == "said":
            cur["said"] = val.strip().strip('"')
        elif key in ORDER:
            cur[key] = val
        else:
            cur["extra"].append((key, val))
    return records


def render_record(r):
    out = ["## %s%s%s" % (r["id"], SEP, r.get("title", ""))]
    for key in ORDER:
        if key == "guard":
            for g in r.get("guards", []):
                out.append("- guard: " + guard_to_line(g))
            continue
        v = r.get(key)
        if not v:
            continue
        if key == "who":
            v = v + (SEP + r["on"] if r.get("on") else "")
        elif key == "said":
            v = '"%s"' % v
        elif key in LIST_KEYS:
            v = ", ".join(v)
        out.append("- %s: %s" % (key, v))
    for k, v in r.get("extra", []):
        out.append("- %s: %s" % (k, v))
    return "\n".join(out)


def render_ledger(records):
    return LEDGER_HEAD + "".join("\n" + render_record(r) + "\n" for r in records)


def describe(r, scope=True):
    """The one line Claude sees for a record."""
    s = "[%s] %s" % (r["id"], r.get("title", ""))
    if r.get("why"):
        s += " — why: " + r["why"]
    who = r.get("who", "")
    if who or r.get("on"):
        s += " (%s)" % ", ".join(x for x in (who, r.get("on")) if x)
    extra = []
    if scope and r.get("where"):
        extra.append("only in " + ", ".join(r["where"]))
    if scope and r.get("when"):
        extra.append("only for: " + ", ".join(r["when"]))
    if r.get("until"):
        extra.append("until " + until_words(r["until"]))
    if extra:
        s += " [" + "; ".join(extra) + "]"
    return s


def until_words(u):
    m = re.match(r"(date|merged|exists|missing|tag|has|lacks):(.+)$", u or "")
    if not m:
        return u or ""
    kind, arg = m.group(1), m.group(2)
    arg = arg.split("@")[0] if kind == "merged" else arg
    if kind == "date":
        return arg
    if kind == "merged":
        return "branch `%s` is merged" % arg
    if kind == "exists":
        return "`%s` exists" % arg
    if kind == "missing":
        return "`%s` is gone" % arg
    if kind == "tag":
        return "tag `%s` exists" % arg
    path, _, needle = arg.partition("::")
    if kind == "has":
        return "`%s` contains `%s`" % (path, needle)
    return "`%s` no longer contains `%s`" % (path, needle)
