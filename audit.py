"""
KnowBe4 Multi-Account Audit System
JBIT Solutions — Internal Tool
Author: Will (IT MSP Intern)

Usage:
    python audit.py

Reads clients.json, audits all accounts, saves JSON snapshot,
and generates a self-contained HTML dashboard.

Requirements:
    pip install httpx python-dotenv openpyxl jinja2
"""

import json
import os
import sys
import time
import logging
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv

load_dotenv()

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────

CLIENTS_FILE = Path("clients.json")
SNAPSHOTS_DIR = Path("snapshots")
REPORTS_DIR = Path("reports")

REGION_BASE_URLS = {
    "us": "https://us.api.knowbe4.com/v1",
    "eu": "https://eu.api.knowbe4.com/v1",
    "ca": "https://ca.api.knowbe4.com/v1",
}

# The only groups that should ever exist in a client account.
# Approved as both "KnowBe4 - Name" (with spaces) and "KnowBe4-Name" (no spaces)
# since KnowBe4 creates both formats across accounts. Case-insensitive exact match.
VALID_GROUP_NAMES = {
    "knowbe4 - manager":  "Manager",
    "knowbe4 - phishing": "Phishing",
    "knowbe4 - training": "Training",
    "knowbe4-manager":    "Manager",   # no-space variant
    "knowbe4-phishing":   "Phishing",  # no-space variant
    "knowbe4-training":   "Training",  # no-space variant
}

# KnowBe4 system groups that are auto-created and cannot be deleted.
# These are silently ignored rather than flagged as rogue.
SYSTEM_GROUPS = {"knowbe4"}

# Health score weights (must sum to 100)
SCORE_WEIGHTS = {
    "all_group_types_present": 40,
    "no_empty_groups": 25,
    "active_phishing_campaign": 20,
    "active_training_campaign": 15,
}

# Campaign statuses that indicate an active/running campaign.
# KnowBe4 API uses varying status strings depending on how a campaign was triggered.
ACTIVE_CAMPAIGN_STATUSES = {"active", "running", "in_progress", "in progress", "started"}

MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2  # seconds
REQUEST_TIMEOUT = 30
PAGE_SIZE = 500

# ─────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("audit.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# API CLIENT
# ─────────────────────────────────────────────

class KnowBe4Client:
    def __init__(self, name: str, api_key: str, region: str = "us"):
        self.name = name
        self.api_key = api_key
        self.base_url = REGION_BASE_URLS.get(region, REGION_BASE_URLS["us"])
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }

    def _get(self, path: str, params: dict = None) -> Optional[list | dict]:
        url = f"{self.base_url}{path}"
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
                    resp = client.get(url, headers=self.headers, params=params or {})

                if resp.status_code == 200:
                    return resp.json()
                elif resp.status_code == 401:
                    log.error(f"[{self.name}] 401 Unauthorized — check API key.")
                    return None
                elif resp.status_code == 403:
                    log.error(f"[{self.name}] 403 Forbidden — insufficient permissions.")
                    return None
                elif resp.status_code == 429:
                    wait = RETRY_BACKOFF_BASE ** attempt
                    log.warning(f"[{self.name}] Rate limited (429). Retrying in {wait}s... (attempt {attempt}/{MAX_RETRIES})")
                    time.sleep(wait)
                elif resp.status_code >= 500:
                    wait = RETRY_BACKOFF_BASE ** attempt
                    log.warning(f"[{self.name}] Server error {resp.status_code}. Retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    log.error(f"[{self.name}] Unexpected status {resp.status_code} for {path}")
                    return None

            except httpx.TimeoutException:
                log.warning(f"[{self.name}] Request timed out for {path} (attempt {attempt})")
                time.sleep(RETRY_BACKOFF_BASE ** attempt)
            except httpx.RequestError as e:
                log.error(f"[{self.name}] Network error: {e}")
                return None

        log.error(f"[{self.name}] All {MAX_RETRIES} retries exhausted for {path}")
        return None

    def get_all_groups(self) -> Optional[list]:
        """Paginated fetch of active groups only. Returns None on API failure."""
        groups = []
        page = 1
        while True:
            result = self._get("/groups", params={"per_page": PAGE_SIZE, "page": page, "status": "active"})
            if result is None:
                return None  # API failure — distinct from empty account (which returns [])
            if not isinstance(result, list):
                break
            groups.extend(result)
            if len(result) < PAGE_SIZE:
                break
            page += 1
        return groups

    def get_group_members(self, group_id: int) -> list:
        """Fetch members for a specific group."""
        result = self._get(f"/groups/{group_id}/members", params={"per_page": PAGE_SIZE})
        if isinstance(result, list):
            return result
        return []

    def get_phishing_campaigns(self) -> list:
        result = self._get("/phishing/campaigns", params={"per_page": PAGE_SIZE})
        return result if isinstance(result, list) else []

    def get_training_campaigns(self) -> list:
        result = self._get("/training/campaigns", params={"per_page": PAGE_SIZE})
        return result if isinstance(result, list) else []

    def get_phishing_campaign_results(self, campaign_id: int) -> list:
        """Paginated fetch of per-recipient results for a single phishing campaign."""
        results = []
        page = 1
        while True:
            batch = self._get(
                f"/phishing/campaigns/{campaign_id}/results",
                params={"per_page": PAGE_SIZE, "page": page},
            )
            if not batch or not isinstance(batch, list):
                break
            results.extend(batch)
            if len(batch) < PAGE_SIZE:
                break
            page += 1
        return results

    def get_training_enrollments(self, campaign_id: int) -> list:
        """Fetch all enrollment records for a training campaign via /training/enrollments."""
        results = []
        page = 1
        while True:
            batch = self._get(
                "/training/enrollments",
                params={"campaign_id": campaign_id, "per_page": PAGE_SIZE, "page": page},
            )
            if not batch or not isinstance(batch, list):
                break
            results.extend(batch)
            if len(batch) < PAGE_SIZE:
                break
            page += 1
            time.sleep(0.25)
        return results

    def get_campaign_security_tests(self, campaign_id: int) -> list:
        """Fetch security tests (PSTs) for a phishing campaign."""
        result = self._get(f"/phishing/campaigns/{campaign_id}/security_tests")
        return result if isinstance(result, list) else []

    def get_security_test(self, pst_id: int) -> Optional[dict]:
        """Fetch full statistics for a single phishing security test."""
        result = self._get(f"/phishing/security_tests/{pst_id}")
        return result if isinstance(result, dict) else None

    def get_security_test_recipients(self, pst_id: int) -> list:
        """Paginated fetch of per-recipient results for a single PST."""
        results = []
        page = 1
        while True:
            batch = self._get(
                f"/phishing/security_tests/{pst_id}/recipients",
                params={"per_page": PAGE_SIZE, "page": page},
            )
            if not batch or not isinstance(batch, list):
                break
            results.extend(batch)
            if len(batch) < PAGE_SIZE:
                break
            page += 1
            time.sleep(0.25)
        return results


# ─────────────────────────────────────────────
# CLASSIFICATION
# ─────────────────────────────────────────────

def classify_group(group: dict) -> str:
    """
    Classify a group by exact name match only.
    Valid groups: 'KnowBe4 - Manager', 'KnowBe4 - Phishing', 'KnowBe4 - Training'.
    Everything else is Unclassified (rogue).
    """
    name = (group.get("name") or "").strip().lower()
    return VALID_GROUP_NAMES.get(name, "Unclassified")


# ─────────────────────────────────────────────
# HEALTH SCORING
# ─────────────────────────────────────────────

def score_client(classified_groups: dict, phishing_campaigns: list, training_campaigns: list) -> tuple[int, dict]:
    """
    Returns (score_0_to_100, breakdown_dict).

    Weights:
        40 — All 3 group types present (Manager, Phishing, Training)
        25 — No empty groups + manager has exactly 1 member
        20 — At least one active phishing campaign
        15 — At least one active training campaign
        Penalty: -10 per unauthorized/rogue group (floored at 0)
    """
    breakdown = {}
    score = 0

    # 1. All group types present
    types_found = {t for t, groups in classified_groups.items() if groups and t != "Unclassified"}
    required = {"Manager", "Phishing", "Training"}
    missing_types = required - types_found

    if not missing_types:
        breakdown["all_group_types_present"] = {"score": 40, "max": 40, "status": "pass", "detail": "All 3 group types found"}
        score += 40
    else:
        # Partial credit: 13.3 per type present
        present_count = len(required & types_found)
        partial = round((present_count / 3) * 40)
        breakdown["all_group_types_present"] = {
            "score": partial, "max": 40, "status": "warn",
            "detail": f"Missing: {', '.join(sorted(missing_types))}"
        }
        score += partial

    # 2. No empty groups + manager count validation
    all_groups = []
    for groups in classified_groups.values():
        all_groups.extend(groups)

    issues = []

    # Manager group must have exactly 1 member
    for mg in classified_groups.get("Manager", []):
        count = mg.get("member_count", 0)
        if count == 0:
            issues.append(f"Manager group '{mg.get('name','?')}' is empty")
        elif count > 1:
            issues.append(f"Manager group '{mg.get('name','?')}' has {count} members (expected 1)")

    # Phishing + Training groups must not be empty
    for gtype in ["Phishing", "Training"]:
        for g in classified_groups.get(gtype, []):
            if g.get("member_count", 0) == 0:
                issues.append(f"{gtype} group '{g.get('name','?')}' is empty")

    if not issues:
        breakdown["no_empty_groups"] = {"score": 25, "max": 25, "status": "pass", "detail": "No empty groups, manager count OK"}
        score += 25
    else:
        breakdown["no_empty_groups"] = {
            "score": 0, "max": 25, "status": "fail",
            "detail": "; ".join(issues[:3])
        }

    # 2b. Unauthorized / rogue groups — every Unclassified group is rogue
    # except KnowBe4 system groups that are auto-created and cannot be deleted.
    rogue_groups = [
        g for g in classified_groups.get("Unclassified", [])
        if g.get("name", "").strip().lower() not in SYSTEM_GROUPS
    ]
    penalty = min(len(rogue_groups) * 10, 30)  # max -30 penalty
    if rogue_groups:
        breakdown["unauthorized_groups"] = {
            "score": -penalty, "max": 0, "status": "fail",
            "detail": f"Remove: {', '.join(g.get('name','?') for g in rogue_groups[:5])}",
            "rogue_names": [g.get("name", "?") for g in rogue_groups],
        }
        score = max(score - penalty, 0)
    else:
        breakdown["unauthorized_groups"] = {
            "score": 0, "max": 0, "status": "pass",
            "detail": "No unauthorized groups",
            "rogue_names": [],
        }

    # 3. Active phishing campaign
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    active_phishing = [
        c for c in phishing_campaigns
        if c.get("status", "").lower() in ACTIVE_CAMPAIGN_STATUSES
        or c.get("end_date", "9999") > now
    ]
    if active_phishing:
        breakdown["active_phishing_campaign"] = {
            "score": 20, "max": 20, "status": "pass",
            "detail": f"{len(active_phishing)} active phishing campaign(s)"
        }
        score += 20
    else:
        breakdown["active_phishing_campaign"] = {
            "score": 0, "max": 20, "status": "fail",
            "detail": "No active phishing campaigns"
        }

    # 4. Active training campaign
    active_training = [
        c for c in training_campaigns
        if c.get("status", "").lower() in ACTIVE_CAMPAIGN_STATUSES
        or c.get("end_date", "9999") > now
    ]
    if active_training:
        breakdown["active_training_campaign"] = {
            "score": 15, "max": 15, "status": "pass",
            "detail": f"{len(active_training)} active training campaign(s)"
        }
        score += 15
    else:
        breakdown["active_training_campaign"] = {
            "score": 0, "max": 15, "status": "fail",
            "detail": "No active training campaigns"
        }

    # 5. Phishing / Training parity (bonus insight, no point change — just status flag)
    phish_groups = classified_groups.get("Phishing", [])
    train_groups = classified_groups.get("Training", [])
    phish_count = phish_groups[0].get("member_count", 0) if phish_groups else 0
    train_count = train_groups[0].get("member_count", 0) if train_groups else 0
    if phish_count > 0 and train_count > 0:
        parity = phish_count == train_count
        breakdown["group_parity"] = {
            "status": "pass" if parity else "warn",
            "phishing_members": phish_count,
            "training_members": train_count,
            "detail": "Phishing and Training match" if parity else f"Mismatch — Phishing: {phish_count}, Training: {train_count}",
        }
    else:
        breakdown["group_parity"] = {
            "status": "warn",
            "phishing_members": phish_count,
            "training_members": train_count,
            "detail": "Cannot check parity — one or both groups empty",
        }

    # Member counts for display (kept separate from scoring)
    mgr_groups = classified_groups.get("Manager", [])
    breakdown["member_counts"] = {
        "manager":  mgr_groups[0].get("member_count", 0) if mgr_groups else None,
        "phishing": phish_count if phish_groups else None,
        "training": train_count if train_groups else None,
    }

    return min(score, 100), breakdown


def score_to_status(score: int) -> str:
    if score >= 80:
        return "green"
    elif score >= 50:
        return "yellow"
    else:
        return "red"


# ─────────────────────────────────────────────
# PHASE 2 — CAMPAIGN ANALYSIS
# ─────────────────────────────────────────────

def analyze_phishing_campaigns(kb: KnowBe4Client, campaigns: list, include_pii: bool = False) -> dict:
    """
    For each campaign, fetch security tests (PSTs), PST detail, and recipients.
    Returns campaign-level QBR metrics even when a campaign has no PST detail yet.
    """
    campaign_summaries = []
    all_clicker_emails: dict[str, int] = {}
    all_template_clicks: dict[str, int] = {}

    sorted_campaigns = sorted(campaigns, key=lambda c: c.get("start_date") or "", reverse=True)
    for campaign in sorted_campaigns[:10]:
        cid = campaign.get("id")
        if not cid:
            continue

        try:
            time.sleep(0.25)
            security_tests = kb.get_campaign_security_tests(cid)
        except Exception as e:
            log.warning(f"[{kb.name}] Failed to fetch security tests for campaign {cid}: {e}")
            security_tests = []

        pst_summaries = []
        campaign_scheduled = 0
        campaign_delivered = 0
        campaign_opened = 0
        campaign_clicked = 0
        campaign_reported = 0
        campaign_data_entered = 0
        campaign_replied = 0
        phish_prone_values = []
        tpl_clicks: dict[str, int] = {}
        click_minutes = []

        for pst in security_tests:
            pst_id = pst.get("pst_id") or pst.get("id")
            if not pst_id:
                continue

            try:
                time.sleep(0.25)
                pst_detail = kb.get_security_test(pst_id)
            except Exception as e:
                log.warning(f"[{kb.name}] Failed to fetch PST {pst_id}: {e}")
                pst_detail = None
            if not pst_detail:
                continue

            scheduled = pst_detail.get("scheduled_count", 0) or 0
            delivered = pst_detail.get("delivered_count", 0) or 0
            opened = pst_detail.get("opened_count", 0) or 0
            clicked = pst_detail.get("clicked_count", 0) or 0
            replied = pst_detail.get("replied_count", 0) or 0
            data_entered = pst_detail.get("data_entered_count", 0) or 0
            reported = pst_detail.get("reported_count", 0) or 0
            phish_prone = pst_detail.get("phish_prone_percentage", 0) or 0

            campaign_scheduled += scheduled
            campaign_delivered += delivered
            campaign_opened += opened
            campaign_clicked += clicked
            campaign_reported += reported
            campaign_data_entered += data_entered
            campaign_replied += replied
            if phish_prone:
                phish_prone_values.append(float(phish_prone))

            tname = "Unknown"
            tpl = pst_detail.get("template")
            if isinstance(tpl, dict):
                tname = tpl.get("name") or pst_detail.get("name", "Unknown")
            elif pst_detail.get("name"):
                tname = pst_detail["name"]
            if clicked > 0:
                tpl_clicks[tname] = tpl_clicks.get(tname, 0) + clicked
                all_template_clicks[tname] = all_template_clicks.get(tname, 0) + clicked

            try:
                time.sleep(0.25)
                recipients = kb.get_security_test_recipients(pst_id)
            except Exception as e:
                log.warning(f"[{kb.name}] Failed to fetch recipients for PST {pst_id}: {e}")
                recipients = []

            for r in recipients:
                clicked_at = r.get("clicked_at")
                email = ""
                user_obj = r.get("user")
                if isinstance(user_obj, dict):
                    email = user_obj.get("email", "")
                elif isinstance(r.get("email"), str):
                    email = r.get("email", "")
                if clicked_at and email:
                    all_clicker_emails[email] = all_clicker_emails.get(email, 0) + 1
                delivered_at = r.get("delivered_at") or r.get("email_delivered_at")
                if clicked_at and delivered_at:
                    try:
                        dt_clicked = datetime.fromisoformat(str(clicked_at).replace("Z", "+00:00"))
                        dt_delivered = datetime.fromisoformat(str(delivered_at).replace("Z", "+00:00"))
                        delta = (dt_clicked - dt_delivered).total_seconds() / 60
                        if delta >= 0:
                            click_minutes.append(delta)
                    except Exception:
                        pass

            pst_summaries.append({
                "pst_id": pst_id,
                "name": pst_detail.get("name", ""),
                "status": pst_detail.get("status", ""),
                "scheduled_count": scheduled,
                "delivered_count": delivered,
                "opened_count": opened,
                "clicked_count": clicked,
                "replied_count": replied,
                "data_entered_count": data_entered,
                "reported_count": reported,
                "phish_prone_percentage": phish_prone,
            })

        total = campaign_scheduled or campaign_delivered or campaign.get("recipient_count") or 0
        avg_phish_prone = round(sum(phish_prone_values) / len(phish_prone_values), 1) if phish_prone_values else 0
        avg_time_to_click = round(sum(click_minutes) / len(click_minutes), 1) if click_minutes else None

        campaign_summaries.append({
            "id": cid,
            "name": campaign.get("name", ""),
            "status": campaign.get("status", ""),
            "start_date": campaign.get("start_date"),
            "end_date": campaign.get("end_date"),
            "total_recipients": total,
            "security_test_count": len(pst_summaries),
            "click_count": campaign_clicked,
            "reported_count": campaign_reported,
            "data_entered_count": campaign_data_entered,
            "replied_count": campaign_replied,
            "phish_prone_percentage": avg_phish_prone,
            "click_rate": round(campaign_clicked / campaign_delivered * 100, 1) if campaign_delivered else 0,
            "open_rate": round(campaign_opened / campaign_delivered * 100, 1) if campaign_delivered else 0,
            "report_rate": round(campaign_reported / campaign_delivered * 100, 1) if campaign_delivered else 0,
            "reply_rate": round(campaign_replied / campaign_delivered * 100, 1) if campaign_delivered else 0,
            "data_entry_rate": round(campaign_data_entered / campaign_delivered * 100, 1) if campaign_delivered else 0,
            "template_clicks": tpl_clicks,
            "avg_time_to_click_minutes": avg_time_to_click,
            "security_tests": pst_summaries,
            "has_results": bool(pst_summaries),
        })

    if include_pii:
        repeat_clickers = sorted(
            [{"email": e, "click_count": c} for e, c in all_clicker_emails.items() if c > 1],
            key=lambda x: -x["click_count"],
        )[:20]
    else:
        repeat_clickers = [
            {"click_count": c}
            for _, c in sorted(all_clicker_emails.items(), key=lambda x: -x[1])
            if c > 1
        ][:20]

    top_templates = sorted(
        [{"template": t, "total_clicks": c} for t, c in all_template_clicks.items()],
        key=lambda x: -x["total_clicks"],
    )[:10]

    return {
        "campaigns": campaign_summaries,
        "repeat_clickers": repeat_clickers,
        "top_clicked_templates": top_templates,
    }


def analyze_training_campaigns(kb: KnowBe4Client, campaigns: list, include_pii: bool = False) -> dict:
    """
    Pull enrollment records for up to 10 most-recent training campaigns.
    Returns completion, in-progress, and pending details even for campaigns with zero enrollments.
    """
    campaign_summaries = []

    sorted_campaigns = sorted(campaigns, key=lambda c: c.get("start_date") or "", reverse=True)
    for campaign in sorted_campaigns[:10]:
        cid = campaign.get("id")
        if not cid:
            continue

        try:
            time.sleep(0.25)
            enrollments = kb.get_training_enrollments(cid)
        except Exception as e:
            log.warning(f"[{kb.name}] Failed to fetch enrollments for training campaign {cid}: {e}")
            enrollments = []
        total = len(enrollments)

        completed = [e for e in enrollments if (e.get("status") or "").lower() in ("passed", "completed")]
        in_progress = [e for e in enrollments if (e.get("status") or "").lower() in ("in_progress", "in progress")]
        not_started = [e for e in enrollments if (e.get("status") or "").lower() in ("not_started", "not started", "enrolled")]

        incomplete_users = []
        if include_pii:
            for e in enrollments:
                if (e.get("status") or "").lower() not in ("passed", "completed"):
                    user = e.get("user") or {}
                    fname = user.get("first_name", "")
                    lname = user.get("last_name", "")
                    incomplete_users.append({
                        "email": user.get("email", ""),
                        "name": f"{fname} {lname}".strip(),
                        "status": e.get("status", ""),
                    })

        content_breakdown: dict[str, dict] = {}
        for e in enrollments:
            for content in (e.get("content") or []):
                cname = (content.get("name") or "Unknown")
                cstatus = (content.get("status") or "").lower()
                if cname not in content_breakdown:
                    content_breakdown[cname] = {"passed": 0, "in_progress": 0, "not_started": 0}
                if cstatus in ("passed", "completed"):
                    content_breakdown[cname]["passed"] += 1
                elif cstatus in ("in_progress", "in progress"):
                    content_breakdown[cname]["in_progress"] += 1
                else:
                    content_breakdown[cname]["not_started"] += 1

        campaign_summaries.append({
            "id": cid,
            "name": campaign.get("name", ""),
            "status": campaign.get("status", ""),
            "start_date": campaign.get("start_date"),
            "end_date": campaign.get("end_date"),
            "total_enrolled": total,
            "completed_count": len(completed),
            "completion_rate": round(len(completed) / total * 100, 1) if total else 0,
            "in_progress_count": len(in_progress),
            "not_started_count": len(not_started),
            "incomplete_users": incomplete_users[:50],
            "content_breakdown": content_breakdown,
            "has_results": total > 0,
        })

    return {"campaigns": campaign_summaries}


def _generate_recommendations(
    breakdown: dict,
    phishing_analysis: dict,
    training_analysis: dict,
) -> list[str]:
    """Plain-language action items derived from audit results. Campaign performance first, group config second."""
    recs = []

    # --- Campaign performance (most actionable) ---

    for campaign in phishing_analysis.get("campaigns", []):
        rate = campaign.get("click_rate", 0)
        if rate >= 20:
            recs.append(
                f"High click rate ({rate}%) in phishing campaign '{campaign.get('name', '')}' — "
                "consider targeted security awareness training for repeat clickers."
            )
        elif rate >= 10:
            recs.append(
                f"Elevated click rate ({rate}%) in '{campaign.get('name', '')}' — monitor trend in next campaign."
            )

    for campaign in training_analysis.get("campaigns", []):
        rate = campaign.get("completion_rate", 100)
        total = campaign.get("total_enrolled", 0)
        if total > 0 and rate < 80:
            recs.append(
                f"Training completion at {rate}% for '{campaign.get('name', '')}' — "
                f"{campaign.get('not_started_count', 0)} not started, "
                f"{campaign.get('in_progress_count', 0)} in progress. Follow up required."
            )

    repeat = phishing_analysis.get("repeat_clickers", [])
    if repeat:
        recs.append(
            f"{len(repeat)} repeat clicker(s) identified across campaigns — "
            "flag for mandatory remedial training."
        )

    # --- Missing campaigns ---

    if breakdown.get("active_phishing_campaign", {}).get("status") == "fail":
        recs.append("No active phishing campaign — a simulated phishing test should always be running.")

    if breakdown.get("active_training_campaign", {}).get("status") == "fail":
        recs.append("No active training campaign — create or activate a training campaign immediately.")

    # --- Group configuration (secondary) ---

    rogue = breakdown.get("unauthorized_groups", {}).get("rogue_names", [])
    if rogue:
        recs.append(f"Remove unauthorized group(s): {', '.join(rogue)}. Only approved KnowBe4 groups should exist.")

    parity = breakdown.get("group_parity", {})
    if parity.get("status") == "warn":
        phish = parity.get("phishing_members", 0)
        train = parity.get("training_members", 0)
        recs.append(
            f"Group parity mismatch — Phishing group: {phish} users, Training group: {train} users. "
            "All users should be enrolled in both."
        )

    empty = breakdown.get("no_empty_groups", {})
    if empty.get("status") == "fail":
        recs.append(f"Group configuration issue: {empty.get('detail', '')}.")

    if not recs:
        recs.append("No critical action items — maintain current security training cadence.")

    return recs


# ─────────────────────────────────────────────
# DRIFT DETECTION
# ─────────────────────────────────────────────

def load_latest_snapshot() -> Optional[dict]:
    """Load the most recent prior snapshot (not today's)."""
    SNAPSHOTS_DIR.mkdir(exist_ok=True)
    snapshots = sorted(SNAPSHOTS_DIR.glob("snapshot_*.json"), reverse=True)
    today_str = date.today().isoformat()
    for snap in snapshots:
        if today_str not in snap.name:
            try:
                with open(snap) as f:
                    return json.load(f)
            except Exception:
                continue
    return None


def save_snapshot(data: dict):
    SNAPSHOTS_DIR.mkdir(exist_ok=True)
    filename = SNAPSHOTS_DIR / f"snapshot_{date.today().isoformat()}.json"
    with open(filename, "w") as f:
        json.dump(data, f, indent=2)
    log.info(f"Snapshot saved: {filename}")


def detect_drift(current_groups: list, previous_snapshot: Optional[dict], client_name: str) -> dict:
    """
    Compare current groups against previous snapshot for this client.
    Returns drift report.
    """
    drift = {"new_groups": [], "deleted_groups": [], "member_changes": [], "new_client": False}

    if not previous_snapshot:
        return drift

    prev_clients = {c["name"]: c for c in previous_snapshot.get("clients", [])}
    if client_name not in prev_clients:
        drift["new_client"] = True
        return drift

    prev_groups = {g["id"]: g for g in prev_clients[client_name].get("raw_groups", [])}
    curr_groups = {g["id"]: g for g in current_groups}

    # New groups
    for gid, g in curr_groups.items():
        if gid not in prev_groups:
            drift["new_groups"].append(g.get("name", str(gid)))

    # Deleted groups
    for gid, g in prev_groups.items():
        if gid not in curr_groups:
            drift["deleted_groups"].append(g.get("name", str(gid)))

    # Member count changes > 10%
    for gid, g in curr_groups.items():
        if gid in prev_groups:
            curr_count = g.get("member_count", 0)
            prev_count = prev_groups[gid].get("member_count", 0)
            if prev_count > 0:
                change_pct = abs(curr_count - prev_count) / prev_count * 100
                if change_pct >= 10:
                    drift["member_changes"].append({
                        "group": g.get("name", str(gid)),
                        "prev": prev_count,
                        "curr": curr_count,
                        "change_pct": round(change_pct, 1),
                    })

    return drift


# ─────────────────────────────────────────────
# HTML DASHBOARD GENERATOR
# ─────────────────────────────────────────────

def generate_dashboard(audit_results: list, run_timestamp: str, output_path: Path):
    """Generate a self-contained HTML dashboard from audit results."""

    # Pre-compute summary stats
    total = len(audit_results)
    green = sum(1 for r in audit_results if r.get("status") == "green")
    yellow = sum(1 for r in audit_results if r.get("status") == "yellow")
    red = sum(1 for r in audit_results if r.get("status") == "red")
    errors = sum(1 for r in audit_results if r.get("error"))
    avg_score = round(sum(r.get("score", 0) for r in audit_results) / total) if total else 0

    # Serialize results for JS
    results_json = json.dumps(audit_results, indent=2)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>KnowBe4 Audit Dashboard — JBIT Solutions</title>
<style>
  :root {{
    --bg: #0a0c10;
    --surface: #111318;
    --surface2: #1a1d24;
    --border: #252830;
    --border-bright: #353840;
    --text: #e8eaf0;
    --text-muted: #6b7280;
    --text-dim: #9ca3af;
    --green: #22c55e;
    --green-dim: #14532d;
    --green-glow: rgba(34,197,94,0.15);
    --yellow: #eab308;
    --yellow-dim: #713f12;
    --yellow-glow: rgba(234,179,8,0.15);
    --red: #ef4444;
    --red-dim: #7f1d1d;
    --red-glow: rgba(239,68,68,0.15);
    --blue: #3b82f6;
    --blue-dim: #1e3a5f;
    --accent: #6366f1;
    --font-mono: ui-monospace, 'Cascadia Code', 'Segoe UI Mono', Consolas, monospace;
    --font-sans: 'Segoe UI', system-ui, -apple-system, sans-serif;
  }}

  * {{ box-sizing: border-box; margin: 0; padding: 0; }}

  body {{
    background: var(--bg);
    color: var(--text);
    font-family: var(--font-sans);
    font-size: 14px;
    line-height: 1.6;
    min-height: 100vh;
  }}

  /* ── Header ── */
  header {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 0 32px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 60px;
    position: sticky;
    top: 0;
    z-index: 100;
  }}

  .header-left {{
    display: flex;
    align-items: center;
    gap: 16px;
  }}

  .logo-mark {{
    width: 32px;
    height: 32px;
    background: var(--accent);
    border-radius: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: var(--font-mono);
    font-size: 14px;
    font-weight: 600;
    color: white;
    letter-spacing: -1px;
  }}

  .header-title {{
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.01em;
  }}

  .header-sub {{
    font-size: 12px;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }}

  .header-right {{
    display: flex;
    align-items: center;
    gap: 24px;
  }}

  .run-time {{
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-muted);
  }}

  .live-dot {{
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 8px var(--green);
    display: inline-block;
    margin-right: 6px;
    animation: pulse 2s infinite;
  }}

  @keyframes pulse {{
    0%, 100% {{ opacity: 1; }}
    50% {{ opacity: 0.4; }}
  }}

  /* ── Main Layout ── */
  .main {{
    max-width: 1400px;
    margin: 0 auto;
    padding: 32px;
  }}

  /* ── KPI Strip ── */
  .kpi-strip {{
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 12px;
    margin-bottom: 28px;
  }}

  .kpi {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px 20px;
    position: relative;
    overflow: hidden;
    transition: border-color 0.2s;
  }}

  .kpi:hover {{ border-color: var(--border-bright); }}

  .kpi-label {{
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    margin-bottom: 8px;
  }}

  .kpi-value {{
    font-family: var(--font-mono);
    font-size: 30px;
    font-weight: 600;
    line-height: 1;
  }}

  .kpi-value.green {{ color: var(--green); }}
  .kpi-value.yellow {{ color: var(--yellow); }}
  .kpi-value.red {{ color: var(--red); }}
  .kpi-value.blue {{ color: var(--blue); }}
  .kpi-value.white {{ color: var(--text); }}

  .kpi-bar {{
    position: absolute;
    bottom: 0; left: 0; right: 0;
    height: 3px;
  }}
  .kpi-bar.green {{ background: var(--green); }}
  .kpi-bar.yellow {{ background: var(--yellow); }}
  .kpi-bar.red {{ background: var(--red); }}
  .kpi-bar.blue {{ background: var(--blue); }}

  /* ── Controls ── */
  .controls {{
    display: flex;
    gap: 12px;
    margin-bottom: 20px;
    align-items: center;
    flex-wrap: wrap;
  }}

  .search-box {{
    flex: 1;
    min-width: 200px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 14px;
    color: var(--text);
    font-family: var(--font-sans);
    font-size: 14px;
    outline: none;
    transition: border-color 0.2s;
  }}
  .search-box::placeholder {{ color: var(--text-muted); }}
  .search-box:focus {{ border-color: var(--accent); }}

  .filter-btn {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 16px;
    color: var(--text-dim);
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
  }}
  .filter-btn:hover {{ border-color: var(--border-bright); color: var(--text); }}
  .filter-btn.active-green {{ border-color: var(--green); color: var(--green); background: var(--green-glow); }}
  .filter-btn.active-yellow {{ border-color: var(--yellow); color: var(--yellow); background: var(--yellow-glow); }}
  .filter-btn.active-red {{ border-color: var(--red); color: var(--red); background: var(--red-glow); }}
  .filter-btn.active-all {{ border-color: var(--accent); color: var(--accent); }}

  /* ── Client Grid ── */
  .client-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
    gap: 16px;
  }}

  .client-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    transition: all 0.2s;
    cursor: pointer;
  }}

  .client-card:hover {{
    border-color: var(--border-bright);
    transform: translateY(-2px);
    box-shadow: 0 8px 32px rgba(0,0,0,0.4);
  }}

  .client-card.expanded {{ border-color: var(--accent); }}

  .card-header {{
    padding: 16px 18px;
    display: flex;
    align-items: center;
    gap: 14px;
    border-bottom: 1px solid var(--border);
  }}

  .status-ring {{
    width: 44px;
    height: 44px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 600;
    flex-shrink: 0;
    position: relative;
  }}

  .status-ring.green {{
    background: var(--green-glow);
    border: 2px solid var(--green);
    color: var(--green);
    box-shadow: 0 0 12px var(--green-glow);
  }}
  .status-ring.yellow {{
    background: var(--yellow-glow);
    border: 2px solid var(--yellow);
    color: var(--yellow);
    box-shadow: 0 0 12px var(--yellow-glow);
  }}
  .status-ring.red {{
    background: var(--red-glow);
    border: 2px solid var(--red);
    color: var(--red);
    box-shadow: 0 0 12px var(--red-glow);
  }}
  .status-ring.error {{
    background: rgba(107,114,128,0.15);
    border: 2px solid #4b5563;
    color: #6b7280;
  }}

  .card-meta {{ flex: 1; min-width: 0; }}
  .card-name {{ font-weight: 600; font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .card-tags {{ display: flex; gap: 6px; margin-top: 5px; flex-wrap: wrap; }}

  .tag {{
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 2px 7px;
    border-radius: 4px;
    font-family: var(--font-mono);
  }}
  .tag.pass {{ background: var(--green-dim); color: var(--green); }}
  .tag.fail {{ background: var(--red-dim); color: var(--red); }}
  .tag.warn {{ background: var(--yellow-dim); color: var(--yellow); }}
  .tag.info {{ background: var(--blue-dim); color: var(--blue); }}
  .tag.drift {{ background: rgba(99,102,241,0.2); color: #818cf8; }}

  .card-body {{ padding: 14px 18px; }}

  .score-bar-wrap {{ margin-bottom: 12px; }}
  .score-bar-label {{ display: flex; justify-content: space-between; font-size: 11px; color: var(--text-muted); margin-bottom: 5px; font-family: var(--font-mono); }}
  .score-bar-track {{ height: 5px; background: var(--border); border-radius: 99px; overflow: hidden; }}
  .score-bar-fill {{ height: 100%; border-radius: 99px; transition: width 0.6s ease; }}
  .score-bar-fill.green {{ background: var(--green); }}
  .score-bar-fill.yellow {{ background: var(--yellow); }}
  .score-bar-fill.red {{ background: var(--red); }}

  .group-summary {{
    display: grid;
    grid-template-columns: 1fr 1fr 1fr 1fr;
    gap: 8px;
  }}

  .group-pill {{
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 10px;
    text-align: center;
  }}

  .group-pill-count {{
    font-family: var(--font-mono);
    font-size: 16px;
    font-weight: 600;
    color: var(--text);
  }}
  .group-pill-count.missing {{ color: var(--red); }}

  .group-pill-label {{
    font-size: 9px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--text-muted);
    margin-top: 2px;
  }}

  /* ── Expanded Detail ── */
  .card-detail {{
    display: none;
    padding: 0 18px 16px;
    border-top: 1px solid var(--border);
  }}
  .client-card.expanded .card-detail {{ display: block; padding-top: 14px; }}

  .detail-section {{
    margin-bottom: 14px;
  }}

  .detail-section-title {{
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    color: var(--text-muted);
    margin-bottom: 8px;
  }}

  .breakdown-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 0;
    border-bottom: 1px solid var(--border);
    font-size: 12px;
    gap: 12px;
  }}
  .breakdown-row:last-child {{ border-bottom: none; }}
  .breakdown-label {{ color: var(--text-dim); flex: 1; }}
  .breakdown-detail {{ color: var(--text-muted); font-size: 11px; flex: 2; text-align: center; }}
  .breakdown-score {{ font-family: var(--font-mono); font-size: 12px; white-space: nowrap; }}
  .breakdown-score.pass {{ color: var(--green); }}
  .breakdown-score.fail {{ color: var(--red); }}
  .breakdown-score.warn {{ color: var(--yellow); }}

  .drift-item {{
    font-size: 12px;
    padding: 4px 0;
    color: var(--text-dim);
    font-family: var(--font-mono);
  }}
  .drift-item::before {{
    margin-right: 6px;
  }}
  .drift-item.new::before {{ content: '+'; color: var(--green); }}
  .drift-item.deleted::before {{ content: '−'; color: var(--red); }}
  .drift-item.changed::before {{ content: '~'; color: var(--yellow); }}

  .no-drift {{ font-size: 12px; color: var(--text-muted); font-style: italic; }}

  .error-badge {{
    background: var(--red-dim);
    border: 1px solid var(--red);
    border-radius: 6px;
    padding: 10px 14px;
    font-size: 12px;
    color: var(--red);
    font-family: var(--font-mono);
  }}

  .rogue-pill {{ border-color: var(--red) !important; background: var(--red-glow) !important; }}

  .member-table {{
    width: 100%;
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    margin-bottom: 12px;
  }}
  .member-row {{
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    padding: 10px 14px;
    border-bottom: 1px solid var(--border);
    gap: 12px;
  }}
  .member-row:last-child {{ border-bottom: none; }}
  .member-row.parity-issue {{ background: rgba(234,179,8,0.05); }}
  .member-group-name {{
    font-size: 12px;
    font-family: var(--font-mono);
    color: var(--text-dim);
  }}
  .member-count {{
    font-family: var(--font-mono);
    font-size: 20px;
    font-weight: 600;
    text-align: center;
    min-width: 48px;
  }}
  .member-count.good  {{ color: var(--green); }}
  .member-count.bad   {{ color: var(--red); }}
  .member-count.warn  {{ color: var(--yellow); }}
  .member-count.missing {{ color: var(--text-muted); }}
  .member-note {{
    font-size: 11px;
    color: var(--text-muted);
    text-align: right;
  }}

  .rogue-alert {{
    margin-top: 12px;
    background: var(--red-glow);
    border: 1px solid var(--red);
    border-radius: 8px;
    padding: 10px 14px;
  }}
  .rogue-alert-title {{
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--red);
    margin-bottom: 6px;
  }}
  .rogue-item {{
    font-family: var(--font-mono);
    font-size: 12px;
    color: #fca5a5;
    padding: 2px 0;
  }}
  .rogue-item::before {{ content: '✕  '; color: var(--red); }}
  .breakdown-row.rogue-row {{ background: rgba(239,68,68,0.06); border-radius: 4px; padding: 6px 4px; }}

  /* ── Empty State ── */
  .empty-state {{
    text-align: center;
    padding: 80px 20px;
    color: var(--text-muted);
    grid-column: 1/-1;
  }}
  .empty-state-icon {{ font-size: 48px; margin-bottom: 16px; opacity: 0.5; }}
  .empty-state-text {{ font-size: 16px; }}

  /* ── Footer ── */
  footer {{
    text-align: center;
    padding: 32px;
    color: var(--text-muted);
    font-size: 11px;
    font-family: var(--font-mono);
    border-top: 1px solid var(--border);
    margin-top: 40px;
  }}

  /* ── Profile View ── */
  .profile-view {{
    display: none;
    max-width: 1100px;
    margin: 0 auto;
    padding: 28px 32px 60px;
  }}

  .profile-back {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 16px;
    color: var(--text-dim);
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    margin-bottom: 24px;
    transition: all 0.15s;
  }}
  .profile-back:hover {{ border-color: var(--accent); color: var(--accent); }}

  .profile-header {{
    display: flex;
    align-items: flex-start;
    gap: 20px;
    margin-bottom: 32px;
  }}

  .profile-ring {{
    width: 72px;
    height: 72px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: var(--font-mono);
    font-size: 20px;
    font-weight: 700;
    flex-shrink: 0;
  }}
  .profile-ring.green {{ background: var(--green-glow); border: 3px solid var(--green); color: var(--green); box-shadow: 0 0 20px var(--green-glow); }}
  .profile-ring.yellow {{ background: var(--yellow-glow); border: 3px solid var(--yellow); color: var(--yellow); box-shadow: 0 0 20px var(--yellow-glow); }}
  .profile-ring.red {{ background: var(--red-glow); border: 3px solid var(--red); color: var(--red); box-shadow: 0 0 20px var(--red-glow); }}

  .profile-title {{ flex: 1; }}
  .profile-name {{ font-size: 24px; font-weight: 700; margin-bottom: 8px; }}
  .profile-tags {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .profile-meta {{ font-size: 11px; color: var(--text-muted); font-family: var(--font-mono); margin-top: 6px; }}

  .profile-body {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
  }}

  .profile-section {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px 22px;
  }}
  .profile-section.full-width {{ grid-column: 1 / -1; }}

  .section-title {{
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    color: var(--text-muted);
    margin-bottom: 14px;
    padding-bottom: 10px;
    border-bottom: 1px solid var(--border);
  }}

  /* Score breakdown */
  .score-check-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 0;
    border-bottom: 1px solid var(--border);
    font-size: 13px;
    gap: 10px;
  }}
  .score-check-row:last-child {{ border-bottom: none; }}
  .score-check-label {{ color: var(--text-dim); flex: 1; }}
  .score-check-detail {{ font-size: 11px; color: var(--text-muted); flex: 2; text-align: center; }}
  .score-check-pts {{ font-family: var(--font-mono); font-size: 13px; white-space: nowrap; }}
  .score-check-pts.pass {{ color: var(--green); }}
  .score-check-pts.fail {{ color: var(--red); }}
  .score-check-pts.warn {{ color: var(--yellow); }}

  /* Campaign cards */
  .campaign-card {{
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px 16px;
    margin-bottom: 12px;
  }}
  .campaign-card:last-child {{ margin-bottom: 0; }}

  .campaign-card-header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 12px;
    gap: 12px;
  }}
  .campaign-card-name {{ font-size: 13px; font-weight: 600; color: var(--text); }}
  .campaign-status-badge {{
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 2px 8px;
    border-radius: 4px;
    font-family: var(--font-mono);
    white-space: nowrap;
    flex-shrink: 0;
  }}
  .campaign-status-badge.active {{ background: var(--green-dim); color: var(--green); }}
  .campaign-status-badge.closed, .campaign-status-badge.complete {{ background: var(--blue-dim); color: var(--blue); }}
  .campaign-status-badge.draft {{ background: var(--surface); color: var(--text-muted); }}

  .campaign-stats {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
    margin-bottom: 12px;
  }}

  .stat-pill {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 10px;
    text-align: center;
  }}
  .stat-pill-value {{
    font-family: var(--font-mono);
    font-size: 18px;
    font-weight: 600;
  }}
  .stat-pill-value.danger {{ color: var(--red); }}
  .stat-pill-value.warn {{ color: var(--yellow); }}
  .stat-pill-value.good {{ color: var(--green); }}
  .stat-pill-value.neutral {{ color: var(--text); }}
  .stat-pill-label {{
    font-size: 9px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--text-muted);
    margin-top: 2px;
  }}

  .campaign-sub-section {{
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
  }}
  .campaign-sub-title {{
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    margin-bottom: 6px;
  }}

  .template-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 4px 0;
    font-size: 12px;
    border-bottom: 1px solid var(--border);
    gap: 12px;
  }}
  .template-row:last-child {{ border-bottom: none; }}
  .template-name {{ color: var(--text-dim); flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .template-clicks {{ font-family: var(--font-mono); color: var(--red); font-size: 12px; white-space: nowrap; }}

  .incomplete-list {{
    max-height: 220px;
    overflow-y: auto;
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }}
  .incomplete-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 5px 0;
    font-size: 12px;
    border-bottom: 1px solid var(--border);
    gap: 10px;
  }}
  .incomplete-row:last-child {{ border-bottom: none; }}
  .incomplete-name {{ color: var(--text-dim); flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .incomplete-email {{ color: var(--text-muted); font-family: var(--font-mono); font-size: 11px; flex: 1.5; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .incomplete-status {{
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    padding: 2px 6px;
    border-radius: 3px;
    font-family: var(--font-mono);
    white-space: nowrap;
  }}
  .incomplete-status.in_progress {{ background: var(--yellow-dim); color: var(--yellow); }}
  .incomplete-status.not_started, .incomplete-status.enrolled {{ background: var(--red-dim); color: var(--red); }}

  .repeat-clicker-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 5px 0;
    font-size: 12px;
    border-bottom: 1px solid var(--border);
    gap: 10px;
  }}
  .repeat-clicker-row:last-child {{ border-bottom: none; }}
  .repeat-clicker-email {{ color: var(--text-dim); font-family: var(--font-mono); flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .repeat-clicker-count {{ font-family: var(--font-mono); font-size: 13px; font-weight: 700; color: var(--red); white-space: nowrap; }}

  .no-data {{ font-size: 12px; color: var(--text-muted); font-style: italic; padding: 8px 0; }}

  @media (max-width: 900px) {{
    .kpi-strip {{ grid-template-columns: repeat(3, 1fr); }}
    .main {{ padding: 16px; }}
    header {{ padding: 0 16px; }}
    .profile-body {{ grid-template-columns: 1fr; }}
    .profile-view {{ padding: 16px 16px 40px; }}
  }}
  @media (max-width: 600px) {{
    .kpi-strip {{ grid-template-columns: repeat(2, 1fr); }}
    .client-grid {{ grid-template-columns: 1fr; }}
    .campaign-stats {{ grid-template-columns: repeat(2, 1fr); }}
  }}
</style>
</head>
<body>

<header>
  <div class="header-left">
    <div class="logo-mark">KB</div>
    <div>
      <div class="header-title">KnowBe4 Audit Dashboard</div>
      <div class="header-sub">JBIT Solutions — Multi-Account Monitor</div>
    </div>
  </div>
  <div class="header-right">
    <span class="run-time"><span class="live-dot"></span>Last run: {run_timestamp}</span>
  </div>
</header>

<div class="main" id="view-grid">

  <div class="kpi-strip">
    <div class="kpi">
      <div class="kpi-label">Total Clients</div>
      <div class="kpi-value white">{total}</div>
      <div class="kpi-bar blue"></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Healthy</div>
      <div class="kpi-value green">{green}</div>
      <div class="kpi-bar green"></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Needs Attention</div>
      <div class="kpi-value yellow">{yellow}</div>
      <div class="kpi-bar yellow"></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Critical</div>
      <div class="kpi-value red">{red}</div>
      <div class="kpi-bar red"></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Avg Score</div>
      <div class="kpi-value {'green' if avg_score >= 80 else 'yellow' if avg_score >= 50 else 'red'}">{avg_score}</div>
      <div class="kpi-bar {'green' if avg_score >= 80 else 'yellow' if avg_score >= 50 else 'red'}"></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Auth Errors</div>
      <div class="kpi-value {'red' if errors else 'white'}">{errors}</div>
      <div class="kpi-bar {'red' if errors else 'blue'}"></div>
    </div>
  </div>

  <div class="controls">
    <input class="search-box" type="text" placeholder="Search clients..." id="searchBox" oninput="filterCards()"/>
    <button class="filter-btn active-all" id="btn-all" onclick="setFilter('all')">All ({total})</button>
    <button class="filter-btn" id="btn-green" onclick="setFilter('green')">Healthy ({green})</button>
    <button class="filter-btn" id="btn-yellow" onclick="setFilter('yellow')">Attention ({yellow})</button>
    <button class="filter-btn" id="btn-red" onclick="setFilter('red')">Critical ({red})</button>
  </div>

  <div class="client-grid" id="clientGrid">
    <!-- Populated by JS -->
  </div>

</div>

<!-- ── Profile View (SPA) ── -->
<div class="profile-view" id="view-profile">
  <!-- Populated by JS when a card is clicked -->
</div>

<footer id="site-footer">
  KnowBe4 Audit System · JBIT Solutions · Generated {run_timestamp} · {total} accounts audited
</footer>

<script>
const AUDIT_DATA = {results_json};

let currentFilter = 'all';

// ── Grid View ────────────────────────────────

function setFilter(f) {{
  currentFilter = f;
  document.querySelectorAll('.filter-btn').forEach(b => {{ b.className = 'filter-btn'; }});
  const btn = document.getElementById('btn-' + f);
  if (btn) btn.classList.add('active-' + f);
  renderCards();
}}

function filterCards() {{ renderCards(); }}

function renderCards() {{
  const grid = document.getElementById('clientGrid');
  const search = document.getElementById('searchBox').value.toLowerCase();
  const filtered = AUDIT_DATA.filter(r => {{
    const matchStatus = currentFilter === 'all' || r.status === currentFilter;
    const matchSearch = !search || r.name.toLowerCase().includes(search);
    return matchStatus && matchSearch;
  }});

  if (filtered.length === 0) {{
    grid.innerHTML = `<div class="empty-state"><div class="empty-state-icon">🔍</div><div class="empty-state-text">No clients match this filter</div></div>`;
    return;
  }}

  grid.innerHTML = filtered.map(r => buildCard(r)).join('');
  requestAnimationFrame(() => {{
    document.querySelectorAll('.score-bar-fill').forEach(el => {{
      el.style.width = el.dataset.pct + '%';
    }});
  }});
}}

function buildCard(r) {{
  if (r.error) {{
    return `<div class="client-card" data-client="${{r.name.replace(/&/g,'&amp;').replace(/"/g,'&quot;')}}" onclick="openProfile(this.dataset.client)">
      <div class="card-header">
        <div class="status-ring error">ERR</div>
        <div class="card-meta">
          <div class="card-name">${{r.name}}</div>
          <div class="card-tags"><span class="tag fail">Auth Failed</span></div>
        </div>
      </div>
      <div class="card-body"><div class="error-badge">${{r.error}}</div></div>
    </div>`;
  }}

  const score = r.score || 0;
  const status = r.status || 'red';
  const bd = r.score_breakdown || {{}};
  const drift = r.drift || {{}};
  const mc = (bd.member_counts) || {{}};
  const mgrMembers   = mc.manager  ?? null;
  const phishMembers = mc.phishing ?? null;
  const trainMembers = mc.training ?? null;
  const parity = bd.group_parity || {{}};
  const parityMismatch = parity.status === 'warn' && phishMembers !== null && trainMembers !== null;
  const rogueNames = bd.unauthorized_groups?.rogue_names || [];
  const hasDrift = (drift.new_groups||[]).length + (drift.deleted_groups||[]).length + (drift.member_changes||[]).length > 0;

  const tags = [];
  if (drift.new_client) tags.push('<span class="tag drift">New Client</span>');
  if (hasDrift) tags.push('<span class="tag drift">Drift Detected</span>');
  if (bd.active_phishing_campaign?.status === 'fail') tags.push('<span class="tag fail">No Phishing</span>');
  if (bd.active_training_campaign?.status === 'fail') tags.push('<span class="tag fail">No Training</span>');
  if (bd.all_group_types_present?.status !== 'pass') tags.push('<span class="tag warn">Missing Groups</span>');
  if (rogueNames.length > 0) tags.push(`<span class="tag fail">${{rogueNames.length}} Rogue</span>`);
  if (parityMismatch) tags.push('<span class="tag warn">Mismatch</span>');
  if (tags.length === 0) tags.push('<span class="tag pass">All Clear</span>');

  const mgrStatus  = mgrMembers === 1 ? 'good' : mgrMembers === 0 ? 'bad' : mgrMembers === null ? 'missing' : 'bad';
  const mgrLabel   = mgrMembers === null ? '—' : mgrMembers === 1 ? '1 ✓' : `${{mgrMembers}} ✕`;
  const phishLabel  = phishMembers === null ? '—' : phishMembers === 0 ? '0 ✕' : phishMembers;
  const phishStatus = phishMembers === null ? 'missing' : phishMembers === 0 ? 'bad' : 'good';
  const trainLabel  = trainMembers === null ? '—' : trainMembers === 0 ? '0 ✕' : trainMembers;
  const trainStatus = trainMembers === null ? 'missing' : trainMembers === 0 ? 'bad' : parityMismatch ? 'warn' : 'good';
  const rogueBlock  = rogueNames.length > 0 ? `
    <div class="rogue-alert">
      <div class="rogue-alert-title">⚠ Unauthorized Groups — Remove Immediately</div>
      ${{rogueNames.map(n => `<div class="rogue-item">${{n}}</div>`).join('')}}
    </div>` : '';

  return `<div class="client-card" data-client="${{r.name.replace(/&/g,'&amp;').replace(/"/g,'&quot;')}}" onclick="openProfile(this.dataset.client)">
    <div class="card-header">
      <div class="status-ring ${{status}}">${{score}}</div>
      <div class="card-meta">
        <div class="card-name">${{r.name}}</div>
        <div class="card-tags">${{tags.join('')}}</div>
      </div>
    </div>
    <div class="card-body">
      <div class="score-bar-wrap">
        <div class="score-bar-track">
          <div class="score-bar-fill ${{status}}" data-pct="${{score}}" style="width:0%"></div>
        </div>
      </div>
      <div class="member-table">
        <div class="member-row">
          <div class="member-group-name">KnowBe4 - Manager</div>
          <div class="member-count ${{mgrStatus}}">${{mgrLabel}}</div>
          <div class="member-note">Must be exactly 1</div>
        </div>
        <div class="member-row">
          <div class="member-group-name">KnowBe4 - Phishing</div>
          <div class="member-count ${{phishStatus}}">${{phishLabel}}</div>
          <div class="member-note">${{parityMismatch ? '⚠ Mismatch' : 'Should match Training'}}</div>
        </div>
        <div class="member-row ${{parityMismatch ? 'parity-issue' : ''}}">
          <div class="member-group-name">KnowBe4 - Training</div>
          <div class="member-count ${{trainStatus}}">${{trainLabel}}</div>
          <div class="member-note">${{parityMismatch ? '⚠ Mismatch' : 'Should match Phishing'}}</div>
        </div>
      </div>
      ${{rogueBlock}}
    </div>
  </div>`;
}}

// ── Profile View ─────────────────────────────

function openProfile(name) {{
  const r = AUDIT_DATA.find(x => x.name === name);
  if (!r) return;
  document.getElementById('view-grid').style.display = 'none';
  document.getElementById('site-footer').style.display = 'none';
  const pv = document.getElementById('view-profile');
  pv.style.display = 'block';
  pv.innerHTML = buildProfile(r);
  window.scrollTo(0, 0);
}}

function closeProfile() {{
  document.getElementById('view-profile').style.display = 'none';
  document.getElementById('view-grid').style.display = 'block';
  document.getElementById('site-footer').style.display = 'block';
  requestAnimationFrame(() => {{
    document.querySelectorAll('.score-bar-fill').forEach(el => {{
      el.style.width = el.dataset.pct + '%';
    }});
  }});
}}

function statusBadge(s) {{
  const cls = s === 'active' ? 'active' : (s === 'closed' || s === 'complete' || s === 'completed') ? 'closed' : 'draft';
  return `<span class="campaign-status-badge ${{cls}}">${{s || 'unknown'}}</span>`;
}}

function rateColor(pct) {{
  if (pct >= 20) return 'danger';
  if (pct >= 10) return 'warn';
  return 'good';
}}

function completionColor(pct) {{
  if (pct >= 80) return 'good';
  if (pct >= 50) return 'warn';
  return 'danger';
}}

function buildProfile(r) {{
  if (r.error) {{
    return `<button class="profile-back" onclick="closeProfile()">← Back to Dashboard</button>
      <div class="profile-header">
        <div class="profile-ring red">ERR</div>
        <div class="profile-title">
          <div class="profile-name">${{r.name}}</div>
          <div class="profile-tags"><span class="tag fail">Auth Failed</span></div>
          <div class="profile-meta">${{r.error}}</div>
        </div>
      </div>`;
  }}

  const score  = r.score || 0;
  const status = r.status || 'red';
  const bd     = r.score_breakdown || {{}};
  const drift  = r.drift || {{}};
  const mc     = (bd.member_counts) || {{}};
  const parity = bd.group_parity || {{}};
  const groups = r.classified_groups || {{}};
  const rogueNames = bd.unauthorized_groups?.rogue_names || [];
  const phishAn = r.phishing_analysis || {{}};
  const trainAn = r.training_analysis || {{}};
  const parityMismatch = parity.status === 'warn' && mc.phishing !== null && mc.training !== null;

  // ── Tags ──
  const tags = [];
  if (drift.new_client) tags.push('<span class="tag drift">New Client</span>');
  if ((drift.new_groups||[]).length + (drift.deleted_groups||[]).length + (drift.member_changes||[]).length > 0)
    tags.push('<span class="tag drift">Drift Detected</span>');
  if (bd.active_phishing_campaign?.status === 'fail') tags.push('<span class="tag fail">No Active Phishing</span>');
  if (bd.active_training_campaign?.status === 'fail') tags.push('<span class="tag fail">No Active Training</span>');
  if (rogueNames.length > 0) tags.push(`<span class="tag fail">${{rogueNames.length}} Rogue Group${{rogueNames.length > 1 ? 's' : ''}}</span>`);
  if (parityMismatch) tags.push('<span class="tag warn">Group Mismatch</span>');
  if (tags.length === 0) tags.push('<span class="tag pass">All Clear</span>');

  // ── Score Breakdown ──
  const checkRows = [
    ['All Group Types Present', bd.all_group_types_present],
    ['No Empty Groups',         bd.no_empty_groups],
    ['Active Phishing Campaign', bd.active_phishing_campaign],
    ['Active Training Campaign', bd.active_training_campaign],
  ].map(([label, chk]) => {{
    if (!chk) return '';
    const pts = chk.score >= 0 ? `+${{chk.score}}` : `${{chk.score}}`;
    const max = chk.max > 0 ? ` / ${{chk.max}}` : '';
    return `<div class="score-check-row">
      <span class="score-check-label">${{label}}</span>
      <span class="score-check-detail">${{chk.detail || ''}}</span>
      <span class="score-check-pts ${{chk.status}}">${{pts}}${{max}}</span>
    </div>`;
  }}).join('');

  const rogueChk = bd.unauthorized_groups;
  const rogueCheckRow = rogueChk && rogueChk.score < 0 ? `
    <div class="score-check-row">
      <span class="score-check-label">Rogue Groups</span>
      <span class="score-check-detail">${{rogueChk.detail || ''}}</span>
      <span class="score-check-pts fail">${{rogueChk.score}}</span>
    </div>` : '';

  // ── Groups ──
  const mgrMembers   = mc.manager  ?? null;
  const phishMembers = mc.phishing ?? null;
  const trainMembers = mc.training ?? null;
  const mgrStatus    = mgrMembers === 1 ? 'good' : mgrMembers === 0 ? 'bad' : 'missing';
  const mgrLabel     = mgrMembers === null ? '—' : mgrMembers === 1 ? '1 ✓' : `${{mgrMembers}} ✕`;
  const phishLabel   = phishMembers === null ? '—' : phishMembers === 0 ? '0 ✕' : phishMembers;
  const phishStatus  = phishMembers === null ? 'missing' : phishMembers === 0 ? 'bad' : 'good';
  const trainLabel   = trainMembers === null ? '—' : trainMembers === 0 ? '0 ✕' : trainMembers;
  const trainStatus  = trainMembers === null ? 'missing' : trainMembers === 0 ? 'bad' : parityMismatch ? 'warn' : 'good';

  const rogueGroupsHtml = rogueNames.length > 0 ? `
    <div class="rogue-alert" style="margin-top:14px;">
      <div class="rogue-alert-title">⚠ Unauthorized Groups — Remove Immediately</div>
      ${{rogueNames.map(n => `<div class="rogue-item">${{n}}</div>`).join('')}}
    </div>` : '';

  const parityNote = parityMismatch
    ? `<div style="margin-top:10px;font-size:12px;color:var(--yellow);">⚠ Phishing (${{mc.phishing}}) and Training (${{mc.training}}) member counts don't match — users may be missing from one group.</div>`
    : `<div style="margin-top:10px;font-size:12px;color:var(--text-muted);">Phishing and Training counts match ✓</div>`;

  // ── Phishing Campaign Cards ──
  const phishCampaigns = phishAn.campaigns || [];
  const phishCampaignHtml = phishCampaigns.length === 0
    ? `<div class="no-data">No campaign results available — campaigns may be new or have no recipients yet.</div>`
    : phishCampaigns.map(c => {{
        const tplRows = Object.entries(c.template_clicks || {{}})
          .sort((a, b) => b[1] - a[1])
          .map(([tname, cnt]) => `<div class="template-row"><span class="template-name">${{tname}}</span><span class="template-clicks">${{cnt}} click${{cnt !== 1 ? 's' : ''}}</span></div>`)
          .join('');
        const tplSection = Object.keys(c.template_clicks || {{}}).length > 0 ? `
          <div class="campaign-sub-section">
            <div class="campaign-sub-title">Template Breakdown</div>
            ${{tplRows}}
          </div>` : '';
        const ttcNote = c.avg_time_to_click_minutes !== null && c.avg_time_to_click_minutes !== undefined
          ? `<div style="font-size:11px;color:var(--text-muted);margin-top:8px;">Avg time to click: <span style="color:var(--yellow);font-family:var(--font-mono);">${{c.avg_time_to_click_minutes}} min</span></div>` : '';
        return `<div class="campaign-card">
          <div class="campaign-card-header">
            <div class="campaign-card-name">${{c.name || 'Unnamed Campaign'}}</div>
            ${{statusBadge(c.status)}}
          </div>
          <div class="campaign-stats">
            <div class="stat-pill">
              <div class="stat-pill-value neutral">${{c.total_recipients}}</div>
              <div class="stat-pill-label">Recipients</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value ${{rateColor(c.click_rate)}}">${{c.click_rate}}%</div>
              <div class="stat-pill-label">Click Rate</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value neutral">${{c.open_rate}}%</div>
              <div class="stat-pill-label">Open Rate</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value good">${{c.report_rate}}%</div>
              <div class="stat-pill-label">Report Rate</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value ${{rateColor(c.data_entry_rate)}}">${{c.data_entry_rate}}%</div>
              <div class="stat-pill-label">Data Entry</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value ${{rateColor(c.reply_rate || 0)}}">${{c.reply_rate || 0}}%</div>
              <div class="stat-pill-label">Reply Rate</div>
            </div>
          </div>
          <div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;font-size:11px;color:var(--text-muted);">
            <span>PSTs: <span style="color:var(--text);font-family:var(--font-mono);">${{c.security_test_count || 0}}</span></span>
            <span>Phish-Prone: <span style="color:var(--red);font-family:var(--font-mono);">${{c.phish_prone_percentage || 0}}%</span></span>
            <span>Dates: <span style="color:var(--text);font-family:var(--font-mono);">${{(c.start_date || '').slice(0,10) || '—'}} → ${{(c.end_date || '').slice(0,10) || 'Ongoing'}}</span></span>
          </div>
          ${{ttcNote}}
          ${{tplSection}}
        </div>`;
      }}).join('');

  // Repeat clickers
  const repeatClickers = phishAn.repeat_clickers || [];
  const repeatHtml = repeatClickers.length === 0
    ? `<div class="no-data">No repeat clickers across campaigns.</div>`
    : repeatClickers.map(rc => `
        <div class="repeat-clicker-row">
          <span class="repeat-clicker-email">${{rc.email || 'Redacted user'}}</span>
          <span class="repeat-clicker-count">${{rc.click_count}}x</span>
        </div>`).join('');

  const topTemplates = phishAn.top_clicked_templates || [];
  const topTemplatesHtml = topTemplates.length === 0
    ? `<div class="no-data">No template click data available.</div>`
    : topTemplates.map(t => `
        <div class="template-row">
          <span class="template-name">${{t.template}}</span>
          <span class="template-clicks">${{t.total_clicks}} clicks</span>
        </div>`).join('');

  // ── Training Campaign Cards ──
  const trainCampaigns = trainAn.campaigns || [];
  const trainCampaignHtml = trainCampaigns.length === 0
    ? `<div class="no-data">No training enrollment data available.</div>`
    : trainCampaigns.map(c => {{
        const incompleteHtml = (c.incomplete_users || []).length === 0
          ? `<div class="no-data">All enrolled users have completed this campaign.</div>`
          : `<div class="incomplete-list">
              ${{c.incomplete_users.map(u => {{
                const st = (u.status || '').toLowerCase().replace(' ', '_');
                return `<div class="incomplete-row">
                  <span class="incomplete-name">${{u.name || '—'}}</span>
                  <span class="incomplete-email">${{u.email}}</span>
                  <span class="incomplete-status ${{st}}">${{u.status || '?'}}</span>
                </div>`;
              }}).join('')}}
            </div>`;
        const contentRows = Object.entries(c.content_breakdown || {{}}).map(([mod, counts]) => `
          <div class="template-row">
            <span class="template-name">${{mod}}</span>
            <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">
              <span style="color:var(--green)">${{counts.passed}} done</span> ·
              <span style="color:var(--yellow)">${{counts.in_progress}} active</span> ·
              <span style="color:var(--red)">${{counts.not_started}} pending</span>
            </span>
          </div>`).join('');
        const contentSection = Object.keys(c.content_breakdown || {{}}).length > 0 ? `
          <div class="campaign-sub-section">
            <div class="campaign-sub-title">Content Modules</div>
            ${{contentRows}}
          </div>` : '';

        return `<div class="campaign-card">
          <div class="campaign-card-header">
            <div class="campaign-card-name">${{c.name || 'Unnamed Campaign'}}</div>
            ${{statusBadge(c.status)}}
          </div>
          <div class="campaign-stats">
            <div class="stat-pill">
              <div class="stat-pill-value neutral">${{c.total_enrolled}}</div>
              <div class="stat-pill-label">Enrolled</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value ${{completionColor(c.completion_rate)}}">${{c.completion_rate}}%</div>
              <div class="stat-pill-label">Complete</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value warn">${{c.in_progress_count}}</div>
              <div class="stat-pill-label">In Progress</div>
            </div>
            <div class="stat-pill">
              <div class="stat-pill-value ${{c.not_started_count > 0 ? 'danger' : 'neutral'}}">${{c.not_started_count}}</div>
              <div class="stat-pill-label">Not Started</div>
            </div>
          </div>
          ${{contentSection}}
          <div class="campaign-sub-section">
            <div class="campaign-sub-title">Incomplete Users (${{(c.incomplete_users||[]).length}})</div>
            ${{incompleteHtml}}
          </div>
        </div>`;
      }}).join('');

  // ── Drift ──
  const driftItems = [
    ...(drift.new_groups||[]).map(g => `<div class="drift-item new">Added: ${{g}}</div>`),
    ...(drift.deleted_groups||[]).map(g => `<div class="drift-item deleted">Removed: ${{g}}</div>`),
    ...(drift.member_changes||[]).map(m => `<div class="drift-item changed">${{m.group}}: ${{m.prev}} → ${{m.curr}} (${{m.change_pct}}%)</div>`),
  ].join('');
  const driftHtml = driftItems || `<div class="no-drift">No changes from previous run.</div>`;

  return `
    <button class="profile-back" onclick="closeProfile()">← Back to Dashboard</button>

    <div class="profile-header">
      <div class="profile-ring ${{status}}">${{score}}</div>
      <div class="profile-title">
        <div class="profile-name">${{r.name}}</div>
        <div class="profile-tags">${{tags.join('')}}</div>
        <div class="profile-meta">Audited: ${{r.audited_at || 'unknown'}} UTC</div>
      </div>
    </div>

    <div class="profile-body">

      <div class="profile-section">
        <div class="section-title">Health Score — ${{score}} / 100</div>
        ${{checkRows}}
        ${{rogueCheckRow}}
      </div>

      <div class="profile-section">
        <div class="section-title">Group Configuration</div>
        <div class="member-table">
          <div class="member-row">
            <div class="member-group-name">KnowBe4 - Manager</div>
            <div class="member-count ${{mgrStatus}}">${{mgrLabel}}</div>
            <div class="member-note">Must be exactly 1</div>
          </div>
          <div class="member-row">
            <div class="member-group-name">KnowBe4 - Phishing</div>
            <div class="member-count ${{phishStatus}}">${{phishLabel}}</div>
            <div class="member-note">Should match Training</div>
          </div>
          <div class="member-row ${{parityMismatch ? 'parity-issue' : ''}}">
            <div class="member-group-name">KnowBe4 - Training</div>
            <div class="member-count ${{trainStatus}}">${{trainLabel}}</div>
            <div class="member-note">Should match Phishing</div>
          </div>
        </div>
        ${{parityNote}}
        ${{rogueGroupsHtml}}
      </div>

      <div class="profile-section full-width">
        <div class="section-title">Phishing Campaigns</div>
        ${{phishCampaignHtml}}
        ${{repeatClickers.length > 0 ? `
          <div style="margin-top:18px;">
            <div class="section-title" style="border:none;padding:0;margin-bottom:10px;">Repeat Clickers (2+ Campaigns)</div>
            ${{repeatHtml}}
          </div>` : ''}}
      </div>

      <div class="profile-section full-width">
        <div class="section-title">Training Campaigns</div>
        ${{trainCampaignHtml}}
      </div>

      <div class="profile-section full-width">
        <div class="section-title">Configuration Drift vs Last Run</div>
        ${{driftHtml}}
      </div>

    </div>`;
}}

// Initial render
renderCards();
</script>
</body>
</html>"""

    output_path.write_text(html, encoding="utf-8")
    log.info(f"Dashboard written: {output_path}")


# ─────────────────────────────────────────────
# CLIENT RESOLUTION + ENTRY POINTS
# ─────────────────────────────────────────────

def _resolve_client(client_name: str) -> tuple[Optional[dict], Optional[dict]]:
    """Match a client by name. Returns (client_dict, None) on success or (None, error_dict) on failure.

    Match order: (1) case-insensitive exact, (2) partial contains match.
    If multiple partial matches are found, returns disambiguation error.
    Error dicts contain only client names — never API keys.
    """
    clients = load_clients()
    name_lower = client_name.strip().lower()

    # 1. Exact match (case-insensitive)
    match = next(
        (c for c in clients if c.get("name", "").strip().lower() == name_lower),
        None,
    )

    # 2. Partial contains match if no exact match
    if match is None:
        partial_matches = [c for c in clients if name_lower in c.get("name", "").strip().lower()]
        if len(partial_matches) == 1:
            match = partial_matches[0]
        elif len(partial_matches) > 1:
            return None, {
                "error": f"'{client_name}' matches multiple clients — be more specific.",
                "matches": sorted(c.get("name", "") for c in partial_matches),
            }

    if match is None:
        available = sorted(c.get("name", "") for c in clients)
        return None, {
            "error": f"No client matching '{client_name}' found.",
            "available_clients": available,
        }

    return match, None


def audit_single_client(client_name: str, include_pii: bool = False) -> dict:
    """Full audit of one client by name. MCP entry point for audit_company tool."""
    client, error = _resolve_client(client_name)
    if error:
        error.update({"status": "red", "score": 0})
        return error

    previous_snapshot = load_latest_snapshot()
    log.info(f"Single-client audit: {client.get('name')}")
    return audit_client(client, previous_snapshot, include_pii=include_pii)


def get_phishing_analysis(client_name: str, include_pii: bool = False) -> dict:
    """Fetch phishing campaign data only — no groups, scoring, or drift. Fast path for MCP."""
    client, error = _resolve_client(client_name)
    if error:
        return error

    name = client.get("name", "Unknown")
    api_key = client.get("api_key", "")
    region = client.get("region", "us")

    log.info(f"[{name}] Fetching phishing campaigns (standalone)")
    kb = KnowBe4Client(name, api_key, region)
    campaigns = kb.get_phishing_campaigns() or []

    log.info(f"[{name}] Analyzing {len(campaigns)} phishing campaign(s)")
    analysis = analyze_phishing_campaigns(kb, campaigns, include_pii=include_pii)

    return {
        "client": name,
        "total_campaigns": len(campaigns),
        "active_campaigns": len([
            c for c in campaigns
            if c.get("status", "").lower() in ACTIVE_CAMPAIGN_STATUSES
            or c.get("end_date", "9999") > datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        ]),
        "campaign_overview": [
            {"name": c.get("name"), "status": c.get("status"),
             "start_date": c.get("start_date"), "end_date": c.get("end_date")}
            for c in campaigns
        ],
        "phishing_analysis": analysis,
        "retrieved_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


def get_training_analysis(client_name: str, include_pii: bool = False) -> dict:
    """Fetch training campaign data only — no groups, scoring, or drift. Fast path for MCP."""
    client, error = _resolve_client(client_name)
    if error:
        return error

    name = client.get("name", "Unknown")
    api_key = client.get("api_key", "")
    region = client.get("region", "us")

    log.info(f"[{name}] Fetching training campaigns (standalone)")
    kb = KnowBe4Client(name, api_key, region)
    campaigns = kb.get_training_campaigns() or []

    log.info(f"[{name}] Analyzing {len(campaigns)} training campaign(s)")
    analysis = analyze_training_campaigns(kb, campaigns, include_pii=include_pii)

    return {
        "client": name,
        "total_campaigns": len(campaigns),
        "active_campaigns": len([
            c for c in campaigns
            if c.get("status", "").lower() in ACTIVE_CAMPAIGN_STATUSES
            or c.get("end_date", "9999") > datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        ]),
        "campaign_overview": [
            {"name": c.get("name"), "status": c.get("status"),
             "start_date": c.get("start_date"), "end_date": c.get("end_date"),
             "modules": [m.get("name") for m in (c.get("content") or [])]}
            for c in campaigns
        ],
        "training_analysis": analysis,
        "retrieved_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


def get_group_config(client_name: str) -> dict:
    """Fetch and classify groups only — no campaigns, scoring, or drift. Fast path for MCP."""
    client, error = _resolve_client(client_name)
    if error:
        return error

    name = client.get("name", "Unknown")
    api_key = client.get("api_key", "")
    region = client.get("region", "us")

    log.info(f"[{name}] Fetching group configuration (standalone)")
    kb = KnowBe4Client(name, api_key, region)
    raw_groups = kb.get_all_groups()

    if raw_groups is None:
        return {"client": name, "error": "API call failed — check key or network"}

    classified = {"Manager": [], "Phishing": [], "Training": [], "Unclassified": []}
    for group in raw_groups:
        gtype = classify_group(group)
        classified[gtype].append(group)

    rogue_names = [g.get("name") for g in classified["Unclassified"]]
    manager_count = classified["Manager"][0].get("member_count", 0) if classified["Manager"] else None
    phishing_count = classified["Phishing"][0].get("member_count", 0) if classified["Phishing"] else None
    training_count = classified["Training"][0].get("member_count", 0) if classified["Training"] else None

    return {
        "client": name,
        "total_groups": len(raw_groups),
        "classified_groups": {
            k: [{"id": g.get("id"), "name": g.get("name"), "member_count": g.get("member_count", 0)} for g in v]
            for k, v in classified.items()
        },
        "member_counts": {
            "manager": manager_count,
            "phishing": phishing_count,
            "training": training_count,
        },
        "rogue_groups": rogue_names,
        "rogue_count": len(rogue_names),
        "parity_match": phishing_count == training_count if phishing_count is not None and training_count is not None else None,
        "missing_groups": [g for g in ("Manager", "Phishing", "Training") if not classified[g]],
        "retrieved_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


# ─────────────────────────────────────────────
# MAIN AUDIT LOOP
# ─────────────────────────────────────────────

def load_clients() -> list:
    """Load client records from clients.json (plaintext or Fernet-encrypted).

    If KNOWBE4_ENCRYPTION_KEY env var is set, reads binary and decrypts.
    Otherwise reads plaintext JSON (dev/workstation mode).
    """
    if not CLIENTS_FILE.exists():
        log.error(f"clients.json not found at {CLIENTS_FILE.resolve()}")
        sys.exit(1)
    encryption_key = os.environ.get("KNOWBE4_ENCRYPTION_KEY")
    if encryption_key:
        from cryptography.fernet import Fernet
        try:
            with open(CLIENTS_FILE, "rb") as f:
                encrypted = f.read()
            fernet = Fernet(encryption_key.encode())
            decrypted = fernet.decrypt(encrypted)
            clients = json.loads(decrypted)
        except Exception:
            log.error("Failed to decrypt clients.json — check KNOWBE4_ENCRYPTION_KEY")
            sys.exit(1)
        finally:
            encryption_key = None  # clear from local scope
    else:
        with open(CLIENTS_FILE) as f:
            clients = json.load(f)
    log.info(f"Loaded {len(clients)} client(s) from {CLIENTS_FILE}")
    return clients


def audit_client(client: dict, previous_snapshot: Optional[dict], include_pii: bool = False) -> dict:
    name = client.get("name", "Unknown")
    api_key = client.get("api_key", "")
    region = client.get("region", "us")

    log.info(f"Auditing: {name}")

    kb = KnowBe4Client(name, api_key, region)

    # Fetch groups
    raw_groups = kb.get_all_groups()
    if raw_groups is None:
        return {"name": name, "error": "API call failed — check key or network", "status": "red", "score": 0}

    # Classify groups — exact name match only
    classified = {"Manager": [], "Phishing": [], "Training": [], "Unclassified": []}
    for group in raw_groups:
        gtype = classify_group(group)
        classified[gtype].append(group)

    # Fetch campaigns
    phishing_campaigns = kb.get_phishing_campaigns() or []
    training_campaigns = kb.get_training_campaigns() or []

    # Score
    score, breakdown = score_client(classified, phishing_campaigns, training_campaigns)
    status = score_to_status(score)

    # Drift
    drift = detect_drift(raw_groups, previous_snapshot, name)

    # Phase 2 — deep campaign analysis
    log.info(f"[{name}] Running phishing campaign analysis ({len(phishing_campaigns)} campaigns)")
    phishing_analysis = analyze_phishing_campaigns(kb, phishing_campaigns, include_pii=include_pii)

    log.info(f"[{name}] Running training campaign analysis ({len(training_campaigns)} campaigns)")
    training_analysis = analyze_training_campaigns(kb, training_campaigns, include_pii=include_pii)

    return {
        "name": name,
        "score": score,
        "status": status,
        "score_breakdown": breakdown,
        "recommendations": _generate_recommendations(breakdown, phishing_analysis, training_analysis),
        "classified_groups": {
            k: [{"id": g.get("id"), "name": g.get("name"), "member_count": g.get("member_count", 0)} for g in v]
            for k, v in classified.items()
        },
        "raw_groups": [{"id": g.get("id"), "name": g.get("name"), "member_count": g.get("member_count", 0)} for g in raw_groups],
        "phishing_campaigns_count": len(phishing_campaigns),
        "phishing_campaigns_detail": [
            {
                "name": c.get("name"),
                "status": c.get("status"),
                "start_date": c.get("start_date"),
                "end_date": c.get("end_date"),
            }
            for c in phishing_campaigns
        ],
        "training_campaigns_count": len(training_campaigns),
        "training_campaigns_detail": [
            {
                "name": c.get("name"),
                "status": c.get("status"),
                "start_date": c.get("start_date"),
                "end_date": c.get("end_date"),
                "modules": [m.get("name") for m in (c.get("content") or [])],
            }
            for c in training_campaigns
        ],
        "phishing_analysis": phishing_analysis,
        "training_analysis": training_analysis,
        "drift": drift,
        "audited_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


def audit_all_clients_batch(include_pii: bool = False) -> list[dict]:
    """Run audit on all clients. Returns sorted list (red -> yellow -> green).

    Does NOT save snapshot or generate dashboard — caller handles persistence.
    Used by MCP server's audit_all tool and by main() for CLI batch runs.
    """
    clients = load_clients()
    previous_snapshot = load_latest_snapshot()
    results = []
    for client in clients:
        try:
            result = audit_client(client, previous_snapshot, include_pii=include_pii)
        except Exception as e:
            log.exception(f"Unexpected error auditing {client.get('name')}: {e}")
            result = {
                "name": client.get("name", "Unknown"),
                "error": str(e),
                "status": "red",
                "score": 0,
            }
        results.append(result)
    status_order = {"red": 0, "yellow": 1, "green": 2}
    results.sort(key=lambda r: (status_order.get(r.get("status", "red"), 0), r.get("name", "")))
    return results


def main() -> None:
    # Single-client mode: python audit.py "Client Name"
    if len(sys.argv) > 1:
        client_name = " ".join(sys.argv[1:])
        log.info(f"=== Single-Client Audit: {client_name} ===")
        result = audit_single_client(client_name)
        print(json.dumps(result, indent=2))
        return

    run_start = datetime.now(timezone.utc).replace(tzinfo=None)
    run_timestamp = run_start.strftime("%Y-%m-%d %H:%M UTC")
    log.info(f"=== KnowBe4 Audit Starting — {run_timestamp} ===")

    REPORTS_DIR.mkdir(exist_ok=True)
    SNAPSHOTS_DIR.mkdir(exist_ok=True)

    results = audit_all_clients_batch()

    # Save snapshot
    snapshot = {"run_timestamp": run_timestamp, "clients": results}
    save_snapshot(snapshot)

    # Generate dashboard
    dashboard_path = REPORTS_DIR / f"dashboard_{date.today().isoformat()}.html"
    generate_dashboard(results, run_timestamp, dashboard_path)

    # Print summary
    log.info("=" * 50)
    log.info(f"AUDIT COMPLETE — {len(results)} clients")
    log.info(f"  Green:  {sum(1 for r in results if r.get('status') == 'green')}")
    log.info(f"  Yellow: {sum(1 for r in results if r.get('status') == 'yellow')}")
    log.info(f"  Red:    {sum(1 for r in results if r.get('status') == 'red')}")
    log.info(f"  Errors: {sum(1 for r in results if r.get('error'))}")
    log.info(f"Dashboard: {dashboard_path.resolve()}")
    log.info("=" * 50)


if __name__ == "__main__":
    main()