"""Nothing once keeps may hold a secret.

Every string is scrubbed before it reaches disk, three ways:

1. by value: any value found in the project's own secret files (`.env*` and
   friends) is replaced wherever it appears, whatever it looks like
2. by shape: well-known token formats, private key blocks, credentials in URLs
3. by context: whatever follows "password is", "token=", "api key:" and so on,
   plus long random-looking strings

A scrubbed value becomes `[redacted]` or `[redacted:NAME]` (the variable's
name, never its value). Erring towards redacting too much is deliberate.
"""

import math
import os
import re

MARK = "[redacted]"

ENV_FILE_RE = re.compile(r"^(\.env(\..*)?|.*\.env|\.envrc|\.npmrc|\.netrc|\.pypirc|"
                         r"secrets?\.(json|ya?ml|toml|env|txt)|credentials(\.json)?|"
                         r".*\.tfvars|local\.settings\.json)$", re.I)
SKIP_DIRS = set([".git", "node_modules", ".venv", "venv", "dist", "build", "target",
                 "__pycache__", ".next", ".once", "vendor", ".idea", ".tox"])

BENIGN = set("""true false yes no on off null none nil undefined localhost 0.0.0.0
127.0.0.1 development production staging test testing local dev prod debug info
warn warning error utf-8 utf8 http https en en_us en-us us-east-1 eu-west-1
default public private root admin user postgres mysql redis sqlite node python
info verbose silent example changeme""".split())

SHAPES = [
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|CERTIFICATE)-----[\s\S]*?(?:-----END [A-Z0-9 ]*-----|$)",
    r"\bsk-[A-Za-z0-9_\-]{16,}",
    r"\b[sprk]k_(?:live|test)_[A-Za-z0-9]{8,}",
    r"\b(?:gh[pousr]|github_pat|glpat|npm|pypi|xox[abprs]|shp(?:at|ss|ca|pa)|dop_v1|hf|rk)[_\-][A-Za-z0-9_\-]{12,}",
    r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[0-9A-Z]{12,}",
    r"\bAIza[0-9A-Za-z_\-]{20,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]*)?",
    r"\b(?:SG|key|tok|sess|secret|whsec|pat)[._\-][A-Za-z0-9_\-]{16,}(?:\.[A-Za-z0-9_\-]{16,})?",
]
SHAPE_RE = re.compile("|".join("(?:%s)" % s for s in SHAPES))

URL_CRED_RE = re.compile(r"\b([a-z][a-z0-9+.\-]*://)[^\s/:@'\"]+:[^\s/@'\"]+@", re.I)
BEARER_RE = re.compile(r"\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=\-]{16,}", re.I)

KEYWORD = (r"pass(?:word|wd|phrase)?|pwd|secret|token|api[ _\-]?key|access[ _\-]?key|"
           r"private[ _\-]?key|client[ _\-]?secret|credentials?")
# NAME=value / name: value / "name": "value"
ASSIGN_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_\-.]*(?:%s)[A-Za-z0-9_\-.]*)(\"?\s*[=:]\s*)(\"[^\"\n]{3,}\"|'[^'\n]{3,}'|[^\s,;\"'`)\]}]{3,})"
    % KEYWORD)
# "the password is hunter2", "token was abc"
SAID_RE = re.compile(
    r"(?i)\b(%s)(\s+(?:is|was|are|equals|to|of|set to|should be)\s+)(\"[^\"\n]{3,}\"|'[^'\n]{3,}'|`[^`\n]{3,}`|[^\s,;\"'`)\]}]{4,})"
    % KEYWORD)
LONG_RE = re.compile(r"[A-Za-z0-9+/=_\-]{24,}")
HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
WORDY = set("is was are not the a an in to of and or it this that be kept stored set "
            "read from env file never always rotated missing required needed expired "
            "invalid wrong changed optional there here used".split())


def _keep(*groups):
    return lambda m: "".join(m.group(g) if isinstance(g, int) else g for g in groups)


def _flag_value(m):
    val = _bare(m.group(3))
    if val.startswith("-") or val.startswith("[redacted") or re.match(r"^\$[\{(]?\w+[\})]?$", val):
        return m.group(0)
    return m.group(1) + m.group(2) + MARK


def _after_keyword(m):
    val = _bare(m.group(3))
    if val.startswith("[redacted") or not _secretish(val):
        return m.group(0)
    return m.group(1) + m.group(2) + MARK


def _secretish(val):
    """Not a word of the sentence: mixed letters with digits or symbols, like Tr0ub4dor or hunter2."""
    if len(val) < 6 or val.lower() in BENIGN or val.lower() in WORDY or val.startswith(("-", "/", "./", "$", "<")):
        return False
    kinds = sum(1 for rx in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]") if re.search(rx, val))
    return kinds >= 2 and bool(re.search(r"[0-9]|[^A-Za-z0-9.,;:]", val)) and not re.match(r"^[A-Z]?[a-z]+[.,;:!?]?$", val)


_CLIENTS = r"(?:mysql\w*|mariadb\w*|mongo\w*|docker|podman|sshpass|smbclient|lftp|ftp|curl|wget|redis-cli|ldap\w+|zip|unzip|7z\w*|psql|pg_\w+|htpasswd|rabbitmq\w+|gh|npm|az|heroku)"
COMMAND_RULES = [
    # --password VALUE, --api-key=VALUE, --token VALUE: whatever follows a secret-named flag
    (re.compile(r"(?i)(--?[A-Za-z0-9\-]*(?:%s)[A-Za-z0-9\-]*)([ =]+)(\"[^\"\n]+\"|'[^'\n]+'|[^\s;|&]+)" % KEYWORD), _flag_value),
    # -u user:password, --user user:password (curl, wget, lftp)
    (re.compile(r"(\s(?:-u|--user|--proxy-user)[ =]+['\"]?[^\s:'\"]+:)([^\s'\"]+)"), _keep(1, MARK)),
    # mysql -pVALUE, 7z -pVALUE, sshpass -pVALUE
    (re.compile(r"(\b(?:mysql\w*|mariadb\w*|7z\w*|sshpass|mongo\w*)\b[^|;&\n]*?\s-p)([^\s'\"][^\s]{2,}|'[^'\n]+'|\"[^\"\n]+\")"), _keep(1, MARK)),
    # docker login -p VALUE, sshpass -p VALUE, redis-cli -a VALUE, ldapsearch -w VALUE, zip -P VALUE
    (re.compile(r"(\b%s\b[^|;&\n]*?\s-[paPwW]\s+)('[^'\n]+'|\"[^\"\n]+\"|[^\s\-][^\s]*)" % _CLIENTS),
     lambda m: m.group(0) if not re.search(r"\b(?:docker|podman|sshpass|redis-cli|ldap\w+|zip|unzip|mysql\w*|mariadb\w*|mongo\w*|smbclient|rabbitmq\w+)\b", m.group(1))
     or (re.search(r"\b(?:docker|podman)\b", m.group(1)) and " login" not in m.group(1)) else m.group(1) + MARK),
    # htpasswd -b file user VALUE
    (re.compile(r"(\bhtpasswd\s+-\w*b\w*\s+\S+\s+\S+\s+)(\S+)"), _keep(1, MARK)),
    # "the db password Tr0ub4dor": a keyword, then something that is clearly not a word
    (re.compile(r"(?i)\b(%s)(\s+)(\"[^\"\n]{3,}\"|'[^'\n]{3,}'|`[^`\n]{3,}`|[^\s,;\"'`)\]}]{6,})" % KEYWORD), _after_keyword),
]


def entropy(s):
    if not s:
        return 0.0
    n = float(len(s))
    return -sum((s.count(c) / n) * math.log(s.count(c) / n, 2) for c in set(s))


def looks_random(tok):
    if len(tok) < 24:
        return False
    classes = sum(1 for rx in (r"[a-z]", r"[A-Z]", r"[0-9]") if re.search(rx, tok))
    return classes == 3 and entropy(tok) >= 3.6


def env_values(root, max_files=40):
    """{value: NAME} for every assignment in the project's secret-bearing files."""
    found, seen = {}, 0
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        if base[len(root):].count(os.sep) > 3:
            dirs[:] = []
        for name in files:
            if not ENV_FILE_RE.match(name) or EXAMPLE_FILE_RE.search(name):
                continue
            seen += 1
            if seen > max_files:
                return found
            try:
                with open(os.path.join(base, name), "r", encoding="utf-8", errors="replace") as f:
                    text = f.read(200000)
            except (IOError, OSError):
                continue
            for line in text.splitlines():
                m = re.match(r"\s*(?:export\s+)?[\"']?([A-Za-z_][A-Za-z0-9_.\-]*)[\"']?\s*[=:]\s*(.*)$", line)
                if not m or line.lstrip().startswith("#"):
                    continue
                name_, val = m.group(1), m.group(2).strip().rstrip(",")
                if val[:1] not in "\"'":
                    val = re.split(r"\s+#", val)[0].strip()
                val = val.strip("\"'")
                if worth_hiding(val, name_):
                    found.setdefault(val, name_)
    return found


SECRET_NAME_RE = re.compile(r"(?i)(%s|auth|signature|salt|dsn|cookie|session|cert|webhook|\bkey\b|_key\b|key_)" % KEYWORD)
EXAMPLE_FILE_RE = re.compile(r"(?i)(example|sample|template|\.dist$|\.defaults?$)")


def worth_hiding(val, name=""):
    if len(val) < 4 or val.lower() in BENIGN:
        return False
    if re.match(r"^\d{1,5}$", val):
        return False
    if re.match(r"^\$\{?[A-Za-z_][A-Za-z0-9_]*\}?$", val):  # a reference, not a value
        return False
    if SECRET_NAME_RE.search(name or ""):
        return True
    # under an ordinary name (CACHE_DRIVER=file, APP_NAME=tidepool) a plain word or path is configuration,
    # and hiding it would eat the same word out of every rule that happens to use it
    if re.match(r"^[A-Za-z]+(?:[ _.\-/][A-Za-z]+)*$", val) or re.match(r"^[./~]?[\w.\-]+(?:/[\w.\-]+)+/?$", val):
        return False
    return len(val) >= 6


class Scrubber(object):
    def __init__(self, root=None):
        self.values = {}
        if root:
            try:
                self.values = env_values(root)
            except Exception:
                self.values = {}
        self._ordered = sorted(self.values, key=len, reverse=True)

    def scrub(self, text):
        if not text or not isinstance(text, str):
            return text
        for val in self._ordered:
            if val in text:
                text = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(val),
                              lambda m, v=val: "[redacted:%s]" % self.values[v], text)
        for rx, fn in COMMAND_RULES:
            text = rx.sub(fn, text)
        text = SHAPE_RE.sub(MARK, text)
        text = URL_CRED_RE.sub(lambda m: m.group(1) + MARK + "@", text)
        text = BEARER_RE.sub(lambda m: m.group(1) + " " + MARK, text)
        text = ASSIGN_RE.sub(_assign, text)
        text = SAID_RE.sub(_said, text)
        text = HEX_RE.sub(MARK, text)
        text = LONG_RE.sub(lambda m: MARK if looks_random(m.group(0)) else m.group(0), text)
        return text


def _bare(v):
    return v.strip("\"'`")


def _wordy(val):
    """Plain prose after a keyword ("token: required") is not a value."""
    return bool(re.match(r"^[A-Za-z][a-z]*$", val)) and len(val) < 16


def _assign(m):
    val = _bare(m.group(3))
    if val.startswith("[redacted") or val.lower() in BENIGN or re.match(r"^\$\{?\w+\}?$", val):
        return m.group(0)
    quoted = m.group(3)[:1] in "\"'"
    if "=" not in m.group(2) and not quoted and _wordy(val):
        return m.group(0)
    return m.group(1) + m.group(2) + MARK


def _said(m):
    val = _bare(m.group(3))
    if val.startswith("[redacted") or val.lower() in WORDY or val.lower() in BENIGN:
        return m.group(0)
    quoted = m.group(3)[:1] in "\"'`"
    if not quoted and _wordy(val):
        return m.group(0)
    return m.group(1) + m.group(2) + MARK


def scrub(text, root=None):
    return Scrubber(root).scrub(text)
