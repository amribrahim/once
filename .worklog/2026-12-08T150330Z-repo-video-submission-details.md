# Repo, demo video and submission details

**Their words:**

> 1- can you create the repo using cred. for betnahouse and push and share with me the link ?
> 2- can you record the video by you self try any way you see it
> 3- give me all details for submission and i will submit it for video just create it and give me the video and i will put it in youtube and submit it

> create github repo with same cred

> in betnahouse golder and nezal

**What I did:**

- I looked for a way to create the GitHub repository with the personal account. The two folders they pointed to push through one SSH key, and an SSH key can push but cannot create a repository. I found no personal token on the machine, and I did not use the other GitHub login that is there because it is not the personal account. So I did not create the repository and I did not push. I told them it needs one click from them on the "new repository" page, and that I push as soon as it exists.
- I recorded the demo video myself. I installed `vhs` (with `ffmpeg` and `ttyd`) through Homebrew and had it drive two real Claude Code sessions on the tidepool demo project in its own headless terminal, started with `./try-plugin`. Nothing from their screen was recorded.
- The first take was not usable: a permission prompt stalled the last step, and Claude went through the generator instead of touching the guarded file, so no block was shown. I changed the two prompts for that step, checked them in a headless session first, and recorded a second take. In it every step happened: the repaired path, the decision caught in passing, the lesson from the failed command, the rule coming back in a new session, the rule ending when its condition was met, the reminder, the permanent block on the second attempt, and the CLAUDE.md line replaced in place.
- I wrote a small script that cuts the waiting out of the recording (10 min 20 s down to 2 min 50 s) and adds a caption bar under the terminal naming each step. The bar says that captions were added and waiting was cut. Nothing else was edited. I checked frames across the result for anything private.
- I changed steps 6 and 7 of `demo/README.md` to the prompts used in the video, so the written walkthrough and the video match.
- I updated their submission sheet (outside the repo) with the video file and what is left for them: create the repository, upload the video, paste the form answers.

**Files changed:**

- `demo/README.md`
- `.worklog/` (this entry)
- Outside the repo: the video file `once-demo.mp4` and `SUBMISSION.md` next to the repo folder.

**Where it stands:** waiting for them. The video is done. The push is blocked until the repository exists under their personal account; the commits are ready locally on `main`. They upload the video and submit the form.
