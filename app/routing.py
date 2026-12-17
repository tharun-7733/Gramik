"""M6: Human agent handover routing, load balancing, agent replies, and console queries."""

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any
import uuid

from app.pricing import get_cluster_price_trend, utc_now_iso


def get_or_create_conversation(
    conn: sqlite3.Connection,
    retailer_id: str,
    default_state: str = "onboarding_lang",
) -> dict[str, Any]:
    """Fetch existing conversation for a retailer or create a new one."""
    row = conn.execute(
        "SELECT id, retailer_id, agent_id, state, context_json, updated_at FROM conversation WHERE retailer_id = ?",
        (retailer_id,),
    ).fetchone()
    if row:
        data = dict(row)
        data["context"] = json.loads(data["context_json"] or "{}")
        return data

    ts = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO conversation (retailer_id, agent_id, state, context_json, updated_at)
        VALUES (?, NULL, ?, '{}', ?)
        """,
        (retailer_id, default_state, ts),
    )
    return {
        "id": cur.lastrowid,
        "retailer_id": retailer_id,
        "agent_id": None,
        "state": default_state,
        "context_json": "{}",
        "context": {},
        "updated_at": ts,
    }


def update_conversation(
    conn: sqlite3.Connection,
    conversation_id: int,
    state: str,
    context: dict[str, Any],
    agent_id: str | None = None,
) -> None:
    """Persist conversation state, context JSON, and assigned agent."""
    conn.execute(
        """
        UPDATE conversation
        SET state = ?, context_json = ?, agent_id = ?, updated_at = ?
        WHERE id = ?
        """,
        (state, json.dumps(context), agent_id, utc_now_iso(), conversation_id),
    )


def save_message(
    conn: sqlite3.Connection,
    conversation_id: int,
    retailer_id: str,
    state: str,
    direction: str,
    sender_type: str,
    body: str,
    wa_message_id: str | None = None,
    agent_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any] | None:
    """Persist a WhatsApp message idempotently using ``wa_message_id``.

    Returns ``None`` if a message with the same ``wa_message_id`` already exists.
    """
    msg_uid = wa_message_id or f"wa-{uuid.uuid4().hex[:16]}"
    existing = conn.execute(
        "SELECT id FROM message WHERE wa_message_id = ?",
        (msg_uid,),
    ).fetchone()
    if existing:
        return None

    ts = timestamp or utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO message (
            conversation_id, retailer_id, agent_id, state,
            direction, sender_type, body, wa_message_id, timestamp
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            conversation_id,
            retailer_id,
            agent_id,
            state,
            direction,
            sender_type,
            body,
            msg_uid,
            ts,
        ),
    )
    return {
        "id": cur.lastrowid,
        "conversation_id": conversation_id,
        "retailer_id": retailer_id,
        "agent_id": agent_id,
        "state": state,
        "direction": direction,
        "sender_type": sender_type,
        "body": body,
        "wa_message_id": msg_uid,
        "timestamp": ts,
    }


def _resolve_target_cluster(
    conn: sqlite3.Connection,
    retailer_id: str,
    preferred_cluster_id: str | None = None,
    sku_id: str | None = None,
) -> dict[str, Any] | None:
    """Pick the most relevant cluster for routing a retailer chat."""
    if preferred_cluster_id:
        row = conn.execute(
            "SELECT id, label, agent_id FROM cluster WHERE id = ?",
            (preferred_cluster_id,),
        ).fetchone()
        if row:
            return dict(row)

    if sku_id:
        row = conn.execute(
            """
            SELECT c.id, c.label, c.agent_id
            FROM cluster c
            JOIN cluster_member cm ON cm.cluster_id = c.id
            JOIN location l ON l.id = cm.location_id
            JOIN retailer r ON r.district = l.district
            WHERE r.id = ? AND c.sku_id = ?
            LIMIT 1
            """,
            (retailer_id, sku_id),
        ).fetchone()
        if row:
            return dict(row)

    row = conn.execute(
        """
        SELECT c.id, c.label, c.agent_id
        FROM retailer_cluster rc
        JOIN cluster c ON c.id = rc.cluster_id
        WHERE rc.retailer_id = ?
        ORDER BY c.id
        LIMIT 1
        """,
        (retailer_id,),
    ).fetchone()
    if row:
        return dict(row)

    row = conn.execute(
        """
        SELECT c.id, c.label, c.agent_id
        FROM cluster c
        JOIN cluster_member cm ON cm.cluster_id = c.id
        JOIN location l ON l.id = cm.location_id
        JOIN retailer r ON r.district = l.district
        WHERE r.id = ?
        ORDER BY c.id
        LIMIT 1
        """,
        (retailer_id,),
    ).fetchone()
    return dict(row) if row else None


def find_agent_for_retailer(
    conn: sqlite3.Connection,
    retailer_id: str,
    cluster_id: str | None = None,
    sku_id: str | None = None,
    max_active_chats: int = 5,
) -> dict[str, Any]:
    """Select the cluster's assigned agent, load-balancing if overloaded."""
    active_agents = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, phone FROM agent WHERE active = 1 ORDER BY id"
        ).fetchall()
    ]
    if not active_agents:
        raise ValueError("No active human agents configured")

    agent_map = {a["id"]: a for a in active_agents}
    load_rows = conn.execute(
        """
        SELECT agent_id, COUNT(*) AS cnt
        FROM conversation
        WHERE state = 'human_handover' AND agent_id IS NOT NULL
        GROUP BY agent_id
        """
    ).fetchall()
    loads = {a["id"]: 0 for a in active_agents}
    for row in load_rows:
        if row["agent_id"] in loads:
            loads[row["agent_id"]] = int(row["cnt"])

    target_cluster = _resolve_target_cluster(
        conn, retailer_id, preferred_cluster_id=cluster_id, sku_id=sku_id
    )
    primary_agent_id = (
        target_cluster["agent_id"]
        if target_cluster and target_cluster["agent_id"] in agent_map
        else active_agents[0]["id"]
    )

    chosen_agent_id = primary_agent_id
    load_balanced = False
    if loads.get(primary_agent_id, 0) >= max_active_chats:
        least_id = min(active_agents, key=lambda a: (loads[a["id"]], a["id"]))["id"]
        if loads[least_id] < loads[primary_agent_id]:
            chosen_agent_id = least_id
            load_balanced = True

    chosen = agent_map[chosen_agent_id]
    return {
        "agent_id": chosen["id"],
        "agent_name": chosen["name"],
        "primary_agent_id": primary_agent_id,
        "cluster_id": target_cluster["id"] if target_cluster else None,
        "cluster_label": target_cluster["label"] if target_cluster else None,
        "load_balanced": load_balanced,
    }


def handover_to_agent(
    conn: sqlite3.Connection,
    retailer_id: str,
    cluster_id: str | None = None,
    sku_id: str | None = None,
    max_active_chats: int = 5,
    reason: str = "requested",
) -> dict[str, Any]:
    """Route a retailer conversation to the right cluster's human agent."""
    conv = get_or_create_conversation(conn, retailer_id)
    context = dict(conv["context"])

    target_sku = sku_id or context.get("active_sku_id") or context.get("last_alert_sku_id")
    target_cluster = cluster_id or context.get("last_alert_cluster_id")

    assignment = find_agent_for_retailer(
        conn,
        retailer_id=retailer_id,
        cluster_id=target_cluster,
        sku_id=target_sku,
        max_active_chats=max_active_chats,
    )
    context["handover_reason"] = reason
    if assignment["cluster_id"]:
        context["handover_cluster_id"] = assignment["cluster_id"]
    if "handover_start_msg_id" not in context or conv["state"] != "human_handover":
        last_in = conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS mid FROM message WHERE conversation_id = ? AND direction = 'inbound'",
            (conv["id"],),
        ).fetchone()
        context["handover_start_msg_id"] = int(last_in["mid"]) if last_in else 0

    update_conversation(
        conn,
        conversation_id=conv["id"],
        state="human_handover",
        context=context,
        agent_id=assignment["agent_id"],
    )
    return assignment


def send_agent_reply(
    conn: sqlite3.Connection,
    agent_id: str,
    retailer_id: str,
    text: str,
    resolve_handover: bool = False,
) -> dict[str, Any]:
    """Send a human agent's reply onto WhatsApp and persist it."""
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Reply text cannot be empty")

    agent = conn.execute(
        "SELECT id, name FROM agent WHERE id = ?",
        (agent_id,),
    ).fetchone()
    if not agent:
        raise ValueError(f"Unknown agent: {agent_id}")

    retailer = conn.execute(
        "SELECT id, shop_name, district FROM retailer WHERE id = ?",
        (retailer_id,),
    ).fetchone()
    if not retailer:
        raise ValueError(f"Unknown retailer: {retailer_id}")

    conv = get_or_create_conversation(conn, retailer_id, default_state="human_handover")
    context = dict(conv["context"])
    next_state = "bot" if resolve_handover else "human_handover"
    next_agent = None if resolve_handover else agent["id"]
    if resolve_handover:
        context.pop("handover_start_msg_id", None)
    update_conversation(
        conn,
        conversation_id=conv["id"],
        state=next_state,
        context=context,
        agent_id=next_agent,
    )

    wa_body = f"Agent ({agent['name']}): {clean_text}"
    msg = save_message(
        conn,
        conversation_id=conv["id"],
        retailer_id=retailer_id,
        state=next_state,
        direction="outbound",
        sender_type="agent",
        body=wa_body,
        agent_id=agent["id"],
    )
    return {
        "message": msg,
        "state": next_state,
        "agent_id": agent["id"],
        "agent_name": agent["name"],
        "retailer_id": retailer_id,
    }


def _get_live_prices_for_retailer(
    conn: sqlite3.Connection,
    retailer_id: str,
    district: str | None,
    focus_sku_id: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch live cluster & district prices relevant to a waiting retailer, prioritizing focus SKU."""
    rows = conn.execute(
        """
        SELECT c.id AS cluster_id, c.label, c.min_price, c.max_price, c.avg_price,
               p.id AS sku_id, p.name AS sku_name, p.unit,
               pc.price AS district_price, l.district, pc.updated_at
        FROM retailer_cluster rc
        JOIN cluster c ON c.id = rc.cluster_id
        JOIN product p ON p.id = c.sku_id
        JOIN cluster_member cm ON cm.cluster_id = c.id
        JOIN location l ON l.id = cm.location_id
        JOIN price_current pc ON pc.sku_id = cm.sku_id AND pc.location_id = cm.location_id
        WHERE rc.retailer_id = ? AND (? IS NULL OR l.district = ?)
        ORDER BY CASE WHEN p.id = ? THEN 0 ELSE 1 END, p.name
        """,
        (retailer_id, district, district, focus_sku_id or ""),
    ).fetchall()
    if rows:
        return [dict(r) for r in rows]

    # Fallback: show district prices for top SKUs if retailer has no cluster links yet
    fallback_rows = conn.execute(
        """
        SELECT c.id AS cluster_id, c.label, c.min_price, c.max_price, c.avg_price,
               p.id AS sku_id, p.name AS sku_name, p.unit,
               pc.price AS district_price, l.district, pc.updated_at
        FROM price_current pc
        JOIN product p ON p.id = pc.sku_id
        JOIN location l ON l.id = pc.location_id
        JOIN cluster_member cm ON cm.sku_id = pc.sku_id AND cm.location_id = pc.location_id
        JOIN cluster c ON c.id = cm.cluster_id
        WHERE (? IS NULL OR l.district = ?)
        ORDER BY CASE WHEN p.id = ? THEN 0 ELSE 1 END, p.id
        LIMIT 8
        """,
        (district, district, focus_sku_id or ""),
    ).fetchall()
    return [dict(r) for r in fallback_rows]


def get_agent_console_data(
    conn: sqlite3.Connection,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """Return assigned clusters (with 24h trend) and waiting chats for the agent console."""
    agents = [
        dict(r)
        for r in conn.execute(
            """
            SELECT a.id, a.name, a.phone, a.active,
                   (SELECT COUNT(*) FROM conversation cv
                    WHERE cv.agent_id = a.id AND cv.state = 'human_handover') AS waiting_chats,
                   (SELECT COUNT(*) FROM cluster cl WHERE cl.agent_id = a.id) AS cluster_count
            FROM agent a
            WHERE a.active = 1
            ORDER BY a.id
            """
        ).fetchall()
    ]

    cluster_sql = """
        SELECT c.id, c.label, c.method, c.sku_id, p.name AS sku_name,
               c.min_price, c.max_price, c.avg_price, c.agent_id,
               a.name AS agent_name, c.updated_at
        FROM cluster c
        JOIN product p ON p.id = c.sku_id
        JOIN agent a ON a.id = c.agent_id
    """
    params: list[Any] = []
    if agent_id:
        cluster_sql += " WHERE c.agent_id = ?"
        params.append(agent_id)
    cluster_sql += " ORDER BY c.sku_id, c.min_price"

    clusters = [dict(r) for r in conn.execute(cluster_sql, params).fetchall()]
    for cl in clusters:
        cl["trend"] = get_cluster_price_trend(conn, cl["id"], limit_runs=24)

    queue_sql = """
        SELECT cv.id AS conversation_id, cv.retailer_id, cv.agent_id, a.name AS agent_name,
               cv.state, cv.context_json, cv.updated_at,
               r.phone, r.shop_name, r.owner_name, r.pin_code, r.district, r.language
        FROM conversation cv
        JOIN retailer r ON r.id = cv.retailer_id
        LEFT JOIN agent a ON a.id = cv.agent_id
        WHERE cv.state = 'human_handover'
    """
    q_params: list[Any] = []
    if agent_id:
        queue_sql += " AND cv.agent_id = ?"
        q_params.append(agent_id)
    queue_sql += " ORDER BY cv.updated_at DESC"

    now_dt = datetime.now(timezone.utc)
    trend_cache: dict[str, list[dict[str, Any]]] = {}
    for cl in clusters:
        trend_cache[cl["id"]] = cl["trend"]

    queue_rows = [dict(r) for r in conn.execute(queue_sql, q_params).fetchall()]
    for chat in queue_rows:
        chat["context"] = json.loads(chat["context_json"] or "{}")
        focus_sku = chat["context"].get("active_sku_id") or chat["context"].get("last_alert_sku_id")
        live_prices = _get_live_prices_for_retailer(
            conn, chat["retailer_id"], chat["district"], focus_sku_id=focus_sku
        )
        for lp in live_prices:
            cid = lp["cluster_id"]
            if cid not in trend_cache:
                trend_cache[cid] = get_cluster_price_trend(conn, cid, limit_runs=24)
            lp["trend"] = trend_cache[cid]
        chat["live_prices"] = live_prices

        last_agent_row = conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM message WHERE conversation_id = ? AND sender_type = 'agent'",
            (chat["conversation_id"],),
        ).fetchone()
        last_agent_id = int(last_agent_row["max_id"]) if last_agent_row else 0
        handover_start_id = int(chat["context"].get("handover_start_msg_id") or 0)

        if handover_start_id > last_agent_id:
            unread_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(timestamp) AS first_ts
                FROM message
                WHERE conversation_id = ? AND direction = 'inbound' AND id >= ?
                """,
                (chat["conversation_id"], handover_start_id),
            ).fetchone()
        else:
            unread_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(timestamp) AS first_ts
                FROM message
                WHERE conversation_id = ? AND direction = 'inbound' AND id > ?
                """,
                (chat["conversation_id"], last_agent_id),
            ).fetchone()
        chat["unread_count"] = int(unread_row["cnt"]) if unread_row else 0
        waiting_since = (unread_row["first_ts"] if unread_row and unread_row["first_ts"] else chat["updated_at"])
        chat["waiting_since"] = waiting_since
        try:
            wait_dt = datetime.fromisoformat(str(waiting_since).replace("Z", "+00:00"))
            chat["wait_seconds"] = max(0, int((now_dt - wait_dt).total_seconds()))
        except ValueError:
            chat["wait_seconds"] = 0

        msgs = conn.execute(
            """
            SELECT id, direction, sender_type, body, timestamp, wa_message_id
            FROM message
            WHERE conversation_id = ?
            ORDER BY id DESC
            LIMIT 25
            """,
            (chat["conversation_id"],),
        ).fetchall()
        chat["messages"] = [dict(m) for m in reversed(msgs)]

    return {
        "agents": agents,
        "clusters": clusters,
        "queue": queue_rows,
    }
