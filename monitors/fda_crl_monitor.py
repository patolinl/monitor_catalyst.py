import sqlite3
import time
import requests

from db import log_alert

OPENFDA_CRL_URL = "https://api.fda.gov/transparency/crl.json"


def _classify_crl_text(text: str) -> str:
    lower = (text or "").lower()
    cmc_hits = sum(1 for kw in ("facility", "inspection", "cgmp", "manufacturing", "chemistry", "cmc", "fill-finish") if kw in lower)
    clin_hits = sum(1 for kw in ("clinical", "efficacy", "primary endpoint", "mortality", "additional trial", "safety signal") if kw in lower)
    if cmc_hits > 0 and clin_hits == 0:
        return "CMC/Facility-Only Candidate"
    if cmc_hits > 0 and clin_hits > 0:
        return "Mixed (CMC + Clinical)"
    if clin_hits > 0:
        return "Clinical/Efficacy Issue"
    return "Unclassified (Manual Read Required)"


def run_fda_crl_monitor(conn: sqlite3.Connection, ticker: str, fda_company_query: str) -> int:
    """Queries openFDA Complete Response Letters endpoint for new CRLs matching company."""
    if not fda_company_query:
        return 0

    alerts_created = 0
    params = {
        "search": f'company_name:"{fda_company_query}" AND letter_type:"COMPLETE RESPONSE"',
        "limit": 20,
    }
    try:
        resp = requests.get(OPENFDA_CRL_URL, params=params, timeout=30)
        if resp.status_code == 404:
            return 0  # openFDA returns 404 when zero matches
        resp.raise_for_status()
        results = resp.json().get("results", [])
    except Exception as exc:
        print(f"[openFDA CRL] Error for {ticker} ({fda_company_query}): {exc}")
        return 0
    finally:
        time.sleep(0.25)

    for rec in results:
        file_name = rec.get("file_name") or f"{rec.get('application_number', 'NA')}_{rec.get('letter_date', 'NA')}"
        exists = conn.execute("SELECT 1 FROM crl_records WHERE file_name = ?", (file_name,)).fetchone()
        if exists:
            continue

        app_num = rec.get("application_number", "Unknown")
        comp_name = rec.get("company_name", fda_company_query)
        letter_type = rec.get("letter_type", "")
        letter_date = rec.get("letter_date", "")
        status = rec.get("approval_status", "Unknown")
        raw_text = rec.get("text", "") if isinstance(rec.get("text"), str) else ""
        category = _classify_crl_text(raw_text)

        conn.execute(
            """
            INSERT OR IGNORE INTO crl_records (
                ticker, file_name, application_number, company_name,
                letter_type, letter_date, approval_status, category_guess
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ticker, file_name, app_num, comp_name, letter_type, letter_date, status, category),
        )
        conn.commit()

        log_alert(
            conn,
            ticker,
            "openFDA_CRL",
            5,
            f"FDA CRL Published ({app_num} | {letter_date})",
            f"Company: {comp_name} | Status: {status} | Initial Triage: {category}. Diff against sponsor press release.",
            "https://open.fda.gov/crltable/",
        )
        alerts_created += 1

    return alerts_created
