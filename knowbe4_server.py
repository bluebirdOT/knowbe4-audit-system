"""
KnowBe4 Audit MCP Server — dual transport (stdio + HTTPS)
JBIT Solutions | Phase 2

10 tools + 2 prompts for Claude Desktop.

Transport:
  Default: stdio (Claude Desktop spawns process directly)
  --https: HTTPS/SSE (production — techs connect by URL)

Dependencies: mcp, httpx, python-dotenv, cryptography (see requirements.txt)
"""

import sys
import os
import json
import copy
import asyncio
import logging
import argparse
from pathlib import Path
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.sse import SseServerTransport
from mcp import types
from starlette.applications import Starlette
from starlette.routing import Mount, Route

# ---------------------------------------------------------------------------
# Bootstrap: set working directory and silence logging BEFORE importing audit
# ---------------------------------------------------------------------------
# audit.py creates audit.log at module level using a relative path and logs
# to stdout. In stdio mode, stdout is the JSON-RPC channel — any non-JSON
# output corrupts the protocol. In HTTPS mode, we still silence for clean output.
AUDIT_DIR = str(Path(__file__).resolve().parent)
os.chdir(AUDIT_DIR)
sys.path.insert(0, AUDIT_DIR)

logging.getLogger().handlers = []
logging.getLogger().addHandler(logging.NullHandler())

from audit import (
    audit_single_client,
    audit_all_clients_batch,
    get_phishing_analysis,
    get_training_analysis,
    get_group_config,
    load_clients,
    load_latest_snapshot,
    ACTIVE_CAMPAIGN_STATUSES,
)

app = Server("knowbe4-audit")


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def _find_in_snapshot(snapshot: dict, client_name: str) -> dict | None:
    """Find a client in snapshot data using case-insensitive partial matching.

    Match order (same as audit_single_client):
      1. Exact case-insensitive match
      2. Single partial substring match
      3. None if ambiguous or not found
    """
    clients = snapshot.get("clients", [])
    name_lower = client_name.strip().lower()
    match = next(
        (c for c in clients if c.get("name", "").strip().lower() == name_lower),
        None,
    )
    if match:
        return match
    partials = [c for c in clients if name_lower in c.get("name", "").strip().lower()]
    if len(partials) == 1:
        return partials[0]
    return None


def _strip_phishing_pii(analysis: dict) -> dict:
    """Remove emails from repeat_clickers, replace with count."""
    result = copy.deepcopy(analysis)
    result["repeat_clicker_count"] = len(result.get("repeat_clickers", []))
    result["repeat_clickers"] = []
    return result


def _strip_training_pii(analysis: dict) -> dict:
    """Remove email/name from incomplete_users, replace with count per campaign."""
    result = copy.deepcopy(analysis)
    for campaign in result.get("campaigns", []):
        count = len(campaign.get("incomplete_users", []))
        campaign["incomplete_user_count"] = count
        campaign["incomplete_users"] = []
    return result


def _strip_audit_pii(audit_result: dict, include_pii: bool = False) -> dict:
    """Strip PII from a full audit result dict if include_pii is False.

    Applied to audit_company, audit_all, and get_client_snapshot responses
    to enforce Option C: aggregate counts by default, PII opt-in.
    """
    if include_pii:
        return audit_result
    result = copy.deepcopy(audit_result)
    if "phishing_analysis" in result:
        result["phishing_analysis"] = _strip_phishing_pii(result["phishing_analysis"])
    if "training_analysis" in result:
        result["training_analysis"] = _strip_training_pii(result["training_analysis"])
    return result


def _error(msg: str) -> list[types.TextContent]:
    """Return a structured error response."""
    return [types.TextContent(type="text", text=json.dumps({"error": msg}))]


# ---------------------------------------------------------------------------
# Dashboard prompt instructions — tell Claude how to render HTML artifacts
# ---------------------------------------------------------------------------
# These are the exact instruction strings embedded in MCP prompt responses.
# Claude Desktop reads them and generates self-contained HTML artifacts.
# IMPORTANT: Each prompt must stay under ~2000 characters to work reliably.

SINGLE_CLIENT_PROMPT = """\
Call the `audit_company` tool with client_name="{client_name}" and include_pii=false. \
If the result has an "error" field, show the error and stop.

Present the data in this order (professional, concise, management-ready):

1. **Phishing Campaign Performance**: Table with columns: Campaign Name, Status, Click Rate, \
Open Rate, Report Rate, Reply Rate, Recipients. Flag click rates >=20% as CRITICAL, >=10% as \
ELEVATED. Below the table show repeat_clicker_count and top_clicked_templates as a ranked list.

2. **Training Campaign Status**: Table with columns: Campaign Name, Status, Completion Rate, \
Enrolled, In Progress, Not Started. Flag completion <80% with a warning note.

3. **Recommendations**: Bulleted list from the recommendations array. Plain language.

4. **Group Configuration**: Only mention if there are rogue/unclassified groups or missing \
required groups (Manager, Phishing, Training). If all groups are correct, skip this section.

Do NOT generate an HTML artifact. Do NOT display health score point values. \
Keep the response text-based and suitable for copy-paste into a QBR deck.\
"""
# Design tokens (for optional HTML rendering): bg #0a0c10, surface #111318, border #252830,
# text #e8eaf0, muted #6b7280, green #22c55e, yellow #eab308, red #ef4444
# Fonts: 'Segoe UI', system-ui; mono: 'Cascadia Code', Consolas

PORTFOLIO_PROMPT = """\
Call the `audit_all` tool with include_pii=false. Present a professional portfolio overview:

1. **Portfolio KPIs**: From portfolio_kpis show: average click rate, average training completion \
rate, count of clients with/without active phishing campaigns, count with/without active training.

2. **Clients Needing Attention**: List clients with high click rates (>=10%) or low training \
completion (<80%). Sort by severity — highest click rate or lowest completion first. Include the \
specific metric that triggered the flag.

3. **Template Performance**: If phishing data is available across clients, show top clicked \
templates as a ranked list with template name, total clicks, and number of clients affected.

4. **Client Summary Table**: All clients with columns: Name, Active Phishing (yes/no), Click \
Rate, Active Training (yes/no), Completion Rate, Top Issue. Sort by click rate descending.

De-emphasize health scores — do not lead with red/yellow/green status unless the user asks. \
Focus on campaign metrics and actionable insights. Do NOT generate an HTML artifact. \
Keep the response text-based and suitable for portfolio review meetings.\
"""
# Design tokens (for optional HTML rendering): bg #0a0c10, surface #111318, border #252830,
# text #e8eaf0, muted #6b7280, green #22c55e, yellow #eab308, red #ef4444


# ---------------------------------------------------------------------------
# Prompt handlers
# ---------------------------------------------------------------------------

@app.list_prompts()
async def list_prompts() -> list[types.Prompt]:
    return [
        types.Prompt(
            name="audit-client-dashboard",
            description=(
                "Audit a single KnowBe4 client and render the results as a visual "
                "HTML dashboard artifact in Claude Desktop. Provide the client name."
            ),
            arguments=[
                types.PromptArgument(
                    name="client_name",
                    description="Company name to audit (partial names work)",
                    required=True,
                ),
            ],
        ),
        types.Prompt(
            name="audit-portfolio-dashboard",
            description=(
                "Audit ALL managed KnowBe4 clients and render a portfolio-wide "
                "HTML dashboard artifact with KPIs, status distribution, and client table. "
                "Takes 2-5 minutes for live API calls."
            ),
            arguments=[],
        ),
    ]


@app.get_prompt()
async def get_prompt(
    name: str, arguments: dict | None = None
) -> types.GetPromptResult:

    if name == "audit-client-dashboard":
        client_name = (arguments or {}).get("client_name", "")
        if not client_name.strip():
            raise ValueError("client_name argument is required.")
        # Sanitize: strip to alphanumeric, spaces, hyphens, ampersands, periods
        import re
        safe_name = re.sub(r"[^a-zA-Z0-9 &.\-']", "", client_name.strip())[:100]
        prompt_text = SINGLE_CLIENT_PROMPT.format(client_name=safe_name)
        return types.GetPromptResult(
            description=f"Audit dashboard for {client_name}",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=prompt_text),
                )
            ],
        )

    if name == "audit-portfolio-dashboard":
        return types.GetPromptResult(
            description="Portfolio-wide KnowBe4 audit dashboard",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=PORTFOLIO_PROMPT),
                )
            ],
        )

    raise ValueError(f"Unknown prompt: {name}")


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        # 1. audit_company — full client analysis
        types.Tool(
            name="audit_company",
            description=(
                "Full analysis of a single KnowBe4 client account. "
                "Returns phishing campaign performance (click/open/report rates, repeat clickers, templates), "
                "training completion data, actionable recommendations, and group configuration. "
                "Partial name matching supported. Makes live API calls — may take 15-30 seconds. "
                "Set include_pii=true to include employee email addresses in results."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Company/account name to audit. Partial names work.",
                    },
                    "include_pii": {
                        "type": "boolean",
                        "description": "If true, include email addresses in results. Default false.",
                        "default": False,
                    },
                },
                "required": ["client_name"],
            },
        ),
        # 2. audit_all — live audit of all clients
        types.Tool(
            name="audit_all",
            description=(
                "Full analysis of ALL managed KnowBe4 client accounts. "
                "Returns portfolio-level KPIs (avg click rate, avg completion rate, campaign coverage) "
                "plus per-client campaign performance, training status, and recommendations. "
                "WARNING: Makes live API calls to every client — typically takes 2-5 minutes. "
                "Set include_pii=true to include employee email addresses in results."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "include_pii": {
                        "type": "boolean",
                        "description": "If true, include email addresses in results. Default false.",
                        "default": False,
                    },
                },
            },
        ),
        # 3. get_client_snapshot — snapshot data, no API calls
        types.Tool(
            name="get_client_snapshot",
            description=(
                "Return the latest snapshot data for a client WITHOUT making live API calls. "
                "Instant — reads from the most recent audit snapshot on disk. "
                "Data is from the last full audit run, not real-time. "
                "Set include_pii=true to include employee email addresses in results."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Company name to look up. Partial names work.",
                    },
                    "include_pii": {
                        "type": "boolean",
                        "description": "If true, include email addresses in results. Default false.",
                        "default": False,
                    },
                },
                "required": ["client_name"],
            },
        ),
        # 4. get_rogue_groups — rogue group report from snapshot
        types.Tool(
            name="get_rogue_groups",
            description=(
                "Return a report of unauthorized (rogue) groups from the latest snapshot. "
                "If client_name is provided, scoped to that client. "
                "If omitted, returns all clients that have rogue groups. "
                "Instant — reads from snapshot, no API calls."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Optional. Company name to scope the report. Omit for portfolio-wide.",
                    }
                },
            },
        ),
        # 5. get_phishing_results — fast, phishing-only
        types.Tool(
            name="get_phishing_results",
            description=(
                "Get phishing campaign results for a client — click rates, open rates, report rates, "
                "repeat clickers, template performance, and per-PST breakdowns. "
                "FAST — fetches only phishing data (5-15 seconds), skips groups and training. "
                "Set include_pii=true to include repeat clicker email addresses."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Company name to audit. Partial names work.",
                    },
                    "include_pii": {
                        "type": "boolean",
                        "description": "If true, include email addresses in results. Default false.",
                        "default": False,
                    },
                },
                "required": ["client_name"],
            },
        ),
        # 6. get_training_completion — fast, training-only
        types.Tool(
            name="get_training_completion",
            description=(
                "Get training campaign status for a client — enrollment counts, completion rates, "
                "content module breakdown, and incomplete user tracking. "
                "FAST — fetches only training data (5-15 seconds), skips groups and phishing. "
                "Set include_pii=true to include incomplete user names and email addresses."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Company name to audit. Partial names work.",
                    },
                    "include_pii": {
                        "type": "boolean",
                        "description": "If true, include email addresses and names. Default false.",
                        "default": False,
                    },
                },
                "required": ["client_name"],
            },
        ),
        # 7. get_drift_report — drift from snapshot
        types.Tool(
            name="get_drift_report",
            description=(
                "Return configuration drift data vs the previous snapshot. "
                "Shows new groups, deleted groups, and member count changes >=10%. "
                "If client_name is provided, scoped to that client. "
                "If omitted, returns all clients with detected drift. "
                "Instant — reads from snapshot, no API calls."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Optional. Company name to scope. Omit for portfolio-wide.",
                    }
                },
            },
        ),
        # 8. compare_template_performance — cross-client from snapshot
        types.Tool(
            name="compare_template_performance",
            description=(
                "Return cross-client phishing template performance from the latest snapshot. "
                "Shows which templates get clicked most, how many clients are affected, "
                "and which clients have no recent phishing test data. "
                "Instant — reads from snapshot, no API calls."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        # 9. get_group_configuration — fast, groups-only
        types.Tool(
            name="get_group_configuration",
            description=(
                "Check KnowBe4 group setup for a client — classified groups (Manager, Phishing, Training), "
                "rogue/unauthorized groups, member counts, and parity check. "
                "FAST — fetches only group data (3-5 seconds), skips campaigns and scoring."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "client_name": {
                        "type": "string",
                        "description": "Company name to check. Partial names work.",
                    },
                },
                "required": ["client_name"],
            },
        ),
        # 10. list_clients — client names only
        types.Tool(
            name="list_clients",
            description=(
                "Return a sorted list of all managed client account names. "
                "Use this for disambiguation when a partial name matches multiple clients. "
                "Returns names only — never API keys or regions."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
    ]


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------

@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:

    # --- 1. audit_company (live, single client — campaign-first response) ---
    if name == "audit_company":
        client_name = arguments.get("client_name", "")
        if not client_name.strip():
            return _error("client_name is required.")
        include_pii = arguments.get("include_pii", False)
        raw = await asyncio.to_thread(audit_single_client, client_name, include_pii)
        raw = _strip_audit_pii(raw, include_pii)
        if raw.get("error"):
            return [types.TextContent(type="text", text=json.dumps(raw, indent=2))]
        # Restructure: campaigns first, groups/score last
        result = {
            "client": raw.get("name"),
            "retrieved_at": raw.get("audited_at"),
            "phishing_summary": {
                "total_campaigns": raw.get("phishing_campaigns_count", 0),
                "campaigns": raw.get("phishing_analysis", {}).get("campaigns", []),
                "repeat_clickers": raw.get("phishing_analysis", {}).get("repeat_clickers", []),
                "top_clicked_templates": raw.get("phishing_analysis", {}).get("top_clicked_templates", []),
            },
            "training_summary": {
                "total_campaigns": raw.get("training_campaigns_count", 0),
                "campaigns": raw.get("training_analysis", {}).get("campaigns", []),
            },
            "recommendations": raw.get("recommendations", []),
            "group_configuration": {
                "classified_groups": raw.get("classified_groups"),
                "rogue_groups": raw.get("score_breakdown", {}).get("unauthorized_groups", {}).get("rogue_names", []),
                "member_counts": raw.get("score_breakdown", {}).get("member_counts"),
                "drift": raw.get("drift"),
            },
            "health_score": raw.get("score"),
            "health_status": raw.get("status"),
        }
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 2. audit_all (live, all clients — with portfolio KPIs) ---
    if name == "audit_all":
        include_pii = arguments.get("include_pii", False)
        results = await asyncio.to_thread(audit_all_clients_batch, include_pii)
        results = [_strip_audit_pii(r, include_pii) for r in results]
        # Compute portfolio-level campaign KPIs
        click_rates = []
        completion_rates = []
        with_phishing = 0
        with_training = 0
        without_phishing = 0
        without_training = 0
        for r in results:
            if r.get("error"):
                continue
            phish = r.get("phishing_analysis", {})
            train = r.get("training_analysis", {})
            for c in phish.get("campaigns", []):
                cr = c.get("click_rate")
                if cr is not None:
                    click_rates.append(cr)
            for c in train.get("campaigns", []):
                cr = c.get("completion_rate")
                if cr is not None:
                    completion_rates.append(cr)
            if r.get("phishing_campaigns_count", 0) > 0:
                with_phishing += 1
            else:
                without_phishing += 1
            if r.get("training_campaigns_count", 0) > 0:
                with_training += 1
            else:
                without_training += 1
        summary = {
            "total_clients": len(results),
            "portfolio_kpis": {
                "avg_click_rate": round(sum(click_rates) / len(click_rates), 1) if click_rates else None,
                "avg_completion_rate": round(sum(completion_rates) / len(completion_rates), 1) if completion_rates else None,
                "clients_with_active_phishing": with_phishing,
                "clients_without_phishing": without_phishing,
                "clients_with_active_training": with_training,
                "clients_without_training": without_training,
            },
            "status_counts": {
                "green": sum(1 for r in results if r.get("status") == "green"),
                "yellow": sum(1 for r in results if r.get("status") == "yellow"),
                "red": sum(1 for r in results if r.get("status") == "red"),
                "errors": sum(1 for r in results if r.get("error")),
            },
            "clients": results,
        }
        return [types.TextContent(type="text", text=json.dumps(summary, indent=2))]

    # --- 3. get_client_snapshot (snapshot, single client) ---
    if name == "get_client_snapshot":
        client_name = arguments.get("client_name", "")
        if not client_name.strip():
            return _error("client_name is required.")
        include_pii = arguments.get("include_pii", False)
        snapshot = load_latest_snapshot()
        if not snapshot:
            return _error("No snapshot found. Run a full audit first.")
        client_data = _find_in_snapshot(snapshot, client_name)
        if not client_data:
            available = sorted(c.get("name", "") for c in snapshot.get("clients", []))
            return _error(
                f"Client '{client_name}' not found in snapshot. "
                f"Available: {', '.join(available)}"
            )
        client_data = _strip_audit_pii(client_data, include_pii)
        result = {
            "snapshot_timestamp": snapshot.get("run_timestamp"),
            "client": client_data,
        }
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 4. get_rogue_groups (snapshot, scoped or all) ---
    if name == "get_rogue_groups":
        snapshot = load_latest_snapshot()
        if not snapshot:
            return _error("No snapshot found. Run a full audit first.")
        client_name = arguments.get("client_name")
        if client_name and client_name.strip():
            client_data = _find_in_snapshot(snapshot, client_name)
            if not client_data:
                return _error(f"Client '{client_name}' not found in snapshot.")
            rogue = client_data.get("classified_groups", {}).get("Unclassified", [])
            rogue_names = client_data.get("score_breakdown", {}).get(
                "unauthorized_groups", {}
            ).get("rogue_names", [])
            result = {
                "client": client_data.get("name"),
                "rogue_group_count": len(rogue),
                "rogue_names": rogue_names,
                "rogue_groups": rogue,
            }
        else:
            report = []
            for c in snapshot.get("clients", []):
                rogue = c.get("classified_groups", {}).get("Unclassified", [])
                if rogue:
                    rogue_names = c.get("score_breakdown", {}).get(
                        "unauthorized_groups", {}
                    ).get("rogue_names", [])
                    report.append({
                        "client": c.get("name"),
                        "rogue_group_count": len(rogue),
                        "rogue_names": rogue_names,
                        "rogue_groups": rogue,
                    })
            result = {
                "snapshot_timestamp": snapshot.get("run_timestamp"),
                "clients_with_rogue_groups": len(report),
                "total_clients": len(snapshot.get("clients", [])),
                "report": report,
            }
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 5. get_phishing_results (fast standalone, PII opt-in) ---
    if name == "get_phishing_results":
        client_name = arguments.get("client_name", "")
        if not client_name.strip():
            return _error("client_name is required.")
        include_pii = arguments.get("include_pii", False)
        result = await asyncio.to_thread(get_phishing_analysis, client_name, include_pii)
        if result.get("error"):
            return [types.TextContent(type="text", text=json.dumps(result, indent=2))]
        if not include_pii:
            result["phishing_analysis"] = _strip_phishing_pii(result.get("phishing_analysis", {}))
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 6. get_training_completion (fast standalone, PII opt-in) ---
    if name == "get_training_completion":
        client_name = arguments.get("client_name", "")
        if not client_name.strip():
            return _error("client_name is required.")
        include_pii = arguments.get("include_pii", False)
        result = await asyncio.to_thread(get_training_analysis, client_name, include_pii)
        if result.get("error"):
            return [types.TextContent(type="text", text=json.dumps(result, indent=2))]
        if not include_pii:
            result["training_analysis"] = _strip_training_pii(result.get("training_analysis", {}))
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 7. get_drift_report (snapshot, scoped or all) ---
    if name == "get_drift_report":
        snapshot = load_latest_snapshot()
        if not snapshot:
            return _error("No snapshot found. Run a full audit first.")
        client_name = arguments.get("client_name")
        if client_name and client_name.strip():
            client_data = _find_in_snapshot(snapshot, client_name)
            if not client_data:
                return _error(f"Client '{client_name}' not found in snapshot.")
            result = {
                "client": client_data.get("name"),
                "drift": client_data.get("drift", {}),
            }
        else:
            report = []
            for c in snapshot.get("clients", []):
                drift = c.get("drift", {})
                has_drift = (
                    drift.get("new_groups")
                    or drift.get("deleted_groups")
                    or drift.get("member_changes")
                    or drift.get("new_client")
                )
                if has_drift:
                    report.append({
                        "client": c.get("name"),
                        "drift": drift,
                    })
            result = {
                "snapshot_timestamp": snapshot.get("run_timestamp"),
                "clients_with_drift": len(report),
                "total_clients": len(snapshot.get("clients", [])),
                "report": report,
            }
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 8. compare_template_performance (snapshot, cross-client) ---
    if name == "compare_template_performance":
        snapshot = load_latest_snapshot()
        if not snapshot:
            return _error("No snapshot found. Run a full audit first.")
        template_map = {}  # template_name -> {total_clicks, clients: set}
        clients_without_phishing = []
        for c in snapshot.get("clients", []):
            phishing = c.get("phishing_analysis", {})
            templates = phishing.get("top_clicked_templates", [])
            if not templates and not phishing.get("campaigns"):
                clients_without_phishing.append(c.get("name"))
                continue
            for t in templates:
                tname = t.get("template", "Unknown")
                clicks = t.get("total_clicks", 0)
                if tname not in template_map:
                    template_map[tname] = {"total_clicks": 0, "clients": []}
                template_map[tname]["total_clicks"] += clicks
                template_map[tname]["clients"].append(c.get("name"))
        ranked = sorted(
            [
                {
                    "template": tname,
                    "total_clicks": data["total_clicks"],
                    "clients_affected": len(data["clients"]),
                    "client_names": data["clients"],
                }
                for tname, data in template_map.items()
            ],
            key=lambda x: x["total_clicks"],
            reverse=True,
        )
        result = {
            "snapshot_timestamp": snapshot.get("run_timestamp"),
            "templates": ranked[:20],
            "clients_without_phishing_data": sorted(clients_without_phishing),
            "clients_without_phishing_count": len(clients_without_phishing),
        }
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 9. get_group_configuration (fast standalone, groups only) ---
    if name == "get_group_configuration":
        client_name = arguments.get("client_name", "")
        if not client_name.strip():
            return _error("client_name is required.")
        result = await asyncio.to_thread(get_group_config, client_name)
        if result.get("error"):
            return [types.TextContent(type="text", text=json.dumps(result, indent=2))]
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- 10. list_clients (utility) ---
    if name == "list_clients":
        clients = load_clients()
        names = sorted(c.get("name", "") for c in clients)
        result = {"total_clients": len(names), "clients": names}
        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    # --- Unknown tool ---
    return _error(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# Transport: stdio (default) or HTTPS/SSE (--https flag)
# ---------------------------------------------------------------------------

sse = SseServerTransport("/messages/")


async def _handle_sse(request):
    """Handle SSE connection from Claude Desktop (HTTPS mode)."""
    async with sse.connect_sse(
        request.scope, request.receive, request._send,
    ) as streams:
        await app.run(streams[0], streams[1], app.create_initialization_options())


starlette_app = Starlette(
    routes=[
        Route("/sse", endpoint=_handle_sse),
        Mount("/messages/", app=sse.handle_post_message),
    ],
)


async def _run_stdio():
    """Run stdio transport — Claude Desktop spawns this process."""
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


def _run_https():
    """Run HTTPS/SSE transport — production deployment on VM."""
    import uvicorn

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "8000"))
    certfile = os.environ.get("MCP_SSL_CERT", str(Path(AUDIT_DIR) / "server.crt"))
    keyfile = os.environ.get("MCP_SSL_KEY", str(Path(AUDIT_DIR) / "server.key"))

    ssl_kwargs = {}
    if Path(certfile).exists() and Path(keyfile).exists():
        ssl_kwargs["ssl_certfile"] = certfile
        ssl_kwargs["ssl_keyfile"] = keyfile
        protocol = "https"
    else:
        print(f"ERROR: SSL cert/key not found at {certfile} / {keyfile}")
        print("HTTPS mode requires a valid certificate. Generate one with:")
        print('  openssl req -x509 -newkey rsa:4096 -keyout server.key -out server.crt \\')
        print('    -days 365 -nodes -subj "/CN=knowbe4-audit.jbit.local"')
        sys.exit(1)

    print(f"KnowBe4 Audit MCP Server starting on {protocol}://{host}:{port}/sse")
    uvicorn.run(starlette_app, host=host, port=port, **ssl_kwargs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KnowBe4 Audit MCP Server")
    parser.add_argument(
        "--https", action="store_true",
        help="Run HTTPS/SSE transport instead of stdio (production mode)",
    )
    args = parser.parse_args()

    if args.https or os.environ.get("MCP_TRANSPORT") == "https":
        _run_https()
    else:
        asyncio.run(_run_stdio())
