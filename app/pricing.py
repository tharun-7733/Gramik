"""M1: Hourly price feed ingestion, simulator, and 24-hour price history."""

from datetime import datetime, timezone
import random
import sqlite3
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (seconds precision)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def round_agri_price(value: float) -> float:
    """Round prices naturally for Indian agri-input trading (nearest 5 above Rs 500)."""
    if value >= 500:
        return float(max(10, round(value / 5.0) * 5))
    return float(max(10, round(value)))


def ingest_price_run(
    conn: sqlite3.Connection,
    run_key: str,
    rows: list[dict[str, Any]],
    recorded_at: str | None = None,
    source: str = "simulator",
) -> dict[str, Any]:
    """Ingest a batch of SKU-location prices idempotently.

    If ``run_key`` already exists in ``price_run``, no rows are duplicated and
    ``duplicate=True`` is returned.
    """
    existing = conn.execute(
        "SELECT id, rows_in, rows_changed, finished_at FROM price_run WHERE run_key = ?",
        (run_key,),
    ).fetchone()
    if existing:
        return {
            "run_id": existing["id"],
            "run_key": run_key,
            "duplicate": True,
            "rows_in": existing["rows_in"],
            "rows_changed": existing["rows_changed"],
            "changes": [],
            "recorded_at": existing["finished_at"],
        }

    ts = recorded_at or utc_now_iso()
    cur = conn.execute(
        "INSERT INTO price_run (run_key, started_at, source) VALUES (?, ?, ?)",
        (run_key, ts, source),
    )
    run_id = cur.lastrowid

    prev_rows = conn.execute(
        "SELECT sku_id, location_id, price FROM price_current"
    ).fetchall()
    prev_map = {(r["sku_id"], r["location_id"]): float(r["price"]) for r in prev_rows}

    deduped: dict[tuple[str, str], float] = {}
    for item in rows:
        deduped[(str(item["sku_id"]), str(item["location_id"]))] = float(item["price"])

    rows_changed = 0
    changes: list[dict[str, Any]] = []

    for (sku_id, location_id), new_price in deduped.items():
        old_price = prev_map.get((sku_id, location_id))
        if old_price is None or abs(new_price - old_price) > 1e-6:
            rows_changed += 1
            pct_change = (
                round(((new_price - old_price) / old_price) * 100.0, 2)
                if old_price and old_price > 0
                else 0.0
            )
            changes.append(
                {
                    "sku_id": sku_id,
                    "location_id": location_id,
                    "old_price": old_price,
                    "new_price": new_price,
                    "pct_change": pct_change,
                }
            )

        conn.execute(
            """
            INSERT INTO price_current (sku_id, location_id, price, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(sku_id, location_id) DO UPDATE SET
                price = excluded.price,
                updated_at = excluded.updated_at
            """,
            (sku_id, location_id, new_price, ts),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO price_history (sku_id, location_id, price, run_id, recorded_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sku_id, location_id, new_price, run_id, ts),
        )

    conn.execute(
        "UPDATE price_run SET finished_at = ?, rows_in = ?, rows_changed = ? WHERE id = ?",
        (ts, len(deduped), rows_changed, run_id),
    )

    return {
        "run_id": run_id,
        "run_key": run_key,
        "duplicate": False,
        "rows_in": len(deduped),
        "rows_changed": rows_changed,
        "changes": changes,
        "recorded_at": ts,
    }


def generate_next_price_batch(
    conn: sqlite3.Connection,
    rng: random.Random | None = None,
    shock_skus: int = 3,
) -> list[dict[str, Any]]:
    """Simulate the next hourly price batch from current prices and base prices."""
    rand = rng or random.Random()
    products = conn.execute("SELECT id, base_price FROM product ORDER BY id").fetchall()
    locations = conn.execute("SELECT id FROM location ORDER BY id").fetchall()
    current_rows = conn.execute("SELECT sku_id, location_id, price FROM price_current").fetchall()
    current_map = {(r["sku_id"], r["location_id"]): float(r["price"]) for r in current_rows}

    sku_ids = [p["id"] for p in products]
    base_map = {p["id"]: float(p["base_price"]) for p in products}
    loc_ids = [loc["id"] for loc in locations]

    shocked = set(rand.sample(sku_ids, min(shock_skus, len(sku_ids)))) if sku_ids else set()
    # Pick 1-2 locations per shocked SKU so district price bands diverge & merge naturally
    batch: list[dict[str, Any]] = []

    for sku_id in sku_ids:
        base_price = base_map[sku_id]
        diverging_locs = set(rand.sample(loc_ids, rand.randint(1, min(2, len(loc_ids))))) if sku_id in shocked else set()
        shock_dir = rand.choice([-1.0, 1.0]) if sku_id in shocked else 0.0

        for loc_id in loc_ids:
            prev = current_map.get((sku_id, loc_id), base_price)
            if loc_id in diverging_locs:
                # 2.5% to 5.5% movement to trigger cluster shifts and price alerts
                pct = shock_dir * rand.uniform(0.025, 0.055)
            else:
                # Gentle hourly drift + mild mean reversion toward base price
                mean_reversion = (base_price - prev) / base_price * 0.08
                pct = rand.uniform(-0.008, 0.008) + mean_reversion

            raw_new = prev * (1.0 + pct)
            # Keep prices within realistic bounds of +/- 18% from base price
            clamped = max(base_price * 0.82, min(base_price * 1.18, raw_new))
            batch.append(
                {
                    "sku_id": sku_id,
                    "location_id": loc_id,
                    "price": round_agri_price(clamped),
                }
            )

    return batch


def get_cluster_price_trend(
    conn: sqlite3.Connection,
    cluster_id: str,
    limit_runs: int = 24,
) -> list[dict[str, Any]]:
    """Return average/min/max price per run for the SKUs and locations in a cluster."""
    rows = conn.execute(
        """
        SELECT ph.run_id, pr.recorded_at AS timestamp,
               MIN(ph.price) AS min_price,
               MAX(ph.price) AS max_price,
               ROUND(AVG(ph.price), 2) AS avg_price
        FROM cluster_member cm
        JOIN price_history ph
          ON ph.sku_id = cm.sku_id AND ph.location_id = cm.location_id
        JOIN (
            SELECT id, COALESCE(finished_at, started_at) AS recorded_at
            FROM price_run
            ORDER BY id DESC
            LIMIT ?
        ) pr ON pr.id = ph.run_id
        WHERE cm.cluster_id = ?
        GROUP BY ph.run_id, pr.recorded_at
        ORDER BY ph.run_id ASC
        """,
        (limit_runs, cluster_id),
    ).fetchall()
    return [dict(r) for r in rows]


def get_recent_price_runs(conn: sqlite3.Connection, limit: int = 24) -> list[dict[str, Any]]:
    """Return the most recent price runs ordered newest-first."""
    rows = conn.execute(
        """
        SELECT id, run_key, started_at, finished_at, rows_in, rows_changed, source
        FROM price_run
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
