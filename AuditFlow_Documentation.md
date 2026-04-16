# KnowBe4 AuditFlow Documentation

**JBIT Solutions -- Internal Tool**
**Author:** William Torres
**Last Updated:** April 2026

---

## Table of Contents

1. [What Is AuditFlow?](#what-is-auditflow)
2. [What Does It Monitor?](#what-does-it-monitor)
3. [How It Works (Overview)](#how-it-works-overview)
4. [Using AuditFlow from Claude Desktop](#using-auditflow-from-claude-desktop)
5. [Available Tools (What You Can Ask)](#available-tools-what-you-can-ask)
6. [Understanding the Dashboard](#understanding-the-dashboard)
7. [Running a Full Audit Manually](#running-a-full-audit-manually)
8. [If the Server Goes Down](#if-the-server-goes-down)
9. [Troubleshooting](#troubleshooting)
10. [Frequently Asked Questions](#frequently-asked-questions)
11. [Glossary](#glossary)

---

## What Is AuditFlow?

AuditFlow is an internal auditing system built to monitor all of JBIT Solutions' KnowBe4
client accounts from one place. Instead of logging into each client's KnowBe4 portal
individually (we manage 43 accounts), AuditFlow connects to the KnowBe4 API and pulls
audit data for every client automatically.

It checks whether each client's account is configured correctly, scores their overall
security posture, analyzes phishing and training campaign results, and flags anything
that needs attention -- all in one run.

The system has two main outputs:

1. **An interactive HTML dashboard** -- a single file you can open in any browser to see
   all 43 clients at a glance, drill into individual profiles, and review campaign data.

2. **Visual dashboards in Claude Desktop** -- ask Claude to audit a client and it builds
   a dashboard right in the chat. Ask for all clients and you get a full portfolio view
   with KPIs, status breakdowns, and top issues. No files to open -- it's all in Claude.

---

## What Does It Monitor?

For each KnowBe4 client account, AuditFlow checks:

### Group Configuration
- Are the three required groups set up? (Manager, Phishing, Training)
- Are there unauthorized ("rogue") groups that shouldn't exist?
- Does the Manager group have exactly one member?
- Are the Phishing and Training groups the same size? (parity check)

### Campaign Status
- Is there an active phishing simulation campaign running?
- Is there an active training campaign running?

### Phishing Campaign Analysis (Deep Dive)
- Click rate, open rate, report rate per campaign
- Which email templates are getting clicked the most
- Repeat clickers -- employees who fell for phishing in multiple campaigns
- Average time-to-click (how fast someone clicks a phishing link after delivery)

### Training Campaign Analysis (Deep Dive)
- Completion rate per campaign
- How many people haven't started or are still in progress
- Per-module breakdown (which training modules are being completed)
- List of incomplete users who need follow-up

### Configuration Drift
- Compares the current state against the previous audit snapshot
- Detects new groups, deleted groups, and membership changes over 10%

### Health Score (0-100)
Every client gets a score based on all the checks above:
- **Green (80-100):** Healthy -- everything is configured correctly
- **Yellow (50-79):** Needs attention -- some issues found
- **Red (0-49):** Critical -- significant configuration problems

### QBR Recommendations
Plain-language action items generated automatically, ready for client presentations:
- "No active training campaign -- create or activate immediately"
- "Remove unauthorized groups: PHISHING, Training"
- "High click rate (23%) in Monthly Phishing Campaign -- targeted training recommended"
- "3 repeat clickers identified -- flag for remedial training"

---

## How It Works (Overview)

```
Step 1:  AuditFlow reads the client list (43 accounts with API keys)
              |
Step 2:  For each client, it connects to the KnowBe4 API
              |
Step 3:  Pulls groups, campaigns, phishing results, training enrollments
              |
Step 4:  Classifies groups, scores health, analyzes campaigns
              |
Step 5:  Generates recommendations based on findings
              |
Step 6:  Saves a snapshot (JSON file) for future drift comparison
              |
Step 7:  Generates the HTML dashboard
```

When you use Claude Desktop instead of running the full audit, only Steps 1-5 run for
the specific client you ask about. Steps 6-7 only happen during a full batch audit.

### How the AuditFlow Server Connects to Claude Desktop

```
You (Claude Desktop)
     |
     |  "Audit Adhesive Applications for me"
     v
Claude (interprets your request)
     |
     |  Calls the audit_company tool
     v
AuditFlow Server (knowbe4_server.py)
     |
     |  Runs audit_single_client("Adhesive")
     v
KnowBe4 API (us.api.knowbe4.com)
     |
     |  Returns groups, campaigns, results
     v
AuditFlow processes the data, scores it, generates recommendations
     |
     v
Claude receives structured data and builds a visual dashboard for you
     |
     v
You see an interactive dashboard right in the Claude Desktop chat
```

**What you'll see:** Claude doesn't just give you raw numbers. When you ask for an audit,
Claude builds a visual dashboard directly in the chat window. For a single client, you'll
see a health score card, group status, campaign tables, and recommendations. For a full
portfolio audit, you'll see summary stats, a status breakdown, and a sortable client table
with the worst-scoring clients highlighted.

---

## Using AuditFlow from Claude Desktop

### First-Time Setup

Your Claude Desktop needs a one-time configuration to connect to the AuditFlow server.
Ask Will to set this up for you -- it involves adding a small config entry that tells
Claude Desktop where the server is.

Once configured, you don't need to install Python or run any scripts. Just open Claude
Desktop and start asking questions.

### How to Ask Claude

You don't need special commands. Just ask in natural language. Claude will automatically
use the right AuditFlow tool. Here are examples:

**Audit a specific client:**
> "Audit Adhesive Applications"
> "Run an audit on Smith Manufacturing"
> "How is Adhesive doing on KnowBe4?"

**Check phishing results:**
> "What are the phishing results for Adhesive?"
> "Show me click rates for Smith Manufacturing"
> "Who are the repeat clickers at Adhesive?"  *(requires PII flag)*

**Check training completion:**
> "What's the training completion for Adhesive?"
> "Who hasn't finished their training at Smith Manufacturing?"  *(requires PII flag)*

**Check for problems across all clients:**
> "Which clients have rogue groups?"
> "Show me all configuration drift"
> "Which phishing templates are getting clicked the most across all clients?"

**List all clients:**
> "List all our KnowBe4 clients"
> "What clients do we manage?"

**Full audit (use sparingly -- takes 2-5 minutes):**
> "Run a full audit of all clients"

### About Employee Names and Emails (PII)

By default, AuditFlow does NOT include employee names or email addresses in results.
You'll see counts instead (e.g., "3 repeat clickers" or "12 users haven't completed training").

If you need the actual names/emails (for example, to send follow-up reminders), tell Claude:

> "Show me the phishing results for Adhesive with employee emails"
> "Who specifically hasn't completed training at Smith Manufacturing? Include names."

Claude will pass the `include_pii` flag to get the detailed data.

---

## Available Tools (What You Can Ask)

You don't need to know these tool names -- Claude handles the mapping. This is a
reference for what's available behind the scenes.

### 1. audit_company
**What it does:** Runs a full live audit of one client account.
**Speed:** 15-30 seconds (makes live API calls to KnowBe4).
**Returns:** Health score, group config, campaign status, phishing analysis, training
analysis, drift, and QBR recommendations.
**Example:** "Audit Adhesive Applications"

### 2. audit_all
**What it does:** Runs a live audit of ALL 43 client accounts.
**Speed:** 2-5 minutes. Use sparingly.
**Returns:** Sorted list of all clients (worst first), with full audit data for each.
**Example:** "Run a full audit of every client"

### 3. get_client_snapshot
**What it does:** Returns the last saved audit data for a client.
**Speed:** Instant (reads from disk, no API calls).
**Returns:** Same data as a full audit, but from the most recent saved snapshot.
**Example:** "What was Adhesive's last audit score?"

### 4. get_rogue_groups
**What it does:** Shows which clients have unauthorized groups.
**Speed:** Instant (reads from snapshot).
**Returns:** List of rogue group names per client, or a portfolio-wide summary.
**Example:** "Which clients have rogue groups?"

### 5. get_phishing_results
**What it does:** Returns phishing campaign analysis for a client.
**Speed:** 15-30 seconds (live API call).
**Returns:** Per-campaign click rates, template breakdown, repeat clicker count.
**Example:** "What are the phishing results for Smith Manufacturing?"

### 6. get_training_completion
**What it does:** Returns training completion data for a client.
**Speed:** 15-30 seconds (live API call).
**Returns:** Per-campaign completion rates, module breakdown, incomplete user count.
**Example:** "How is training completion at Adhesive?"

### 7. get_drift_report
**What it does:** Shows what changed since the last audit.
**Speed:** Instant (reads from snapshot).
**Returns:** New groups, deleted groups, membership changes over 10%.
**Example:** "Has anything changed at Adhesive since last audit?"

### 8. compare_template_performance
**What it does:** Cross-client phishing template comparison.
**Speed:** Instant (reads from snapshot).
**Returns:** Which templates get clicked most, which clients are affected.
**Example:** "Which phishing templates are most effective across all clients?"

### 9. list_clients
**What it does:** Lists all managed client names.
**Speed:** Instant.
**Returns:** Sorted alphabetical list of all 43 client names.
**Example:** "List all our KnowBe4 clients"

---

## Understanding the Dashboard

The HTML dashboard is generated after every full audit run. You can find it at:

```
KnowBe4-Audit/reports/dashboard_YYYY-MM-DD.html
```

Open it in Chrome or Edge by double-clicking the file. No internet connection needed.

### Dashboard Layout

**Top Strip:** Summary stats -- how many clients are green, yellow, red, and the
average health score across all accounts.

**Card Grid:** Every client gets a card showing their name, score, and status color.
Cards are sorted worst-first (red, then yellow, then green).

**Search and Filter:** Use the search bar to find a client by name, or click the
filter buttons to show only green, yellow, or red clients.

**Client Profile (click a card):** Click any client card to see their full profile:
- Score breakdown (which checks passed/failed)
- Group configuration and parity status
- Phishing campaign history with status
- Training campaign history with module list
- QBR recommendations
- Drift since last audit

Click the back arrow to return to the card grid.

---

## Running a Full Audit Manually

A full audit scans all 43 clients, saves a snapshot, and generates a new dashboard.

### From the Command Line

Open a terminal in the `KnowBe4-Audit` folder and run:

```
python audit.py
```

This will:
1. Audit all 43 clients (takes 2-5 minutes)
2. Save a snapshot to `snapshots/snapshot_YYYY-MM-DD.json`
3. Generate a dashboard to `reports/dashboard_YYYY-MM-DD.html`
4. Print a summary showing green/yellow/red counts

### Auditing a Single Client

```
python audit.py "Adhesive Applications"
```

Partial names work:

```
python audit.py "Adhesive"
```

This prints the audit result as JSON to the terminal. It does NOT generate a dashboard
or save a snapshot.

---

## If the Server Goes Down

The AuditFlow server runs automatically when Claude Desktop starts. If it stops
unexpectedly, here's how to get it back.

### How to Tell If the Server Is Down

If you ask Claude to audit a client and get a response like:
- "I don't have access to the KnowBe4 audit tools"
- "The knowbe4 server is not responding"
- "Tool not found" or a generic error

The server is likely not running.

### How to Restart It

**If the server runs in stdio mode (Will's workstation):**

1. Close Claude Desktop completely (right-click the system tray icon > Quit)
2. Wait a few seconds
3. Reopen Claude Desktop
4. The server will start automatically
5. Try your audit request again

**If the server runs in HTTPS mode (production VM):**

See the "Restarting the Server" section under Deploying the Server above.

**If restarting doesn't work — check the configuration:**

The Claude Desktop config file is located at:
```
C:\Users\<YourUsername>\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json
```

For stdio mode (Will's workstation), it should contain:
```json
{
  "mcpServers": {
    "knowbe4": {
      "command": "python",
      "args": ["<path-to>\\knowbe4_server.py"]
    }
  }
}
```

For HTTPS mode (production), it should contain:
```json
{
  "mcpServers": {
    "knowbe4-audit": {
      "url": "https://<server-ip>:8000/sse"
    }
  }
}
```

If the file is missing or doesn't have the correct section, ask Will to reconfigure it.

**Option 3: Check That Python Is Installed**

Open a terminal (Command Prompt or PowerShell) and type:
```
python --version
```

If you get "Python 3.11" or higher, Python is fine. If you get an error, Python needs
to be installed or added to your PATH.

### What If a Full Audit Is Stuck?

If `python audit.py` seems frozen:
- It's probably still running -- a full audit of 43 clients takes 2-5 minutes
- Check `audit.log` in the project folder for progress updates
- If it's been more than 10 minutes, press Ctrl+C to cancel and try again

---

## Deploying the Server (Production Setup)

AuditFlow can be deployed on either a Windows or Linux server. The server runs as a
background process and accepts secure HTTPS connections from Claude Desktop clients.

### Prerequisites (Both Platforms)
- Python 3.11 or higher
- Network access to `*.api.knowbe4.com` (outbound HTTPS)
- A copy of `clients.json` with valid API keys
- The Fernet encryption key for `clients.json` (ask Will)

### Windows Deployment

1. **Install Python 3.11+** from python.org. Check "Add to PATH" during install.

2. **Copy the project folder** to the server (e.g., `C:\AuditFlow\`).

3. **Install dependencies:**
   ```powershell
   cd C:\AuditFlow
   python -m pip install -r requirements.txt
   ```

4. **Encrypt clients.json** (if not already encrypted):
   ```powershell
   python encrypt_clients.py
   ```
   Save the key it prints — you'll need it in step 5.

5. **Set environment variables** (System Properties > Environment Variables):
   ```
   KNOWBE4_ENCRYPTION_KEY = <key from step 4>
   MCP_HOST = 0.0.0.0          (to accept LAN connections)
   MCP_PORT = 8000              (or your preferred port)
   ```

6. **Generate a self-signed TLS certificate:**
   ```powershell
   # Using OpenSSL (install via winget or chocolatey if needed):
   openssl req -x509 -newkey rsa:4096 -keyout server.key -out server.crt -days 365 -nodes -subj "/CN=knowbe4-audit.jbit.local"
   ```
   Place `server.crt` and `server.key` in the project folder.

7. **Start the server:**
   ```powershell
   python knowbe4_server.py --https
   ```
   You should see: `KnowBe4 Audit MCP Server starting on https://0.0.0.0:8000/sse`

8. **Configure Claude Desktop on each tech's machine.** Edit their config file:
   ```
   %LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json
   ```
   Add:
   ```json
   {
     "mcpServers": {
       "knowbe4-audit": {
         "url": "https://<server-ip>:8000/sse"
       }
     }
   }
   ```

9. **Run as a Windows Service (optional):** Use NSSM or Task Scheduler to keep the
   server running after logoff. Set the working directory to the project folder.

### Linux Deployment

1. **Install Python 3.11+:**
   ```bash
   sudo apt update && sudo apt install python3.11 python3.11-venv python3-pip
   ```

2. **Create a service user:**
   ```bash
   sudo useradd -r -s /usr/sbin/nologin knowbe4svc
   ```

3. **Copy the project** to `/opt/knowbe4-audit/` and set permissions:
   ```bash
   sudo mkdir -p /opt/knowbe4-audit
   sudo cp -r ./* /opt/knowbe4-audit/
   sudo chown -R knowbe4svc:knowbe4svc /opt/knowbe4-audit
   sudo chmod 600 /opt/knowbe4-audit/clients.json
   sudo chmod 700 /opt/knowbe4-audit/snapshots /opt/knowbe4-audit/reports
   ```

4. **Install dependencies:**
   ```bash
   cd /opt/knowbe4-audit
   sudo -u knowbe4svc python3.11 -m pip install -r requirements.txt
   ```

5. **Encrypt clients.json** (if not already):
   ```bash
   sudo -u knowbe4svc python3.11 encrypt_clients.py
   ```

6. **Generate TLS certificate:**
   ```bash
   openssl req -x509 -newkey rsa:4096 -keyout server.key -out server.crt \
     -days 365 -nodes -subj "/CN=knowbe4-audit.jbit.local"
   sudo chown knowbe4svc:knowbe4svc server.crt server.key
   sudo chmod 600 server.crt server.key
   ```

7. **Create systemd service** (`/etc/systemd/system/knowbe4-audit.service`):
   ```ini
   [Unit]
   Description=KnowBe4 Audit MCP Server
   After=network.target

   [Service]
   Type=simple
   User=knowbe4svc
   WorkingDirectory=/opt/knowbe4-audit
   ExecStart=/usr/bin/python3.11 knowbe4_server.py --https
   EnvironmentFile=/opt/knowbe4-audit/.env
   Restart=on-failure
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```

8. **Create environment file** (`/opt/knowbe4-audit/.env`):
   ```
   KNOWBE4_ENCRYPTION_KEY=<your-key>
   MCP_HOST=0.0.0.0
   MCP_PORT=8000
   ```
   ```bash
   sudo chmod 600 /opt/knowbe4-audit/.env
   sudo chown knowbe4svc:knowbe4svc /opt/knowbe4-audit/.env
   ```

9. **Start and enable:**
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now knowbe4-audit
   sudo systemctl status knowbe4-audit
   ```

10. **Firewall** (allow only internal subnet):
    ```bash
    sudo ufw allow from 192.168.0.0/16 to any port 8000
    ```

11. **Configure Claude Desktop** on each tech's machine (same as Windows step 8).

### Restarting the Server (Production HTTPS Mode)

**Windows:**
```powershell
# If running in a terminal:
Ctrl+C to stop, then: python knowbe4_server.py --https

# If running as a scheduled task or service:
# Restart via Task Scheduler or NSSM
```

**Linux:**
```bash
sudo systemctl restart knowbe4-audit
sudo systemctl status knowbe4-audit    # verify it's running
journalctl -u knowbe4-audit -f         # view live logs
```

---

## Troubleshooting

### "No snapshot found. Run a full audit first."
The tool you asked about reads from saved data, but no audit has been run yet today.
Either run `python audit.py` to generate a fresh snapshot, or use a "live" tool like
`audit_company` instead.

### "Client not found" or "No client matching..."
The client name you used doesn't match any account. Ask Claude to "list all clients"
to see the exact names. Partial matching works -- "Adhesive" finds "Adhesive Applications"
-- but the partial must be unique.

### Phishing/training analysis is empty
Some client accounts may not have the API permissions needed for deep campaign analysis.
The basic audit data (groups, scores, campaign names/status) will still work. Ask Will
to check the API key permissions for that specific client.

### Dashboard won't open or looks broken
- Make sure you're opening it in Chrome or Edge
- The file must be opened locally (double-click), not through a web server
- Check that the file isn't 0 bytes -- if it is, the audit may have failed mid-run

### Claude says the tool timed out
Live audit tools connect to the KnowBe4 API in real time. If KnowBe4's API is slow
or rate-limiting, the request may take longer than expected. Try again in a minute.

---

## Frequently Asked Questions

**Q: Do I need Python to use this?**
A: No. If you're using Claude Desktop, the server handles everything. You only need
Python if you want to run the command-line audit or generate the dashboard manually.

**Q: How often should we run a full audit?**
A: At least weekly. The dashboard and snapshot are only as current as the last full run.
The drift detection feature compares against the previous snapshot, so running regularly
gives better trend data.

**Q: Can I break anything by asking Claude to audit a client?**
A: No. AuditFlow is read-only -- it only reads data from KnowBe4's API. It never
modifies any client's account, campaigns, groups, or settings.

**Q: Why do some clients show a score of 0 with a red status?**
A: This usually means the API key for that client has expired or doesn't have the
right permissions. The audit couldn't connect to their KnowBe4 account. Let Will know
so the key can be updated.

**Q: Can I see employee names and emails?**
A: By default, no -- the system shows counts only for privacy. If you need names/emails
(e.g., to follow up on incomplete training), ask Claude with a phrase like "include
employee names" or "show emails." This is logged for compliance.

**Q: What's a "rogue group"?**
A: A group in a client's KnowBe4 account that isn't one of the three approved groups
(KnowBe4 - Manager, KnowBe4 - Phishing, KnowBe4 - Training). Rogue groups are usually
created manually by someone who didn't follow the standard naming convention. They
should be reviewed and either renamed or removed.

**Q: What's "drift"?**
A: Changes between two audit runs. For example, if a client had 3 groups last week
and now has 4, that's drift. It helps catch unexpected configuration changes.

**Q: What is a QBR?**
A: Quarterly Business Review. The recommendations generated by AuditFlow are designed
to be presented directly to clients during these meetings.

---

## Glossary

| Term | Definition |
|------|------------|
| **API Key** | A secret token that authorizes AuditFlow to read data from a client's KnowBe4 account |
| **Click Rate** | Percentage of people who clicked a link in a simulated phishing email |
| **Dashboard** | The HTML file that shows all client audit data in a visual format |
| **Drift** | Changes detected between the current audit and the previous one |
| **Health Score** | A 0-100 rating of how well a client's KnowBe4 account is configured |
| **MCP Server** | The background service that lets Claude Desktop communicate with AuditFlow |
| **Open Rate** | Percentage of people who opened a simulated phishing email |
| **Parity** | Whether the Phishing and Training groups have the same number of members |
| **PII** | Personally Identifiable Information -- employee names and email addresses |
| **QBR** | Quarterly Business Review -- client-facing meetings where we present security data |
| **Repeat Clicker** | An employee who clicked phishing links in two or more separate campaigns |
| **Report Rate** | Percentage of people who reported a simulated phishing email as suspicious |
| **Rogue Group** | An unauthorized group in a KnowBe4 account that doesn't match the standard naming |
| **Snapshot** | A saved copy of all audit data from a specific date, stored as a JSON file |
| **stdio** | Standard input/output -- the communication method between Claude Desktop and the server |

---

*For technical questions or to report issues, contact William Torres.*
