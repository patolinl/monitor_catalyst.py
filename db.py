import sqlite3
from pathlib import Path

DB_PATH = Path("radar.db")


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    conn = get_conn(db_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS ctgov_snapshots (
            snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            nct_id TEXT NOT NULL,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            brief_title TEXT,
            overall_status TEXT,
            enrollment_count INTEGER,
            enrollment_type TEXT,
            primary_completion_date TEXT,
            why_stopped TEXT,
            primary_outcomes_hash TEXT,
            site_count INTEGER
        );

        CREATE INDEX IF NOT EXISTS idx_ctgov_nct_time
            ON ctgov_snapshots (nct_id, observed_at DESC);

        CREATE TABLE IF NOT EXISTS sec_filings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            accession_number TEXT UNIQUE,
            form_type TEXT NOT NULL,
            filing_date TEXT,
            items TEXT,
            description TEXT,
            url TEXT,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS form4_buys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            accession_number TEXT,
            insider_name TEXT,
            transaction_date TEXT,
            shares REAL,
            price REAL,
            is_10b5_1 INTEGER DEFAULT 0,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(accession_number, insider_name, transaction_date, shares)
        );

        CREATE TABLE IF NOT EXISTS cash_runway (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            as_of_date TEXT,
            total_cash_usd REAL,
            quarterly_burn_usd REAL,
            runway_months REAL
        );

        CREATE TABLE IF NOT EXISTS crl_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticker TEXT NOT NULL,
            file_name TEXT UNIQUE,
            application_number TEXT,
            company_name TEXT,
            letter_type TEXT,
            letter_date TEXT,
            approval_status TEXT,
            category_guess TEXT,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS alerts (
            alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ticker TEXT NOT NULL,
            module TEXT NOT NULL,
            severity INTEGER NOT NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL,
            url TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def log_alert(conn: sqlite3.Connection, ticker: str, module: str, severity: int, title: str, details: str, url: str = "") -> None:
    conn.execute(
        """
        INSERT INTO alerts (ticker, module, severity, title, details, url)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (ticker, module, severity, title, details, url),
    )
    conn.commit()
