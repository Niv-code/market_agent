"""DuckDB connection + point-in-time schema.

Every table carries `ingested_at` (when WE learned it). Backtests must filter
on ingested_at <= decision_time, never just on the event date.
"""
from pathlib import Path
import duckdb

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "market.duckdb"

SCHEMA = """
CREATE TABLE IF NOT EXISTS universe (
    market      VARCHAR NOT NULL,      -- US
    ticker      VARCHAR NOT NULL,      -- vendor symbol, e.g. AAPL
    name        VARCHAR,
    sector      VARCHAR,
    index_name  VARCHAR,               -- SP500 | TA125
    added_on    DATE,
    removed_on  DATE,
    ingested_at TIMESTAMP NOT NULL,
    PRIMARY KEY (market, ticker, ingested_at)
);

CREATE TABLE IF NOT EXISTS prices_daily (
    market      VARCHAR NOT NULL,
    ticker      VARCHAR NOT NULL,
    trade_date  DATE    NOT NULL,
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    adj_close   DOUBLE,
    volume      BIGINT,
    source      VARCHAR NOT NULL,
    ingested_at TIMESTAMP NOT NULL,    -- snapshots are appended, never overwritten
    PRIMARY KEY (market, ticker, trade_date, ingested_at)
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id       VARCHAR PRIMARY KEY,   -- sha1(source + url/title)
    source       VARCHAR NOT NULL,      -- cnbc_top, sec_8k, yahoo_ticker, fed_press ...
    source_type  VARCHAR NOT NULL,      -- filing | news | macro
    title        VARCHAR,
    summary      VARCHAR,
    url          VARCHAR,
    published_at TIMESTAMP,             -- UTC, as claimed by the source (may be unreliable)
    ingested_at  TIMESTAMP NOT NULL,    -- UTC, when WE first saw it. Backtests use THIS.
    tickers      VARCHAR[],
    link_method  VARCHAR,               -- feed | sec_cik | cashtag | exchange_tag | name
    event_type   VARCHAR,
    reliability  DOUBLE,
    dup_group    VARCHAR                -- doc_id of the first doc of a near-duplicate cluster
);
CREATE TABLE IF NOT EXISTS doc_embeddings (
    doc_id VARCHAR PRIMARY KEY, model VARCHAR, vec FLOAT[]
);
CREATE TABLE IF NOT EXISTS doc_bodies (            -- full text of SEC filings / press releases (documents.summary is only item codes)
    doc_id VARCHAR PRIMARY KEY, kind VARCHAR, body VARCHAR, fetched_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS macro_series (
    series_id VARCHAR, obs_date DATE, value DOUBLE, ingested_at TIMESTAMP,
    PRIMARY KEY (series_id, obs_date, ingested_at)
);

CREATE TABLE IF NOT EXISTS ingest_log (
    job VARCHAR, started_at TIMESTAMP, finished_at TIMESTAMP,
    rows_written BIGINT, status VARCHAR, detail VARCHAR
);
"""

VIEWS = """
-- Latest snapshot per bar: always query this, never prices_daily directly.
CREATE OR REPLACE VIEW prices_latest AS
SELECT * EXCLUDE (rn) FROM (
  SELECT *, row_number() OVER (PARTITION BY market, ticker, trade_date
                               ORDER BY ingested_at DESC) rn
  FROM prices_daily) WHERE rn = 1;
"""

def connect(path: Path = DB_PATH) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute(SCHEMA)
    con.execute(VIEWS)
    return con
