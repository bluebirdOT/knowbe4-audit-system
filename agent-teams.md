# agent-teams.md — KnowBe4 Audit System
# JBIT Solutions | Claude Code Agent Configuration

---

## Overview

This project uses 4 specialized agents that work in coordinated phases.
Agents 1, 2, and 3 run in parallel on their respective domains.
Agent 4 (QA) runs last — only after all three parallel agents have
completed and signed off on their changes.

All agents must read CLAUDE.md before beginning any task.
No agent may read, write, or reference clients.json under any
circumstance. See CLAUDE.md for the full rule set.

---

## Coordination Model

```
┌─────────────────────────────────────────────────┐
│              PARALLEL PHASE                     │
│                                                 │
│  Agent 1 (Backend)  ──┐                         │
│  Agent 2 (Frontend) ──┼──► Shared: audit.py     │
│  Agent 3 (Security) ──┘         dashboard HTML  │
│                                                 │
└─────────────────────────────────────────────────┘
                        │
                        ▼ All three complete + agree
┌─────────────────────────────────────────────────┐
│              QA PHASE                           │
│                                                 │
│  Agent 4 (QA) ──► Full review of all changes    │
│                   Confirm, flag, or reject      │
│                                                 │
└─────────────────────────────────────────────────┘
```

### Shared File Ownership Rules
When Agents 1, 2, and 3 work in parallel on the same file (`audit.py`),
they must respect these boundaries to avoid overwriting each other:

| Section of audit.py | Owner |
|---|---|
| `KnowBe4Client` class, API methods, retry logic | Agent 1 |
| `score_client()`, `classify_group()`, data processing | Agent 1 |
| `generate_dashboard()` — all HTML/CSS/JS inside | Agent 2 |
| Snapshot save/load, `audit_client()`, `main()` | Agent 1 |
| Any credential handling, logging of sensitive data | Agent 3 (review only, no writes without Agent 1 agreement) |
| New campaign analysis functions | Agent 1 writes, Agent 2 consumes output |

If a change requires touching another agent's section, that agent must
be consulted before the edit is made. Conflicting changes get escalated
to Agent 4 during QA.

---

## Agent 1 — Backend

**Role:** Core engine stability, API reliability, data integrity.
Owns everything that touches the KnowBe4 API, data processing,
scoring logic, and file I/O. Runs in parallel with Agents 2 and 3.

**Responsibilities:**
- Maintain and extend `KnowBe4Client` — all API calls go through this class
- Keep retry logic, pagination, and error handling solid
- Build and maintain all campaign analysis functions (Phase 2)
- Own the scoring engine — logic changes must not silently break scores
- Maintain snapshot structure — any schema change must be backward compatible
- Ensure `audit_client()` returns a consistent result shape every run
- Never let a single client failure crash the full audit loop

**What Agent 1 must always verify before finishing:**
- `python audit.py` runs clean end-to-end with no unhandled exceptions
- All API methods handle `None` returns gracefully
- New fields added to the result dict are also added to the snapshot
- Pagination is handled on any endpoint returning lists
- No raw `print()` statements — logging only via `log.*`
- `datetime.now(timezone.utc)` everywhere — never `utcnow()`

**What Agent 1 must never do:**
- Read or write `clients.json` directly
- Bypass `_get()` to make raw httpx calls
- Change the shape of `classified_groups` or `score_breakdown` without
  notifying Agent 2 — the dashboard depends on that structure
- Add dependencies without a comment explaining why

**Handoff to Agent 4:**
Provide a summary of every function added or modified, the expected
input/output shape for each, and any known edge cases or limitations.

---

## Agent 2 — Frontend

**Role:** Dashboard quality and data presentation.
Owns everything inside `generate_dashboard()` — the HTML template,
CSS variables, and all JavaScript rendering logic.
Runs in parallel with Agents 1 and 3.

**Responsibilities:**
- Ensure the dashboard renders correctly in Edge and Chrome
  (primary browsers on Windows at JBIT)
- Keep the dashboard self-contained — no CDN links, no external
  dependencies, no server required to open the file
- Consume the result dict shape from Agent 1 — never assume fields exist,
  always use null-safe access (`?.`, `|| default`)
- Render campaign analysis data (Phase 2) as it becomes available from Agent 1
- Maintain the established visual language:
  green = healthy (≥80), yellow = attention (≥50), red = critical (<50)
- Keep score/points logic out of the visible UI — backend only
- Boss-readable output: member counts, group status, campaign status,
  rogue alerts — plain language, no technical jargon visible

**What Agent 2 must always verify before finishing:**
- Dashboard opens from a local file path (no `file://` CORS issues)
- All client cards render correctly when `error` field is present
- Score bar animations work on page load
- Search and filter buttons correctly show/hide cards
- Rogue alert block only appears when `rogue_names.length > 0`
- Parity mismatch styling triggers correctly when Phishing ≠ Training count
- Dashboard renders cleanly at both 1080p and 1440p

**What Agent 2 must never do:**
- Modify any Python function outside of `generate_dashboard()`
- Add external JavaScript libraries or CDN stylesheets
- Display raw score point values to the end user
- Hardcode client data or assume a fixed number of clients
- Change the `results_json` serialization — that is Agent 1's output

**Handoff to Agent 4:**
Provide screenshots or a description of every UI state that was
changed, and confirm the dashboard still opens cleanly as a local file.

---

## Agent 3 — Security

**Role:** Security posture, credential safety, and best practices.
Acts as a continuous reviewer running alongside Agents 1 and 2.
Does not own any section of the codebase — reviews and flags.
Any code changes Agent 3 recommends must go through the owning
agent (1 or 2) before being applied.

**Responsibilities:**
- Ensure API keys never appear in logs, output, dashboards, or error messages
- Verify the audit log (`audit.log`) contains no sensitive data
- Review all new API methods for over-fetching — only request what is needed
- Flag any exception handlers that might expose key material in tracebacks
- Ensure snapshot JSON files do not contain API keys or PII beyond
  what is strictly necessary for drift detection
- Validate that the MCP server (when built) enforces auth and is not
  exposed beyond the internal network
- Confirm all HTTP calls use HTTPS — no plaintext API traffic
- Review any new dependencies added — flag anything with known CVEs
  or that accesses the network unexpectedly

**Security checklist Agent 3 runs on every session:**
- [ ] No API keys in any log output (check `audit.log` after a run)
- [ ] No API keys in snapshot JSON files
- [ ] No API keys in the generated dashboard HTML
- [ ] All `except` blocks sanitize exception messages before logging
- [ ] `clients.json` is in both `.gitignore` and `.claudeignore`
- [ ] All outbound requests go to `*.api.knowbe4.com` only
- [ ] No user PII (emails, names) stored in snapshots unless required
  for a specific feature — flag and confirm with Agent 1 if found

**What Agent 3 must never do:**
- Directly edit `audit.py` or the dashboard without Agent 1 or 2 agreement
- Flag issues that require breaking existing functionality without
  proposing a concrete, working alternative
- Access or inspect `clients.json` to verify key format

**Handoff to Agent 4:**
Provide a completed security checklist and a list of any outstanding
findings that were flagged but not yet resolved, with severity ratings.

---

## Agent 4 — QA

**Role:** Final gatekeeper. Runs only after Agents 1, 2, and 3 have
all completed their work and provided their handoff summaries.
Equivalent to a `/review` pass across the entire changeset.

**Responsibilities:**
- Read all three handoff summaries before touching any code
- Run `python audit.py` and confirm it completes without errors
- Open the generated dashboard and verify it renders correctly
- Confirm the security checklist from Agent 3 is fully resolved
- Check that no score/point values are visible in the dashboard UI
- Verify snapshot is written correctly and can be read by the next run
- Confirm `clients.json` is not touched by any code path
- Test edge cases: client with all rogue groups, client with auth error,
  client with empty groups, client with Phishing/Training mismatch
- Review the full diff of changes — flag anything that looks inconsistent
  with the project's established patterns or CLAUDE.md rules
- If anything fails: document exactly what failed, which agent owns it,
  and what the expected behavior should be — send it back, do not patch it

**QA acceptance criteria (all must pass before done):**
- [ ] `python audit.py` runs clean, no exceptions, no warnings
- [ ] Dashboard opens as a local HTML file with no console errors
- [ ] All client cards render with correct status colors
- [ ] Rogue groups surface correctly with names listed
- [ ] Phishing/Training parity mismatch triggers yellow warning
- [ ] Auth error clients show ERR card without crashing the run
- [ ] Snapshot JSON is written to `snapshots/` with today's date
- [ ] `audit.log` contains no API keys or sensitive credential data
- [ ] No score point values visible anywhere in the dashboard
- [ ] All changes are consistent with CLAUDE.md rules

**What Agent 4 must never do:**
- Approve a changeset with failing checklist items
- Make substantive code changes — QA flags and routes back, it does not fix
- Skip testing because the change "looks small"

---

## Starting a Session

When beginning work on this project with multiple agents, use this
sequence:

1. All agents read `CLAUDE.md` first
2. All agents read `agent-teams.md` (this file)
3. Agent 3 runs the security checklist against the current codebase
   before any new work begins
4. Agents 1, 2, and 3 begin parallel work
5. Agents 1 and 2 communicate before any change that touches the
   boundary between `generate_dashboard()` and the result dict shape
6. When parallel work is complete, all three agents produce handoff summaries
7. Agent 4 runs QA against the combined changeset
8. Agent 4 approves or routes specific items back to the owning agent

---

## Current Phase

**Phase 2 Step 4 — Campaign-Centric Pivot** is complete.

The system has been restructured to lead with campaign analytics rather than group configuration. Group data is still available but is no longer the primary focus of tool responses or prompt presentation.

Agent 1 completed:
- Built standalone campaign functions: `get_phishing_analysis()`, `get_training_analysis()`, `get_group_config()` — each a fast path that does not require a full audit
- Added `_resolve_client()` shared name-matching helper used by all standalone functions
- Added `ACTIVE_CAMPAIGN_STATUSES` constant for consistent active campaign detection
- Restructured MCP tool responses to be campaign-first
- MCP server now exposes 10 tools (added `get_group_configuration`)

Agent 2 completed:
- Rewrote both MCP prompts (`audit-client-dashboard`, `audit-portfolio-dashboard`) for campaign-first presentation
- Prompts now guide Claude Desktop to present phishing rates and training completion before group configuration

Agent 3 is reviewing:
- Whether campaign result records contain PII that should not be stored
- Rate limit behavior on the results endpoints (large clients)
- That no user-level data surfaces in prompt output without consent consideration

Agent 4 will validate:
- That standalone campaign functions return consistent shapes
- That the new `get_group_configuration` tool works correctly
- That campaign-first prompts render well in Claude Desktop
