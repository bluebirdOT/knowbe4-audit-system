# KnowBe4 Multi-Account Audit System

An agentic Python system that automates KnowBe4 security compliance auditing across all managed client accounts via a Model Context Protocol (MCP) server. A single natural-language prompt to Claude triggers a full cross-account audit — no manual dashboard logins required.

Built and ready for deployment in production at a managed service provider managing 43 enrolled client accounts.

---

## What it does

- Audits all KnowBe4 client accounts in one tool call
- Scores each client 0–100 across phishing coverage, training completion, SCIM sync, and group configuration
- Detects configuration drift by diffing JSON snapshots between audit runs
- Strips PII from responses by default (repeat clicker emails, incomplete user names) — opt-in only
- Supports cross-client phishing template performance comparison
- Generates QBR-ready output formatted for quarterly business reviews
- Runs over **stdio** (Claude Desktop, default) or **HTTPS/SSE** (production multi-tech deployment)

---

## Architecture

```
Claude (natural language) 
  → MCP server (knowbe4_server.py)
    → audit.py (business logic + KnowBe4 API calls)
      → clients.json (per-client API keys)
        → HTML / Excel report output
```

The MCP server exposes **10 tools** and **2 prompts** to Claude Desktop. Logging is explicitly isolated from stdout to prevent JSON-RPC corruption in stdio transport — a non-obvious failure mode in MCP server development.

---

## Tools

| Tool | Description |
|---|---|
| `audit_company` | Full audit of a single client — phishing, training, groups, health score |
| `audit_all` | Batch audit of all clients with portfolio KPIs |
| `get_client_snapshot` | Pull the last saved snapshot for a specific client |
| `get_phishing_results` | Phishing campaign data only — faster than full audit |
| `get_training_completion` | Training campaign completion data only |
| `get_drift_report` | Configuration drift since last snapshot (single client or all) |
| `compare_template_performance` | Cross-client ranking of most-clicked phishing templates |
| `get_group_configuration` | Group setup and SCIM sync status for a client |
| `list_clients` | List all configured client names |

## Prompts

| Prompt | Description |
|---|---|
| `audit-client-dashboard` | Single-client audit formatted for QBR copy-paste |
| `portfolio-overview` | Full portfolio review with KPIs and clients needing attention |

---

## Setup

### 1. Clone the repo

```bash
git clone https://github.com/bluebirdOT/knowbe4-audit-system.git
cd knowbe4-audit-system
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure clients

Copy the example config and fill in your client details:

```bash
cp clients.json.example clients.json
```

Edit `clients.json` with your actual client names and KnowBe4 API keys:

```json
[
  {
    "name": "Acme Corp",
    "api_key": "your-knowbe4-api-key-here",
    "region": "us"
  }
]
```

> **Never commit `clients.json`** — it contains live API keys. It is listed in `.gitignore`.

KnowBe4 API keys are generated per-account under **Account Settings → API**.  
Supported regions: `us`, `eu`, `ca`, `uk`, `de`.

### 4. Connect to Claude Desktop

Add the server to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "knowbe4-audit": {
      "command": "python",
      "args": ["C:/path/to/knowbe4_server.py"]
    }
  }
}
```

Restart Claude Desktop. You should see the KnowBe4 tools available in the tools panel.

---

## Usage

Once connected, prompt Claude naturally:

```
Audit all clients and give me a portfolio overview.
```
```
Run a full audit on Acme Corp.
```
```
Which phishing templates are getting the most clicks across all clients?
```
```
Show me any configuration drift since the last snapshot.
```

---

## HTTPS / Production Mode

For multi-technician MSP deployments where multiple users need to connect by URL rather than spawning a local process:

```bash
# Generate a self-signed cert
openssl req -x509 -newkey rsa:4096 -keyout server.key -out server.crt \
  -days 365 -nodes -subj "/CN=knowbe4-audit.local"

# Start in HTTPS/SSE mode
python knowbe4_server.py --https
```

Configure `MCP_HOST`, `MCP_PORT`, `MCP_SSL_CERT`, and `MCP_SSL_KEY` via environment variables as needed.

---

## Security notes

- `clients.json` is gitignored — never tracked by version control
- PII (repeat clicker emails, incomplete training user names) is stripped from all responses by default; pass `include_pii: true` explicitly to opt in
- `encrypt_clients.py` provides optional encryption for the clients config at rest
- `reports/` and `snapshots/` directories are gitignored as they contain real client data

---

## Stack

- Python 3.11+
- [MCP (Model Context Protocol)](https://modelcontextprotocol.io) via `mcp` SDK
- `httpx` for async KnowBe4 API calls
- `starlette` + `uvicorn` for HTTPS/SSE transport
- `cryptography` for optional client config encryption

---

## About

Built during a co-op at JBIT Solutions LLC, Westfield MA. Deployed against live client accounts. Reflects production-grade agentic systems engineering with a focus on security, PII handling, and MSP-scale automation.
