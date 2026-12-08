# Is the video good enough, and how the entry compares

**Their words:**

> ok for video are sure this video will take their attention ? or need to make smart one with emoj and so on ?
>
> second thing is the solution the better solution in github or can make extra work make it attractive and give me the first plave

**What I did:**

- I looked at the other public entries for this challenge on GitHub (about 40) by reading their READMEs. Many have the same building blocks as this one: hooks, no model calls, rules that end on a condition, guards, a replay of a rule with and without. So I told them plainly that this entry is in the strong group but not clearly ahead on features, and that I cannot promise first place.
- Several of the strongest entries show measured results. This one had none, so I wrote `eval/measure.py`: the same prompts in a fresh copy of the demo project, with the plugin and without it, in real headless sessions, with the outcome checked by code. I ran it: 3 runs per side, 84 sessions, plus 18 more while fixing what it found.
- The measurement found a real bug: when Claude named the old line by a wrong line number, the plugin replaced an unrelated line of CLAUDE.md (1 of 3 runs, then 1 of 6). I fixed it: a replacement by line number is refused when the line is about something else, and the message names the line that fits. I added a test. After the fix it passed 8 of 8.
- While comparing I found a second gap: a failed command hidden behind a pipe (`npm test 2>&1 | tail -5` exits 0) was not recorded by the plugin's code, and a lesson's guard did not stop the piped form. I fixed both, fixed how `2>&1` was split, and added tests. 53 tests pass on Python 3.9 and 3.14.
- I put the results in the README as a table, including the two rows that are not wins (one tie, and the bug above with its fix).
- I added a short clip of the block moment at the top of the README (cut from the demo video).
- Video: I told them emoji would not help and what would. I changed one thing: the caption bar now opens with one line saying what the plugin is. The file next to the repo folder is the new render. Still real sessions, waiting cut, captions added.

**Files changed:**

- `solution/lib/once/hooks.py`, `solution/lib/once/guards.py`, `solution/lib/once/match.py`, `solution/lib/once/core.py`
- `tests/test_once.py`
- `eval/measure.py` (new)
- `docs/guard-blocks-second-attempt.gif` (new)
- `README.md`
- `.worklog/` (this entry)
- Outside the repo: the video file and the submission sheet.

**Where it stands:** done and pushed. They upload the video and submit the form.
