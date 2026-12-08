# A livelier video, an honest ranking, and hardening the code

This entry covers several messages in a row. I did not write one entry per reply while this work was going on, so they are together here, in order.

**Their words:**

> dude the video is demo only i think we should add some spiky to it ? like emojs intro and end and make the video creative and make the demo less time for 2 min and other i mentioned is the remaning

> and also evaluate my repo if it will take first place as well

> ok for video i can push it on google drive or must youtube ?

> and what is better

> ok so give me evualtion result first

> still enhance the code until i get first place

**What I did:**

- Video. I rebuilt it as they asked: an intro card with emoji, the demo cut down to 2 minutes, and a closing card that sums up what was shown and the measured results. 2 min 23 s in total. Still two real sessions; only the waiting is cut, and the intro says so.
- Where to host it. I told them YouTube, set to Unlisted: the submission form asks for a YouTube, Vimeo or Loom link, and a Drive link can ask the judges to sign in.
- Evaluation. I had a separate agent judge the repo against the other public entries, without my own opinion in its brief. Its answer, which I passed on as it came: about 6th of the 7 strongest, somewhere between 8th and 14th of about 40, first place unlikely (2 to 3 in 100). It listed five weaknesses and two smaller ones. I did not soften that.
- Then I worked through that list:
  - Written rules were watched too narrowly and a flag in another position got past a guard. Now a command, a path or a piece of text in a folder is picked up from CLAUDE.md, and flags match in any order and spelling.
  - A guard on a path stopped any shell command that named the path, also one that only read it. Now only what changes the path is stopped.
  - A credential on a failed command line (`--password VALUE`, `-u user:pass`) could reach disk, and replacing `.env` values by value could turn an ordinary word inside a rule into `[redacted]`. Both fixed.
  - A path that moved but was not committed yet was not followed. Now it is, also a file renamed and moved at once (matched by content). The search has a time budget so a very large repository cannot hold up a session start.
  - Two nested bullets with the same words under different parents were removed as a repeat. Now they are kept apart.
  - The cue matcher read "Run the tests again!" as a complaint and chased task talk ("should never return null", "for now") at the end of the turn, while missing "Sara asked to keep the old checkout page" and "Timestamps are UTC in this project". It now separates what is surely meant to last (chased once) from what is often the task (pointed out, never chased), and notices stated facts and passed-on requests, but not the same words in a question.
  - A failed `npm test` followed by a working `npm run lint` was paired as a lesson. Now two commands must be about the same thing.
  - New: when the same command fails with the same error in a second session and the working form was seen, the lesson is written without the model deciding anything, and the note says it was written unasked.
- I ran the measurement again on the final code, with the plugin only (the other side does not depend on the code): 18 of 18 over 42 sessions. Every run of both measurements is now in `eval/results/`.
- Tests went from 53 to 73. They pass on Python 3.9 and 3.14, and `./check` passes.
- README: new behaviour, the final column in the results table, a note that three runs is a small sample, three more limits stated plainly, and a link to the video file. The video's closing card now says 73 tests.

**Files changed:**

- `solution/lib/once/hooks.py`, `match.py`, `guards.py`, `core.py`, `redact.py`, `instructions.py`
- `tests/test_once.py`
- `eval/results/` (new: two result files)
- `docs/once-demo.mp4` (new)
- `README.md`
- `.worklog/` (this entry)
- Outside the repo: the video file and the submission sheet.

**Where it stands:** committed and pushed. The measurement runs used their own Claude account (about 140 sessions today in total). Nobody can promise first place; the entry is stronger than the one that was ranked. Left for them: upload the video to YouTube as Unlisted and submit the form before Wednesday 9 December, 09:00 CET.
