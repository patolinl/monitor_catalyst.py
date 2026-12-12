import os
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple
import requests

from db import log_alert

# SEC requires a descriptive User-Agent with contact email
SEC_USER_AGENT = os.getenv("SEC_USER_AGENT", "BiotechRadarPersonalResearch your_email@example.com")
HEADERS = {"User-Agent": SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"}

_TICKER_CIK_CACHE: Dict[str, str] = {}


def load_ticker_cik_map() -> Dict[str, str]:
    global _TICKER_CIK_CACHE
    if _TICKER_CIK_CACHE:
        return _TICKER_CIK_CACHE
    resp = requests.get("https://www.sec.gov/files/company_tickers.json", headers=HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    for entry in data.values():
        t = str(entry.get("ticker", "")).upper()
        cik = str(entry.get("cik_str", "")).zfill(10)
        if t:
            _TICKER_CIK_CACHE[t] = cik
    time.sleep(0.2)
    return _TICKER_CIK_CACHE


def _latest_fact_value(us_gaap: dict, tag_candidates: list) -> Tuple[Optional[float], Optional[str]]:
    for tag in tag_candidates:
        if tag in us_gaap:
            units = us_gaap[tag].get("units", {}).get("USD", [])
            # Filter to 10-Q / 10-K entries and pick most recent end date
            valid = [u for u in units if u.get("form") in ("10-Q", "10-K") and u.get("val") is not None]
            if valid:
                valid.sort(key=lambda x: (x.get("end", ""), x.get("filed", "")), reverse=True)
                return float(valid[0]["val"]), valid[0].get("end")
    return None, None


def compute_cash_runway(conn: sqlite3.Connection, ticker: str, cik: str) -> int:
    """Computes total cash + short-term investments vs operating cash burn from SEC XBRL."""
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return 0
        us_gaap = resp.json().get("facts", {}).get("us-gaap", {})
    except Exception as exc:
        print(f"[SEC XBRL] Error for {ticker}: {exc}")
        return 0
    finally:
        time.sleep(0.2)

    cash, cash_date = _latest_fact_value(
        us_gaap,
        [
            "CashCashEquivalentsAndShortTermInvestments",
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        ],
    )
    mkt_sec, _ = _latest_fact_value(
        us_gaap,
        [
            "MarketableSecuritiesCurrent",
            "ShortTermInvestments",
            "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
        ],
    )

    # Avoid double-counting if combined tag was used
    if cash is None:
        return 0
    total_cash = cash
    if "CashCashEquivalentsAndShortTermInvestments" not in us_gaap and mkt_sec:
        total_cash += mkt_sec

    # Operating cash flow (quarterly/YTD approximation)
    ocf_units = us_gaap.get("NetCashProvidedByUsedInOperatingActivities", {}).get("units", {}).get("USD", [])
    ocf_valid = [u for u in ocf_units if u.get("form") in ("10-Q", "10-K") and u.get("start") and u.get("end")]
    if not ocf_valid:
        return 0
    ocf_valid.sort(key=lambda x: (x.get("end", ""), x.get("filed", "")), reverse=True)
    latest_ocf = ocf_valid[0]

    try:
        d_start = datetime.strptime(latest_ocf["start"], "%Y-%m-%d")
        d_end = datetime.strptime(latest_ocf["end"], "%Y-%m-%d")
        months_covered = max(1.0, (d_end - d_start).days / 30.4375)
    except Exception:
        months_covered = 3.0

    ocf_val = float(latest_ocf["val"])
    # Negative OCF = cash burn
    if ocf_val >= 0:
        quarterly_burn = 0.0
        runway_months = 999.0  # Cash-flow positive
    else:
        monthly_burn = abs(ocf_val) / months_covered
        quarterly_burn = monthly_burn * 3.0
        runway_months = round(total_cash / monthly_burn, 1) if monthly_burn > 0 else 999.0

    conn.execute(
        """
        INSERT INTO cash_runway (ticker, as_of_date, total_cash_usd, quarterly_burn_usd, runway_months)
        VALUES (?, ?, ?, ?, ?)
        """,
        (ticker, cash_date, total_cash, quarterly_burn, runway_months),
    )
    conn.commit()

    if runway_months < 12.0:
        sev = 5 if runway_months < 6.0 else 4
        log_alert(
            conn,
            ticker,
            "SEC_CashRunway",
            sev,
            f"Low Cash Runway: ~{runway_months} months",
            f"Cash/ST Inv: ${total_cash/1e6:.1f}M | Est. Quarterly Burn: ${quarterly_burn/1e6:.1f}M (as of {cash_date}). High dilution risk.",
            f"https://www.sec.gov/edgar/browse/?CIK={cik}",
        )
        return 1
    return 0


def _parse_form4_open_market_buys(cik_int: str, accession: str, primary_doc: str) -> list:
    """Downloads Form 4 XML and extracts open-market purchases ('P'), noting 10b5-1 flag."""
    acc_no_dash = accession.replace("-", "")
    # Strip XSLT prefix if present (e.g., xslF345X05/form4.xml -> form4.xml)
    raw_doc = primary_doc.split("/")[-1]
    xml_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_no_dash}/{raw_doc}"
    try:
        resp = requests.get(xml_url, headers=HEADERS, timeout=20)
        time.sleep(0.2)
        if resp.status_code != 200 or not resp.text.strip().startswith("<"):
            return []
        root = ET.fromstring(resp.text)
    except Exception:
        return []

    owner = root.findtext(".//reportingOwner/reportingOwnerId/rptOwnerName", default="Unknown").strip()
    # Check 10b5-1 checkbox (introduced in 2023 Form 4 schema)
    aff10b5 = root.findtext(".//aff10b5One", default="0").strip().lower() in ("1", "true")

    buys = []
    for tx in root.findall(".//nonDerivativeTransaction"):
        code = tx.findtext(".//transactionCoding/transactionCode", default="").strip().upper()
        if code != "P":  # Open-market purchase only
            continue
        tx_date = tx.findtext(".//transactionDate/value", default="").strip()
        shares_str = tx.findtext(".//transactionAmounts/transactionShares/value", default="0").strip()
        price_str = tx.findtext(".//transactionAmounts/transactionPricePerShare/value", default="0").strip()
        try:
            shares = float(shares_str)
            price = float(price_str)
        except ValueError:
            continue
        if shares > 0:
            buys.append(
                {
                    "insider_name": owner,
                    "transaction_date": tx_date,
                    "shares": shares,
                    "price": price,
                    "is_10b5_1": 1 if aff10b5 else 0,
                }
            )
    return buys


def run_sec_monitor(conn: sqlite3.Connection, ticker: str) -> int:
    """Checks recent 8-K, S-3/424B5 dilution, Form 4 opportunistic buys, and XBRL runway."""
    alerts_created = 0
    cik_map = load_ticker_cik_map()
    cik = cik_map.get(ticker.upper())
    if not cik:
        print(f"[SEC] CIK not found for ticker {ticker}")
        return 0

    alerts_created += compute_cash_runway(conn, ticker, cik)

    sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    try:
        resp = requests.get(sub_url, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        recent = resp.json().get("filings", {}).get("recent", {})
    except Exception as exc:
        print(f"[SEC] Submissions error for {ticker}: {exc}")
        return alerts_created
    finally:
        time.sleep(0.2)

    forms = recent.get("form", [])
    dates = recent.get("filingDate", [])
    accessions = recent.get("accessionNumber", [])
    primary_docs = recent.get("primaryDocument", [])
    items_list = recent.get("items", [])

    cutoff_date = (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%d")
    cik_int = str(int(cik))

    for i in range(min(40, len(forms))):
        form = forms[i]
        fdate = dates[i]
        if fdate < cutoff_date:
            break
        acc = accessions[i]
        pdoc = primary_docs[i]
        items = ",".join(items_list[i]) if isinstance(items_list[i], list) else str(items_list[i] or "")
        filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc.replace('-', '')}/{pdoc.split('/')[-1]}"

        exists = conn.execute("SELECT 1 FROM sec_filings WHERE accession_number = ?", (acc,)).fetchone()
        if exists:
            continue

        conn.execute(
            """
            INSERT OR IGNORE INTO sec_filings (ticker, accession_number, form_type, filing_date, items, description, url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ticker, acc, form, fdate, items, f"{form} filed {fdate}", filing_url),
        )
        conn.commit()

        # Dilution alert: S-3 or 424B5
        if form in ("S-3", "S-3ASR", "424B5"):
            log_alert(
                conn,
                ticker,
                "SEC_Dilution",
                4,
                f"Potential Dilution Filing: {form}",
                f"{form} filed on {fdate}. Check for shelf registration or ATM offering ahead of catalyst.",
                filing_url,
            )
            alerts_created += 1

        # Material 8-K alert
        elif form == "8-K":
            sev = 4 if any(x in items for x in ("1.01", "8.01", "2.05")) else 2
            log_alert(
                conn,
                ticker,
                "SEC_8K",
                sev,
                f"New 8-K Filed (Items: {items or 'N/A'})",
                f"8-K filed on {fdate}. Review for licensing deal (1.01), clinical/FDA update (8.01), or restructuring.",
                filing_url,
            )
            alerts_created += 1

        # Opportunistic Form 4 open-market buys
        elif form == "4":
            buys = _parse_form4_open_market_buys(cik_int, acc, pdoc)
            for b in buys:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO form4_buys (ticker, accession_number, insider_name, transaction_date, shares, price, is_10b5_1)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ticker, acc, b["insider_name"], b["transaction_date"], b["shares"], b["price"], b["is_10b5_1"]),
                )
            conn.commit()

    # Check for opportunistic insider cluster (2+ distinct non-10b5-1 buyers in last 30 days)
    cluster = conn.execute(
        """
        SELECT COUNT(DISTINCT insider_name) as buyers, SUM(shares * price) as total_usd
        FROM form4_buys
        WHERE ticker = ? AND is_10b5_1 = 0 AND transaction_date >= ?
        """,
        (ticker, cutoff_date),
    ).fetchone()

    if cluster and cluster["buyers"] and cluster["buyers"] >= 2:
        log_alert(
            conn,
            ticker,
            "SEC_InsiderCluster",
            4,
            f"Opportunistic Insider Buy Cluster ({cluster['buyers']} insiders)",
            f"{cluster['buyers']} distinct insiders made non-10b5-1 open-market purchases totaling ~${(cluster['total_usd'] or 0):,.0f} in the past 30 days.",
            f"https://www.sec.gov/edgar/browse/?CIK={cik}",
        )
        alerts_created += 1

    return alerts_created
