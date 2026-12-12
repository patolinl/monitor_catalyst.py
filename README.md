# Biotech Radar — Week 1 Core

Zero-bloat, 100% public-data daily biotech monitor built with Python + SQLite + GitHub Actions.

## What It Monitors Daily
1. **ClinicalTrials.gov API v2 (`monitors/ctgov_monitor.py`)**
   - Silent primary endpoint edits (SHA256 hash diff of `outcomesModule`)
   - Enrollment closing (`ESTIMATED` -> `ACTUAL`)
   - Primary completion date pushbacks (tracks revision count)
   - Trial terminations/suspensions (`whyStopped`) and >20% site drops
2. **SEC EDGAR (`monitors/sec_monitor.py`)**
   - Automated XBRL cash runway in months (flags <12m / <6m dilution risk)
   - New S-3 / 424B5 shelf & ATM filings + material 8-Ks
   - Opportunistic Form 4 open-market buy clusters (filters out 10b5-1 scheduled buys)
3. **openFDA CRLs (`monitors/fda_crl_monitor.py`)**
   - Polls `api.fda.gov/transparency/crl.json` for newly published Complete Response Letters and flags CMC/facility vs. clinical keywords.

## 3-Minute Setup on Mac

1. **Edit `watchlist.csv`** with your 10–25 tickers and sponsor names.
2. **Open Terminal** inside this folder and run:
   ```bash
   pip3 install -r requirements.txt
   export SEC_USER_AGENT="YourName your_email@domain.com"
   python3 run_daily.py
   ```
   *(Optional)* Add `export NTFY_TOPIC="your-private-topic"` to receive phone push notifications for Severity 4–5 alerts.
3. **Check `digests/YYYY-MM-DD_Biotech_Radar.md`** — drag/sync the `digests/` folder into your Obsidian vault.

> **Note on Day 1:** Your first run builds the baseline snapshots in `radar.db`. ClinicalTrials.gov diff alerts fire starting on Day 2 whenever a sponsor modifies a trial record.

## Automate Free on GitHub Actions (6:00 AM EST)
1. Push this folder to a **private** GitHub repository.
2. Go to **Settings -> Secrets and variables -> Actions** and add:
   - `SEC_USER_AGENT` (e.g., `LinaLahoz you@email.com`)
   - `NTFY_TOPIC` (optional, for `ntfy` mobile alerts)
3. Go to the **Actions** tab and click **Run workflow** to test immediately.
