import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import requests

THESES_DIR = Path("theses")
SEC_USER_AGENT = os.getenv("SEC_USER_AGENT", "BiotechRadarPersonalResearch your_email@example.com")


def init_ai_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ai_scores (
            score_id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id INTEGER UNIQUE,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ticker TEXT NOT NULL,
            pillar_affected TEXT,
            direction TEXT,
            magnitude INTEGER,
            action TEXT,
            rationale TEXT,
            pm_verdict TEXT,
            pm_reason TEXT,
            next_step TEXT,
            model_used TEXT
        );
        """
    )
    conn.commit()


def load_thesis_notes(ticker: str) -> str:
    """Reads theses/TICKER.md (plain Obsidian Markdown, no header required) if present."""
    md_path = THESES_DIR / f"{ticker.upper().strip()}.md"
    if md_path.exists():
        return md_path.read_text(encoding="utf-8")[:6000]
    return "No custom thesis file on record."


def _fetch_sec_excerpt(url: str) -> str:
    """Pulls clean text from an SEC 8-K/filing URL so Gemini can summarize what was actually announced."""
    if not url or "sec.gov" not in url:
        return ""
    try:
        resp = requests.get(url, headers={"User-Agent": SEC_USER_AGENT}, timeout=20)
        if resp.status_code != 200:
            return ""
        text = re.sub(r"<[^>]+>", " ", resp.text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:4000]
    except Exception:
        return ""


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def call_gemini_json(system_prompt: str, user_prompt: str) -> Tuple[Dict[str, Any], str]:
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not gemini_key:
        return {}, "none"
    model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
    url = f"[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/){model}:generateContent?key={gemini_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"parts": [{"text": user_prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    resp = requests.post(url, json=payload, timeout=45)
    resp.raise_for_status()
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    return _extract_json(text), f"gemini:{model}"


def score_today_alerts(conn: sqlite3.Connection) -> int:
    """Scores today's unscored alerts using Gemini + Skeptical PM veto."""
    init_ai_tables(conn)

    if not os.getenv("GEMINI_API_KEY", "").strip():
        print("[AI Scorer] GEMINI_API_KEY not found in secrets. Skipping AI scoring.")
        return 0

    unscored = conn.execute(
        """
        SELECT a.* FROM alerts a
        LEFT JOIN ai_scores s ON a.alert_id = s.alert_id
        WHERE date(a.observed_at) = date('now') AND s.alert_id IS NULL
        ORDER BY a.severity DESC
        """
    ).fetchall()

    scored_count = 0
    for alert in unscored:
        ticker = alert["ticker"]
        thesis_notes = load_thesis_notes(ticker)
        filing_excerpt = _fetch_sec_excerpt(alert["url"]) if alert["module"] in ("SEC_8K", "SEC_Dilution") else ""

        scorer_system = (
            "You are a senior biopharma equity research analyst. "
            "Summarize what the company actually announced and score it against the investor's thesis notes. "
            "Never invent clinical data or financial numbers. "
            "Return ONLY valid JSON with keys: "
            "pillar_affected (string), direction ('bullish'|'bearish'|'neutral'), "
            "magnitude (integer 1-5), action ('log'|'review'|'alert'|'kill_check'), "
            "rationale (string, max 2 concise sentences explaining what happened and why it matters)."
        )
        scorer_user = json.dumps(
            {
                "alert": {
                    "ticker": ticker,
                    "module": alert["module"],
                    "raw_severity": alert["severity"],
                    "title": alert["title"],
                    "details": alert["details"],
                },
                "filing_excerpt": filing_excerpt or "N/A",
                "thesis_notes": thesis_notes,
            },
            indent=2,
        )

        try:
            score_json, model_used = call_gemini_json(scorer_system, scorer_user)
        except Exception as exc:
            print(f"[AI Scorer] Failed scoring alert {alert['alert_id']} ({ticker}): {exc}")
            continue

        magnitude = int(score_json.get("magnitude", alert["severity"]))
        pm_verdict = "N/A (Low Mag)"
        pm_reason = "Below Magnitude 4 threshold."
        next_step = "Log only."

        if magnitude >= 4:
            pm_system = (
                "You are a skeptical biopharma portfolio manager with veto authority. "
                "Veto ('NO_TRADE_VETO') routine housekeeping 8-Ks, conference presentations, or unconfirmed noise. "
                "Pass ('PASS_TO_REVIEW') or flag ('DEFENSIVE_ACTION') only for material clinical, FDA, M&A, or dilution events. "
                "Return ONLY valid JSON with keys: "
                "pm_verdict ('PASS_TO_REVIEW'|'NO_TRADE_VETO'|'DEFENSIVE_ACTION'), "
                "pm_reason (string, max 2 sentences), next_step (string, 1 concrete action)."
            )
            pm_user = json.dumps(
                {
                    "analyst_score": score_json,
                    "alert": dict(alert),
                    "thesis_notes": thesis_notes,
                },
                indent=2,
            )
            try:
                pm_json, _ = call_gemini_json(pm_system, pm_user)
                pm_verdict = str(pm_json.get("pm_verdict", "PASS_TO_REVIEW"))
                pm_reason = str(pm_json.get("pm_reason", ""))
                next_step = str(pm_json.get("next_step", ""))
            except Exception as exc:
                pm_verdict = "PM_ERROR"
                pm_reason = f"Veto agent error: {exc}"

        conn.execute(
            """
            INSERT OR IGNORE INTO ai_scores (
                alert_id, ticker, pillar_affected, direction, magnitude,
                action, rationale, pm_verdict, pm_reason, next_step, model_used
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert["alert_id"],
                ticker,
                str(score_json.get("pillar_affected", "General")),
                str(score_json.get("direction", "neutral")),
                magnitude,
                str(score_json.get("action", "review")),
                str(score_json.get("rationale", "")),
                pm_verdict,
                pm_reason,
                next_step,
                model_used,
            ),
        )
        conn.commit()
        scored_count += 1

    return scored_count
