"""Shared pytest fixtures for isolated temporary SQLite databases."""

from pathlib import Path
import pytest

from app.db import db_session, init_db
from app.pricing import ingest_price_run


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "test_gramik.db"
    init_db(path)
    with db_session(path) as conn:
        conn.executemany(
            "INSERT INTO product (id, name, aliases, category, brand, pack_size, unit, stock_status, base_price) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'Available', ?)",
            [
                ("SKU-001", "DAP 50kg", "dap,khad,डीपी", "Fertilisers", "IFFCO", "50kg", "bag", 1350.0),
                ("SKU-002", "Urea 45kg", "urea,यूरिया", "Fertilisers", "IFFCO", "45kg", "bag", 270.0),
            ],
        )
        conn.executemany(
            "INSERT INTO location (id, name, district, pin_prefixes) VALUES (?, ?, ?, ?)",
            [
                ("BBK-DS1", "Barabanki Dark Store", "Barabanki", "225"),
                ("LKO-DS1", "Lucknow Dark Store", "Lucknow", "226"),
                ("STP-DS1", "Sitapur Dark Store", "Sitapur", "261"),
                ("HRD-DS1", "Hardoi Dark Store", "Hardoi", "241"),
            ],
        )
        conn.executemany(
            "INSERT INTO agent (id, name, phone, active) VALUES (?, ?, ?, 1)",
            [
                ("AGT-1", "Rajesh Kumar", "919811001001"),
                ("AGT-2", "Priya Verma", "919811001002"),
                ("AGT-3", "Amit Tiwari", "919811001003"),
            ],
        )
    return path


def seed_initial_prices(db_path: Path) -> int:
    """Helper to ingest run 1 with known baseline prices."""
    with db_session(db_path) as conn:
        res = ingest_price_run(
            conn,
            run_key="test-run-1",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1345.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1410.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T10:00:00Z",
        )
        return res["run_id"]
