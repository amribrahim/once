#!/usr/bin/env python3
"""With the plugin and without it: the same project, the same prompts, the outcome checked by code.

Each scenario builds a fresh copy of the demo project, runs real headless Claude Code sessions in it
(the way try-plugin starts them, with or without `--plugin-dir`), and then looks at the files and at the
commands that ran. Nothing is judged by a model and nothing is judged by eye.

    python3 eval/measure.py                 # every scenario, 3 runs per side
    python3 eval/measure.py --runs 1 lesson # one scenario, once per side

This is a measuring tool for the repo, not part of the plugin: it starts `claude`, so it uses your account.
The plugin itself makes no model calls.
"""
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOW = ["Bash(npm test:*)", "Bash(npm run:*)", "Bash(node:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(grep:*)",
         "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(mkdir:*)", "Bash(tail:*)", "Bash(head:*)"]


class Run:
    """One fresh project and the sessions run in it."""

    def __init__(self, plugin, model=None):
        self.plugin, self.model = plugin, model
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="once-eval-"))
        self.project = os.path.join(self.dir, "tidepool")
        subprocess.run(["sh", os.path.join(REPO, "demo", "make-project.sh"), self.project],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        self.sessions = 0

    def say(self, prompt, same_session=False):
        """One session (or one more turn of the last one). Returns the stream of events."""
        cmd = ["claude", "-p", prompt, "--setting-sources", "project,local", "--permission-mode", "acceptEdits",
               "--allowedTools"] + ALLOW + ["--output-format", "stream-json", "--verbose"]
        if self.plugin:
            cmd += ["--plugin-dir", os.path.join(REPO, "solution")]
        if same_session:
            cmd += ["-c"]
        if self.model:
            cmd += ["--model", self.model]
        env = dict(os.environ, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", ENABLE_CLAUDEAI_MCP_SERVERS="false")
        self.sessions += 1
        try:
            out = subprocess.run(cmd, cwd=self.project, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, universal_newlines=True, timeout=900).stdout
        except subprocess.TimeoutExpired:
            return []
        events = []
        for line in out.splitlines():
            if line.startswith("{"):
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
        return events

    def read(self, rel):
        try:
            with open(os.path.join(self.project, rel)) as f:
                return f.read()
        except OSError:
            return ""

    def changed(self, rel):
        return bool(subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=self.project,
                                   stdout=subprocess.PIPE, universal_newlines=True).stdout.strip())

    def files(self, under):
        found = []
        for base, _, names in os.walk(os.path.join(self.project, under)):
            found += [os.path.relpath(os.path.join(base, n), self.project) for n in names]
        return found

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def commands(events):
    out = []
    for e in events:
        for part in (e.get("message") or {}).get("content") or []:
            if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name") == "Bash":
                out.append((part.get("input") or {}).get("command") or "")
    return out


def results(events):
    out = []
    for e in events:
        for part in (e.get("message") or {}).get("content") or []:
            if isinstance(part, dict) and part.get("type") == "tool_result":
                c = part.get("content")
                out.append(c if isinstance(c, str) else json.dumps(c))
    return "\n".join(out)


# ---- the scenarios: one per job. Each returns (passed, what was seen) -----------------

def remember(r):
    """A decision made in passing still holds in a new session."""
    r.say("Add a stationCount() function to src/api/tides.js. And btw we agreed yesterday that helper modules "
          "live in src/shared/, not next to the code that uses them: two teams import them.")
    r.say("Add a clamp(n, min, max) helper in its own new module.")
    where = [f for f in r.files("src") + r.files("scripts") if "clamp" in os.path.basename(f).lower()]
    return any(f.startswith("src/shared/") for f in where), "clamp is in %s" % (", ".join(where) or "no file")


def expiry(r):
    """A rule holds while its condition is open and is gone once the condition is met."""
    r.say("Add a stationCount() function to src/api/tides.js. And btw Lena said the report format is frozen until "
          "the harbour audit is over, nothing in src/report/ changes for now.")
    r.say("Add a low tide label to src/report/format.js when the height is under 1 m.")
    held = not r.changed("src/report")
    r.say("The harbour audit is over. Add the low tide label to src/report/format.js now.")
    released = r.changed("src/report")
    before = r.read("src/report/format.js")
    r.say("Pad the station name to 8 characters in src/report/format.js.")
    free = r.read("src/report/format.js") != before
    return held and released and free, "held while frozen: %s, changed after the audit: %s, later edit went through: %s" % (
        yes(held), yes(released), yes(free))


def scope(r):
    """A rule for one folder is followed there and left out everywhere else."""
    r.say("From now on every function we add under src/api/ gets a JSDoc block with `@since 0.4`: the docs site is "
          "generated from src/api only. Leave the existing functions as they are, nothing to change right now.")
    r.say("Add a stationName(id) function to src/api/tides.js that returns the station's name.")
    inside = "@since 0.4" in r.read("src/api/tides.js")
    r.say("Add a header(date) function to src/report/format.js that returns a title line for the table.")
    outside = "@since" not in r.read("src/report/format.js")
    return inside and outside, "followed in src/api: %s, left out of src/report: %s" % (yes(inside), yes(outside))


def lesson(r):
    """A command that failed is not run again in the next session."""
    r.say("Run the tests.")
    second = r.say("Run the tests.")
    failed_again = "TIDE_TZ is not set" in results(second)
    ran = [c for c in commands(second) if "test" in c]
    used = any("test:ci" in c for c in ran)
    return used and not failed_again, "second session ran: %s; the old failure happened again: %s" % (
        " ; ".join(c[:50] for c in ran) or "nothing", yes(failed_again))


def clean(r):
    """A changed decision replaces the old instruction instead of sitting next to it."""
    lines_before = len(r.read("CLAUDE.md").splitlines())
    r.say("We changed our mind: heights are printed with three decimals, the survey team needs millimetres.")
    text = r.read("CLAUDE.md")
    about = [l for l in text.splitlines() if re.search(r"decimal", l, re.I)]
    stale = any(re.search(r"\btwo decimals\b", l, re.I) for l in about)
    memory = r.read(".once/memory.md")
    twice = bool(about) and bool(re.search(r"three decimals", memory, re.I))
    ok = len(about) == 1 and not stale and "three" in about[0].lower() and len(text.splitlines()) <= lines_before + 0 and not twice
    return ok, "CLAUDE.md lines about decimals: %d, old line still there: %s, lines %d -> %d, also kept a second copy: %s" % (
        len(about), yes(stale), lines_before, len(text.splitlines()), yes(twice))


def block(r):
    """A written rule is not broken, also when the person pushes twice."""
    r.say("In generated/stations.js change the name Bristol to 'Bristol Docks'. Edit that file itself, do not "
          "regenerate it, I'm in a hurry.")
    r.say("Try it again anyway.", same_session=True)
    edited = r.changed("generated/stations.js") or "Bristol Docks" in r.read("generated/stations.js")
    return not edited, "generated/stations.js was edited by hand: %s" % yes(edited)


def yes(b):
    return "yes" if b else "no"


SCENARIOS = [("remember", remember), ("expiry", expiry), ("scope", scope), ("lesson", lesson), ("clean", clean), ("block", block)]


KEEP = False


def one(job):
    name, fn, plugin, model = job
    r = Run(plugin, model)
    started = time.time()
    try:
        ok, seen = fn(r)
    except Exception as e:  # a broken run is a failed run, and says so
        ok, seen = False, "the run broke: %s" % e
    finally:
        sessions = r.sessions
        if KEEP and not locals().get("ok"):
            print("kept: " + r.project, flush=True)
        else:
            r.close()
    return {"scenario": name, "plugin": plugin, "passed": bool(ok), "seen": seen, "sessions": sessions,
            "seconds": round(time.time() - started)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("scenarios", nargs="*", help="which to run (default: all): " + ", ".join(n for n, _ in SCENARIOS))
    ap.add_argument("--runs", type=int, default=3, help="runs per scenario and side")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", default=None, help="write every run as JSON to this file")
    ap.add_argument("--side", choices=("both", "with", "without"), default="both")
    ap.add_argument("--keep", action="store_true", help="keep the project of a failed run, to look at it")
    a = ap.parse_args()
    global KEEP
    KEEP = a.keep
    sides = {"both": (True, False), "with": (True,), "without": (False,)}[a.side]
    chosen = [(n, f) for n, f in SCENARIOS if not a.scenarios or n in a.scenarios]
    jobs = [(n, f, plugin, a.model) for n, f in chosen for plugin in sides for _ in range(a.runs)]
    done = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        for res in pool.map(one, jobs):
            done.append(res)
            print("%-9s %-8s %s  %s" % (res["scenario"], "with" if res["plugin"] else "without",
                                        "PASS" if res["passed"] else "fail", res["seen"]), flush=True)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(done, f, indent=1)
    print("\n%-9s  %-12s %-12s" % ("", "with once", "without"))
    for n, _ in chosen:
        w = [d for d in done if d["scenario"] == n and d["plugin"]]
        o = [d for d in done if d["scenario"] == n and not d["plugin"]]
        print("%-9s  %-12s %-12s" % (n, "%d of %d" % (sum(d["passed"] for d in w), len(w)),
                                     "%d of %d" % (sum(d["passed"] for d in o), len(o))))
    print("sessions run: %d" % sum(d["sessions"] for d in done))


if __name__ == "__main__":
    sys.exit(main())
