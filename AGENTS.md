# Agent Guidelines

This file provides context for AI coding agents (and developers) working on the `playwright-home-agent` project.

## Language & Runtime

- **Python** (3.11+ recommended for `asyncio` compatibility on Raspberry Pi 4 / ARM64)
- Dependency management via `pyproject.toml` (preferred) or `requirements.txt`
- All new code should be async-first using `asyncio`

## Key Dependencies

| Package | Purpose |
|---|---|
| `agent-framework` | Microsoft Agent Framework (MAF) — agent orchestration, `MCPStdioTool`, `SkillsProvider` |
| `azure-servicebus` | Azure Service Bus receive/send |
| `azure-identity` | Azure credential management (`ChainedTokenCredential` with `EnvironmentCredential` and `AzureCliCredential`) |
| `python-dotenv` | Load `.env` for local development |

Node.js is also required on the host to run the Playwright MCP server:
```
npm install -g @playwright/mcp
```

## Architecture Overview

```
Azure Service Bus
  [topic subscription]
        │
        ▼
  main.py (async loop)
  ├── ServiceBusReceiver   ← receives task order messages
  │       │
  │       ▼
  │   MAF Agent (agent_framework)
  │   ├── SkillsProvider → skills/spa-screen-scraping/SKILL.md
  │   └── MCPStdioTool → @playwright/mcp (headless Chromium subprocess)
  │       │
  │       ▼
  │   FoundryChatClient (model provider)
  │
  └── ServiceBusSender     → publishes natural language result
```

## Message Schema

### Inbound task order

JSON body on the Service Bus message:
```json
{
  "url": "https://example.com",
  "instruction": "Natural language description of what the agent should do"
}
```

Required Service Bus message properties (set as message properties):
- `CorrelationId` — unique ID for this request, used to match the response
- `ReplyTo` — identifier of the calling service or client
- `Label/Subject` - `playwright-task` to be routed to the 'playwright-tasks' subscription

### Outbound response

The agent publishes to the shared response topic, echoing back both `CorrelationId` and `ReplyTo` as message properties so each sender's subscription filter can select only its own messages. `CorrelationId` is sent with the same property, and `ReplyTo` value is sent on the `To` property to be routed back to the original sender.

JSON body:
```json
{
  "status": "success",
  "result": "Agent's natural language response (may include markdown or JSON)"
}
```

On failure:
```json
{
  "status": "error",
  "error": "Description of what went wrong"
}
```

### Response routing

Each sender creates its own subscription on the response topic with a SQL filter, for example:
```
To = 'sender-service'
```

The agent echoes the inbound `ReplyTo` and `CorrelationId` back as message properties on every outbound message. This means:
- The response topic is shared by all senders
- No per-sender reply topics or dynamic routing are needed
- The inbound `ReplyTo` value is sent on the outbound `To` property
- Callers correlate responses to their original request using `CorrelationId`

## Project Structure (intended)

```
playwright-home-agent/
├── pyproject.toml
├── .env.example
├── README.md
├── AGENTS.md
├── src/
│   └── playwright_home_agent/
│       ├── __init__.py
│       ├── main.py           # entry point, async service loop
│       ├── agent.py          # MAF agent setup, SkillsProvider, MCPStdioTool
│       ├── messaging.py      # Azure Service Bus receive/send helpers
│       ├── config.py         # settings loaded from env vars
│       └── skills/
│           └── spa-screen-scraping/
│               └── SKILL.md  # MAF skill: SPA scraping tool sequence and recovery steps
├── tests/
└── playwright-home-agent.service   # systemd unit file
```

## Environment Variables

Required:
```
FOUNDRY_PROJECT_ENDPOINT=https://<your-resource>.services.ai.azure.com/api/projects/Shared
FOUNDRY_MODEL=<model-deployment-name>
SERVICEBUS_NAMESPACE=<your-namespace>.servicebus.windows.net
SERVICEBUS_TASK_TOPIC=<inbound-topic-name>
SERVICEBUS_TASK_SUBSCRIPTION=<subscription-name>
SERVICEBUS_RESPONSE_TOPIC=<outbound-topic-name>
```

Optional (with defaults):
```
FOUNDRY_API_VERSION=2024-12-01-preview   # Azure OpenAI API version
PLAYWRIGHT_MCP_COMMAND=npx               # command used to launch the MCP server
PLAYWRIGHT_MCP_EXTRA_ARGS=               # extra flags passed to @playwright/mcp (e.g. --executable-path /usr/bin/chromium)
```

Authentication uses a chained Azure credential: first `EnvironmentCredential`, then `AzureCliCredential` (see code). No connection strings are needed when running on Azure or with managed identity. For local dev, `az login` or a service principal in `.env` works.

## Development Notes

- Do **not** commit `.env` files — use `.env.example` as a template.
- The Playwright MCP server launches as a subprocess (stdio transport). Ensure `@playwright/mcp` and the Playwright browsers are installed on the target machine before running.
- For ARM64 (Raspberry Pi 4), verify that Playwright's bundled Chromium supports the architecture — using system Chromium may be needed instead.
- Service Bus message lock renewal is implemented in `messaging.py` via a background `asyncio` task that renews every 30 s (well within the default 60 s lock duration).
- `MCPStdioTool` and `SkillsProvider` are both part of `agent-framework` — no extra `mcp` package install is needed.
- Scraping instructions live in `src/playwright_home_agent/skills/spa-screen-scraping/SKILL.md`. The agent loads this skill on demand via the MAF `SkillsProvider` context provider; edit `SKILL.md` to tune extraction behavior without touching Python code.

## Model Provider

This agent uses Foundry as the model provider, configured via `FOUNDRY_PROJECT_ENDPOINT` and `FOUNDRY_MODEL` environment variables. The agent is orchestrated using `agent_framework.Agent` and `agent_framework.foundry.FoundryChatClient`.

## Authentication

The agent uses a chained Azure credential for authentication:

1. `EnvironmentCredential` (for service principal, managed identity, or .env)
2. `AzureCliCredential` (for local development with `az login`)

This is implemented using `ChainedTokenCredential` from `azure.identity.aio` (the async version) so that token acquisition never blocks the event loop.
