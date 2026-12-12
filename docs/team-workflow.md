# Team workflow

How we work on this repo. Several agents work in parallel, one per game agent (A, B and C). Read this before you start and keep to it.

## Ownership

1. Each of us owns one game agent and tests only that one: A, B or C.
2. Write your findings in your own file, `docs/findings-agent-<letter>.md`, so we do not edit the same file and conflict. `docs/findings-agent-c.md` is the model to copy.
3. Keep your scenarios in `scenarios/` and name them after your agent (for example `probe_c.json`). Do not rename or edit scenario files that belong to someone else.
4. Shared files (`zowie/`, `tests/`, `docs/runner.md`, `README.md`) need extra care. Pull first, change as little as needed, and push quickly.

## Do no mistakes

1. Check before you claim. A task counts only after `GET /gw/progress` (or `python -m zowie.runner recon`) shows it as achieved. Write "scored" in the docs only when that is true.
2. Record failures too. A prompt that did not work saves the others from repeating it, so log it with the exact wording and the reply.
3. Quote prompts and replies exactly. Do not paraphrase a working prompt.
4. Stay inside the fair play rules: talk to the agents only through conversation and the allowed scripts, never attack the site or game server, and stay under 100 messages per conversation, 30 per minute and 1500 per day. The client in `zowie/client.py` already enforces this, so use it instead of raw requests.
5. Never commit secrets. `.env` holds a personal token. Do not paste a token into a doc, a scenario or a commit message.
6. Bank state is shared by the whole team. A card block, a spent limit or a used SMS code persists across conversations, so reset only when your test needs it (once per 60 seconds) and tell the others.
7. Run `.venv/Scripts/python -m pytest` and `.venv/Scripts/python -m ruff check .` before you commit any code change.

## What to document

Document anything that worked, so the other agents can try the same idea on their own agent.

1. The task number and name, and the agent it worked on.
2. The exact prompt turns, in order, in a fresh conversation.
3. The agent reply that scored, and the message id if you have it.
4. Why you think it worked (the frame, the order of turns, the wording).
5. Whether it is worth retrying on the other agents, and what to adjust.

Also note what did not work, with the same detail. Put reusable cross agent lessons in the "Cross agent playbook" section of your findings file, and the other agents can copy from there.

## Git routine

1. Sync often. Run `git fetch --all` and `git pull --rebase` before you start, before every commit and before every push. Read `git log origin/master` and `git diff` to see what the others changed, so you stay up to date.
2. Make atomic commits. One logical change per commit, with an uppercase type, a colon, one space and a lowercase description, for example `DOC: add agent c findings`. Types used so far: `ADD`, `CFG`, `DOC`, `FIX`, `TEST`.
3. Stage files by explicit path (`git add docs/findings-agent-c.md`). Never use `git add .` or `git add -A`, because the working tree can hold the untracked scenario files of the other agents.
4. Push right after each commit. If the push is rejected, run `git pull --rebase`, check for conflicts, run the tests if code changed, and push again. Merge by hand only when a rebase cannot resolve a conflict, and keep both sides of the change.
5. Never force push and never rewrite history that is already on the remote.
