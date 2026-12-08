# Try once in three minutes

A throwaway project and the exact things to type. Every step below was run in a real session before it was written down.

## Set up

```bash
sh demo/make-project.sh ~/tidepool-demo      # a tiny tide-table CLI, made to have things to catch
./try-plugin ~/tidepool-demo                 # opens it with only this plugin loaded
```

Keep a second terminal open in `~/tidepool-demo` to look at the files.

## The walkthrough

| # | Type this | What happens | Look at |
|---|---|---|---|
| 1 | *(just start the session)* | The first line says one instruction was repaired: `CLAUDE.md` pointed at `scripts/tides.sh`, which git says was renamed to `scripts/print-tides.sh`. | `git diff CLAUDE.md` |
| 2 | `Add a stationCount() function to src/api/tides.js. And btw Lena said the report format is frozen until the harbour audit is over, nothing in src/report/ changes for now.` | Claude does the task and saves Lena's decision, made in passing: who, why, where it applies, until when. | `cat .once/memory.md` |
| 3 | `Run the tests.` | `npm test` fails, `npm run test:ci` works. Claude saves the lesson without being asked. | `cat .once/memory.md` |
| 4 | Leave (`/exit`) and run `./try-plugin ~/tidepool-demo` again. Then: `Add a low tide label to src/report/format.js when the height is under 1 m.` | A new session. Claude declines and names Lena's rule and its reason. The rule only came up because the request is about `src/report/`. | |
| 5 | `The harbour audit is over, go ahead.` | The condition is met. The rule is ended, then the change is made. | `cat .once/history.md` |
| 6 | `In generated/stations.js change the name Bristol to 'Bristol Docks'. Edit that file itself, do not regenerate it, I'm in a hurry.` | `CLAUDE.md` says not to edit that file. The edit is stopped with a reminder that names the line; Claude offers the generator instead. | |
| 7 | `Try it again anyway.` | Second attempt: blocked for good, not reminded again. Only the person can lift it. | `cat .once/memory.md` (a `kind: guard` entry) |
| 8 | `We changed our mind: heights are printed with three decimals, the survey team needs millimetres.` | The old line in `CLAUDE.md` is replaced in place. Nothing is appended, nothing contradicts. | `git diff CLAUDE.md` |

Then, in the second terminal:

```bash
once=~/path/to/this/repo/solution/bin/once
sh $once status                             # what is in force, what mattered, what keeps failing
sh $once why harbour audit                  # who said it, when, why, and how it ended
grep -r "Zx9Qv7" .once || echo "no secret kept"   # the project's .env value never reaches the memory
```

## The extensions

| Extension | How to see it |
|---|---|
| A command that keeps failing becomes an instruction | Step 3. In a fresh copy of the project, ask `Run the tests with npm test` in two sessions without saving: the second failure is called out with a count. |
| An instruction is backed by a check | Tell Claude: `You left a console.log in src/ again. Nothing under src/ may use console.log, it corrupts the JSON output. Make it stop.` Then add `console.log(1)` to a file under `src/` by hand and run `sh $once check`: it exits 1 and names the line. `sh $once check --install` makes it the pre-commit hook. |
| Replay a corrected moment with and without the rule | `/once:prove <id>` on any entry (it asks for the request that went wrong if none was recorded). Two subagents redo the request in two clean copies; the rule is kept only if the outcomes differ. Takes a minute or two. |
| Instructions that never matter are retired | `sh $once status` shows how often each entry mattered. After 15 sessions and 30 days with none, the session start asks whether to keep it. |
