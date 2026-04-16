# CLAUDE.md — KnowBe4 Audit & Monitoring System

## HARD RULES

### clients.json is OFF LIMITS
Do not read, write, reference, log, or include `clients.json` in any code.
Access client data only through `load_clients()` in `audit.py`.
Record shape (reference only): `{ "name": "...", "api_key": "REDACTED", "region": "us" }`

### What Claude Code Must Never Do
- Read/write/reference `clients.json`
- Log or return API keys, even partially
- Bypass `KnowBe4Client._get()` for raw HTTP calls
- Add external JS/CSS/fonts to dashboard (must be self-contained)
- Display raw score point values in dashboard UI
- Use `JSON.stringify(x)` inside `onclick="..."` attributes (use `data-*` + `this.dataset.*`)
- Break snapshot schema (new fields additive only, never rename/remove)

---

## Project Structure

```
KnowBe4-Audit/
├── audit.py              ← Main audit engine (2300+ lines)
├── knowbe4_server.py     ← MCP server: 10 tools, 2 prompts, dual transport (stdio + HTTPS)
├── encrypt_clients.py    ← One-time utility to encrypt clients.json with Fernet
├── clients.json          ← OFF LIMITS — encrypted API keys (Fernet)
├── requirements.txt      ← Python dependencies
├── CLAUDE.md             ← This file
├── updated-plan.md       ← Full plan, result dict shape, next priorities
├── agent-teams.md        ← Agent coordination (Agents 1-4)
├── AuditFlow_Documentation.md ← Non-technical docs for technicians
├── server.crt / .key     ← Self-signed TLS cert (generated per deployment, not committed)
├── snapshots/            ← JSON snapshots per audit run
└── reports/              ← Generated HTML dashboards
```

## Phase Status

| Phase | Status | Description |
|-------|--------|-------------|
| Phase 1 | COMPLETE | Group audit, scoring, drift, HTML dashboard |
| Phase 2 Step 1 | COMPLETE | Campaign analysis, SPA dashboard, single-client audit |
| Phase 2 Step 2 | COMPLETE | stdio MCP server, 9 tools, PII Option C |
| Phase 2 Step 2.5 | COMPLETE | MCP prompts for dashboard rendering in Claude Desktop |
| Phase 2 Step 3 | COMPLETE | HTTPS/SSE transport, encryption at rest, security hardened |
| Phase 2 Step 4 | COMPLETE | Campaign-centric pivot: standalone campaign functions, 10 tools, campaign-first prompts |
| Phase 3 | PLANNED | Template intelligence, score trends, auto-schedule |

---

## Architecture — audit.py

Campaign analytics first, group configuration available on demand.

### API Layer — `KnowBe4Client`
All HTTP goes through `_get()`: retry 3x, exponential backoff, 429 handling.
`get_all_groups() -> Optional[list]` — `None` = API failure, `[]` = empty account.

### Classification — exact name match only
```python
VALID_GROUP_NAMES = {
    "knowbe4 - manager": "Manager", "knowbe4 - phishing": "Phishing",
    "knowbe4 - training": "Training", "knowbe4-manager": "Manager",
    "knowbe4-phishing": "Phishing", "knowbe4-training": "Training",
}
SYSTEM_GROUPS = {"knowbe4"}  # silently ignored
```

### Active Campaign Detection
```python
ACTIVE_CAMPAIGN_STATUSES = {"active", "running", "in_progress", "in progress", "started"}
```
Used for both phishing and training active detection. Includes `"started"` to catch global-level campaigns that have launched but not yet completed.

### Health Scoring (0-100, backend only — never shown in UI)
| Check | Points |
|---|---|
| All 3 groups present | 40 |
| No empty groups, Manager = 1 member | 25 |
| Active phishing campaign | 20 |
| Active training campaign | 15 |
| Each rogue group | -10 (max -30) |

Status: >=80 green, >=50 yellow, <50 red

### API Methods (KnowBe4Client)
- `_get(path, params)` — all HTTP; retry 3x, backoff, 429/5xx handling
- `get_all_groups()` — paginated, active only. `None` = failure, `[]` = empty
- `get_phishing_campaigns()` / `get_training_campaigns()` — campaign lists
- `get_campaign_security_tests(cid)` — PSTs for a phishing campaign
- `get_security_test(pst_id)` — full stats for one PST
- `get_security_test_recipients(pst_id)` — paginated per-recipient results
- `get_training_enrollments(cid)` — paginated enrollment records

### Key Functions
- `_resolve_client(client_name)` — shared name-matching helper (exact → partial → disambiguation), used by all standalone functions
- `analyze_phishing_campaigns(kb, campaigns, include_pii)` — Campaign → PSTs → recipients. Top 10 campaigns, rates, repeat clickers, templates, avg time-to-click.
- `analyze_training_campaigns(kb, campaigns, include_pii)` — Enrollments via API, completion rates, content breakdown. Handles `"in_progress"` AND `"in progress"`.
- `get_phishing_analysis(client_name, include_pii)` — standalone phishing fetch, fast path (no full audit required)
- `get_training_analysis(client_name, include_pii)` — standalone training fetch, fast path (no full audit required)
- `get_group_config(client_name)` — standalone group fetch, fast path (no full audit required)
- `_generate_recommendations(breakdown, phishing, training)` — QBR action items
- `audit_all_clients_batch(include_pii)` — batch audit, sorted red→yellow→green. No side effects.
- `audit_single_client(client_name, include_pii)` — exact → partial match → disambiguation. MCP entry point.
- `audit_client(client, snapshot, include_pii)` — core audit. See `updated-plan.md` for return dict shape.
- `load_clients()` — auto-detects Fernet-encrypted vs plaintext `clients.json`

### Dashboard
Self-contained HTML, system fonts (`Segoe UI`, `Cascadia Code`). SPA navigation via `data-client` attribute + `openProfile(this.dataset.client)`.

---

## MCP Server — knowbe4_server.py

**Transport:** stdio (default) or HTTPS/SSE (`--https`) | **PII:** Option C (`include_pii=False` default)

### 10 Tools
| Tool | Type | PII | Description |
|------|------|-----|-------------|
| `audit_company` | Live | opt-in | Full audit of one client (15-30s) |
| `audit_all` | Live | opt-in | All 43 clients (2-5 min) |
| `get_client_snapshot` | Snapshot | opt-in | Last audit data, instant |
| `get_rogue_groups` | Snapshot | — | Rogue groups, scoped or all |
| `get_phishing_results` | Live | opt-in | Campaign-first phishing analysis (standalone, fast path) |
| `get_training_completion` | Live | opt-in | Campaign-first training analysis (standalone, fast path) |
| `get_group_configuration` | Live | — | Group setup and classification (standalone, fast path) |
| `get_drift_report` | Snapshot | — | Drift vs previous snapshot |
| `compare_template_performance` | Snapshot | — | Cross-client template stats |
| `list_clients` | Utility | — | Names only, never keys |

### 2 Campaign-First Prompts
- `audit-client-dashboard` — campaign-first single-client presentation (phishing rates, training completion, group config, recommendations)
- `audit-portfolio-dashboard` — campaign-first portfolio overview (aggregate campaign metrics, status distribution, client table)

### Security
- HTTPS refuses to start without valid cert/key (no plaintext fallback)
- Prompt arguments sanitized (regex whitelist, 100 char cap)
- Fernet decryption errors log generic message; key cleared from scope
- `_strip_audit_pii()` defense-in-depth on all tool responses
- `include_pii` passed through to audit engine (not just post-stripped)

**Critical patterns:** `os.chdir(AUDIT_DIR)` + silence logging before import. `asyncio.to_thread()` for blocking calls. Dynamic path: `Path(__file__).resolve().parent`.

---

## Code Standards
- Python 3.11+, type hints on all signatures
- All API through `KnowBe4Client._get()` only
- Logging via `log` — never `print()`
- `datetime.now(timezone.utc)` — never `utcnow()`
- Defensive `.get()` everywhere in training analysis (varying field shapes)
- New audit fields must also appear in snapshot JSON

---

## Known Limitations
- Training endpoint returns varying field shapes across tiers — `.get()` required
- `member_count` from `/groups` is cached ~15 min by KnowBe4
- Campaign results may be empty for scheduled-but-not-sent campaigns (normal)
- Snapshot drift keys on client name — renaming breaks history
- Repeat clicker + incomplete user emails in snapshots/dashboard = PII-sensitive files
