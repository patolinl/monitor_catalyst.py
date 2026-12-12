import hashlib
import json
import sqlite3
import time
from typing import Dict, Any, List
import requests

from db import log_alert

CTGOV_URL = "https://clinicaltrials.gov/api/v2/studies"


def _hash_outcomes(outcomes_module: Dict[str, Any]) -> str:
    primary = outcomes_module.get("primaryOutcomes", [])
    canonical = json.dumps(primary, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def fetch_sponsor_studies(sponsor_name: str, page_size: int = 50) -> List[Dict[str, Any]]:
    params = {
        "query.spons": sponsor_name,
        "pageSize": page_size,
        "filter.overallStatus": "RECRUITING,ACTIVE_NOT_RECRUITING,ENROLLING_BY_INVITATION,NOT_YET_RECRUITING,SUSPENDED,TERMINATED",
    }
    resp = requests.get(CTGOV_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json().get("studies", [])


def run_ctgov_monitor(conn: sqlite3.Connection, ticker: str, sponsor_name: str) -> int:
    """Fetches active/recently stopped studies for sponsor, snapshots them, and diffs vs last snapshot."""
    alerts_created = 0
    try:
        studies = fetch_sponsor_studies(sponsor_name)
    except Exception as exc:
        print(f"[CTGOV] Error fetching {ticker} ({sponsor_name}): {exc}")
        return 0

    cur = conn.cursor()
    for study in studies:
        proto = study.get("protocolSection", {})
        ident = proto.get("identificationModule", {})
        status_mod = proto.get("statusModule", {})
        design_mod = proto.get("designModule", {})
        outcomes_mod = proto.get("outcomesModule", {})
        contacts_mod = proto.get("contactsLocationsModule", {})

        nct_id = ident.get("nctId")
        if not nct_id:
            continue

        brief_title = ident.get("briefTitle", "")
        overall_status = status_mod.get("overallStatus", "")
        why_stopped = status_mod.get("whyStopped", "")
        pcd = (status_mod.get("primaryCompletionDateStruct") or {}).get("date", "")
        enroll_info = design_mod.get("enrollmentInfo") or {}
        enroll_count = enroll_info.get("count")
        enroll_type = enroll_info.get("type", "")
        outcomes_hash = _hash_outcomes(outcomes_mod)
        site_count = len(contacts_mod.get("locations", []) or [])
        study_url = f"https://clinicaltrials.gov/study/{nct_id}"

        prev = cur.execute(
            """
            SELECT * FROM ctgov_snapshots
            WHERE nct_id = ?
            ORDER BY snapshot_id DESC
            LIMIT 1
            """,
            (nct_id,),
        ).fetchone()

        # Insert new snapshot
        cur.execute(
            """
            INSERT INTO ctgov_snapshots (
                ticker, nct_id, brief_title, overall_status,
                enrollment_count, enrollment_type, primary_completion_date,
                why_stopped, primary_outcomes_hash, site_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticker,
                nct_id,
                brief_title,
                overall_status,
                enroll_count,
                enroll_type,
                pcd,
                why_stopped,
                outcomes_hash,
                site_count,
            ),
        )
        conn.commit()

        if not prev:
            continue

        # 1. Silent primary endpoint modification
        if prev["primary_outcomes_hash"] and prev["primary_outcomes_hash"] != outcomes_hash:
            log_alert(
                conn,
                ticker,
                "ClinicalTrials",
                5,
                f"Primary Endpoint Edited ({nct_id})",
                f"Silent change detected in primaryOutcomes for '{brief_title}'. Audit ClinicalTrials.gov history immediately.",
                study_url,
            )
            alerts_created += 1

        # 2. Trial terminated or suspended
        if prev["overall_status"] != overall_status and overall_status in ("TERMINATED", "SUSPENDED"):
            log_alert(
                conn,
                ticker,
                "ClinicalTrials",
                5,
                f"Trial {overall_status} ({nct_id})",
                f"Status moved {prev['overall_status']} -> {overall_status}. Why stopped: {why_stopped or 'Not listed'}.",
                study_url,
            )
            alerts_created += 1

        # 3. Enrollment closed (ESTIMATED -> ACTUAL)
        if prev["enrollment_type"] == "ESTIMATED" and enroll_type == "ACTUAL":
            log_alert(
                conn,
                ticker,
                "ClinicalTrials",
                4,
                f"Enrollment Closed ({nct_id})",
                f"Enrollment flipped ESTIMATED -> ACTUAL ({enroll_count} patients). Primary completion date: {pcd}. Readout clock started.",
                study_url,
            )
            alerts_created += 1

        # 4. Primary completion date pushed back
        if prev["primary_completion_date"] and pcd and pcd > prev["primary_completion_date"]:
            # Count how many distinct past dates existed to catch 2nd+ pushback
            distinct_dates = cur.execute(
                "SELECT COUNT(DISTINCT primary_completion_date) FROM ctgov_snapshots WHERE nct_id = ? AND primary_completion_date != ''",
                (nct_id,),
            ).fetchone()[0]
            sev = 4 if distinct_dates >= 3 else 3
            log_alert(
                conn,
                ticker,
                "ClinicalTrials",
                sev,
                f"Completion Date Pushed Back ({nct_id})",
                f"Primary completion date moved {prev['primary_completion_date']} -> {pcd} (revision #{distinct_dates - 1}).",
                study_url,
            )
            alerts_created += 1

        # 5. Significant site count drop (>20% drop when >=5 sites)
        if prev["site_count"] and prev["site_count"] >= 5 and site_count < int(prev["site_count"] * 0.8):
            log_alert(
                conn,
                ticker,
                "ClinicalTrials",
                3,
                f"Trial Site Count Dropped ({nct_id})",
                f"Active sites fell from {prev['site_count']} to {site_count} for '{brief_title}'.",
                study_url,
            )
            alerts_created += 1

    time.sleep(0.25)
    return alerts_created
