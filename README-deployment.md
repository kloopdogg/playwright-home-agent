# Deployment Guide — Raspberry Pi 4

This guide covers deploying `playwright-home-agent` as a systemd service on a Raspberry Pi 4 running Raspberry Pi OS (or any Debian-based ARM64 Linux).

## Prerequisites on the Pi

### Python 3.11+

Raspberry Pi OS (Bookworm) ships with Python 3.11. Verify:

```bash
python3 --version
```

### Node.js 18+

```bash
curl -fsSL https://deb.nodesource.com/setup_18.x | sudo bash -
sudo apt-get install -y nodejs
node --version
npm --version
```

### Playwright system dependencies

Playwright's bundled Chromium may not support ARM64 out of the box. Install system Chromium as a fallback:

```bash
sudo apt-get install -y chromium-browser
```

If you need to point Playwright at the system browser, set `PLAYWRIGHT_MCP_EXTRA_ARGS` in your `.env`:

```dotenv
PLAYWRIGHT_MCP_EXTRA_ARGS=--executable-path /usr/bin/chromium-browser
```

### Azure CLI (for initial auth setup)

```bash
curl -sL https://aka.ms/InstallAzureCLIDeb | sudo bash
```

## Install the application

### 1. Create a service user

```bash
sudo useradd --system --create-home --shell /usr/sbin/nologin playwright-agent
```

### 2. Copy the project

```bash
sudo mkdir -p /opt/playwright-home-agent
sudo cp -r . /opt/playwright-home-agent/
sudo chown -R playwright-agent:playwright-agent /opt/playwright-home-agent
```

### 3. Create the virtual environment

```bash
sudo -u playwright-agent bash -c '
  cd /opt/playwright-home-agent
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -e .
'
```

### 4. Install the Playwright MCP server globally

```bash
sudo npm install -g @playwright/mcp
```

Verify:

```bash
npx @playwright/mcp --headless --help
```

### 5. Configure environment variables

```bash
sudo cp /opt/playwright-home-agent/.env.example /opt/playwright-home-agent/.env
sudo chown playwright-agent:playwright-agent /opt/playwright-home-agent/.env
sudo chmod 600 /opt/playwright-home-agent/.env
```

Edit `/opt/playwright-home-agent/.env` with your actual values:

```bash
sudo nano /opt/playwright-home-agent/.env
```

## Authentication

The service authenticates using `ChainedTokenCredential(EnvironmentCredential(), AzureCliCredential())` for both Azure OpenAI and Azure Service Bus. On a headless Pi, the recommended approach is a **service principal** with environment variables.

### Create a service principal (one-time, from any machine with `az` access)

```bash
az ad sp create-for-rbac \
  --name playwright-home-agent \
  --role "Azure Service Bus Data Owner" \
  --scopes /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.ServiceBus/namespaces/<namespace>
```

Also grant the service principal access to your Azure OpenAI resource:

```bash
az role assignment create \
  --assignee <sp-app-id> \
  --role "Cognitive Services OpenAI User" \
  --scope /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.CognitiveServices/accounts/<openai-resource>
```

### Add credentials to `.env`

```dotenv
AZURE_TENANT_ID=<tenant-id>
AZURE_CLIENT_ID=<app-id>
AZURE_CLIENT_SECRET=<client-secret>
```

`DefaultAzureCredential` will pick these up automatically via `EnvironmentCredential`.

## Install and start the systemd service

### 1. Install the unit file

```bash
sudo cp /opt/playwright-home-agent/playwright-home-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
```

### 2. Enable and start

```bash
sudo systemctl enable playwright-home-agent
sudo systemctl start playwright-home-agent
```

### 3. Check status

```bash
sudo systemctl status playwright-home-agent
```

### 4. View logs

```bash
sudo journalctl -u playwright-home-agent -f
```

Logs are written to stdout in `timestamp [LEVEL] logger: message` format, which systemd/journald captures automatically.

## Updating the service

After pulling new code or changing configuration:

```bash
cd /opt/playwright-home-agent

# Pull latest code
sudo -u playwright-agent git pull

# Reinstall if dependencies changed
sudo -u playwright-agent .venv/bin/pip install -e .

# Restart
sudo systemctl restart playwright-home-agent

# Verify
sudo journalctl -u playwright-home-agent -f
```

## Troubleshooting

**Service fails to start with "Missing required environment variable(s)"**
Check that `/opt/playwright-home-agent/.env` has all required variables filled in. The error message lists exactly which ones are missing.

**"npx: command not found" in logs**
The systemd unit adds common Node.js paths to `PATH`. If your Node.js is installed elsewhere, edit the `Environment=PATH=...` line in the service file to include the correct path, then `sudo systemctl daemon-reload && sudo systemctl restart playwright-home-agent`.

**Playwright/Chromium crashes on ARM64**
Install system Chromium (`sudo apt-get install chromium-browser`) and set `PLAYWRIGHT_MCP_EXTRA_ARGS=--executable-path /usr/bin/chromium-browser` in `.env`.

**Service Bus authentication errors**
Verify the service principal credentials in `.env` are correct and that the principal has been granted `Azure Service Bus Data Owner` on the namespace and `Cognitive Services OpenAI User` on the OpenAI resource.

**Agent times out on complex pages**
Long-running tasks may exceed the Service Bus message lock duration (default 60s). The service automatically renews the message lock every 30s via a background task in `messaging.py`, well within the default 60s duration. If tasks routinely exceed several minutes, consider increasing the lock duration on the subscription in the Azure portal as a further safeguard.
