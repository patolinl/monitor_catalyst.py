import csv
import os
from datetime import datetime
from pathlib import Path
import requests

from db import init_db, get_conn
from monitors.ctgov_monitor import run_ctgov_monitor
from monitors.sec_monitor import run_sec_monitor
from monitors.fda_crl_monitor import run_fda_crl_monitor

WATCHLIST_PATH = Path("watchlist.csv")
DIGEST_DIR = Path("digests")


def send_ntfy_alert(title: str, message: str, priority: str = "high") -> None:
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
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
        SELECT * FROM alerts
        WHERE date(observed_at) = date('now')
        ORDER BY severity DESC, ticker ASC
        """
    ).fetchall()

    runways = conn.execute(
        """
        SELECT c1.* FROM cash_runway c1
        INNER JOIN (
            SELECT ticker, MAX(id) as max_id FROM cash_runway GROUP BY ticker
        ) c2 ON c1.id = c2.max_id
        ORDER BY c1.runway_months ASC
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
        "## Priority Alerts (Severity 4–5)",
    ]

    high_alerts = [a for a in today_alerts if a["severity"] >= 4]
    if not high_alerts:
        lines.append("> [!info] No high-severity signals today.")
    else:
        for a in high_alerts:
            callout = "danger" if a["severity"] == 5 else "warning"
            lines.append(f"> [!{callout}] **{a['ticker']}** — {a['title']} *(Sev {a['severity']}/5 | {a['module']})*")
            lines.append(f"> {a['details']}")
            if a["url"]:
                lines.append(f"> [Source Link]({a['url']})")
            lines.append("")

    lines.append("## Watchlist Alerts (Severity 1–3)")
    low_alerts = [a for a in today_alerts if a["severity"] < 4]
    if not low_alerts:
        lines.append("- None today.")
    else:
        lines.append("| Ticker | Module | Sev | Signal | Details |")
        lines.append("| :--- | :--- | :---: | :--- | :--- |")
        for a in low_alerts:
            lines.append(f"| **{a['ticker']}** | {a['module']} | {a['severity']} | {a['title']} | {a['details']} |")

    lines.append("")
    lines.append("## Latest XBRL Cash Runway Snapshot")
    if not runways:
        lines.append("- No XBRL cash runway records yet.")
    else:
        lines.append("| Ticker | As Of | Cash + ST Inv ($M) | Est. Qtr Burn ($M) | Runway (Months) |")
        lines.append("| :--- | :--- | :---: | :---: | :---: |")
        for r in runways:
            runway_str = "CF+" if r["runway_months"] >= 999 else f"{r['runway_months']:.1f}"
            lines.append(
                f"| **{r['ticker']}** | {r['as_of_date'] or 'N/A'} | "
                f"${(r['total_cash_usd'] or 0)/1e6:,.1f}M | ${(r['quarterly_burn_usd'] or 0)/1e6:,.1f}M | **{runway_str}** |"
            )

    digest_path.write_text("\n".join(lines), encoding="utf-8")

    # Push notification if any Severity 4-5 alerts fired
    if high_alerts:
        summary = "\n".join(f"- {a['ticker']}: {a['title']}" for a in high_alerts[:8])
        send_ntfy_alert(f"Biotech Radar: {len(high_alerts)} High-Priority Alerts", summary)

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

    run_date = datetime.now().strftime("%Y-%m-%d")
    digest_file = write_obsidian_digest(conn, run_date, len(rows))
    conn.close()
    print(f"Done. {total_alerts} new alerts logged. Digest saved to: {digest_file}")


if __name__ == "__main__":
    main()
