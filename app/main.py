"""FastAPI application: WhatsApp webhook, WebSockets, Agent Console, and Price/Cluster APIs."""

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any
import uuid

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.alerts import dispatch_price_alerts
from app.bot import normalize_phone, parse_whatsapp_webhook_payload, process_inbound_message
from app.clustering import recompute_clusters
from app.config import Settings, get_settings
from app.db import db_session
from app.pricing import (
    generate_next_price_batch,
    get_cluster_price_trend,
    get_recent_price_runs,
    ingest_price_run,
    utc_now_iso,
)
from app.routing import get_agent_console_data, send_agent_reply
from app.seed import seed_database
from app.ws_manager import ConnectionManager


class TriggerPriceRunRequest(BaseModel):
    run_key: str | None = None
    shock_skus: int = Field(default=4, ge=0, le=28)
    prices: list[dict[str, Any]] | None = None


class AgentReplyRequest(BaseModel):
    agent_id: str
    retailer_id: str
    text: str
    resolve_handover: bool = False


def execute_price_cycle(
    settings: Settings,
    run_key: str | None = None,
    shock_skus: int = 4,
    custom_prices: list[dict[str, Any]] | None = None,
    source: str = "synthetic_simulator",
) -> dict[str, Any]:
    """Run M1 (price ingest) -> M2/M3 (cluster update) -> M5 (price alerts) in one transaction."""
    key = run_key or f"run-{utc_now_iso()}-{uuid.uuid4().hex[:6]}"
    ts = utc_now_iso()

    with db_session(settings.database_path) as conn:
        rows = custom_prices if custom_prices is not None else generate_next_price_batch(conn, shock_skus=shock_skus)
        ingest_res = ingest_price_run(conn, run_key=key, rows=rows, recorded_at=ts, source=source)

        if ingest_res["duplicate"]:
            return {
                "duplicate": True,
                "run": ingest_res,
                "clustering": None,
                "alerts": [],
            }

        cluster_res = recompute_clusters(
            conn,
            run_id=ingest_res["run_id"],
            band_pct=settings.cluster_band_pct,
            recorded_at=ts,
        )
        alerts = dispatch_price_alerts(
            conn,
            run_id=ingest_res["run_id"],
            price_changes=ingest_res["changes"],
            previous_clusters=cluster_res["previous_clusters"],
            threshold_pct=settings.alert_threshold_pct,
            recorded_at=ts,
        )

    return {
        "duplicate": False,
        "run": {
            "run_id": ingest_res["run_id"],
            "run_key": ingest_res["run_key"],
            "rows_in": ingest_res["rows_in"],
            "rows_changed": ingest_res["rows_changed"],
            "recorded_at": ingest_res["recorded_at"],
        },
        "clustering": {
            "cluster_count": cluster_res["cluster_count"],
            "changes_count": len(cluster_res["changes"]),
            "changes": cluster_res["changes"][:25],
            "retailer_links": cluster_res["retailer_links"],
        },
        "alerts": alerts,
    }


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = custom_settings or get_settings()
    ws_manager = ConnectionManager()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        seed_database(settings.database_path, reset=False)
        scheduler_task: asyncio.Task[None] | None = None

        async def _price_scheduler() -> None:
            while True:
                await asyncio.sleep(settings.price_run_interval_seconds)
                try:
                    result = execute_price_cycle(settings, source="synthetic_simulator")
                    if not result["duplicate"]:
                        await ws_manager.broadcast("price_run_completed", result)
                except Exception:
                    # Keep the background job alive even if one tick errors
                    pass

        if settings.price_run_interval_seconds > 0:
            scheduler_task = asyncio.create_task(_price_scheduler())

        try:
            yield
        finally:
            if scheduler_task:
                scheduler_task.cancel()
                with suppress(asyncio.CancelledError):
                    await scheduler_task

    app = FastAPI(title="Gramik WhatsApp Price Clusters", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.ws_manager = ws_manager

    @app.get("/health")
    def health() -> dict[str, Any]:
        with db_session(settings.database_path) as conn:
            counts = {
                "products": conn.execute("SELECT COUNT(*) FROM product").fetchone()[0],
                "locations": conn.execute("SELECT COUNT(*) FROM location").fetchone()[0],
                "retailers": conn.execute("SELECT COUNT(*) FROM retailer").fetchone()[0],
                "agents": conn.execute("SELECT COUNT(*) FROM agent WHERE active = 1").fetchone()[0],
                "clusters": conn.execute("SELECT COUNT(*) FROM cluster").fetchone()[0],
                "price_runs": conn.execute("SELECT COUNT(*) FROM price_run").fetchone()[0],
                "waiting_chats": conn.execute(
                    "SELECT COUNT(*) FROM conversation WHERE state = 'human_handover'"
                ).fetchone()[0],
                "change_logs": conn.execute("SELECT COUNT(*) FROM cluster_change_log").fetchone()[0],
                "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                "alerts_sent": conn.execute("SELECT COUNT(*) FROM price_alert_log").fetchone()[0],
                "messages": conn.execute("SELECT COUNT(*) FROM message").fetchone()[0],
            }
            last_row = conn.execute(
                "SELECT COALESCE(finished_at, started_at) AS ts FROM price_run ORDER BY id DESC LIMIT 1"
            ).fetchone()
            last_run_at = last_row["ts"] if last_row else None
        return {
            "status": "ok",
            "price_run_interval_seconds": settings.price_run_interval_seconds,
            "alert_threshold_pct": settings.alert_threshold_pct,
            "cluster_band_pct": settings.cluster_band_pct,
            "last_run_at": last_run_at,
            "counts": counts,
        }

    @app.get("/webhook/whatsapp")
    def verify_whatsapp_webhook(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
    ) -> PlainTextResponse:
        if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token:
            return PlainTextResponse(content=hub_challenge, status_code=200)
        raise HTTPException(status_code=403, detail="Invalid webhook verification token")

    @app.post("/webhook/whatsapp")
    async def receive_whatsapp_webhook(request: Request) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "")
        if "application/x-www-form-urlencoded" in content_type:
            form = await request.form()
            payload = dict(form)
        else:
            payload = await request.json()

        inbound_items = parse_whatsapp_webhook_payload(payload)
        if not inbound_items:
            # Meta Cloud API sends delivery/read status events with no 'messages' array
            if isinstance(payload, dict) and "entry" in payload:
                return {"status": "ok", "processed": 0, "results": []}
            raise HTTPException(status_code=400, detail="Unsupported or empty WhatsApp payload")

        results: list[dict[str, Any]] = []
        with db_session(settings.database_path) as conn:
            for item in inbound_items:
                res = process_inbound_message(
                    conn,
                    from_phone=item["from_phone"],
                    body=item["body"],
                    wa_message_id=item["wa_message_id"],
                    timestamp=item["timestamp"],
                    max_agent_active_chats=settings.max_agent_active_chats,
                )
                results.append(res)

        for res in results:
            if not res.get("duplicate"):
                await ws_manager.broadcast(
                    "message_added",
                    {
                        "retailer_id": res["retailer_id"],
                        "phone": res.get("phone"),
                        "state": res["state"],
                        "inbound": res["inbound"],
                        "outbound": res["outbound"],
                    },
                )
                if res.get("handover") or res["state"] == "human_handover":
                    await ws_manager.broadcast("agent_queue_updated", {"retailer_id": res["retailer_id"]})

        return {"status": "ok", "processed": len(results), "results": results}

    @app.get("/api/retailers")
    def list_retailers(
        search: str = Query(default=""),
        district: str = Query(default=""),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, Any]:
        sql = """
            SELECT r.id, r.phone, r.shop_name, r.owner_name, r.pin_code, r.district,
                   r.language, r.preferred_skus,
                   COALESCE(cv.state, 'bot') AS conversation_state,
                   cv.agent_id,
                   (SELECT COUNT(*) FROM retailer_cluster rc WHERE rc.retailer_id = r.id) AS cluster_count,
                   (SELECT m.body FROM message m WHERE m.retailer_id = r.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM retailer r
            LEFT JOIN conversation cv ON cv.retailer_id = r.id
            WHERE 1=1
        """
        params: list[Any] = []
        if district:
            sql += " AND r.district = ?"
            params.append(district)
        if search:
            like = f"%{search.strip()}%"
            sql += " AND (r.shop_name LIKE ? OR r.phone LIKE ? OR r.owner_name LIKE ? OR r.district LIKE ?)"
            params.extend([like, like, like, like])
        sql += " ORDER BY CASE WHEN cv.state = 'human_handover' THEN 0 WHEN cv.id IS NOT NULL THEN 1 ELSE 2 END, cv.updated_at DESC, r.id LIMIT ?"
        params.append(limit)

        with db_session(settings.database_path) as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"retailers": rows}

    @app.get("/api/retailers/{phone}/messages")
    def get_retailer_chat(phone: str) -> dict[str, Any]:
        norm = normalize_phone(phone)
        with db_session(settings.database_path) as conn:
            retailer = conn.execute(
                "SELECT * FROM retailer WHERE phone = ?",
                (norm,),
            ).fetchone()
            if not retailer:
                return {
                    "retailer": None,
                    "conversation": None,
                    "clusters": [],
                    "orders": [],
                    "messages": [],
                }

            ret = dict(retailer)
            conv_row = conn.execute(
                """
                SELECT cv.*, a.name AS agent_name
                FROM conversation cv
                LEFT JOIN agent a ON a.id = cv.agent_id
                WHERE cv.retailer_id = ?
                """,
                (ret["id"],),
            ).fetchone()

            messages = [
                dict(m)
                for m in conn.execute(
                    "SELECT * FROM message WHERE retailer_id = ? ORDER BY id ASC",
                    (ret["id"],),
                ).fetchall()
            ]
            clusters = [
                dict(c)
                for c in conn.execute(
                    """
                    SELECT c.id, c.label, c.min_price, c.max_price, c.avg_price, c.agent_id, a.name AS agent_name
                    FROM retailer_cluster rc
                    JOIN cluster c ON c.id = rc.cluster_id
                    JOIN agent a ON a.id = c.agent_id
                    WHERE rc.retailer_id = ?
                    ORDER BY c.id
                    """,
                    (ret["id"],),
                ).fetchall()
            ]
            orders = [
                dict(o)
                for o in conn.execute(
                    """
                    SELECT o.order_id, o.status, o.total, o.created_at, p.name AS sku_name, oi.qty
                    FROM orders o
                    JOIN order_item oi ON oi.order_id = o.order_id
                    JOIN product p ON p.id = oi.sku_id
                    WHERE o.retailer_id = ?
                    ORDER BY o.id DESC
                    LIMIT 5
                    """,
                    (ret["id"],),
                ).fetchall()
            ]

        return {
            "retailer": ret,
            "conversation": dict(conv_row) if conv_row else None,
            "clusters": clusters,
            "orders": orders,
            "messages": messages,
        }

    @app.get("/api/clusters")
    def list_clusters(
        district: str = Query(default=""),
        agent_id: str = Query(default=""),
        search: str = Query(default=""),
    ) -> dict[str, Any]:
        with db_session(settings.database_path) as conn:
            sql = """
                SELECT c.id, c.label, c.method, c.sku_id, p.name AS sku_name, p.category,
                       c.min_price, c.max_price, c.avg_price, c.agent_id, a.name AS agent_name,
                       c.updated_at,
                       (SELECT COUNT(*) FROM retailer_cluster rc WHERE rc.cluster_id = c.id) AS retailer_count
                FROM cluster c
                JOIN product p ON p.id = c.sku_id
                JOIN agent a ON a.id = c.agent_id
                WHERE 1=1
            """
            params: list[Any] = []
            if agent_id:
                sql += " AND c.agent_id = ?"
                params.append(agent_id)
            if search:
                like = f"%{search.strip()}%"
                sql += " AND (c.label LIKE ? OR p.name LIKE ? OR p.category LIKE ?)"
                params.extend([like, like, like])
            sql += " ORDER BY p.category, p.name, c.min_price"

            clusters = [dict(r) for r in conn.execute(sql, params).fetchall()]
            filtered: list[dict[str, Any]] = []
            for cl in clusters:
                members = [
                    dict(m)
                    for m in conn.execute(
                        """
                        SELECT cm.location_id, l.district, l.name AS store_name, pc.price, cm.since_run_id
                        FROM cluster_member cm
                        JOIN location l ON l.id = cm.location_id
                        JOIN price_current pc ON pc.sku_id = cm.sku_id AND pc.location_id = cm.location_id
                        WHERE cm.cluster_id = ?
                        ORDER BY pc.price
                        """,
                        (cl["id"],),
                    ).fetchall()
                ]
                if district and not any(m["district"] == district for m in members):
                    continue
                cl["members"] = members
                cl["trend"] = get_cluster_price_trend(conn, cl["id"], limit_runs=24)
                filtered.append(cl)

        return {"clusters": filtered}

    @app.get("/api/price-runs")
    def list_price_runs_and_logs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        with db_session(settings.database_path) as conn:
            runs = get_recent_price_runs(conn, limit=limit)
            change_logs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, run_id, cluster_id, change_type, details, created_at
                    FROM cluster_change_log
                    ORDER BY id DESC
                    LIMIT 50
                    """
                ).fetchall()
            ]
            alert_logs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT pal.id, pal.run_id, pal.cluster_id, pal.retailer_id, r.phone AS retailer_phone, r.shop_name,
                           r.district, p.name AS sku_name, pal.old_price, pal.new_price,
                           pal.pct_change, pal.sent_at
                    FROM price_alert_log pal
                    JOIN retailer r ON r.id = pal.retailer_id
                    JOIN product p ON p.id = pal.sku_id
                    ORDER BY pal.id DESC
                    LIMIT 50
                    """
                ).fetchall()
            ]
        return {"runs": runs, "change_logs": change_logs, "alert_logs": alert_logs}

    @app.post("/api/price-runs/trigger")
    async def trigger_price_run(body: TriggerPriceRunRequest | None = None) -> dict[str, Any]:
        req = body or TriggerPriceRunRequest()
        result = execute_price_cycle(
            settings,
            run_key=req.run_key,
            shock_skus=req.shock_skus,
            custom_prices=req.prices,
            source="manual_trigger",
        )
        if not result["duplicate"]:
            await ws_manager.broadcast("price_run_completed", result)
            for alert in result["alerts"]:
                await ws_manager.broadcast(
                    "message_added",
                    {
                        "retailer_id": alert["retailer_id"],
                        "phone": alert["retailer_phone"],
                        "outbound": alert["message"],
                        "alert": True,
                    },
                )
        return result

    @app.get("/api/agent/console")
    def agent_console(agent_id: str = Query(default="")) -> dict[str, Any]:
        with db_session(settings.database_path) as conn:
            return get_agent_console_data(conn, agent_id=agent_id or None)

    @app.post("/api/agent/reply")
    async def agent_reply(body: AgentReplyRequest) -> dict[str, Any]:
        try:
            with db_session(settings.database_path) as conn:
                result = send_agent_reply(
                    conn,
                    agent_id=body.agent_id,
                    retailer_id=body.retailer_id,
                    text=body.text,
                    resolve_handover=body.resolve_handover,
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        await ws_manager.broadcast(
            "message_added",
            {
                "retailer_id": body.retailer_id,
                "state": result["state"],
                "outbound": result["message"],
            },
        )
        await ws_manager.broadcast("agent_queue_updated", {"retailer_id": body.retailer_id})
        return {"status": "ok", **result}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await ws_manager.connect(websocket)
        try:
            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_json({"event": "pong", "data": {}})
        except WebSocketDisconnect:
            await ws_manager.disconnect(websocket)
        except Exception:
            await ws_manager.disconnect(websocket)

    static_dir = Path(__file__).resolve().parent.parent / "static"
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    return app


app = create_app()
