"""M2 & M3: Price-band clustering, cluster ID stabilization, change logging, and retailer sync."""

import re
import sqlite3
from typing import Any

from app.pricing import utc_now_iso

CLUSTER_METHOD = "sku_price_band_v1"


def format_inr(amount: float) -> str:
    """Format a rupee price cleanly with commas (e.g. Rs. 1,350)."""
    return f"Rs. {int(round(amount)):,}"


def format_district_list(districts: list[str]) -> str:
    """Format district names cleanly (e.g. 'Barabanki and Lucknow')."""
    unique = sorted(set(districts))
    if len(unique) == 1:
        return unique[0]
    if len(unique) == 2:
        return f"{unique[0]} and {unique[1]}"
    return ", ".join(unique[:-1]) + f" and {unique[-1]}"


def build_cluster_label(
    sku_name: str,
    districts: list[str],
    total_locations: int,
    min_price: float,
    max_price: float,
) -> str:
    """Build a human-readable cluster label matching the assignment style."""
    unique_districts = sorted(set(districts))
    if total_locations > 1 and len(unique_districts) >= total_locations:
        loc_part = f"All {len(unique_districts)} districts"
    else:
        loc_part = format_district_list(unique_districts)

    if int(round(min_price)) == int(round(max_price)):
        price_part = format_inr(min_price)
    else:
        price_part = f"Rs. {int(round(min_price)):,}-{int(round(max_price)):,}"

    return f"{sku_name}, {loc_part}, {price_part}"


def group_sku_prices_into_bands(
    items: list[dict[str, Any]],
    band_pct: float = 1.5,
) -> list[list[dict[str, Any]]]:
    """Group sorted SKU-location price records into contiguous price-band clusters.

    A new band starts when either the span from the band's lowest price or the
    step from the previous price exceeds ``reference_price * band_pct / 100``.
    """
    if not items:
        return []

    ordered = sorted(items, key=lambda x: (float(x["price"]), str(x["location_id"])))
    bands: list[list[dict[str, Any]]] = [[ordered[0]]]

    for item in ordered[1:]:
        current_band = bands[-1]
        band_low = float(current_band[0]["price"])
        prev_price = float(current_band[-1]["price"])
        price = float(item["price"])

        span_limit = max(1.0, band_low * (band_pct / 100.0)) + 1e-6
        step_limit = max(1.0, prev_price * (band_pct / 100.0)) + 1e-6

        if (price - band_low) <= span_limit and (price - prev_price) <= step_limit:
            current_band.append(item)
        else:
            bands.append([item])

    return bands


def _next_cluster_counter(conn: sqlite3.Connection) -> int:
    """Return the next integer suffix for generating unique CLU-XXXX IDs."""
    max_num = 0
    for table, col in (("cluster", "id"), ("cluster_change_log", "cluster_id")):
        rows = conn.execute(f"SELECT DISTINCT {col} AS cid FROM {table}").fetchall()
        for row in rows:
            m = re.match(r"^CLU-(\d+)$", str(row["cid"]))
            if m:
                max_num = max(max_num, int(m.group(1)))
    return max_num + 1


def recompute_clusters(
    conn: sqlite3.Connection,
    run_id: int,
    band_pct: float = 1.5,
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Recompute all price clusters from ``price_current`` and log every change."""
    ts = recorded_at or utc_now_iso()

    agents = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM agent WHERE active = 1 ORDER BY id"
        ).fetchall()
    ]
    if not agents:
        raise ValueError("At least one active agent is required for clustering")

    total_locations = conn.execute("SELECT COUNT(*) AS cnt FROM location").fetchone()["cnt"]

    prev_clusters_rows = conn.execute(
        "SELECT id, label, sku_id, min_price, max_price, avg_price, agent_id FROM cluster"
    ).fetchall()
    prev_clusters = {r["id"]: dict(r) for r in prev_clusters_rows}

    prev_member_rows = conn.execute(
        "SELECT cluster_id, sku_id, location_id, since_run_id FROM cluster_member"
    ).fetchall()
    prev_member_map = {
        (r["sku_id"], r["location_id"]): {
            "cluster_id": r["cluster_id"],
            "since_run_id": r["since_run_id"],
        }
        for r in prev_member_rows
    }

    price_rows = conn.execute(
        """
        SELECT pc.sku_id, pc.location_id, pc.price,
               p.name AS sku_name, l.district
        FROM price_current pc
        JOIN product p ON p.id = pc.sku_id
        JOIN location l ON l.id = pc.location_id
        ORDER BY pc.sku_id, pc.price, pc.location_id
        """
    ).fetchall()

    by_sku: dict[str, list[dict[str, Any]]] = {}
    for r in price_rows:
        by_sku.setdefault(r["sku_id"], []).append(dict(r))

    candidates: list[dict[str, Any]] = []
    for sku_id, items in sorted(by_sku.items()):
        bands = group_sku_prices_into_bands(items, band_pct=band_pct)
        for band in bands:
            prices = [float(x["price"]) for x in band]
            min_p = round(min(prices), 2)
            max_p = round(max(prices), 2)
            avg_p = round(sum(prices) / len(prices), 2)
            label = build_cluster_label(
                sku_name=band[0]["sku_name"],
                districts=[x["district"] for x in band],
                total_locations=total_locations,
                min_price=min_p,
                max_price=max_p,
            )
            members = [(x["sku_id"], x["location_id"]) for x in band]
            candidates.append(
                {
                    "sku_id": sku_id,
                    "label": label,
                    "min_price": min_p,
                    "max_price": max_p,
                    "avg_price": avg_p,
                    "members": members,
                }
            )

    # Match candidate clusters to previous cluster IDs by maximum member overlap
    overlap_pairs: list[tuple[int, int, str]] = []
    for idx, cand in enumerate(candidates):
        overlap_counts: dict[str, int] = {}
        for m in cand["members"]:
            prev_info = prev_member_map.get(m)
            if prev_info:
                cid = prev_info["cluster_id"]
                overlap_counts[cid] = overlap_counts.get(cid, 0) + 1
        for prev_cid, count in overlap_counts.items():
            overlap_pairs.append((-count, idx, prev_cid))

    overlap_pairs.sort()
    matched_cand: dict[int, str] = {}
    used_prev_cids: set[str] = set()
    for _, idx, prev_cid in overlap_pairs:
        if idx not in matched_cand and prev_cid not in used_prev_cids:
            matched_cand[idx] = prev_cid
            used_prev_cids.add(prev_cid)

    next_num = _next_cluster_counter(conn)
    agent_cluster_counts: dict[str, int] = {a: 0 for a in agents}
    for idx, cand in enumerate(candidates):
        if idx in matched_cand:
            cid = matched_cand[idx]
            agent_id = prev_clusters[cid]["agent_id"]
            if agent_id not in agent_cluster_counts:
                agent_id = agents[0]
            cand["cluster_id"] = cid
            cand["agent_id"] = agent_id
            agent_cluster_counts[agent_id] += 1

    for idx, cand in enumerate(candidates):
        if idx not in matched_cand:
            cid = f"CLU-{next_num:04d}"
            next_num += 1
            least_loaded_agent = min(agents, key=lambda a: (agent_cluster_counts[a], a))
            cand["cluster_id"] = cid
            cand["agent_id"] = least_loaded_agent
            agent_cluster_counts[least_loaded_agent] += 1

    # Detect changes before overwriting tables
    change_logs: list[dict[str, str]] = []
    new_member_to_cid: dict[tuple[str, str], str] = {}

    for cand in candidates:
        cid = cand["cluster_id"]
        if cid not in prev_clusters:
            change_logs.append(
                {
                    "cluster_id": cid,
                    "change_type": "created",
                    "details": f"Created cluster '{cand['label']}' ({len(cand['members'])} locations)",
                }
            )
        else:
            prev = prev_clusters[cid]
            if (
                abs(prev["min_price"] - cand["min_price"]) > 1e-6
                or abs(prev["max_price"] - cand["max_price"]) > 1e-6
                or abs(prev["avg_price"] - cand["avg_price"]) > 1e-6
            ):
                change_logs.append(
                    {
                        "cluster_id": cid,
                        "change_type": "range_changed",
                        "details": (
                            f"{cand['label']}: avg Rs. {prev['avg_price']:.0f} -> Rs. {cand['avg_price']:.0f} "
                            f"(range {prev['min_price']:.0f}-{prev['max_price']:.0f} -> "
                            f"{cand['min_price']:.0f}-{cand['max_price']:.0f})"
                        ),
                    }
                )

        for m in cand["members"]:
            new_member_to_cid[m] = cid
            prev_info = prev_member_map.get(m)
            if prev_info and prev_info["cluster_id"] != cid:
                change_logs.append(
                    {
                        "cluster_id": cid,
                        "change_type": "member_moved",
                        "details": (
                            f"{m[0]} @ {m[1]} moved from {prev_info['cluster_id']} to {cid} ({cand['label']})"
                        ),
                    }
                )

    for prev_cid, prev in prev_clusters.items():
        if prev_cid not in used_prev_cids:
            change_logs.append(
                {
                    "cluster_id": prev_cid,
                    "change_type": "removed",
                    "details": f"Removed cluster '{prev['label']}'",
                }
            )

    # Rebuild cluster & cluster_member tables cleanly
    conn.execute("DELETE FROM cluster_member")
    conn.execute("DELETE FROM cluster")

    for cand in candidates:
        conn.execute(
            """
            INSERT INTO cluster (id, label, method, sku_id, min_price, max_price, avg_price, agent_id, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cand["cluster_id"],
                cand["label"],
                CLUSTER_METHOD,
                cand["sku_id"],
                cand["min_price"],
                cand["max_price"],
                cand["avg_price"],
                cand["agent_id"],
                ts,
            ),
        )
        for sku_id, location_id in cand["members"]:
            prev_info = prev_member_map.get((sku_id, location_id))
            since_run = (
                prev_info["since_run_id"]
                if prev_info and prev_info["cluster_id"] == cand["cluster_id"]
                else run_id
            )
            conn.execute(
                """
                INSERT INTO cluster_member (cluster_id, sku_id, location_id, since_run_id)
                VALUES (?, ?, ?, ?)
                """,
                (cand["cluster_id"], sku_id, location_id, since_run),
            )

    for log in change_logs:
        conn.execute(
            """
            INSERT INTO cluster_change_log (run_id, cluster_id, change_type, details, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, log["cluster_id"], log["change_type"], log["details"], ts),
        )

    linked_pairs = sync_retailer_clusters(conn)

    return {
        "run_id": run_id,
        "cluster_count": len(candidates),
        "changes": change_logs,
        "retailer_links": linked_pairs,
        "previous_clusters": prev_clusters,
    }


def sync_retailer_clusters(conn: sqlite3.Connection) -> int:
    """Link each retailer to the clusters matching their district and preferred SKUs."""
    conn.execute("DELETE FROM retailer_cluster")

    retailers = conn.execute(
        "SELECT id, district, preferred_skus FROM retailer WHERE district IS NOT NULL AND district != ''"
    ).fetchall()

    member_rows = conn.execute(
        """
        SELECT cm.cluster_id, cm.sku_id, l.district
        FROM cluster_member cm
        JOIN location l ON l.id = cm.location_id
        """
    ).fetchall()

    lookup: dict[tuple[str, str], set[str]] = {}
    for row in member_rows:
        lookup.setdefault((row["district"], row["sku_id"]), set()).add(row["cluster_id"])

    inserted = 0
    for ret in retailers:
        skus = [s.strip() for s in str(ret["preferred_skus"]).split(",") if s.strip()]
        seen_cids: set[str] = set()
        for sku_id in skus:
            for cid in lookup.get((ret["district"], sku_id), set()):
                if cid not in seen_cids:
                    seen_cids.add(cid)
                    conn.execute(
                        "INSERT OR IGNORE INTO retailer_cluster (retailer_id, cluster_id) VALUES (?, ?)",
                        (ret["id"], cid),
                    )
                    inserted += 1
    return inserted
