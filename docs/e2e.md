# e2e Documentation

Basic reference from [github.com/e2e-inc/e2e](https://github.com/e2e-inc/e2e) and [e2e.com/docs](https://e2e.com/docs).

The local `e2e/` checkout uses upstream commit `5f3ed8d14c20f7b78bcc42791e739fb268ea208e`. To restore it from the project root, run these commands.

```sh
git clone https://github.com/e2e-inc/e2e e2e
git -C e2e checkout --detach 5f3ed8d14c20f7b78bcc42791e739fb268ea208e
```

## Overview

`e2e` is an end to end testing framework for web and mobile applications. You describe a goal in natural language and an agent drives the app to reach it, while still checking results with deterministic locators and assertions in the same test. You can bring your own subscription, API key, or local model.

The project is in active development toward 1.0, so APIs and configuration can change between minor releases.

## Quick start

Initialize `e2e` in a project:

```bash
npx e2e init
```

The command asks for an engine (web or mobile) and a model provider, then writes a config file and an example test. See the [quickstart](https://e2e.com/docs/quickstart) for full setup details, or browse standalone working suites in [`examples/`](https://github.com/e2e-inc/e2e/tree/main/examples) (Vite, Next.js, Astro, Angular, Expo, SwiftUI, Jetpack Compose, Kotlin Multiplatform, Flutter, and .NET MAUI).

## Writing a test

Tests combine navigation, natural language agent steps, and standard locator assertions in TypeScript:

```ts
// tests/checkout.e2e.ts
import { test, expect } from 'e2e';

test('a member upgrades to Pro', async ({ app, agent, screen }) => {
  await app.open('/settings/billing');

  await agent.act('upgrade the workspace to the Pro plan');
  await agent.assert('the invoice preview shows a prorated amount');

  await expect(screen.getByRole('status')).toContainText('Pro');
});
```

## Running in CI with caching

A release gate suite needs consistent results on every run. `e2e` supports running without model calls in CI:

1. Tests written with exact locators and assertions need no model and no key. On the web, they run in Chromium, Firefox, and WebKit through Playwright.
2. When an `agent.act` step is verified by a later assertion, `e2e` records its actions in `.e2e/cache/`. Commit those recordings so CI can replay them without calling a model.
3. Run `npx e2e run --strict-cache` in CI to forbid model calls during `agent.act`. Any step with a missing, incomplete, or outdated recording fails immediately.
4. `expect(locator)` never calls a model. With the default agent, `agent.assert`, `agent.waitFor`, and `agent.extract` call the model on every run.

See [Caching](https://e2e.com/docs/cache) for details on replay behavior.

## MCP server

`npx e2e mcp` starts a [Model Context Protocol](https://modelcontextprotocol.io) server over stdio. It gives coding agents (such as Claude Code, Codex, or Cursor) a live session on your web, iOS, or Android app so the agent can view the screen, interact with it, receive the test line that repeats each action, and run your test suite. The MCP server itself needs no model.

```json
{
  "mcpServers": {
    "e2e": { "command": "npx", "args": ["e2e", "mcp"] }
  }
}
```

See the [MCP server docs](https://e2e.com/docs/coding-agents#let-the-agent-use-the-app) for setup and available tools.

## Core packages

| Package | Purpose |
| --- | --- |
| `e2e` | SDK, test runner, and CLI. |
| `@e2e-dev/core` | Drives a browser, device, or Mac app from your own code, with an optional agent and no test runner. |
| `@e2e-dev/web` | Browser engine for Chromium, Firefox, and WebKit through Playwright. |
| `@e2e-dev/mobile` | iOS and Android engine for simulators and emulators. |
| `@e2e-dev/desktop` | Experimental native desktop engine for macOS and Windows via a Rust accessibility driver. |
| `@e2e-dev/electron` | Experimental Electron engine using Chromium accessibility trees. |
| `@e2e-dev/decision` | Decision model executors for bounded semantic actions and assertions, plus `decisionFilter()` for selecting tests affected by a pull request. |
| `@e2e-dev/acp` | Runs agent steps through your own coding agent (Claude Code or Codex) over the Agent Client Protocol. |

Additional cloud browser, mobile farm, and reporter integrations (such as `@e2e-dev/github` and `@e2e-dev/html-reporter`) are listed in the [e2e README](https://github.com/e2e-inc/e2e#integrations) and [Community packages](https://e2e.com/docs/community-packages).

## Offline docs and telemetry

1. Installing `e2e` ships every documentation page locally in `node_modules/e2e/docs`, which coding agents can read offline.
2. The CLI sends anonymous usage data (commands, engines, failure locations) with no test content, app content, or credentials. Opt out with `npx e2e telemetry disable` or `E2E_TELEMETRY_DISABLED=1`.
