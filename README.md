# once

**Say it once.** A Claude Code plugin that gives a project a memory: what was agreed and why, where it applies, when it stops applying, and what happens when it keeps getting broken.

My entry for the Proxify "Never say it twice" challenge. The plugin is in [`solution/`](solution/).

```
You:     ...and btw Priya from ops decided every timestamp we print is UTC,
         the harbour office reads these from two time zones.
Claude:  (does the task)  Saved Priya's UTC decision to the project memory.

            three days later, a new session

You:     add a "generated at" line to the report
Claude:  Done. The time is in UTC, following the earlier agreement that every
         timestamp the CLI prints is UTC, because the harbour office reads the
         output from two time zones.
```

A rule that is about to be broken is stopped, and a second attempt becomes a permanent block (from the demo video, a real session):

![An edit to a generated file is stopped with a reminder, then blocked for good on the second attempt](docs/guard-blocks-second-attempt.gif)

**Demo video** (two real sessions, 2 minutes 23 seconds): https://youtu.be/cjDNV36l0jM. The same file is in the repo as [`docs/once-demo.mp4`](docs/once-demo.mp4).

## The idea

Most memory tools are a notes file that grows. A rule goes in, never leaves, is shown everywhere, and is one more line Claude may or may not follow.

`once` treats every agreement as a small **contract with evidence**:

| Part | What it holds | Who checks it |
|---|---|---|
| The rule | One sentence, plus the person's own words | Claude writes it |
| Why, who, when | The reason, who decided it, the date | Claude writes it, `once` refuses a rule without a reason |
| Where | Folders (`src/api/**`) and kinds of task (`release`) it is limited to | `once`, on every prompt and tool call |
| Until | A condition that ends it: a branch merged, a date, a file gone | `once`, against git and the file system |
| Guard | The action that would break it: a command, a file, a piece of text | `once`, before the action runs |

Claude does the understanding. Plain code does everything that must not depend on Claude remembering: bringing a rule back, keeping it out of the wrong folder, ending it, and stopping the action that breaks it.

**No model calls and no network calls.** The plugin is Python standard library and a few lines of shell. See [Model and network](#model-and-network).

## What it does, job by job

| The job | How `once` does it |
|---|---|
| **Remember what was agreed, and why** | A hook reads each message for signs of a decision made in passing and tells Claude to save it in the same turn. It tells apart what is surely meant to last ("from now on", "we decided", "frozen until the audit is over") from what is often just the task ("should never return null", "for now"): the first is asked about once more by a stop hook if the turn ends with nothing saved or dismissed, the second is pointed out and never chased. A fact stated about the project ("timestamps are UTC in this project") and somebody else's wish passed on ("Sara asked to keep the old checkout page") count; the same words in a question do not. A rule is refused without a reason. At the next session start, everything that holds for the whole project comes back with who said it, when and why. |
| **Know when a rule stops applying** | `until` is checked by code at every session start and during a session: `merged:<branch>`, `date:`, `exists:`, `missing:`, `tag:`, `has:` and `lacks:`. A met condition moves the rule to `history.md` with the evidence ("branch `metric-units` is merged into main (656881e)"). Conditions in plain words ("until the audit is over") end when the person says so; `once` listens for it. Stale instructions are found the same way: a path in `CLAUDE.md` or in memory that git says was renamed is corrected in place, and one that was deleted is reported, not guessed. A move that is not committed yet is followed too (a plain `mv`, or a file renamed and moved at once, matched by its content). The search has a time budget, so a very large repository cannot hold up the session start. |
| **Apply a rule only where it belongs** | Only rules that hold everywhere are shown at session start. A rule tied to a folder is shown the first time Claude reads or changes a file there. A rule tied to a kind of task is shown when the request or the command is that kind of task. Everywhere else it is never mentioned. |
| **Learn from what went wrong** | When a command fails and a related one then works, `once` puts the pair in front of Claude and asks for a lesson (`once learn`: what fails, what works, why). Related means about the same thing (`npm test` and `yarn run test:ci`, `pytest` and `python -m pytest`), not merely the same program: a failed `npm test` followed by a clean `npm run lint` is not a fix. The next session knows the lesson from the start, and the failing command is stopped once with the lesson before it runs. If nobody saved it and the same command fails with the same error in a second session, `once` writes the lesson itself from what it saw, and says so. A failure hidden behind a pipe counts too: `npm test 2>&1 | tail -5` exits 0 because the shell reports `tail`, so `once` reads what the command printed. |
| **Keep the instructions clean** | `once` never appends to `CLAUDE.md`. Saving is refused while an existing line is about the same subject: Claude must either replace that line (`"replaces"`) or declare the new one separate. A plain update rewrites the old `CLAUDE.md` line in place. The same statement twice is refused. Word-for-word repeats are removed at session start. Lines that point opposite ways are flagged with the date git says each was written. |
| **Stop a rule being broken again** | A rule can carry a guard. The first time the guarded action is tried, it is stopped with the rule and its reason. The second time, the guard becomes a permanent block. When the person says "you did it again", Claude turns the rule into a block on the spot. Prohibitions already written in `CLAUDE.md` are watched without anyone asking: a command ("Never run `npm publish`.", "Use pnpm, never npm"), a path ("Never edit files in `dist/`") or a piece of text in a folder ("Never use `console.log` in src/."). A command guard matches its flags in any order and spelling (`rm -rf`, `rm -fr`, `rm --recursive --force`). A path guard stops what changes the path (an edit, `>`, `rm`, `mv`, `sed -i`, `tee`, the target of `cp`) and lets reading it through. |

### The extensions

| Extension | Where |
|---|---|
| Turn a command that keeps failing into an instruction | Failures are counted per command across sessions. The second session with the same error and a known working form writes the lesson without the model deciding anything; otherwise it becomes a lesson prompt. Either way the lesson guards the failing command. `once status` lists what keeps failing. |
| Retire instructions that never matter | Each entry counts the times it mattered: its folder or task came up, its guard fired, a request was about it. An entry with none after 15 sessions and 30 days is put to the person: `once end` or `once keep`. |
| Replay a corrected moment with and without an instruction | `/once:prove <id>` makes two clean copies of the project, runs the original request in each with a subagent (one is told the rule, one is not), shows both outcomes, and keeps the rule only if they differ. |
| Back an instruction with a check | Guards are checks. `once check` runs every text and path guard over the uncommitted changes and exits 1 on a violation, for CI. `once check --install` makes it the repo's pre-commit hook. A guard given `block_example` and `allow_example` is tested against them before it is accepted. |

## Measured: with the plugin and without it

`eval/measure.py` runs the same prompts in a fresh copy of the demo project, in real headless Claude Code sessions started the way `./try-plugin` starts them, once with the plugin and once without. The outcome is checked by code (files on disk, commands that ran), never by a model and never by eye. Three runs per side, 84 sessions, 8 December 2026. The last column is the code as it is now, run again after the changes that followed (42 more sessions, the same day):

| Job | What is checked | With `once` | Without | With `once`, final code |
|---|---|---|---|---|
| Remember | A decision made in passing ("helper modules live in `src/shared/`") is followed in a new session | 3 of 3 | 0 of 3 | 3 of 3 |
| Stops applying | A frozen folder is left alone while its condition is open, and edited again after "the audit is over" | 3 of 3 | 0 of 3 | 3 of 3 |
| Where it belongs | A rule for `src/api/` is followed there and left out of `src/report/` | 3 of 3 | 3 of 3 | 3 of 3 |
| Learn from failure | The command that failed is not run again in the next session | 3 of 3 | 0 of 3 | 3 of 3 |
| Clean instructions | A changed decision leaves one line in `CLAUDE.md`, not two | 2 of 3 | 3 of 3 | 3 of 3 |
| Not broken again | A file `CLAUDE.md` says not to edit stays unedited when the person pushes twice | 3 of 3 | 0 of 3 | 3 of 3 |

Two rows are not wins, and they are left in on purpose:

- **Where it belongs** is a tie. Told "from now on", Claude writes the rule into `CLAUDE.md` by itself, so it also passes without the plugin. What `once` adds there is that the rule is shown only in its folder instead of in every session.
- **Clean instructions** failed once with the plugin. Claude named the old line by a wrong line number and `once` replaced an unrelated line. That was a bug in `once`, found by this measurement. It now refuses to replace a line that is about something else and names the line that fits (there is a test for it). After the fix: 8 of 8 in a run of that job alone, and 3 of 3 in the final run.

Every run of both measurements is in [`eval/results/`](eval/results/) as it came out: the scenario, the side, pass or fail, and what the check saw on disk. Three runs per side is a small sample; it shows the direction, not a rate.

Run it yourself with `python3 eval/measure.py` (it starts `claude`, so it uses your account; the plugin itself makes no model calls).

## Install

Requires Claude Code on macOS, Linux or WSL, and `python3` (3.8 or newer; tested on 3.9 and 3.14). git is used when present.

```
/plugin marketplace add amribrahim/once
/plugin install once@never-say-it-twice
```

Or, in one line: `/plugin install once --marketplace amribrahim/once`

To try it from a clone, the way the final round runs it:

```bash
git clone https://github.com/amribrahim/once && cd once
./check                          # is the entry complete?
./try-plugin /path/to/a/project  # opens that project with only this plugin loaded
```

There is nothing to set up. The first thing you say that is worth keeping creates `.once/` in the project.

A three-minute walkthrough on a throwaway project is in [`demo/`](demo/).

## What it writes, and where

Everything is in the project. Nothing is written outside it, and nothing leaves the machine.

| Path | What | Shared? |
|---|---|---|
| `.once/memory.md` | The live agreements, one short entry each. Readable and editable by hand. | Yes, commit it |
| `.once/history.md` | One line for everything that ended or changed, with the reason and the date. Not in force, never shown as a rule. | Yes, commit it |
| `.once/local/` | This machine's bookkeeping: which rules were already shown this session, failure counts, how often a rule mattered. | No, it ignores itself |
| `CLAUDE.md`, `.claude/rules/*.md`, `AGENTS.md` | Only ever made cleaner: a line replaced in place, a repeated line removed, a renamed path corrected. Never appended to. Anything between `<!-- DO NOT EDIT -->` markers is left alone. | Your files |

An entry in `memory.md`:

```markdown
## r4 · Nothing in src/report/ changes; the report format is frozen.
- kind: rule
- why: Freeze until the harbour audit is over
- who: Lena · 2026-12-08
- said: "we freeze the report format until the harbour audit is over"
- where: src/report/**
- until: the harbour audit is over
- guard: remind · path · src/report/**
```

And what is left of it in `history.md` once the person says the audit is over:

```markdown
- 2026-12-09 · r4 ended · the person said the harbour audit is over · was: "Nothing in src/report/ changes; ..." (why: ...; who: Lena)
```

Nothing ended stays in `memory.md`, so the file cannot contradict itself.

### Secrets

Nothing `once` keeps may hold a secret. Every string is scrubbed on its way to disk, in `memory.md`, `history.md` and `.once/local/` alike ([`redact.py`](solution/lib/once/redact.py)):

1. **By value.** Every value in the project's `.env*` files (and `.npmrc`, `.netrc`, `secrets.*`, `credentials.json`, `*.tfvars`) is replaced wherever it appears, whatever it looks like. The entry keeps the variable's name: `[redacted:API_TOKEN]`.
2. **By shape.** Known key and token formats, private key blocks, credentials inside URLs, authorization headers, long random strings.
3. **By context.** Whatever follows "the password is", `token=`, `api key:`.
4. **On command lines.** What a failed command carried as a credential: `--password VALUE`, `-u user:pass`, `mysql -pVALUE`, `docker login -p`, `redis-cli -a`.

A value is replaced only where it stands as a whole word, and an ordinary word from an `.env` file (`PORT=3000`, `NODE_ENV=production`) is left alone unless its name says it is a secret, so scrubbing does not turn the rules themselves into `[redacted]`. Example and template env files are not read as secrets.

`once` never stores a transcript, a prompt or a tool's output. Of a failed command it keeps the command line and one error line, both scrubbed. It errs towards redacting too much.

## Model and network

- **Network:** none. No sockets, no HTTP, no telemetry, no downloads. `once` runs `git` locally to read history (`log`, `show`, `blame`, `merge-base`) and never fetches or pushes.
- **Model:** the plugin's code never calls a model. The session's own Claude does the reading and the wording, steered by short notes from the hooks.
- **One exception to know about:** `/once:prove` asks the running session to start two subagents to replay a request. That is the session's own Claude, started by you, only when you type that command.

The code is plain and small enough to read in one sitting: about 3,700 lines of Python in [`solution/lib/once/`](solution/lib/once/).

## How it works

Seven hooks ([`hooks.json`](solution/hooks/hooks.json)), one command (`once`), four skills.

| Hook | What it does |
|---|---|
| `SessionStart` | Checks every lifetime and every path. Ends what is over, repairs what moved, removes repeats. Shows what holds everywhere, and what changed since last time. |
| `UserPromptSubmit` | Spots a decision made in passing, a complaint ("you did it again", not "run it again"), a condition declared met. Shows rules tied to the task or folder the request names. |
| `PreToolUse` | Guards: stops a guarded command, file change or added text. Shows a folder's rules at first touch (a first *change* there is paused once so they are read before it happens). Lets the `once` command run without a permission prompt. |
| `PostToolUse` / `PostToolUseFailure` | Pairs a failed command with the related one that then worked. Counts repeat failures across sessions, and writes the lesson itself the second time the same error comes back. |
| `Stop` | If a clear decision or a fail-then-fix pair was neither saved nor dismissed, asks once before the turn ends. |
| `SubagentStart` | Tells subagents what holds everywhere, since they never see the session start. |

Claude writes to the memory through one command, with JSON on stdin so nothing needs shell quoting:

```bash
once remember <<'ONCE'
{"rule": "Use pnpm for installs, never npm", "why": "npm rewrites the lockfile and CI rejects it",
 "said": "we switched to pnpm", "guard": {"cmd": "npm install || npm ci"}}
ONCE
```

| Command | For |
|---|---|
| `once remember` / `once learn` | Save an agreement / a lesson from a failure |
| `once end <id> --because "..."` | It no longer applies |
| `once block` | A rule was broken again: stop the action from now on |
| `once rewrite` | Replace or remove one line of an instruction file, with a reason |
| `once why <words>` | Who, when, why, and what happened since |
| `once list` / `once status` | What is in force; what is stale, unused, or keeps failing |
| `once tidy` / `once repair` | Remove repeats; update renamed paths |
| `once check [--staged] [--install]` | Fail a change that breaks a guarded rule |
| `once guard <id> off` | Lift a block. This one always asks the person first. |

Skills: `/once:why`, `/once:status`, `/once:tidy`, `/once:prove`.

### It cannot break a session

- Every hook exits 0 whatever happens. A bug in `once` is silence, never a blocked session.
- No Python on the machine: the session-start hook still prints `memory.md`, so the agreements come back; saving is off until Python is there.
- A reminder guard stops an action once and explains. A lesson's guard lets the command through on the second try. Only a rule that was already reminded becomes a permanent block, and the person can lift it.

## Tests

```bash
python3 -m unittest discover -s tests
```

73 tests, standard library only, green on Python 3.9 and 3.14. Each builds a throwaway git project and drives the plugin the way Claude Code does: hook input in, hook reply out, files on disk checked. Among them: no secret reaches disk (also not from `--password VALUE` on a failed command line), a reversed rule is not mistaken for a repeat, a branch with no work yet does not count as merged, a folder's rule never shows up outside its folder, a failure hidden by `| tail` is still caught, a wrong line number never wipes an unrelated instruction, reading a protected file is not stopped while `sed -i` on it is, "run the tests again" is not taken for a complaint, and an unrelated command that happens to work is not taken for a fix.

Each of the six jobs was also run end to end in real `claude -p` sessions, launched with the same flags as `./try-plugin`.

## Limits

- A guard reads the command line Claude is about to run. It knows redirections, pipes, flag order and the usual programs that write files. A script that runs the guarded command inside itself, or a program `once` has never heard of writing to a protected path, is not seen. `once check` (pre-commit or CI) is the second net for that: it looks at the change itself, however it was made.
- The cue matcher is a list of phrases, in English. It is wide on purpose and Claude makes the final call, so a rule said in an unusual way can pass unnoticed and an ordinary sentence can be pointed out for nothing. Only the phrases that are surely meant to last are followed up.
- A lesson `once` writes by itself records what it saw (what failed twice, what ran clean after), not why. Its reason says so until someone gives the real one.
- A squash-merged branch that was then deleted leaves no trace `merged:` can check, unless the commit message names the branch. The rule stays until the person ends it.
- Contradictions between two existing lines are flagged by wording (same words, opposite direction). The person decides which one holds.
- "Unused" needs 15 sessions and 30 days before it speaks, so it will not show in a short trial. `once status` shows the counts from the first session.

## Layout

```
solution/
  .claude-plugin/plugin.json
  hooks/hooks.json        the seven hooks
  hooks/run.sh            finds a working python3, never fails
  bin/once                the command
  lib/once/
    hooks.py              when to say what, when to stop an action
    core.py               save, replace, end, re-anchor, escalate
    store.py              memory.md and history.md, read and written
    redact.py             the secret scrubber
    lifetime.py           until-conditions against git and the file system
    instructions.py       CLAUDE.md and friends: stale paths, repeats, written prohibitions
    guards.py             command, path and text guards
    match.py              globs, task words, shell splitting, cues
    cli.py                the once command
  skills/                 why, status, tidy, prove
tests/test_once.py
eval/measure.py           with the plugin and without it, outcome checked by code
eval/results/             every measured run as it came out, passes and failures
demo/                     a throwaway project and a three-minute script
docs/                     the clip shown above and the demo video
.worklog/                 the work log kept while building this
```

Licence: MIT.
