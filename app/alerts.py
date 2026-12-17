"""M5: Cluster price alert formatting, affected-retailer targeting, and anti-spam logging."""

from datetime import datetime
import sqlite3
from typing import Any
import uuid

from app.clustering import format_inr
from app.pricing import utc_now_iso
from app.routing import get_or_create_conversation, save_message, update_conversation


def format_display_time(iso_ts: str) -> str:
    """Format ISO UTC timestamp as readable IST/local-style short time (e.g. 10:00 AM)."""
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return dt.strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return iso_ts


def format_price_alert(
    cluster_label: str,
    sku_name: str,
    old_price: float,
    new_price: float,
    updated_at: str,
    language: str = "hi",
) -> str:
    """Format price alert strictly following Annexure A3."""
    diff = int(round(new_price - old_price))
    sign = "+" if diff >= 0 else "-"
    diff_str = f"{sign}Rs. {abs(diff):,}"
    time_str = format_display_time(updated_at)

    if language == "en":
        actions = "1. Place order 2. Talk to agent"
    else:
        actions = "1. Order karein 2. Agent se baat karein"

    return (
        f"Rate update - {cluster_label}\n"
        f"{sku_name}: {format_inr(old_price)} -> {format_inr(new_price)} ({diff_str})\n"
        f"Updated: {time_str}\n"
        f"{actions}"
    )


def dispatch_price_alerts(
    conn: sqlite3.Connection,
    run_id: int,
    price_changes: list[dict[str, Any]],
    previous_clusters: dict[str, dict[str, Any]] | None = None,
    threshold_pct: float = 1.0,
    recorded_at: str | None = None,
) -> list[dict[str, Any]]:
    """Send Annexure A3 WhatsApp alerts only to affected retailers, once per change."""
    ts = recorded_at or utc_now_iso()
    sent_alerts: list[dict[str, Any]] = []

    # 1. Identify affected (sku_id, location_id) pairs exceeding threshold
    significant_by_sku_loc: dict[tuple[str, str], dict[str, Any]] = {}
    for ch in price_changes:
        old_p = ch.get("old_price")
        new_p = ch.get("new_price")
        if old_p is None or old_p <= 0:
            continue
        pct = abs(((float(new_p) - float(old_p)) / float(old_p)) * 100.0)
        if pct >= threshold_pct:
            significant_by_sku_loc[(ch["sku_id"], ch["location_id"])] = {
                "old_price": float(old_p),
                "new_price": float(new_p),
                "pct_change": round(((float(new_p) - float(old_p)) / float(old_p)) * 100.0, 2),
            }

    # 2. Also detect cluster-level average shifts >= threshold vs previous cluster snapshot
    cluster_rows = conn.execute(
        """
        SELECT c.id, c.label, c.sku_id, c.avg_price, p.name AS sku_name
        FROM cluster c
        JOIN product p ON p.id = c.sku_id
        """
    ).fetchall()
    cluster_map = {r["id"]: dict(r) for r in cluster_rows}

    if previous_clusters:
        for cid, cl in cluster_map.items():
            prev = previous_clusters.get(cid)
            if not prev or prev["avg_price"] <= 0:
                continue
            pct = ((cl["avg_price"] - prev["avg_price"]) / prev["avg_price"]) * 100.0
            if abs(pct) >= threshold_pct:
                members = conn.execute(
                    "SELECT sku_id, location_id FROM cluster_member WHERE cluster_id = ?",
                    (cid,),
                ).fetchall()
                for m in members:
                    key = (m["sku_id"], m["location_id"])
                    if key not in significant_by_sku_loc:
                        significant_by_sku_loc[key] = {
                            "old_price": float(prev["avg_price"]),
                            "new_price": float(cl["avg_price"]),
                            "pct_change": round(pct, 2),
                        }

    if not significant_by_sku_loc:
        return []

    # 3. Map significant SKU-locations to affected retailers in that cluster and district
    for (sku_id, location_id), delta in significant_by_sku_loc.items():
        member_row = conn.execute(
            """
            SELECT cm.cluster_id, c.label, c.agent_id, p.name AS sku_name, l.district
            FROM cluster_member cm
            JOIN cluster c ON c.id = cm.cluster_id
            JOIN product p ON p.id = cm.sku_id
            JOIN location l ON l.id = cm.location_id
            WHERE cm.sku_id = ? AND cm.location_id = ?
            """,
            (sku_id, location_id),
        ).fetchone()
        if not member_row:
            continue

        retailers = conn.execute(
            """
            SELECT r.id, r.phone, r.shop_name, r.language
            FROM retailer_cluster rc
            JOIN retailer r ON r.id = rc.retailer_id
            WHERE rc.cluster_id = ? AND r.district = ?
            ORDER BY r.id
            """,
            (member_row["cluster_id"], member_row["district"]),
        ).fetchall()

        for ret in retailers:
            conv = get_or_create_conversation(conn, ret["id"], default_state="bot")
            if conv["state"].startswith("onboarding_"):
                continue

            wa_msg_id = f"alert-{run_id}-{member_row['cluster_id']}-{ret['id']}-{sku_id}"
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO price_alert_log (
                    run_id, cluster_id, retailer_id, sku_id,
                    old_price, new_price, pct_change, wa_message_id, sent_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    member_row["cluster_id"],
                    ret["id"],
                    sku_id,
                    delta["old_price"],
                    delta["new_price"],
                    delta["pct_change"],
                    wa_msg_id,
                    ts,
                ),
            )
            if cur.rowcount == 0:
                continue

            body = format_price_alert(
                cluster_label=member_row["label"],
                sku_name=member_row["sku_name"],
                old_price=delta["old_price"],
                new_price=delta["new_price"],
                updated_at=ts,
                language=ret["language"] or "hi",
            )
            msg = save_message(
                conn,
                conversation_id=conv["id"],
                retailer_id=ret["id"],
                state=conv["state"],
                direction="outbound",
                sender_type="alert",
                body=body,
                wa_message_id=wa_msg_id,
                agent_id=member_row["agent_id"],
                timestamp=ts,
            )

            ctx = dict(conv["context"])
            ctx.update(
                {
                    "active_sku_id": sku_id,
                    "active_sku_name": member_row["sku_name"],
                    "active_unit_price": delta["new_price"],
                    "active_location_id": location_id,
                    "last_alert_sku_id": sku_id,
                    "last_alert_cluster_id": member_row["cluster_id"],
                    "awaiting_alert_reply": True,
                }
            )
            update_conversation(
                conn,
                conversation_id=conv["id"],
                state=conv["state"],
                context=ctx,
                agent_id=conv["agent_id"],
            )

            sent_alerts.append(
                {
                    "run_id": run_id,
                    "cluster_id": member_row["cluster_id"],
                    "cluster_label": member_row["label"],
                    "retailer_id": ret["id"],
                    "retailer_phone": ret["phone"],
                    "shop_name": ret["shop_name"],
                    "sku_id": sku_id,
                    "sku_name": member_row["sku_name"],
                    "old_price": delta["old_price"],
                    "new_price": delta["new_price"],
                    "pct_change": delta["pct_change"],
                    "body": body,
                    "message": msg,
                }
            )

    return sent_alerts
