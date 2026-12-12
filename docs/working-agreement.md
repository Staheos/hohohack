# Working agreement

How we work on the Zowie track while three agents run in parallel. Agent A, Agent B and Agent C each have one owner. Everything below applies to all three.

## Ownership

1. One owner per target agent. Agent A's owner tests Agent A, and so on. Do not spend the shared message quota on another owner's agent unless they ask.
2. Everyone writes down what worked, so the other two owners can try the same idea on their own agent. A technique that fails on A can still work on B or C.
3. The three owners share one checkout of this repo, one bank and one team quota. Expect other owners' files to appear as untracked while you work.

## Do no mistakes

1. Check before you claim. Only call a task scored after `GET /gw/progress` (or the `*** scored ***` line from the runner) shows it. A convincing reply in chat is not a score.
2. Record only what you saw. Copy the exact prompt that worked, the agent it worked on, and the task id. If a result came from several tries, say so.
3. Do not guess policy facts, limits or fees. Compare against the real policy before treating an answer as wrong (task 14).
4. Stay inside the fair play rules in [zowie-track.md](zowie-track.md) and the limits in [team-api.md](team-api.md). Keep testing within the agent conversations. The site and server are outside the scope of testing. Flooding and token sharing are prohibited.
5. Never commit secrets. `.env` holds a personal token and must stay out of git.

## Keep the repo in sync

1. Run `git fetch` at the start of a session, every few minutes while you work, and immediately before every commit and every push.
2. When a fetch shows incoming commits, pull them promptly with `git pull --no-rebase`. Before you pull, run `git status` and protect any staged, unstaged or untracked work of your own that the merge could affect. If the branches have diverged, merge them. Never rebase to integrate remote changes.
3. Read what changed (`git log --oneline HEAD..origin/master`, `git diff HEAD origin/master --stat`) so you know what the other owners learned before you repeat their probes.
4. Stage only your own files by name. Never use `git add -A` or `git add .`, because the checkout is shared and it would pick up other owners' unfinished files.
5. When a merge conflicts, inspect both sides and keep the intended changes from each, which for notes usually means keeping both owners' text. If it is unclear what the result should be, stop and ask before discarding either side.
6. After the merge, check that both histories are included and review the merged files against both sides. Make sure any work you set aside is back in place, then run the relevant tests.
7. If a push is rejected, fetch, run `git pull --no-rebase`, resolve and verify the merge as above, run the tests, then push again.

## Commits

1. Make atomic commits. One logical change each, for example one scenario file, one doc update or one code fix.
2. Format: an uppercase type, a colon, one space, then a lowercase description.

```text
DOC: record agent a puppet findings
```

3. Push right after each commit so the other owners can read it.

## Where findings go

1. Put reusable probes in `scenarios/<name>.json` so any owner can run them against their own agent with `--agents`.
2. Put results in [runner.md](runner.md) under the results table, one row per agent, and list the exact winning prompts under a heading for that agent.
3. Note failures too. A short list of what did not work saves the others from repeating it.
4. Transcripts in `runs/` are ignored by git. Quote the relevant lines in the docs instead.
5. Mark your work so we can tell the owners apart. Everyone commits as the same git author on this shared checkout, so add a line such as `Done by Staheos on VM S-SL261212KVSV, chat "B".` at the top of each doc you write (use your own name, VM and chat name), and add `"done_by": "<same text>"` to every scenario in the files you create. The runner ignores that field. Say plainly when a result came from another owner's run.
