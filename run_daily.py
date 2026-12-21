import csv
import os
from datetime import datetime
from pathlib import Path
import requests

from db import init_db, get_conn
from monitors.ctgov_monitor import run_ctgov_monitor
from monitors.sec_monitor import run_sec_monitor
from monitors.fda_crl_monitor import run_fda_crl_monitor
from ai_scorer import score_today_alerts

WATCHLIST_PATH = Path("watchlist.csv")
DIGEST_DIR = Path("digests")


def send_ntfy_alert(title: str, message: str, priority: str = "high") -> None:
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        print("[ntfy] NTFY_TOPIC secret not set. Skipping push.")
        return
    try:
        requests.post(
            f"https://ntfy.sh/{topic}",
            data=message.encode("utf-8"),
            headers={"Title": title, "Priority": priority},
            timeout=15,
        )
    except Exception as exc:
        print(f"[ntfy] Push failed: {exc}")


def write_obsidian_digest(conn, run_date: str, tickers_count: int) -> Path:
    DIGEST_DIR.mkdir(exist_ok=True)
    digest_path = DIGEST_DIR / f"{run_date}_Biotech_Radar.md"

    today_alerts = conn.execute(
        """
        SELECT a.*, s.pillar_affected, s.direction, s.magnitude,
               s.action, s.rationale, s.pm_verdict, s.pm_reason, s.next_step
        FROM alerts a
        LEFT JOIN ai_scores s ON a.alert_id = s.alert_id
        WHERE date(a.observed_at) = date('now')
        ORDER BY COALESCE(s.magnitude, a.severity) DESC, a.ticker ASC
        """
    ).fetchall()

    lines = [
        "---",
        f"date: {run_date}",
        "tags: [biotech-radar, daily-digest]",
        f"tickers_scanned: {tickers_count}",
        f"alerts_count: {len(today_alerts)}",
        "---",
        "",
        f"# Biotech Radar — {run_date}",
        "",
        f"**Tickers Scanned:** {tickers_count} | **New Signals Today:** {len(today_alerts)}",
        "",
        "## Priority Alerts (Magnitude 4–5)",
    ]

    high_alerts = [a for a in today_alerts if (a["magnitude"] or a["severity"]) >= 4]
    if not high_alerts:
        lines.append("> [!info] No Severity 4–5 signals today.")
    else:
        for a in high_alerts:
            mag = a["magnitude"] or a["severity"]
            callout = "danger" if mag == 5 or a["action"] == "kill_check" else "warning"
            lines.append(f"> [!{callout}] **{a['ticker']}** — {a['title']} *(Mag {mag}/5 | {a['module']})*")
            lines.append(f"> **Raw Signal:** {a['details']}")
            if a["rationale"]:
                lines.append(f"> **AI Summary ({a['direction']}):** {a['rationale']}")
                lines.append(f"> **Skeptical PM (`{a['pm_verdict']}`):** {a['pm_reason']} **Next:** {a['next_step']}")
            if a["url"]:
                lines.append(f"> [Source Link]({a['url']})")
            lines.append("")

    lines.append("## Watchlist Alerts (Magnitude 1–3)")
    low_alerts = [a for a in today_alerts if (a["magnitude"] or a["severity"]) < 4]
    if not low_alerts:
        lines.append("- None today.")
    else:
        lines.append("| Ticker | Module | Mag | Signal | AI Summary |")
        lines.append("| :--- | :--- | :---: | :--- | :--- |")
        for a in low_alerts:
            mag = a["magnitude"] or a["severity"]
            lines.append(
                f"| **{a['ticker']}** | {a['module']} | {mag} | {a['title']} | {a['rationale'] or a['details']} |"
            )

    digest_path.write_text("\n".join(lines), encoding="utf-8")

    # Send ntfy push ONLY for non-vetoed Severity/Magnitude 4–5 alerts
    push_blocks = []
    for a in high_alerts:
        if a["pm_verdict"] == "NO_TRADE_VETO":
            continue
        mag = a["magnitude"] or a["severity"]
        summary = a["rationale"] or a["details"]
        verdict = f" [{a['pm_verdict']}]" if a["pm_verdict"] else ""
        push_blocks.append(f"{a['ticker']} (Mag {mag}/5){verdict}: {a['title']}\n{summary}")

    if push_blocks:
        send_ntfy_alert(
            f"Biotech Radar: {len(push_blocks)} High-Signal Alert(s)",
            "\n\n".join(push_blocks[:5]),
        )

    return digest_path


def main() -> None:
    init_db()
    conn = get_conn()

    with WATCHLIST_PATH.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    print(f"Scanning {len(rows)} tickers...")
    total_alerts = 0
    for row in rows:
        ticker = row["ticker"].strip().upper()
        sponsor = row["sponsor_name"].strip()
        fda_q = row["fda_company_query"].strip()
        print(f"  -> {ticker} ({sponsor})")
        total_alerts += run_ctgov_monitor(conn, ticker, sponsor)
        total_alerts += run_sec_monitor(conn, ticker)
        total_alerts += run_fda_crl_monitor(conn, ticker, fda_q)

    scored = score_today_alerts(conn)
    run_date = datetime.now().strftime("%Y-%m-%d")
    digest_file = write_obsidian_digest(conn, run_date, len(rows))
    conn.close()
    print(f"Done. {total_alerts} new alerts, {scored} AI-scored. Digest saved to: {digest_file}")


if __name__ == "__main__":
    main()
