"""Tests for M2 & M3: 1.5% price-band clustering, stable cluster IDs, and all change types."""

from app.clustering import group_sku_prices_into_bands, recompute_clusters
from app.db import db_session
from app.pricing import ingest_price_run
from tests.conftest import seed_initial_prices


def test_1_5_pct_band_groups_within_threshold_and_splits_beyond():
    items = [
        {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
        {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1365.0},  # +1.11% -> same band
        {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1380.0},  # +2.22% from 1350 -> splits
    ]
    bands = group_sku_prices_into_bands(items, band_pct=1.5)
    assert len(bands) == 2
    assert [x["location_id"] for x in bands[0]] == ["BBK-DS1", "LKO-DS1"]
    assert [x["location_id"] for x in bands[1]] == ["STP-DS1"]


def test_clustering_stable_ids_and_all_four_change_types(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        # Run 1 (1.5% band): SKU-001 -> [1345, 1355] & [1410, 1415]; SKU-002 -> [268, 270, 272] & [274]
        res1 = recompute_clusters(conn, run_id=run1_id, band_pct=1.5, recorded_at="2026-12-18T10:00:00Z")
        assert {c["change_type"] for c in res1["changes"]} == {"created"}
        assert res1["cluster_count"] == 4

        dap_clusters = conn.execute(
            "SELECT * FROM cluster WHERE sku_id = 'SKU-001' ORDER BY min_price"
        ).fetchall()
        assert len(dap_clusters) == 2
        assert dap_clusters[0]["label"] == "DAP 50kg, Barabanki and Lucknow, Rs. 1,345-1,355"
        low_cid = dap_clusters[0]["id"]
        high_cid = dap_clusters[1]["id"]

        # Run 2: Price shifts within same band -> cluster ID stays identical & range_changed is logged
        run2 = ingest_price_run(
            conn,
            run_key="test-run-2",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1410.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T11:00:00Z",
        )
        res2 = recompute_clusters(conn, run_id=run2["run_id"], band_pct=1.5, recorded_at="2026-12-18T11:00:00Z")
        assert any(c["change_type"] == "range_changed" and c["cluster_id"] == low_cid for c in res2["changes"])
        still_low = conn.execute(
            "SELECT cluster_id FROM cluster_member WHERE sku_id = 'SKU-001' AND location_id = 'BBK-DS1'"
        ).fetchone()["cluster_id"]
        assert still_low == low_cid

        # Run 3: Sitapur drops from 1410 -> 1355 (moves into low_cid -> member_moved)
        run3 = ingest_price_run(
            conn,
            run_key="test-run-3",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T12:00:00Z",
        )
        res3 = recompute_clusters(conn, run_id=run3["run_id"], band_pct=1.5, recorded_at="2026-12-18T12:00:00Z")
        assert any(c["change_type"] == "member_moved" for c in res3["changes"])
        stp_cid = conn.execute(
            "SELECT cluster_id FROM cluster_member WHERE sku_id = 'SKU-001' AND location_id = 'STP-DS1'"
        ).fetchone()["cluster_id"]
        assert stp_cid == low_cid

        # Run 4: Hardoi also drops to 1358 -> high_cid merges and is logged as removed
        run4 = ingest_price_run(
            conn,
            run_key="test-run-4",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1358.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T13:00:00Z",
        )
        res4 = recompute_clusters(conn, run_id=run4["run_id"], band_pct=1.5, recorded_at="2026-12-18T13:00:00Z")
        assert any(c["change_type"] == "removed" and c["cluster_id"] == high_cid for c in res4["changes"])

        # Run 5: Hardoi spikes to 1450 -> splits out into a newly created cluster
        run5 = ingest_price_run(
            conn,
            run_key="test-run-5",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1350.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1360.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1450.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
            recorded_at="2026-12-18T14:00:00Z",
        )
        res5 = recompute_clusters(conn, run_id=run5["run_id"], band_pct=1.5, recorded_at="2026-12-18T14:00:00Z")
        assert any(c["change_type"] == "created" for c in res5["changes"])
        assert any(c["change_type"] == "member_moved" for c in res5["changes"])
