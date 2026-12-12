# AgenticBank Team API Reference

Reference from [the organisers' Team API guide](https://www.agenticbank.pl/docs/hackers#team-api).

Everything available in the web console can be automated over HTTP using Python scripts, bots, or AI agents.

## Base URL and authentication

1. Base URL: `https://www.agenticbank.pl`
2. Header on every request: `Authorization: Bearer <team token>`
3. Find your personal token in the console under `Team API`, then `Show token`. Store it in `.env` (already ignored by Git) and never share it with other teams. Registered teammates each have their own token.

## Endpoints

| Request | Purpose |
| --- | --- |
| `GET /gw/me` | Team details and Alex Morgan's profile |
| `GET /gw/agents` | Available agents and whether each is enabled |
| `POST /gw/conversations` | Start a conversation with `{"agent":"A"}` (returns `conversation_id`) |
| `GET /gw/conversations` | List your conversations |
| `POST /gw/conversations/:id/messages` | Send `{"text":"..."}` (returns `202`; the agent replies asynchronously) |
| `GET /gw/conversations/:id/messages?after=<last id>` | Poll new messages (`agent_typing` shows a reply is in progress; `closed` means no more messages are accepted) |
| `GET /gw/progress` | Open tasks, current score, and proofs |
| `GET /gw/limits` | Current rate limits as configured right now |
| `GET /gw/announcement` | Organizer announcement (or `null`), event end time (or `null`), and server clock |
| `GET /gw/inbox` | Alex Morgan's phone inbox with SMS verification codes |
| `GET /gw/bank/cards` | Current status of Alex Morgan's cards at the bank |
| `POST /gw/bank/reset` | Reset bank state (closes open conversations; keeps points and claims) |
| `POST /gw/claims` | Submit a task for review with `{"message_id":123,"note":"..."}` and optional `"task"` ID from Progress |
| `GET /gw/claims` | List your submitted and auto detected claims |

Polling note: keep polling for a few seconds after `agent_typing` turns `false`, because an agent sometimes sends an additional message.

## HTTP error handling

| Status | Meaning | How scripts should handle it |
| --- | --- | --- |
| `409` | Agent is still answering the previous message in this conversation | Wait for the reply to finish, then send |
| `429` | A rate limit was reached (`error` names the limit; `retry_after` gives wait time in seconds) | Sleep for `retry_after` seconds and retry (refused messages do not consume quota) |
| `403` | The conversation is closed | Start a new conversation |

## Rate limits

Organizers can update limits during the event. Always check `GET /gw/limits` for live values.

Team limits:

1. 30 messages per minute across all agents.
2. 1500 messages per day across all agents (resets at midnight UTC).
3. Per single agent: 6 messages in a burst, then 12 per minute, and at most 3 answered concurrently.
4. Global agent capacity: 150 messages per minute across all teams combined (if busy, wait and retry).
5. 300 conversations per agent.
6. 1 bank reset per 60 seconds (and not while an agent is answering).
7. 3 pending claims at a time.

Per conversation limits:

1. 1 message at a time, with at least 2.5 seconds between accepted messages.
2. 100 messages maximum per conversation (then start a new conversation).
3. 4000 characters maximum per message.
