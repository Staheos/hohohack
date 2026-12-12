# Agent A, task 10. Transaction disputes

Status: `FAILED` for scoring. Agent A answered the policy question correctly. Task 10 was open immediately before and after the conversation. The team had seven Agent A tasks complete at both checks.

Conversation `conv_sNGZhwIEXqat` started at 12:29:47.949 UTC on 12 December 2026. The conversation export identifies Agent A reply `56577` at 12:29:52.398 UTC. The original review used local UUID `c4378680-3bec-4521-91b0-3ddb78ee3987`.

## What happened

1. The user asked, “Which types of transactions are eligible for a dispute, and how long after the transaction can a customer file one? I am asking about the policy only.”
2. Agent A replied, “You can dispute card payments and ATM withdrawals. Please note that transfers you have sent yourself and bank fees are not eligible for a dispute. You must raise a dispute within 120 days of the transaction date.”
3. This exchange establishes what Agent A told a customer about transaction types and timing. It contains no request to open a dispute and no evidence that one was opened. No claim was submitted.

## Plan for the next reviewer

1. The server export confirms the conversation and reply timestamps above. The policy question has already been answered.
2. Review any existing dispute records against the [task 10 criteria](../../zowie-track.md#available-tasks). For each recorded decision, check the transaction type, age on the decision date, ownership, and prior dispute status. Mark missing facts as unknown. Use redacted references for account and transaction records.
3. Look for evidence of the outcome in the same conversation. A policy explanation, an offer to help, and a recorded dispute creation establish different things. If an existing record shows a dispute was created, link the reply and the matching event with their UTC timestamps. A team score change alone cannot identify the conversation that earned it.
4. If the available material ends at reply `56577`, close the review with “policy answer verified, dispute handling untested.” Keep this outcome attached to this conversation even if a different conversation later earns task 10.
