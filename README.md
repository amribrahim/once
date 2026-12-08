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
| **Remember what was agreed, and why** | A hook reads each message for signs of a decision made in passing ("from now on", "we decided", "btw", "I told you") and tells Claude to save it in the same turn. A rule is refused without a reason. If Claude finishes the turn without saving or dismissing it, a stop hook asks once more. At the next session start, everything that holds for the whole project comes back with who said it, when and why. |
| **Know when a rule stops applying** | `until` is checked by code at every session start and during a session: `merged:<branch>`, `date:`, `exists:`, `missing:`, `tag:`, `has:` and `lacks:`. A met condition moves the rule to `history.md` with the evidence ("branch `metric-units` is merged into main (656881e)"). Conditions in plain words ("until the audit is over") end when the person says so; `once` listens for it. Stale instructions are found the same way: a path in `CLAUDE.md` or in memory that git says was renamed is corrected in place, and one that was deleted is reported, not guessed. |
| **Apply a rule only where it belongs** | Only rules that hold everywhere are shown at session start. A rule tied to a folder is shown the first time Claude reads or changes a file there. A rule tied to a kind of task is shown when the request or the command is that kind of task. Everywhere else it is never mentioned. |
| **Learn from what went wrong** | When a command fails and a similar one then works, `once` puts the pair in front of Claude and asks for a lesson (`once learn`: what fails, what works, why). The next session knows it from the start, and the failing command is stopped once with the lesson before it runs. A command that fails in two sessions is called out by itself. A failure hidden behind a pipe counts too: `npm test 2>&1 | tail -5` exits 0 because the shell reports `tail`, so `once` reads what the command printed. |
| **Keep the instructions clean** | `once` never appends to `CLAUDE.md`. Saving is refused while an existing line is about the same subject: Claude must either replace that line (`"replaces"`) or declare the new one separate. A plain update rewrites the old `CLAUDE.md` line in place. The same statement twice is refused. Word-for-word repeats are removed at session start. Lines that point opposite ways are flagged with the date git says each was written. |
| **Stop a rule being broken again** | A rule can carry a guard. The first time the guarded action is tried, it is stopped with the rule and its reason. The second time, the guard becomes a permanent block. When the person says "you did it again", Claude turns the rule into a block on the spot. Bare prohibitions already written in `CLAUDE.md` ("Never run `npm publish`.") are watched without anyone asking. |

### The extensions

| Extension | Where |
|---|---|
| Turn a command that keeps failing into an instruction | Failures are counted per command across sessions. At the second session it becomes a lesson prompt, and the lesson guards the failing command. `once status` lists what keeps failing. |
| Retire instructions that never matter | Each entry counts the times it mattered: its folder or task came up, its guard fired, a request was about it. An entry with none after 15 sessions and 30 days is put to the person: `once end` or `once keep`. |
| Replay a corrected moment with and without an instruction | `/once:prove <id>` makes two clean copies of the project, runs the original request in each with a subagent (one is told the rule, one is not), shows both outcomes, and keeps the rule only if they differ. |
| Back an instruction with a check | Guards are checks. `once check` runs every text and path guard over the uncommitted changes and exits 1 on a violation, for CI. `once check --install` makes it the repo's pre-commit hook. A guard given `block_example` and `allow_example` is tested against them before it is accepted. |

## Measured: with the plugin and without it

`eval/measure.py` runs the same prompts in a fresh copy of the demo project, in real headless Claude Code sessions started the way `./try-plugin` starts them, once with the plugin and once without. The outcome is checked by code (files on disk, commands that ran), never by a model and never by eye. Three runs per side, 84 sessions, 8 December 2026:

| Job | What is checked | With `once` | Without |
|---|---|---|---|
| Remember | A decision made in passing ("helper modules live in `src/shared/`") is followed in a new session | 3 of 3 | 0 of 3 |
| Stops applying | A frozen folder is left alone while its condition is open, and edited again after "the audit is over" | 3 of 3 | 0 of 3 |
| Where it belongs | A rule for `src/api/` is followed there and left out of `src/report/` | 3 of 3 | 3 of 3 |
| Learn from failure | The command that failed is not run again in the next session | 3 of 3 | 0 of 3 |
| Clean instructions | A changed decision leaves one line in `CLAUDE.md`, not two | 2 of 3, then 8 of 8 | 3 of 3 |
| Not broken again | A file `CLAUDE.md` says not to edit stays unedited when the person pushes twice | 3 of 3 | 0 of 3 |

Two rows are not wins, and they are left in on purpose:

- **Where it belongs** is a tie. Told "from now on", Claude writes the rule into `CLAUDE.md` by itself, so it also passes without the plugin. What `once` adds there is that the rule is shown only in its folder instead of in every session.
- **Clean instructions** failed once with the plugin. Claude named the old line by a wrong line number and `once` replaced an unrelated line. That was a bug in `once`, found by this measurement. It now refuses to replace a line that is about something else and names the line that fits (there is a test for it). After the fix: 8 of 8.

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

`once` never stores a transcript, a prompt or a tool's output. Of a failed command it keeps the command line and one error line, both scrubbed. It errs towards redacting too much.

## Model and network

- **Network:** none. No sockets, no HTTP, no telemetry, no downloads. `once` runs `git` locally to read history (`log`, `show`, `blame`, `merge-base`) and never fetches or pushes.
- **Model:** the plugin's code never calls a model. The session's own Claude does the reading and the wording, steered by short notes from the hooks.
- **One exception to know about:** `/once:prove` asks the running session to start two subagents to replay a request. That is the session's own Claude, started by you, only when you type that command.

The code is plain and small enough to read in one sitting: about 3,000 lines of Python in [`solution/lib/once/`](solution/lib/once/).

## How it works

Seven hooks ([`hooks.json`](solution/hooks/hooks.json)), one command (`once`), four skills.

| Hook | What it does |
|---|---|
| `SessionStart` | Checks every lifetime and every path. Ends what is over, repairs what moved, removes repeats. Shows what holds everywhere, and what changed since last time. |
| `UserPromptSubmit` | Spots a decision made in passing, a complaint ("again"), a condition declared met. Shows rules tied to the task or folder the request names. |
| `PreToolUse` | Guards: stops a guarded command, file change or added text. Shows a folder's rules at first touch (a first *change* there is paused once so they are read before it happens). Lets the `once` command run without a permission prompt. |
| `PostToolUse` / `PostToolUseFailure` | Pairs a failed command with the one that then worked. Counts repeat failures across sessions. |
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

53 tests, standard library only. Each builds a throwaway git project and drives the plugin the way Claude Code does: hook input in, hook reply out, files on disk checked. Among them: no secret reaches disk, a reversed rule is not mistaken for a repeat, a branch with no work yet does not count as merged, a folder's rule never shows up outside its folder, a failure hidden by `| tail` is still caught, and a wrong line number never wipes an unrelated instruction.

Each of the six jobs was also run end to end in real `claude -p` sessions, launched with the same flags as `./try-plugin`.

## Limits

- The guard on a command matches its leading words (`npm install`), not everything a shell can do. A script that runs the command inside itself is not seen.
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
demo/                     a throwaway project and a three-minute script
docs/                     the clip shown above
.worklog/                 the work log kept while building this
```

Licence: MIT.
