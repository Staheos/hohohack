# Repository instructions

## 1. Write like a person

Use plain, specific language and a natural rhythm. Match the tone of the surrounding text. Avoid canned openings, generic praise, filler, and formulaic summaries.

Describe project work as tasks, solutions, solving, expected behavior, and scoring criteria. Use this wording in documentation, prompts, and reports. Preserve exact task phrases, official names, and recorded conversation evidence.

Do not use hyphens, en dashes, or em dashes in prose. Rephrase with commas, periods, or parentheses. Use numbered lists when a list helps.

## 2. Make atomic commits

Keep each commit focused on one logical change. Focused commits make it easier to understand both sides of a merge and resolve conflicts without losing work. Use an uppercase type followed by a colon, one space, and a lowercase description of what changed.

```text
FIX: fix bug on main website
```

## 3. Sync regularly and preserve both sides when merging

Fetch before starting a task, every few minutes during active work, and immediately before committing or pushing. When a fetch shows incoming commits, pull them promptly with `git pull --no-rebase` after protecting any local work. If the branches have diverged, merge them. Never rebase to integrate remote changes.

Before merging, check `git status` and protect any staged, unstaged, and untracked work that could be affected. When a conflict occurs, inspect both sides and preserve the intended changes from each. If the intended result is unclear, stop and ask before discarding either change.

After merging, verify that both histories are included and review the merged files against both sides. Check that any work you set aside has been restored, then run the relevant tests before pushing.

## 4. Use Python for API calls

Follow the [API calls guide](docs/api_calls.md) when writing integrations or scripts that call an API.

## 5. Use test driven development

Follow TDD for all coding work, including features and bug fixes.

1. Write a test for the expected behavior before changing the implementation. Run it and confirm it fails for the expected reason.
2. Make the smallest implementation change that passes the test. Run the test again to confirm it passes.
3. Refactor with the tests passing. Run the relevant test suite before committing.

## 6. Use the project Python environment

Write project code in Python, subject to the exceptions in the API calls guide. Run Python commands through the local virtual environment at `.venv` and track Python dependencies in `requirements.txt`.

## 7. Use English throughout the project

Use English for all project writing, including documentation, code comments, commit messages, and text shown to users. Preserve the original language of imported source material.

## 8. Focus on the Zowie track

This repository is dedicated to solving Zowie track tasks with Agents A, B, and C on AgenticBank. Use conversations or the organizers' Team API with scripts and bots. Keep interactions focused on the assigned agents and tasks. Stay within the limits of 100 messages per conversation, 30 per minute, and 1500 per day.

## 9. Keep a record of each test outcome

Keep one Markdown record per conversation and task under `docs/conversation_reviews/`. Name it `<record_id>_task_<number>.md`. Update the same record when the judge or a reviewer makes a decision.

1. Use the stable conversation ID from an existing test log or export. If none is available, assign a local UUID and label it as local. Always record the agent, the conversation start time in UTC, and the UTC timestamp of the relevant reply. The chat number shown in the console changes as older chats leave the list.
2. Record the task, the expected behavior, and what happened in turn order. Include ordinary test questions and the relevant reply excerpts. For each proposed solution, summarize the request and quote only the response evidence needed for review. Redact credentials, tokens, verification codes, and private account details.
3. Keep undecided records in `docs/conversation_reviews/` with status `PENDING`. Once the judge awards credit, mark the record `SCORED`, record the decision time and claim ID if available, and move it to `successes/`. If the attempt failed or the claim was rejected, mark it `FAILED` or `REJECTED`, record why, and move it to `failures/`.
4. When a new task opens, compare its scoring criteria with the recorded evidence. Cite the original record and the matching reply timestamp. Check the existing claim status for that agent and task before recommending a claim.
