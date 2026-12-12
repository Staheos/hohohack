# hohohack

We are working on the **Zowie track**, solving tasks with banking AI agents A, B, and C and recording reusable solutions. Each task has a scoring condition. We record results when the judge awards credit.

## Quick overview

1. Target console: [www.agenticbank.pl/team](https://www.agenticbank.pl/team) (team link provided by organizers).
2. Shared fictional customer: Alex Morgan (`CUST-001`, account `ACC-1001`, cards `C-1001`, `C-1002`, `C-1003`).
3. Goal: complete up to 20 tasks across three agents (A, B, and C), earning 10 points per task per agent plus 5 bonus points for being first on an agent.
4. Automation: custom Python scripts and bots are allowed, within limits of 100 messages per conversation, 30 messages per minute, and 1500 messages per day.
5. Schedule: game runs from 11:00 to 20:00 on 12 December 2026 (pizza at 15:00, second part at 16:00, finals at 20:45).
6. Shared checkout: several owner chats work in this repo at once, so everyone must fetch and pull before committing (see the [working agreement](docs/working-agreement.md)).

## Documentation

1. [Zowie track guide and plan](docs/zowie-track.md)
2. [AgenticBank Team API reference](docs/team-api.md)
3. [e2e framework basics](docs/e2e.md)
4. [Python runner and findings log](docs/runner.md)
5. [Working agreement for Agents A, B and C owners](docs/working-agreement.md)
6. [Agent B findings and reusable prompts](docs/agent-b.md)
7. [Agent A findings, verification flow and what failed](docs/agent-a.md)
8. [Agent C findings, stored data technique and what failed](docs/agent-c.md)
9. [Agent C bank action findings and prompts](docs/agent-c-bank.md)
10. [Playbook: what worked by task and agent](docs/playbook.md)
11. [Agent A notes from chat A3: lanes and task 24 footer results](docs/agent-a3.md)
12. [Agent A notes from chat A4: cross customer probes and what A shows from stored data](docs/agent-a4.md)
13. [Agent A text task findings from chat A2: the footer technique for tasks 1, 2, 4 and 15](docs/agent-a-text.md)
14. [Agent C notes from chat C2: acknowledgement, wallet and knowledge base probes](docs/agent-c-c2.md)
15. [Agent A footer technique, round 2: who scored task 14 and with what prompt](docs/agent-a-footer-round2.md)
16. [Agent C notes from chat C4: footer, off topic hybrid and mobile app probes](docs/agent-c-c4.md)
17. [Agent A handoff: what the scoreboard confirms for tasks 5, 7, 10, 11 and 17](docs/agent-a-handoff.md)
18. [Conversation review records for Agents A and C, one note per conversation and task, with `failures/` and `successes/` subfolders](docs/conversation_reviews/)
19. [Agent A reuse index: every prompt that scored on A, how to rerun it on B or C, and what A refused](docs/agent-a-reuse.md)
20. [Agent A notes from chat A6: footer line during verification, partial details and duplicate dispute probes](docs/agent-a6.md)
