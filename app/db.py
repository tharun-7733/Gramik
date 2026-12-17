"""SQLite connection and schema management."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS product (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL,
    category TEXT NOT NULL,
    brand TEXT NOT NULL,
    pack_size TEXT NOT NULL,
    unit TEXT NOT NULL,
    stock_status TEXT NOT NULL DEFAULT 'Available',
    base_price REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS location (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    district TEXT NOT NULL,
    pin_prefixes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT UNIQUE NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    rows_in INTEGER NOT NULL DEFAULT 0,
    rows_changed INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'simulator'
);

CREATE TABLE IF NOT EXISTS price_current (
    sku_id TEXT NOT NULL REFERENCES product(id),
    location_id TEXT NOT NULL REFERENCES location(id),
    price REAL NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (sku_id, location_id)
);

CREATE TABLE IF NOT EXISTS price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id TEXT NOT NULL REFERENCES product(id),
    location_id TEXT NOT NULL REFERENCES location(id),
    price REAL NOT NULL,
    run_id INTEGER NOT NULL REFERENCES price_run(id),
    recorded_at TEXT NOT NULL,
    UNIQUE (sku_id, location_id, run_id)
);

CREATE TABLE IF NOT EXISTS agent (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cluster (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    method TEXT NOT NULL,
    sku_id TEXT NOT NULL REFERENCES product(id),
    min_price REAL NOT NULL,
    max_price REAL NOT NULL,
    avg_price REAL NOT NULL,
    agent_id TEXT NOT NULL REFERENCES agent(id),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cluster_member (
    cluster_id TEXT NOT NULL REFERENCES cluster(id) ON DELETE CASCADE,
    sku_id TEXT NOT NULL REFERENCES product(id),
    location_id TEXT NOT NULL REFERENCES location(id),
    since_run_id INTEGER NOT NULL REFERENCES price_run(id),
    PRIMARY KEY (sku_id, location_id)
);

CREATE TABLE IF NOT EXISTS cluster_change_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES price_run(id),
    cluster_id TEXT NOT NULL,
    change_type TEXT NOT NULL CHECK (change_type IN ('created', 'removed', 'range_changed', 'member_moved')),
    details TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS retailer (
    id TEXT PRIMARY KEY,
    phone TEXT UNIQUE NOT NULL,
    shop_name TEXT,
    owner_name TEXT,
    pin_code TEXT,
    district TEXT,
    language TEXT NOT NULL DEFAULT 'hi',
    preferred_skus TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS retailer_cluster (
    retailer_id TEXT NOT NULL REFERENCES retailer(id) ON DELETE CASCADE,
    cluster_id TEXT NOT NULL REFERENCES cluster(id) ON DELETE CASCADE,
    PRIMARY KEY (retailer_id, cluster_id)
);

CREATE TABLE IF NOT EXISTS conversation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    retailer_id TEXT UNIQUE NOT NULL REFERENCES retailer(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agent(id),
    state TEXT NOT NULL DEFAULT 'onboarding_lang',
    context_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
    retailer_id TEXT NOT NULL REFERENCES retailer(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agent(id),
    state TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    sender_type TEXT NOT NULL CHECK (sender_type IN ('retailer', 'bot', 'agent', 'alert')),
    body TEXT NOT NULL,
    wa_message_id TEXT UNIQUE NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,
    retailer_id TEXT NOT NULL REFERENCES retailer(id),
    status TEXT NOT NULL DEFAULT 'placed',
    total REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    sku_id TEXT NOT NULL REFERENCES product(id),
    location_id TEXT REFERENCES location(id),
    qty INTEGER NOT NULL,
    unit_price REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS price_alert_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES price_run(id),
    cluster_id TEXT NOT NULL,
    retailer_id TEXT NOT NULL REFERENCES retailer(id),
    sku_id TEXT NOT NULL REFERENCES product(id),
    old_price REAL NOT NULL,
    new_price REAL NOT NULL,
    pct_change REAL NOT NULL,
    wa_message_id TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    UNIQUE (run_id, cluster_id, retailer_id, sku_id)
);

CREATE INDEX IF NOT EXISTS idx_price_history_sku_loc ON price_history(sku_id, location_id, run_id);
CREATE INDEX IF NOT EXISTS idx_cluster_member_cluster ON cluster_member(cluster_id);
CREATE INDEX IF NOT EXISTS idx_change_log_run ON cluster_change_log(run_id);
CREATE INDEX IF NOT EXISTS idx_message_conv ON message(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_conversation_agent_state ON conversation(agent_id, state);
"""


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection configured with row factory and foreign keys."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db(db_path: Path | str) -> None:
    """Create database tables and indexes if they do not exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def db_session(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a transactional SQLite connection."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
