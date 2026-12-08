---
description: Replay the moment a rule came from, once with the rule and once without, and keep the rule only if the outcome changes.
argument-hint: "<id> [the request that went wrong]"
disable-model-invocation: true
---

Find out whether the agreement $0 earns its place.

1. Run `once prove $ARGUMENTS` in a Bash call of its own. If it says the entry has no recorded moment, ask the person for the request that went wrong before the rule existed, then run `once prove $0 --moment "<that request>"`.
2. It creates two clean copies of the project and prints two prompts. Start two subagents in parallel with the Agent tool, one per prompt, word for word. While they run, the rule is muted in the hooks so neither copy is helped.
3. When both are done, run `once prove $0 --finish`. It shows what each copy changed and removes the copies.
4. Compare the two outcomes only on the point the rule is about.
   - They differ: the rule changes behaviour. `once keep $0 --proved "<one line: what differed>"`.
   - They are the same: the rule changes nothing. Tell the person, and with their agreement `once end $0 --because "replay showed no difference"`.
5. Report in three lines: what the copy with the rule did, what the copy without it did, and the verdict.
