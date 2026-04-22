# Playwright Home Agent

`Playwright Home Agent` is an AI agent that runs as an always-running service on a Raspberry Pi 4 on the home network.

It receives "orders" from Azure Service Bus Topic Subscriptions, indicating a web-scraping type of task to perform. The agent will employ the Playwright MCP server utilizing a headless Playwright-controlled browser to perform each task.

When the agent determines the result, it will send a message back to an Azure Service Bus Topic that will be redirected to the caller that sent the Playwright task order. The message that gets sent back will be an Agent-created natural language response, maybe containing a markdown or JSON string result.

## Technology

- **Language**: Python 3.11+
- **Agent framework**: [Microsoft Agent Framework (MAF)](https://learn.microsoft.com/en-us/agent-framework/overview/agent-framework-overview) — Python package `agent-framework`
- **Browser automation**: Playwright MCP server (`@playwright/mcp`) running as a local stdio subprocess, connected via `MCPStdioTool`
- **Messaging**: Azure Service Bus (`azure-servicebus` Python package) — topic subscriptions for inbound tasks, topic publish for outbound responses
- **Model provider**: Azure OpenAI (configurable)

## Prerequisites

- **Python 3.11+**
- **Node.js 18+** and **npm** (required to run the Playwright MCP server via `npx`)
- An **Azure OpenAI** deployment with a chat model (e.g. `gpt-4o`)
- An **Azure Service Bus** namespace with a task topic/subscription and a response topic
- Azure CLI (`az login`) or another credential method supported by `DefaultAzureCredential`

## Setup

### 1. Clone and create a virtual environment

```bash
git clone <repo-url> playwright-home-agent
cd playwright-home-agent

python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Python dependencies

```bash
pip install -e .
```

This installs the project and all dependencies defined in `pyproject.toml`, including `agent-framework`, `agent-framework-openai`, `mcp`, `azure-servicebus`, `azure-identity`, and `python-dotenv`.

To also install test dependencies:

```bash
pip install -e ".[dev]"
```

### 3. Install the Playwright MCP server

```bash
npm install -g @playwright/mcp
```

Verify it launches:

```bash
npx @playwright/mcp --headless --help
```

On ARM64 (Raspberry Pi 4), if Playwright's bundled Chromium does not work, you may need to use the system Chromium instead. See AGENTS.md for notes.

### 4. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` and fill in your values:

```dotenv
# Environment variables for Azure authentication
AZURE_TENANT_ID=<tenant-id>
AZURE_CLIENT_ID=<app-id>
AZURE_CLIENT_SECRET=<client-secret>

# Foundry
FOUNDRY_PROJECT_ENDPOINT=<foundry-project-endpoint>
FOUNDRY_MODEL=<foundry-model-name>

# Azure Service Bus
SERVICEBUS_NAMESPACE=<your-namespace>.servicebus.windows.net
SERVICEBUS_TASK_TOPIC=agent-task-requests
SERVICEBUS_TASK_SUBSCRIPTION=playwright-tasks
SERVICEBUS_RESPONSE_TOPIC=agent-task-responses
```

Authentication uses a chained Azure credential:

1. `EnvironmentCredential` (for service principal, managed identity, or .env)
2. `AzureCliCredential` (for local development with `az login`)

This is implemented using `ChainedTokenCredential` from `azure.identity`. No connection strings are needed when running on Azure or with managed identity. For local development, run `az login` or set a service principal in `.env`. See [README-deployment.md](README-deployment.md) for deployment details.

### 5. Run locally

```bash
python -m playwright_home_agent
```

The service will start listening for messages on the configured Service Bus topic subscription. Send a test message to the task topic (see below) and watch the logs in your terminal.

Press `Ctrl+C` to stop gracefully — the agent will finish any in-progress task before shutting down.

### 6. Run tests

```bash
pytest
```

## Sending a test message

You can use the Azure CLI to send a test task to the Service Bus topic:

```bash
az servicebus topic send \
  --namespace-name <your-namespace> \
  --topic-name playwright-tasks \
  --body '{"url": "https://example.com", "instruction": "What is the page title?"}' \
  --application-properties CorrelationId=test-001 SenderId=manual-test
```

Then check the response topic subscription for the result:

```bash
az servicebus topic subscription peek-lock \
  --namespace-name <your-namespace> \
  --topic-name playwright-responses \
  --subscription-name manual-test
```

## Deployment

The agent is designed to run as a systemd service on a Raspberry Pi 4 (ARM64 Linux). See [README-deployment.md](README-deployment.md) for full deployment instructions.

## Project structure

```
playwright-home-agent/
├── pyproject.toml
├── .env.example
├── README.md
├── README-deployment.md
├── AGENTS.md
├── playwright-home-agent.service
├── src/
│   └── playwright_home_agent/
│       ├── __init__.py
│       ├── __main__.py           # python -m entry point
│       ├── main.py               # async service loop, signal handling
│       ├── agent.py              # MAF agent, SkillsProvider, MCPStdioTool
│       ├── messaging.py          # Service Bus receive/send, message models
│       ├── config.py             # settings from environment variables
│       └── skills/
│           └── spa-screen-scraping/
│               └── SKILL.md      # MAF skill: SPA scraping sequence and recovery steps
├── tests/
│   ├── test_config.py
│   └── test_messaging.py
└── docs/
    └── implementation-plan.md
```
