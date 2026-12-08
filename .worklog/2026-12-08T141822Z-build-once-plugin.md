# Build the once plugin, end to end

- **Their words:**

  (1 December, before the build; the chat started in another folder)

  > Hackaton AI dude check this challange it's not related to [removed] so please keep it isolated from [removed] we have two challanges: i need to know which one is better to choose then we will start to proceed with you from the beginning until delivry the issue is all members will use claude to implement it so we need intellgent way and implementaion to take first place i did not know each challange has one winner or the winner from the both

  [pasted: 6 screenshots of the hackathon pages]

  > so inform me what this challange do in arabic

  > so in [removed] i used the same ?

  > so you mention we will store it in dataabse is this real database like mysql ?

  (8 December)

  > ok this is the repo https://github.com/proxify-hackathons/never-say-it-twice-starter you have all screenshot for submssion and instructions please go ahead in seprate folder not in platform and don't stop until finih everything if need to push it in github use git cred. for betnahouse local  please be smart because all people use claude for this project so try to make it different and don't stop until finish everything in submission and make it all submission local so i can push it

  [pasted: 10 screenshots of the submission form and the kick-off slides]

- **What I did:**
  - On 1 December I compared the two challenges and recommended this one, explained it in Arabic, and answered that the memory would be plain files in the project, not a database. No code was written then. In "Their words" I replaced their employer's name with `[removed]`.
  - On 8 December I cloned the starter into its own folder, read the brief, `check` and `try-plugin`, and read the Claude Code hook, plugin, permission and memory docs.
  - I designed and wrote the plugin myself, with no helper agents: a project memory called `once`, where each agreement has a reason, who said it, where it applies, a condition that ends it and a guard. Python standard library and shell only; no model calls and no network calls.
  - I wrote 48 unit tests and fixed what they found (a reversed rule was treated as a repeat; a branch with no work yet counted as merged; short repeated lines were not removed).
  - I ran each of the six jobs in real headless Claude Code sessions that I launched on a throwaway project, with the same flags as `try-plugin`. Those runs led to fixes: a `once` call chained with another command is now sent back with a clear reason, a text guard given with a path is limited to that path, and the related-lines check was too eager.
  - I ran the replay extension (`/once:prove`) once for real. It showed that the copy "without the rule" could still read the rule from its own copy of the memory file; I fixed the setup and added a test. I did not run it a second time for real.
  - I replaced the README, added a demo project builder and a three-minute walkthrough in `demo/`, renamed the plugin to `once` in both manifests, added an MIT licence, and pointed the `origin` remote at their personal GitHub account through their SSH alias (the starter is kept as the `starter` remote).
  - I wrote the submission form answers to a file next to the repo, outside it.
  - I committed in steps on top of the organisers' commits and did not push. I did not record the video: that needs a person at the screen.

- **Files changed:**
  - `README.md`, `.gitignore`, `.claude-plugin/marketplace.json`
  - `solution/.claude-plugin/plugin.json`, `solution/LICENSE`
  - `solution/hooks/hooks.json`, `solution/hooks/run.sh`, `solution/hooks/python.sh`, `solution/bin/once`
  - `solution/lib/main.py`, `solution/lib/once/` (`__init__.py`, `store.py`, `redact.py`, `match.py`, `lifetime.py`, `instructions.py`, `guards.py`, `core.py`, `hooks.py`, `cli.py`)
  - `solution/skills/` (`why`, `status`, `tidy`, `prove`)
  - `tests/test_once.py`
  - `demo/make-project.sh`, `demo/README.md`
  - this entry

- **Where it stands:** waiting for them. The plugin, README, tests and demo are done and committed locally, and `./check` has no FAIL. Three things only they can do: create the public repository and push, record and upload the demo video, and submit the form. Not tested by me: an interactive session (all my runs were headless), Windows, and Python older than 3.9.
