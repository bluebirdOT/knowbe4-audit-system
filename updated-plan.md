# KnowBe4 Audit System — Development Plan
## JBIT Solutions | Updated 2026-04-03

## End Goal

Centralized MCP server where every technician's Claude Desktop can audit any client's
**campaign performance** — phishing click rates, training completion, repeat clickers,
template effectiveness — and get professional, presentation-ready results.
`clients.json` encrypted at rest. API keys never touch Claude.

---

## Current Priorities (in order)

1. **Deploy to production VM** (Windows or Linux — boss decides)
2. **Test MCP tools via Claude Desktop** — verify campaign data flows correctly
3. **Phase 3 — Template intelligence, score trends, auto-schedule**

---

## Completed Phases

| Phase | Status | Description |
|-------|--------|-------------|
| Phase 1 | COMPLETE | Group audit, scoring, drift, HTML dashboard (2026-03-30) |
| Phase 2 Step 1 | COMPLETE | Campaign analysis, SPA dashboard, single-client CLI |
| Phase 2 Step 2 | COMPLETE | stdio MCP server, 9 tools, PII Option C |
| Phase 2 Step 2.5 | COMPLETE | MCP prompts for dashboard rendering in Claude Desktop |
| Phase 2 Step 3 | COMPLETE | HTTPS/SSE transport, encryption at rest, security hardened |
| Phase 2 Step 4 | COMPLETE | Campaign-centric pivot: standalone functions, 10 tools, campaign-first prompts (2026-04-03) |

---

## Architecture — Campaign-Centric, Dual Transport

`knowbe4_server.py` handles both stdio and HTTPS. 10 tools + 2 prompts.

**Design principle:** Campaign analytics first, group configuration available on demand.
Standalone functions (`get_phishing_analysis`, `get_training_analysis`, `get_group_config`)
provide fast paths that skip the full audit pipeline.

- **stdio** (default): Claude Desktop spawns the process directly
- **HTTPS** (`--https` flag): Production mode, self-signed TLS cert, techs connect by URL

```
[Tech's Claude Desktop] → HTTPS/SSE → [VM: knowbe4_server.py --https]
    → imports audit.py → HTTPS → [KnowBe4 API]
    → clients.json (Fernet-encrypted, key in env var)
```

### MCP Tool Response Structure

`audit_company` returns campaign-first:
```python
{
    "client": str, "retrieved_at": str,
    "phishing_summary": { "total_campaigns", "campaigns": [...], "repeat_clickers", "top_clicked_templates" },
    "training_summary": { "total_campaigns", "campaigns": [...] },
    "recommendations": list[str],
    "group_configuration": { "classified_groups", "rogue_groups", "member_counts", "drift" },
    "health_score": int, "health_status": str,  # kept for compat, de-emphasized
}
```

`audit_all` includes portfolio KPIs:
```python
{
    "total_clients": int,
    "portfolio_kpis": {
        "avg_click_rate", "avg_completion_rate",
        "clients_with_active_phishing", "clients_without_phishing",
        "clients_with_active_training", "clients_without_training",
    },
    "status_counts": { "green", "yellow", "red", "errors" },
    "clients": [...]
}
```

### Security
- HTTPS mandatory in production (refuses to start without cert/key)
- `clients.json` encrypted with Fernet; key in `KNOWBE4_ENCRYPTION_KEY` env var
- Default bind: `127.0.0.1` (override via `MCP_HOST` for LAN access)
- Input sanitization on prompt arguments (regex whitelist, 100 char cap)
- PII opt-in only (`include_pii=False` default on all tools)
- API keys never in tool responses, never in logs
- Decryption errors log generic message; key cleared from scope immediately

### Env Vars
| Var | Default | Purpose |
|-----|---------|---------|
| `MCP_HOST` | `127.0.0.1` | Bind address |
| `MCP_PORT` | `8000` | HTTPS port |
| `MCP_SSL_CERT` | `./server.crt` | TLS certificate path |
| `MCP_SSL_KEY` | `./server.key` | TLS private key path |
| `MCP_TRANSPORT` | (unset) | Set to `https` as alternative to `--https` flag |
| `KNOWBE4_ENCRYPTION_KEY` | (unset) | Fernet key for clients.json decryption |

---

## Standalone Function Return Shapes

### `get_phishing_analysis(client_name, include_pii)` — fast path, 5-15s
```python
{
    "client": str,
    "total_campaigns": int,
    "active_campaigns": int,
    "campaign_overview": [{ "name", "status", "start_date", "end_date" }],
    "phishing_analysis": { ... },  # same shape as audit_client().phishing_analysis
    "retrieved_at": str,
}
```

### `get_training_analysis(client_name, include_pii)` — fast path, 5-15s
```python
{
    "client": str,
    "total_campaigns": int,
    "active_campaigns": int,
    "campaign_overview": [{ "name", "status", "start_date", "end_date", "modules" }],
    "training_analysis": { ... },  # same shape as audit_client().training_analysis
    "retrieved_at": str,
}
```

### `get_group_config(client_name)` — fast path, 3-5s
```python
{
    "client": str,
    "total_groups": int,
    "classified_groups": { "Manager": [...], "Phishing": [...], "Training": [...], "Unclassified": [...] },
    "member_counts": { "manager", "phishing", "training" },
    "rogue_groups": list[str],
    "rogue_count": int,
    "parity_match": bool | None,
    "missing_groups": list[str],
    "retrieved_at": str,
}
```

---

## Open Tech Debt

| # | Sev | Item |
|---|-----|------|
| 1 | HIGH | Campaign analysis empty for some clients — API key permissions, not code |
| 2 | MED | PII in snapshots/dashboard HTML — treat files as sensitive |
| 3 | LOW | No auth middleware on HTTPS endpoint — acceptable for internal LAN |
| 4 | LOW | `audited_at` strips tzinfo before labeling UTC — cosmetic |
| 5 | LOW | `end_date` comparison uses string ordering — fragile if API returns timezone suffix |

---

## Audit Result Dict Shape (audit_client — unchanged)

Every `audit_single_client()` / `audit_client()` returns:

```python
{
    "name": str, "score": int, "status": str,  # green/yellow/red
    "score_breakdown": { ... },  # per-check pass/fail with detail
    "recommendations": list[str],
    "classified_groups": { "Manager": [...], "Phishing": [...], "Training": [...], "Unclassified": [...] },
    "raw_groups": list[dict],
    "phishing_campaigns_count": int,
    "phishing_campaigns_detail": [{ "name", "status", "start_date", "end_date" }],
    "training_campaigns_count": int,
    "training_campaigns_detail": [{ "name", "status", "start_date", "end_date", "modules" }],
    "phishing_analysis": {
        "campaigns": [{  # top 10, each with PST-level stats
            "id", "name", "status", "total_recipients", "security_test_count",
            "click_count", "click_rate", "open_rate", "report_rate",
            "reply_rate", "data_entry_rate", "phish_prone_percentage",
            "template_clicks": { name: count },
            "avg_time_to_click_minutes": float | None,
            "security_tests": [{ pst_id, name, status, counts... }],
        }],
        "repeat_clickers": [{ "email", "click_count" }],  # PII-gated
        "top_clicked_templates": [{ "template", "total_clicks" }],
    },
    "training_analysis": {
        "campaigns": [{
            "id", "name", "status", "total_enrolled",
            "completed_count", "completion_rate",
            "in_progress_count", "not_started_count",
            "incomplete_users": [{ "email", "name", "status" }],  # PII-gated
            "content_breakdown": { module: { "passed", "in_progress", "not_started" } },
        }]
    },
    "drift": { "new_groups", "deleted_groups", "member_changes", "new_client" },
    "audited_at": str,
}
```

Error shape: `{ "name", "error": str, "status": "red", "score": 0 }`

Note: This dict is unchanged for snapshot compatibility. The MCP layer in `knowbe4_server.py`
restructures the response for `audit_company` to put campaigns first — see "MCP Tool Response
Structure" above.

---

## Phase 3 — Planned

- Template intelligence: rotation gap detection (unused 90+ days), difficulty distribution
- Score trends over time ("improved from 65 -> 80 since last audit")
- Auto-schedule weekly audit via cron, email summary on red clients
