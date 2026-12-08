# Push with the personal key

**Their words:**

> use push key in betnahouse and nezal

**What I did:**

- I confirmed that the two folders they named use one SSH key through one alias, and that this repo's remote already uses the same key. The key works: it reaches their existing repositories.
- I pushed with it. GitHub refused because the repository does not exist. A push cannot create a repository on GitHub.
- I told them the push key is the right key and is already in use, and that the only missing piece is the empty repository, which has to be created in the browser.

**Files changed:** `.worklog/` (this entry)

**Where it stands:** blocked until the empty public repository exists under the personal account. Then the same push goes through.
