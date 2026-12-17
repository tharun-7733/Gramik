"""Tests for M5: 1% threshold price alerts, affected-only targeting, and anti-spam."""

from app.alerts import dispatch_price_alerts
from app.clustering import recompute_clusters, sync_retailer_clusters
from app.db import db_session
from app.pricing import ingest_price_run
from tests.conftest import seed_initial_prices


def test_price_alerts_require_1_pct_move_target_affected_only_and_never_spam(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        # RET-A in Barabanki buys DAP; RET-B in Sitapur buys DAP; RET-C in Barabanki buys Urea only
        conn.executemany(
            "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
            "VALUES (?, ?, ?, ?, ?, ?, 'hi', ?)",
            [
                ("RET-A", "919800000001", "A Khad", "Ram", "225001", "Barabanki", "SKU-001"),
                ("RET-B", "919800000002", "B Khad", "Shyam", "261001", "Sitapur", "SKU-001"),
                ("RET-C", "919800000003", "C Khad", "Mohan", "225002", "Barabanki", "SKU-002"),
            ],
        )
        recompute_clusters(conn, run_id=run1_id, band_pct=1.5)
        sync_retailer_clusters(conn)

        # Run 2: Barabanki DAP moves only +0.74% (1345 -> 1355) -> below 1%, so 0 alerts!
        run2 = ingest_price_run(
            conn,
            run_key="alert-run-small",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1410.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T11:00:00Z",
        )
        clust2 = recompute_clusters(conn, run_id=run2["run_id"], band_pct=1.5)
        small_alerts = dispatch_price_alerts(
            conn,
            run_id=run2["run_id"],
            price_changes=run2["changes"],
            previous_clusters=clust2["previous_clusters"],
            threshold_pct=1.0,
            recorded_at="2026-12-18T11:00:00Z",
        )
        assert small_alerts == []

        # Run 3: Barabanki DAP moves +1.11% (1355 -> 1370) -> >= 1%, alerts ONLY RET-A!
        run3 = ingest_price_run(
            conn,
            run_key="alert-run-1pct",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1370.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1410.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T12:00:00Z",
        )
        clust3 = recompute_clusters(conn, run_id=run3["run_id"], band_pct=1.5)
        alerts = dispatch_price_alerts(
            conn,
            run_id=run3["run_id"],
            price_changes=run3["changes"],
            previous_clusters=clust3["previous_clusters"],
            threshold_pct=1.0,
            recorded_at="2026-12-18T12:00:00Z",
        )
        assert len(alerts) == 1
        assert alerts[0]["retailer_id"] == "RET-A"
        assert "Rate update -" in alerts[0]["body"]
        assert "1. Order karein 2. Agent se baat karein" in alerts[0]["body"]

        # Calling dispatch again for the same run must send 0 alerts (anti-spam)
        dup_alerts = dispatch_price_alerts(
            conn,
            run_id=run3["run_id"],
            price_changes=run3["changes"],
            previous_clusters=clust3["previous_clusters"],
            threshold_pct=1.0,
        )
        assert dup_alerts == []
