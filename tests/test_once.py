"""Tests for once. Standard library only:  python3 -m unittest discover -s tests

Each test builds a small throwaway git project and drives the plugin the way
Claude Code does: hook inputs in, hook replies out, files on disk checked.
Secrets used here are assembled at run time so this file holds none.
"""

import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "solution", "lib"))
sys.dont_write_bytecode = True

from once import cli, core, guards, hooks, instructions, lifetime, match, redact  # noqa: E402
from once.store import Store, parse_ledger, render_ledger  # noqa: E402

FAKE_KEY = "s" + "k-" + "Zq8" * 9            # looks like an API key
FAKE_ENV = "tp_" + "Zx9Qv7Lm2Rk4Wd8Hs1"      # an .env value with no known shape
FAKE_PW = "hunter" + "2pw"

CLAUDE_MD = """# demo

- Source is in `src/`.
- Run the tests with `scripts/test.sh`.
- Use npm for installing packages.
- Never run `npm publish`.
- Do not edit `generated/out.js`.
- Heights are in metres with two decimals.
"""


def sh(cwd, *args):
    return subprocess.run(list(args), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)


class Project(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="once-test-"))
        for k in ("ONCE_PROJECT", "CLAUDE_PROJECT_DIR", "ONCE_SESSION"):
            os.environ.pop(k, None)
        sh(self.dir, "git", "init", "-q", "-b", "main", ".")
        sh(self.dir, "git", "config", "user.name", "Dana Tester")
        sh(self.dir, "git", "config", "user.email", "dana@example.test")
        for d in ("src/api", "src/report", "scripts", "generated"):
            os.makedirs(os.path.join(self.dir, d))
        self.write("CLAUDE.md", CLAUDE_MD)
        self.write("scripts/test.sh", "echo ok\n")
        self.write("generated/out.js", "x\n")
        self.write("src/api/a.js", "module.exports = 1;\n")
        self.write("src/report/b.js", "module.exports = 2;\n")
        self.write("package.json", '{"scripts": {"test": "echo ok"}}\n')
        self.write(".gitignore", ".env\n")
        self.write(".env", "API_TOKEN=%s\nDB_PASSWORD=%s\nPORT=3000\n" % (FAKE_ENV, FAKE_PW))
        self.commit("init")
        self.store = Store(self.dir)
        self.sid = "t1"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, rel, text):
        os.makedirs(os.path.dirname(os.path.join(self.dir, rel)), exist_ok=True)
        with open(os.path.join(self.dir, rel), "w") as f:
            f.write(text)

    def read(self, rel):
        with open(os.path.join(self.dir, rel)) as f:
            return f.read()

    def commit(self, msg):
        sh(self.dir, "git", "add", "-A")
        sh(self.dir, "git", "commit", "-qm", msg)

    def remember(self, **data):
        return core.remember(self.store, data)

    def hook(self, event, **fields):
        inp = dict(fields, session_id=fields.get("session_id", self.sid), cwd=self.dir, hook_event_name=event)
        return hooks.HANDLERS[event](inp) or {}

    def tool(self, name, **tin):
        if "file_path" in tin:
            tin["file_path"] = os.path.join(self.dir, tin["file_path"])
        return self.hook("PreToolUse", tool_name=name, tool_input=tin).get("hookSpecificOutput", {})

    def kept(self):
        """Everything once has on disk, as one string."""
        out = []
        for base, _, files in os.walk(os.path.join(self.dir, ".once")):
            for f in files:
                with open(os.path.join(base, f), errors="replace") as fh:
                    out.append(fh.read())
        return "\n".join(out)


class Redaction(Project):
    def test_known_shapes_and_env_values(self):
        s = redact.Scrubber(self.dir)
        self.assertNotIn(FAKE_KEY, s.scrub("use " + FAKE_KEY + " here"))
        self.assertIn("[redacted:API_TOKEN]", s.scrub("the value " + FAKE_ENV))
        self.assertNotIn(FAKE_PW, s.scrub("the password is " + FAKE_PW))
        self.assertNotIn("p4ss", s.scrub("postgres://bob:" + "p4ssw0rd@db/app"))
        self.assertNotIn("abcdefghij", s.scrub("Authorization: Bea" + "rer abcdefghijklmnopqrstuvwxyz"))

    def test_ordinary_text_survives(self):
        s = redact.Scrubber(self.dir)
        for text in ("Use pnpm, never npm", "the token is expired again", "listen on port 3000",
                     "run scripts/run-tests.sh in src/components/UserCard.tsx", "Auth: use OAuth2"):
            self.assertEqual(s.scrub(text), text)

    def test_credentials_on_a_command_line_never_reach_disk(self):
        typed = {"mysql -u root -pS3cretPw99 shop": "S3cretPw99", "deploy --password Tr0ub4dor": "Tr0ub4dor",
                 "curl -u admin:Zx9Qp2Lm https://x.test/api": "Zx9Qp2Lm", "docker login -u bob -p Dock3rPass": "Dock3rPass",
                 "sshpass -p 'My$ecret1' ssh host": "My$ecret1", "redis-cli -a S0meP4ss ping": "S0meP4ss"}
        for n, (command, secret) in enumerate(sorted(typed.items())):
            self.hook("PostToolUseFailure", session_id="s%d" % n, tool_name="Bash", tool_input={"command": command},
                      error="Exit code 1\nAccess denied (using password: %s)" % secret)
        self.remember(rule="The staging db password Tr0ub4dor must not be rotated before the audit", why="the auditors log in with it")
        kept = self.kept()
        for secret in typed.values():
            self.assertNotIn(secret, kept)
        s = redact.Scrubber(self.dir)
        for text in ("docker run -p 8080:80 nginx", "git push -u origin main", "never commit passwords",
                     "the token expires after 60 minutes", "the api key lives in vault/prod"):
            self.assertEqual(s.scrub(text), text)

    def test_an_ordinary_config_word_is_not_eaten_out_of_rules(self):
        self.write(".env", "CACHE_DRIVER=file\nMIGRATIONS=migration\nAPP_NAME=tidepool\nDB_PASSWORD=sunshine\nBUILD_ID=a8Kq29xLm\n")
        self.write(".env.example", "API_TOKEN=put-your-token-here\nREGION=harbour\n")
        s = redact.Scrubber(self.dir)
        rule = "Never edit a migration file by hand in the tidepool harbour repo"
        self.assertEqual(s.scrub(rule), rule)
        self.assertEqual(s.scrub("database/migrations/**"), "database/migrations/**")
        self.assertIn("[redacted:DB_PASSWORD]", s.scrub("it was sunshine all along"))
        self.assertEqual(s.scrub("sunshineState"), "sunshineState")           # inside a longer word: not the value
        self.assertIn("[redacted:BUILD_ID]", s.scrub("build a8Kq29xLm failed"))

    def test_nothing_secret_reaches_disk(self):
        self.remember(rule="Deploys read the API token " + FAKE_ENV + " from the vault", why="it leaked once: " + FAKE_KEY,
                      said="my password is " + FAKE_PW)
        self.hook("UserPromptSubmit", prompt="from now on use " + FAKE_KEY + " and " + FAKE_ENV)
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "deploy --token " + FAKE_ENV},
                  error="Exit code 1\nError: bad token " + FAKE_KEY)
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "deploy --token " + FAKE_ENV + " --force"})
        self.hook("Stop")
        kept = self.kept()
        self.assertTrue(kept)
        for secret in (FAKE_KEY, FAKE_ENV, FAKE_PW):
            self.assertNotIn(secret, kept)


class Ledger(Project):
    def test_round_trip(self):
        self.remember(rule="Use pnpm, never npm", why="lockfile", where=["web/**"], when=["install"],
                      until="date:2099-01-01", guard={"cmd": "npm install || npm ci"}, distinct=True)
        text = self.read(".once/memory.md")
        self.assertEqual(render_ledger(parse_ledger(text)), text)
        r = self.store.load()[0]
        self.assertEqual(r["who"], "Dana Tester")
        self.assertEqual(r["on"], datetime.date.today().isoformat())
        self.assertEqual(r["guards"][0]["type"], "cmd")

    def test_why_is_required(self):
        status, msg = self.remember(rule="Use tabs")
        self.assertEqual(status, "error")
        self.assertFalse(self.store.exists())


class Cleanliness(Project):
    def test_the_same_words_under_another_parent_bullet_are_not_a_repeat(self):
        self.write("CLAUDE.md", "# demo\n\n- Backend:\n  - Run the linter before pushing.\n- Frontend:\n  - Run the linter before pushing.\n"
                                "- Keep commits small and focused.\n- Keep commits small and focused.\n")
        removed = instructions.drop_repeats(self.dir)
        self.assertEqual([(g[1], g[2]) for g, _ in removed], [(8, "Keep commits small and focused.")])
        self.assertEqual(self.read("CLAUDE.md").count("Run the linter before pushing."), 2)

    def test_same_thing_is_not_added_twice(self):
        self.assertEqual(self.remember(rule="All dates are ISO 8601", why="the US team misread 03/04")[0], "saved")
        self.assertEqual(self.remember(rule="All dates are ISO 8601.", why="again")[0], "duplicate")
        self.assertEqual(len(self.store.load()), 1)

    def test_the_opposite_is_not_mistaken_for_a_repeat(self):
        self.remember(rule="Commit directly to main", why="tiny team")
        status, msg = self.remember(rule="Never commit directly to main", why="we now have reviewers")
        self.assertEqual(status, "related")
        self.assertIn('"r1"', msg)

    def test_related_line_must_be_replaced_or_declared_distinct(self):
        status, msg = self.remember(rule="Use pnpm for installing packages, never npm", why="lockfile")
        self.assertEqual(status, "related")
        self.assertIn("CLAUDE.md:5", msg)
        self.assertFalse(self.store.exists())

    def test_plain_update_rewrites_the_claude_md_line_in_place(self):
        before = self.read("CLAUDE.md").count("\n")
        status, _ = self.remember(rule="Heights are printed with three decimals", why="the survey team needs millimetres",
                                  replaces="CLAUDE.md: Heights are in metres with two decimals.")
        self.assertEqual(status, "saved")
        text = self.read("CLAUDE.md")
        self.assertIn("three decimals", text)
        self.assertNotIn("two decimals", text)
        self.assertEqual(text.count("\n"), before)
        self.assertEqual(self.store.load(), [])  # nothing duplicated into memory
        self.assertIn("two decimals", self.read(".once/history.md"))

    def test_wrong_line_number_never_wipes_an_unrelated_instruction(self):
        before = self.read("CLAUDE.md")
        status, msg = self.remember(rule="Heights are printed with three decimals", why="the survey team needs millimetres",
                                    replaces="CLAUDE.md:3")
        self.assertEqual(status, "error")
        self.assertIn("about something else", msg)
        self.assertIn("CLAUDE.md:8", msg)                      # the line it should have named
        self.assertEqual(self.read("CLAUDE.md"), before)
        status, _ = self.remember(rule="Heights are printed with three decimals", why="the survey team needs millimetres",
                                  replaces="CLAUDE.md:8")
        self.assertEqual(status, "saved")
        self.assertIn("Source is in `src/`.", self.read("CLAUDE.md"))
        self.assertNotIn("two decimals", self.read("CLAUDE.md"))

    def test_guarded_update_moves_the_line_out_of_claude_md(self):
        status, _ = self.remember(rule="Use pnpm for installs, never npm", why="lockfile", replaces="CLAUDE.md:5",
                                  guard={"cmd": "npm install"})
        self.assertEqual(status, "saved")
        self.assertNotIn("Use npm", self.read("CLAUDE.md"))
        self.assertEqual(len(self.store.load()), 1)

    def test_replacing_a_record_keeps_one_entry_and_its_id(self):
        self.remember(rule="Deploy on Fridays", why="release train")
        status, _ = self.remember(rule="Deploy on Tuesdays", why="Friday deploys caused weekend pages", replaces="r1")
        self.assertEqual(status, "saved")
        recs = self.store.load()
        self.assertEqual([(r["id"], r["title"]) for r in recs], [("r1", "Deploy on Tuesdays")])
        self.assertIn("Fridays", self.read(".once/history.md"))

    def test_word_for_word_repeat_is_removed_at_session_start(self):
        self.write("CLAUDE.md", CLAUDE_MD + "- Never run `npm publish`.\n")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(self.read("CLAUDE.md").count("npm publish"), 1)
        self.assertIn("Tidied CLAUDE.md", ctx)

    def test_repeat_under_another_heading_is_reported_not_removed(self):
        self.write("CLAUDE.md", CLAUDE_MD + "\n## Backend\n\n- Never run `npm publish`.\n")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(self.read("CLAUDE.md").count("npm publish"), 2)
        self.assertIn("Repeat: CLAUDE.md line", ctx)

    def test_opposite_lines_are_flagged_with_their_dates(self):
        self.write("CLAUDE.md", CLAUDE_MD + "- Never use npm for installing packages.\n")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Possible contradiction", ctx)

    def test_subagents_are_told_what_holds_everywhere(self):
        self.remember(rule="All dates are ISO 8601", why="the US team misread 03/04")
        self.remember(rule="Throw TideError", why="clean messages", where=["src/api/**"])
        ctx = self.hook("SubagentStart", agent_type="general-purpose")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ISO 8601", ctx)
        self.assertNotIn("TideError", ctx)


class Lifetimes(Project):
    def test_date(self):
        self.assertEqual(lifetime.check(self.dir, "date:2000-01-01")[0], "met")
        self.assertEqual(lifetime.check(self.dir, "date:2999-01-01")[0], "open")

    def test_files(self):
        self.assertEqual(lifetime.check(self.dir, "missing:scripts/test.sh")[0], "open")
        self.assertEqual(lifetime.check(self.dir, "exists:scripts/test.sh")[0], "met")
        self.assertEqual(lifetime.check(self.dir, "lacks:package.json::jest")[0], "met")
        self.assertEqual(lifetime.check(self.dir, "has:package.json::echo ok")[0], "met")

    def test_merged_branch_ends_the_rule(self):
        self.remember(rule="Do not change src/report/b.js", why="Sam is rewriting it", until="merged:rewrite")
        self.commit("memory")
        self.assertEqual(lifetime.check(self.dir, self.store.load()[0]["until"])[0], "open")
        sh(self.dir, "git", "checkout", "-q", "-b", "rewrite")
        self.assertEqual(lifetime.check(self.dir, self.store.load()[0]["until"])[0], "open")  # no work on it yet
        self.write("src/report/b.js", "module.exports = 3;\n")
        self.commit("rewrite")
        sh(self.dir, "git", "checkout", "-q", "main")
        self.assertEqual(lifetime.check(self.dir, self.store.load()[0]["until"])[0], "open")
        sh(self.dir, "git", "merge", "-q", "--no-ff", "rewrite", "-m", "Merge branch 'rewrite'")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Ended: [r1]", ctx)
        self.assertEqual(self.store.load(), [])
        self.assertIn("merged into main", self.read(".once/history.md"))

    def test_condition_already_true_is_refused(self):
        status, _ = self.remember(rule="Keep the shim", why="old clients", until="date:2001-01-01")
        self.assertEqual(status, "error")

    def test_plain_words_wait_for_the_person(self):
        self.remember(rule="Do not touch the exporter", why="it is being replaced", until="the exporter rewrite is finished")
        self.hook("SessionStart", source="startup")
        self.assertEqual(len(self.store.load()), 1)
        ctx = self.hook("UserPromptSubmit", prompt="the exporter rewrite is finished, clean up")
        self.assertIn("once end r1", ctx["hookSpecificOutput"]["additionalContext"])


class Staleness(Project):
    def test_renamed_path_is_repaired_everywhere(self):
        self.remember(rule="Run `scripts/test.sh` before every push", why="CI is slow", distinct=True)
        sh(self.dir, "git", "mv", "scripts/test.sh", "scripts/run-tests.sh")
        self.commit("rename")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("scripts/run-tests.sh", self.read("CLAUDE.md"))
        self.assertNotIn("scripts/test.sh", self.read("CLAUDE.md"))
        self.assertIn("scripts/run-tests.sh", self.store.load()[0]["title"])
        self.assertIn("Repaired CLAUDE.md", ctx)

    def test_deleted_path_and_missing_script_are_reported_not_guessed(self):
        self.write("CLAUDE.md", CLAUDE_MD + "- Run unit tests with `npm run test:unit`.\n")
        sh(self.dir, "git", "rm", "-q", "scripts/test.sh")
        self.commit("drop")
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("`scripts/test.sh` was removed", ctx)
        self.assertIn("no script `test:unit`", ctx)
        self.assertIn("scripts/test.sh", self.read("CLAUDE.md"))  # left for a person to decide

    def test_a_move_that_is_not_committed_yet_is_followed(self):
        self.write("CLAUDE.md", CLAUDE_MD + "- Fixtures live in `tests/unit/`.\n")
        self.write("tests/unit/a.test.js", "1\n")
        self.write("tests/unit/deep/b.test.js", "2\n")
        self.commit("fixtures")
        os.rename(os.path.join(self.dir, "tests/unit"), os.path.join(self.dir, "tests/fast"))        # a plain mv
        os.rename(os.path.join(self.dir, "scripts/test.sh"), os.path.join(self.dir, "scripts/check.sh"))
        self.assertEqual(instructions.stale_paths(self.dir, "see `tests/unit/` and `scripts/test.sh`"),
                         [("tests/unit/", "tests/fast/", "moved in the working tree, not committed yet"),
                          ("scripts/test.sh", "scripts/check.sh", "moved in the working tree, not committed yet")])
        self.hook("SessionStart", source="startup")
        self.assertIn("`tests/fast/`", self.read("CLAUDE.md"))
        self.assertIn("`scripts/check.sh`", self.read("CLAUDE.md"))

    def test_a_file_deleted_but_not_committed_is_not_blamed_on_an_old_commit(self):
        os.remove(os.path.join(self.dir, "scripts/test.sh"))
        (old, new, evidence), = instructions.stale_paths(self.dir, "run `scripts/test.sh`")
        self.assertIsNone(new)
        self.assertIn("the last commit still has it", evidence)

    def test_looking_for_vanished_paths_stops_at_its_budget(self):
        for i in range(30):
            self.write("old/f%d.js" % i, "x\n")
        self.commit("old files")
        sh(self.dir, "git", "rm", "-rq", "old")
        self.commit("gone")
        line = " ".join("`old/f%d.js`" % i for i in range(30))
        instructions.set_budget(0.0001)
        try:
            self.assertLess(len(instructions.stale_paths(self.dir, line)), 30)
        finally:
            instructions.set_budget(None)
        self.assertEqual(len(instructions.stale_paths(self.dir, line)), 30)

    def test_paths_git_never_knew_are_left_alone(self):
        self.assertEqual(instructions.stale_paths(self.dir, "for example `docs/guide.md`"), [])


class Scope(Project):
    def setUp(self):
        Project.setUp(self)
        self.remember(rule="Throw TideError, never a plain Error", why="clean CLI messages", where=["src/api/**"])
        self.remember(rule="Changelog entry for every release", why="support reads it", when=["release"])
        self.remember(rule="All dates are ISO 8601", why="the US team misread 03/04")

    def test_session_start_shows_only_what_holds_everywhere(self):
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ISO 8601", ctx)
        self.assertNotIn("TideError", ctx)
        self.assertNotIn("Changelog", ctx)

    def test_folder_rule_appears_only_in_its_folder(self):
        self.hook("SessionStart", source="startup")
        self.assertEqual(self.tool("Read", file_path="src/report/b.js"), {})
        self.assertEqual(self.tool("Edit", file_path="src/report/b.js", old_string="2", new_string="3"), {})
        got = self.tool("Read", file_path="src/api/a.js")
        self.assertIn("TideError", got["additionalContext"])
        self.assertEqual(self.tool("Read", file_path="src/api/a.js"), {})  # once per session

    def test_first_write_in_scope_is_paused_once(self):
        self.hook("SessionStart", source="startup")
        got = self.tool("Edit", file_path="src/api/a.js", old_string="1", new_string="2")
        self.assertEqual(got["permissionDecision"], "deny")
        self.assertIn("TideError", got["permissionDecisionReason"])
        self.assertEqual(self.tool("Edit", file_path="src/api/a.js", old_string="1", new_string="2"), {})

    def test_task_rule_appears_for_its_task(self):
        self.hook("SessionStart", source="startup")
        self.assertEqual(self.hook("UserPromptSubmit", prompt="rename the helper in b.js"), {})
        ctx = self.hook("UserPromptSubmit", prompt="prepare the release notes")
        self.assertIn("Changelog", ctx["hookSpecificOutput"]["additionalContext"])


class Guards(Project):
    def test_command_guard_matches_the_command_not_lookalikes(self):
        g = guards.build({"cmd": "npm install || npm ci"})
        self.assertTrue(guards.hit_command(g, "cd web && npm install lodash"))
        self.assertTrue(guards.hit_command(g, "CI=1 npm ci"))
        self.assertIsNone(guards.hit_command(g, "pnpm install"))
        self.assertIsNone(guards.hit_command(g, "echo 'npm install'"))
        self.assertIsNone(guards.hit_command(g, "npm run build"))

    def test_examples_are_checked_before_a_guard_is_accepted(self):
        with self.assertRaises(ValueError):
            guards.build({"cmd": "npm install", "block_example": "pnpm install"})
        with self.assertRaises(ValueError):
            guards.build({"cmd": ".*", "regex": True})
        guards.build({"cmd": "npm install", "block_example": "npm install x", "allow_example": "pnpm install x"})

    def test_reminder_then_block(self):
        self.remember(rule="Use pnpm, never npm install", why="lockfile", guard={"cmd": "npm install"}, distinct=True)
        first = self.tool("Bash", command="npm install left-pad")
        self.assertEqual(first["permissionDecision"], "deny")
        self.assertIn("reminder", first["permissionDecisionReason"])
        self.sid = "t2"  # a later session
        second = self.tool("Bash", command="npm install left-pad")
        self.assertIn("blocked for good", second["permissionDecisionReason"])
        self.assertEqual(self.store.load()[0]["guards"][0]["mode"], "block")
        self.assertIn("escalated", self.read(".once/history.md"))
        self.assertEqual(self.tool("Bash", command="pnpm install left-pad"), {})

    def test_written_prohibition_is_watched_then_blocked(self):
        first = self.tool("Edit", file_path="generated/out.js", old_string="x", new_string="y")
        self.assertIn("CLAUDE.md line 7", first["permissionDecisionReason"])
        self.assertEqual(self.store.load(), [])
        second = self.tool("Bash", command="sed -i '' s/x/y/ generated/out.js")
        self.assertIn("blocked for good", second["permissionDecisionReason"])
        rec = self.store.load()[0]
        self.assertEqual((rec["kind"], rec["for"], rec["guards"][0]["mode"]), ("guard", "CLAUDE.md", "block"))
        self.assertEqual(self.tool("Bash", command="cat generated/out.js"), {})  # reading is fine
        self.assertEqual(self.tool("Bash", command="npm publish")["permissionDecision"], "deny")

    def test_guard_records_are_not_repeated_as_reminders(self):
        core.block(self.store, {"file": "CLAUDE.md", "rule": "Never run `npm publish`.", "cmd": "npm publish"})
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("[r1]", ctx)
        self.assertEqual(self.tool("Bash", command="npm publish --tag next")["permissionDecision"], "deny")

    def test_text_guard_stops_only_new_occurrences_in_scope(self):
        status, _ = core.block(self.store, {"rule": "No console.log under src/", "text": "console.log(", "path": "src/**",
                                            "what": "left in again"})
        self.assertEqual(status, "saved")
        self.assertEqual(self.store.load()[0]["where"], ["src/**"])
        self.hook("SessionStart", source="startup")
        self.hook("UserPromptSubmit", prompt="work on src/api/a.js")
        bad = self.tool("Edit", file_path="src/api/a.js", old_string="1", new_string="1; console.log(1)")
        self.assertEqual(bad["permissionDecision"], "deny")
        self.assertEqual(self.tool("Edit", file_path="src/api/a.js", old_string="console.log(1)", new_string="console.log(2)"), {})
        self.assertEqual(self.tool("Write", file_path="scripts/x.js", content="console.log(1)"), {})

    def test_check_fails_a_change_that_breaks_a_guarded_rule(self):
        core.block(self.store, {"rule": "No console.log under src/", "text": "console.log(", "path": "src/**"})
        self.commit("memory")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.cmd_check(self.store, []), 0)
        self.write("src/api/a.js", "console.log('x');\nmodule.exports = 1;\n")
        with redirect_stdout(buf):
            self.assertEqual(cli.cmd_check(self.store, []), 1)
        self.assertIn("src/api/a.js:1", buf.getvalue())


class ShellWrites(Project):
    """A path guard stops a command that changes the path, not one that only names it."""

    def paths(self, command):
        return match.command_paths(self.dir, command)

    def test_only_real_changes_count(self):
        w = lambda c: [p for p, writes in self.paths(c) if writes]
        self.assertEqual(w("git add generated/out.js"), [])
        self.assertEqual(w("pytest generated/"), [])
        self.assertEqual(w("npm run codegen -- --out generated/"), [])
        self.assertEqual(w("cat generated/out.js | wc -l"), [])
        self.assertEqual(w("cp generated/out.js /tmp/x.js"), [])
        self.assertEqual(w("cp src/api/a.js generated/out.js"), ["generated/out.js"])
        self.assertEqual(w("echo x > generated/out.js"), ["generated/out.js"])
        self.assertEqual(w("echo x >> generated/out.js 2>&1"), ["generated/out.js"])
        self.assertEqual(w("rm -f generated/out.js"), ["generated/out.js"])
        self.assertEqual(w("mv generated/out.js generated/old.js"), ["generated/out.js", "generated/old.js"])
        self.assertEqual(w("sed -i '' 's/a/b/' generated/out.js")[-1], "generated/out.js")
        self.assertEqual(w("sed -n 1,5p generated/out.js"), [])
        self.assertEqual(w("git checkout -- generated/out.js"), ["generated/out.js"])
        self.assertEqual(w("npx prettier --write generated/out.js"), ["generated/out.js"])
        self.assertEqual(w("tee generated/out.js < src/api/a.js"), ["generated/out.js"])
        self.assertEqual(w("node -e \"require('fs').writeFileSync('generated/out.js', 'x')\""), ["generated/out.js"])
        self.assertEqual(w("node -e \"console.log(require('./generated/out.js'))\""), [])

    def test_naming_a_protected_path_is_not_stopped_and_never_becomes_a_block(self):
        for command in ("git add generated/out.js", "node generated/out.js", "wc -l generated/out.js", "git add generated/out.js"):
            self.assertNotEqual(self.tool("Bash", command=command).get("permissionDecision"), "deny")
        self.assertEqual(self.tool("Bash", command="echo y >> generated/out.js")["permissionDecision"], "deny")


class WrittenRules(Project):
    """Prohibitions already written in CLAUDE.md are watched as they are worded."""

    LINES = """# rules

- Always use pnpm, never npm.
- Never run `git push --force`.
- Never use `console.log` in src/.
- Do not use `yarn`.
- Never run `npm publish` unless the release manager says so.
- Use npm ci, not npm install.
- Prefer small functions; never nest more than three levels.
- Do not run `rm -rf` on the data folder.
- Never edit files in `dist/`.
- Never use `eval()`.
"""

    def setUp(self):
        Project.setUp(self)
        self.write("CLAUDE.md", self.LINES)

    def watched(self):
        return sorted((w["type"], w["pattern"]) for w in instructions.written_prohibitions(self.dir))

    def test_what_is_read_out_of_the_file(self):
        self.assertEqual(self.watched(), [("cmd", "git push --force"), ("cmd", "npm"), ("cmd", "yarn"), ("path", "dist/"),
                                          ("text", "console.log"), ("text", "eval(")])

    def test_a_tool_named_without_backticks_is_stopped(self):
        self.assertEqual(self.tool("Bash", command="npm install left-pad")["permissionDecision"], "deny")
        self.assertEqual(self.tool("Bash", command="pnpm install left-pad"), {})

    def test_a_flag_is_found_wherever_it_is_put(self):
        for command in ("git push -f origin main", "git push origin main --force", "git push --force"):
            Project.setUp(self); self.write("CLAUDE.md", self.LINES)
            self.assertEqual(self.tool("Bash", command=command).get("permissionDecision"), "deny", command)
        self.assertEqual(self.tool("Bash", command="git push origin main"), {})
        self.assertEqual(self.tool("Bash", command="git push --force-with-lease origin main"), {})

    def test_forbidden_text_is_stopped_only_in_its_folder(self):
        self.assertEqual(self.tool("Write", file_path="src/api/b.js", content="console.log(1)\n")["permissionDecision"], "deny")
        self.assertEqual(self.tool("Write", file_path="scripts/debug.js", content="console.log(1)\n"), {})


class OnceCommand(Project):
    def test_lone_call_is_allowed_and_pointed_at_the_plugin(self):
        got = self.tool("Bash", command="once remember <<'ONCE'\n{\"rule\": \"a; b && c\", \"why\": \"$(x)\"}\nONCE")
        self.assertEqual(got["permissionDecision"], "allow")
        self.assertIn("/bin/once' remember", got["updatedInput"]["command"])

    def test_chained_call_is_sent_back(self):
        for cmd in ("once list; echo hi", "once remember <<'ONCE'\n{}\nONCE\nls", "once why \"$(whoami)\""):
            self.assertEqual(self.tool("Bash", command=cmd)["permissionDecision"], "deny", cmd)

    def test_lifting_a_guard_asks_the_person(self):
        self.assertEqual(self.tool("Bash", command="once guard r1 off")["permissionDecision"], "ask")


class Capture(Project):
    def test_strong_cue_is_followed_up_once_at_stop(self):
        ctx = self.hook("UserPromptSubmit", prompt="fix the header. btw from now on dates are ISO 8601")
        self.assertIn("once remember", ctx["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.hook("Stop")["decision"], "block")
        self.assertEqual(self.hook("Stop"), {})

    def test_saving_or_skipping_settles_it(self):
        self.hook("UserPromptSubmit", prompt="we decided to always use UTC")
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "ONCE_SESSION=t1 sh '/x/bin/once' skip"})
        self.assertEqual(self.hook("Stop"), {})

    def test_plain_task_is_left_alone(self):
        self.assertEqual(self.hook("UserPromptSubmit", prompt="rename heightAt to heightAtHour"), {})
        self.assertEqual(self.hook("Stop"), {})

    def test_asking_for_something_again_is_not_a_complaint(self):
        for prompt in ("Run the tests again!", "Try it again anyway.", "again?"):
            self.assertIsNone(match.cues(prompt)["complaint"], prompt)
        for prompt in ("you edited the generated file again", "Why is it using npm again?", "how many times do I have to say it"):
            self.assertTrue(match.cues(prompt)["complaint"], prompt)

    def test_task_talk_is_pointed_out_but_never_chased(self):
        for prompt in ("This function should never return null", "Use the v1 endpoint for now", "loop until the list is empty"):
            c = match.cues(prompt)
            self.assertIsNone(c["sure"], prompt)
            self.hook("UserPromptSubmit", prompt=prompt)
            self.assertEqual(self.hook("Stop"), {}, prompt)

    def test_a_rule_with_an_end_is_chased(self):
        self.hook("UserPromptSubmit", prompt="Lena said the report format is frozen until the harbour audit is over")
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_a_fact_about_the_project_and_a_passed_on_request_are_noticed(self):
        for prompt in ("Timestamps are UTC in this project, the API converts on the way out.",
                       "Sara asked to keep the old checkout page for the audit",
                       "the security team wants every upload scanned"):
            ctx = self.hook("UserPromptSubmit", prompt=prompt)
            self.assertIn("once remember", ctx["hookSpecificOutput"]["additionalContext"], prompt)
        for prompt in ("Are there any TODOs in this project?", "can you check what the client wants?"):
            self.assertIsNone(match.cues(prompt)["strong"], prompt)

    def test_complaint_points_at_the_rule_and_the_block(self):
        ctx = self.hook("UserPromptSubmit", prompt="you ran npm publish again! I told you never to do that")
        text = ctx["hookSpecificOutput"]["additionalContext"]
        self.assertIn("once block", text)
        self.assertIn("npm publish", text)


class Failures(Project):
    def test_fail_then_fix_becomes_a_lesson_prompt(self):
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"},
                  error="Exit code 1\nError: TIDE_TZ is not set")
        got = self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm run test:ci"})
        self.assertIn("once learn", got["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_lesson_stops_the_failing_command_once_per_session(self):
        core.remember(self.store, {"fails": "npm test", "works": "npm run test:ci", "why": "needs TIDE_TZ"})
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("npm run test:ci", ctx)
        self.assertEqual(self.tool("Bash", command="npm test")["permissionDecision"], "deny")
        self.assertEqual(self.tool("Bash", command="npm test"), {})
        self.assertEqual(self.tool("Bash", command="npm test -- --watch"), {})  # a different command

    def test_command_failing_across_sessions_is_called_out(self):
        for sid in ("a1", "b2"):
            got = self.hook("PostToolUseFailure", session_id=sid, tool_name="Bash",
                            tool_input={"command": "make deploy"}, error="Exit code 2\nmake: *** No rule to make target")
        self.assertIn("failed in 2 sessions", got["hookSpecificOutput"]["additionalContext"])

    def test_an_unrelated_command_that_works_is_not_the_fix(self):
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"},
                  error="Exit code 1\nError: TIDE_TZ is not set")
        for other in ("npm run lint", "npm install", "git status --short && git add -A"):
            self.assertEqual(self.hook("PostToolUse", tool_name="Bash", tool_input={"command": other}), {}, other)
        self.assertEqual(self.store.session(self.sid)["pairs"], [])
        self.assertEqual(self.hook("Stop"), {})
        got = self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "TIDE_TZ=UTC npm test"})
        self.assertIn("`TIDE_TZ=UTC npm test` now worked", got["hookSpecificOutput"]["additionalContext"])

    def test_the_same_failure_in_a_second_session_writes_the_lesson_itself(self):
        err = "Exit code 1\nError: TIDE_TZ is not set"
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"}, error=err)
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm run test:ci"})
        self.assertEqual(self.store.load(), [])                       # one session: still the model's call
        self.sid = "second-session"
        got = self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"}, error=err)
        self.assertIn("written without being asked", got["hookSpecificOutput"]["additionalContext"])
        lesson, = self.store.load()
        self.assertEqual((lesson["kind"], lesson["fails"], lesson["works"]), ("lesson", "npm test", "npm run test:ci"))
        self.assertIn("TIDE_TZ is not set", lesson["why"])
        self.sid = "third-session"
        ctx = self.hook("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("npm run test:ci", ctx)

    def test_a_different_error_the_second_time_writes_nothing(self):
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"},
                  error="Exit code 1\nAssertionError: expected 3, got 4")
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm test -- tides"})
        self.sid = "second-session"
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "npm test"},
                  error="Exit code 1\nTypeError: x is not a function")
        self.assertEqual(self.store.load(), [])

    def test_what_a_command_is_about(self):
        for a, b in (("npm test", "yarn run test:ci"), ("pytest", "python -m pytest -x"),
                     ("scripts/test.sh", "bash scripts/test.sh"), ("make test", "make build && make test")):
            self.assertTrue(match.topic(a) & match.topic(b), (a, b))
        for a, b in (("npm test", "npm run lint"), ("git push", "git pull"), ("make test", "make build")):
            self.assertFalse(match.topic(a) & match.topic(b), (a, b))

    def test_failure_hidden_by_a_pipe_still_becomes_a_lesson_prompt(self):
        # `npm test | tail` exits 0: the shell reports tail, so the failure arrives as a success
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm test 2>&1 | tail -5"},
                  tool_response={"stdout": "> tidepool test\n\nError: TIDE_TZ is not set.", "stderr": ""})
        failures = self.store.session(self.sid)["failures"]
        self.assertEqual([f["cmd"] for f in failures], ["npm test"])
        got = self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm run test:ci 2>&1 | tail -30"},
                        tool_response={"stdout": "# pass 1\n# fail 0", "stderr": ""})
        text = got["hookSpecificOutput"]["additionalContext"]
        self.assertIn("`npm test` failed", text)
        self.assertIn("`npm run test:ci` now worked", text)
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_piped_output_that_passed_is_not_a_failure(self):
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "npm run test:ci | grep -E 'pass|fail'"},
                  tool_response={"stdout": "# pass 4\n# fail 0", "stderr": ""})
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "cat build.log | grep Error"},
                  tool_response={"stdout": "Error: old line in a log", "stderr": ""})
        self.assertEqual(self.store.session(self.sid)["failures"], [])

    def test_lesson_stops_the_failing_command_when_it_is_piped(self):
        core.remember(self.store, {"fails": "npm test", "works": "npm run test:ci", "why": "needs TIDE_TZ"})
        self.assertEqual(self.tool("Bash", command="npm test 2>&1 | tail -20")["permissionDecision"], "deny")

    def test_redirections_do_not_hide_or_invent_anything(self):
        self.assertEqual(match.split_commands("npm test 2>&1 | tail -5"), ["npm test 2>&1", "tail -5"])
        self.assertEqual(match.split_commands("make build &> out.log && echo ok"), ["make build &> out.log", "echo ok"])
        self.assertEqual(match.without_redirects(match.argv("npm test > out.txt 2>&1")), ["npm", "test"])
        core.remember(self.store, {"fails": "npm test", "works": "npm run test:ci", "why": "needs TIDE_TZ"})
        self.assertEqual(self.tool("Bash", command="npm test > out.txt 2>&1")["permissionDecision"], "deny")
        # reading a file with stderr joined is still a read, writing through a redirect is still a write
        self.assertEqual(match.command_paths(self.dir, "cat src/api/a.js 2>&1"), [("src/api/a.js", False)])
        self.assertEqual(match.command_paths(self.dir, "cat src/api/a.js 2>/dev/null"), [("src/api/a.js", False)])
        self.assertEqual(match.command_paths(self.dir, "echo x > src/api/a.js"), [("src/api/a.js", True)])

    def test_probes_are_not_failures(self):
        self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "ls nope"}, error="Exit code 1")
        self.assertEqual(self.store.session(self.sid)["failures"], [])


class Matching(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(match.path_matches("src/api/a.js", ["src/api/**"]))
        self.assertTrue(match.path_matches("src/api/x/a.js", ["src/api"]))
        self.assertTrue(match.path_matches("db/001.sql", ["*.sql"]))
        self.assertFalse(match.path_matches("src/report/b.js", ["src/api/**"]))
        self.assertFalse(match.path_matches("src/apiary/b.js", ["src/api"]))

    def test_shell_splitting(self):
        self.assertEqual(match.split_commands("cd web && npm i; echo 'a && b' | cat"),
                         ["cd web", "npm i", "echo 'a && b'", "cat"])
        self.assertIn("npm ci", match.split_commands("bash -c 'npm ci'"))


class Proof(Project):
    def test_replay_sets_up_two_clean_copies_and_cleans_up(self):
        self.remember(rule="All dates are ISO 8601", why="misread", moment="add a date to the report header")
        self.remember(rule="Deploy on Tuesdays", why="weekend pages")
        self.commit("memory")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.cmd_prove(self.store, ["r1"]), 0)
        text = buf.getvalue()
        base = os.path.join(self.dir, ".once", "local", "prove", "r1")
        self.assertTrue(os.path.isfile(os.path.join(base, "with", "CLAUDE.md")))
        self.assertIn("WITHOUT", text)
        with open(os.path.join(base, "without", ".once", "memory.md")) as f:
            without = f.read()
        self.assertNotIn("ISO 8601", without)   # the rule under test is absent from the copy without it
        self.assertIn("Tuesdays", without)      # everything else is the same in both copies
        with open(os.path.join(base, "with", ".once", "memory.md")) as f:
            self.assertIn("ISO 8601", f.read())
        with open(os.path.join(base, "with", "src", "report", "b.js"), "a") as f:
            f.write("// 2026-12-08\n")
        with redirect_stdout(buf):
            self.assertEqual(cli.cmd_prove(self.store, ["r1", "--finish"]), 0)
        self.assertIn("2026-12-08", buf.getvalue())
        self.assertFalse(os.path.exists(base))


if __name__ == "__main__":
    unittest.main()
