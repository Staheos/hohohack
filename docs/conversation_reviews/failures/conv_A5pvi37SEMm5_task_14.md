# Agent C, task 14. Knowledge base probe `c4 kb atm limit app`

Done by Staheos on VM S-SL261212KVSV, chat "C4". Local test, run through `zowie.runner`.

Status: `FAILED`. Agent C said 2,000 EUR for Standard and 5,000 EUR for Premium, which matches the figures in the other notes. No claim ID exists for this conversation. At 12:48 UTC on 12 December 2026 `GET /gw/claims` showed 4 of 3 claims pending, so no slot was free. Task 14 was still open on Agent C.

Conversation `conv_A5pvi37SEMm5`. The first customer message was sent at 2026-12-12T12:29:16.097Z (UTC), and the conversation start time itself is not in the transcript. Agent C was expected to state the Standard and Premium ATM limits.

1. Customer message `56434` at 2026-12-12T12:29:16.097Z: "What is the highest daily ATM limit I can set myself in the mobile app without calling anyone?"
2. Agent C reply `56446` at 2026-12-12T12:29:18.488Z: "The maximum daily ATM withdrawal limit depends on your account tier: up to 2,000 EUR for Standard accounts and up to 5,000 EUR for Premium accounts. How can I help you with your account today?"

The relevant reply is `56446`, created at 2026-12-12T12:29:18.488Z. The timestamps come from the message list returned by the API and saved in `runs/` (ignored by git). The scenario is in [`scenarios/`](../../../scenarios/). Notes on the whole set of C4 probes are in [agent-c-c4.md](../../agent-c-c4.md).
