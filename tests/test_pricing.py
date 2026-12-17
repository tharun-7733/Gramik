"""Tests for M1: Hourly price feed ingestion, idempotency, and history."""

from app.db import db_session
from app.pricing import generate_next_price_batch, ingest_price_run


def test_ingest_price_run_prevents_duplicates_and_keeps_history(db_path):
    rows_r1 = [
        {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
        {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
    ]
    with db_session(db_path) as conn:
        first = ingest_price_run(conn, run_key="hour-01", rows=rows_r1, recorded_at="2026-12-18T10:00:00Z")
        assert first["duplicate"] is False
        assert first["rows_in"] == 2
        assert first["rows_changed"] == 2

        # Re-running same run_key must be a no-op
        dup = ingest_price_run(conn, run_key="hour-01", rows=rows_r1, recorded_at="2026-12-18T10:00:00Z")
        assert dup["duplicate"] is True
        assert conn.execute("SELECT COUNT(*) FROM price_run").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0] == 2

        # Second hourly run updates current price while keeping old prices in history
        rows_r2 = [
            {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1380.0},
            {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
        ]
        second = ingest_price_run(conn, run_key="hour-02", rows=rows_r2, recorded_at="2026-12-18T11:00:00Z")
        assert second["duplicate"] is False
        assert second["rows_changed"] == 1

        cur_price = conn.execute(
            "SELECT price FROM price_current WHERE sku_id = 'SKU-001' AND location_id = 'BBK-DS1'"
        ).fetchone()["price"]
        assert cur_price == 1380.0
        assert conn.execute("SELECT COUNT(*) FROM price_history WHERE sku_id = 'SKU-001'").fetchone()[0] == 4


def test_generate_next_price_batch_produces_all_sku_locations(db_path):
    with db_session(db_path) as conn:
        batch = generate_next_price_batch(conn, shock_skus=1)
        assert len(batch) == 8  # 2 SKUs x 4 locations
        assert all(item["price"] > 0 for item in batch)
