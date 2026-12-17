"""Tests for M6: Human agent handover, load balancing, and WhatsApp reply delivery."""

from app.alerts import dispatch_price_alerts
from app.bot import process_inbound_message
from app.clustering import recompute_clusters, sync_retailer_clusters
from app.db import db_session
from app.pricing import ingest_price_run
from app.routing import get_agent_console_data, send_agent_reply
from tests.conftest import seed_initial_prices


def test_handover_routes_to_cluster_agent_and_delivers_reply(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
            "VALUES ('RET-10', '919800000010', 'Sharma Khad', 'Sharma', '225001', 'Barabanki', 'hi', 'SKU-001')"
        )
        recompute_clusters(conn, run_id=run1_id, band_pct=2.5)
        sync_retailer_clusters(conn)

        cluster_agent = conn.execute(
            """
            SELECT c.agent_id
            FROM retailer_cluster rc
            JOIN cluster c ON c.id = rc.cluster_id
            WHERE rc.retailer_id = 'RET-10'
            """
        ).fetchone()["agent_id"]

        # Retailer queries DAP, then chooses option 3 (Agent se baat karein)
        process_inbound_message(conn, "919800000010", "DAP ka rate", wa_message_id="r1")
        handover = process_inbound_message(conn, "919800000010", "3", wa_message_id="r2")
        assert handover["state"] == "human_handover"
        assert handover["handover"]["agent_id"] == cluster_agent
        assert "jod rahe hain" in handover["outbound"]["body"]

        console = get_agent_console_data(conn, agent_id=cluster_agent)
        assert len(console["queue"]) == 1
        assert console["queue"][0]["retailer_id"] == "RET-10"
        assert len(console["queue"][0]["live_prices"]) >= 1

        reply = send_agent_reply(
            conn,
            agent_id=cluster_agent,
            retailer_id="RET-10",
            text="Namaste Sharma ji, DAP ka aaj ka best rate Rs. 1,345 hai. Kitna chahiye?",
        )
        assert reply["message"]["sender_type"] == "agent"
        assert reply["message"]["body"].startswith("Agent (")


def test_reply_to_price_alert_routes_to_cluster_agent_and_load_balances(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        # Create 3 retailers in Barabanki linked to SKU-001
        for idx in range(1, 4):
            conn.execute(
                "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
                "VALUES (?, ?, ?, 'Owner', '225001', 'Barabanki', 'hi', 'SKU-001')",
                (f"RET-L{idx}", f"91980000100{idx}", f"Shop {idx}"),
            )
        recompute_clusters(conn, run_id=run1_id, band_pct=2.5)
        sync_retailer_clusters(conn)

        run2 = ingest_price_run(
            conn,
            run_key="lb-run-2",
            rows=[
                {"sku_id": "SKU-001", "location_id": "BBK-DS1", "price": 1390.0},
                {"sku_id": "SKU-001", "location_id": "LKO-DS1", "price": 1355.0},
                {"sku_id": "SKU-001", "location_id": "STP-DS1", "price": 1410.0},
                {"sku_id": "SKU-001", "location_id": "HRD-DS1", "price": 1415.0},
                {"sku_id": "SKU-002", "location_id": "BBK-DS1", "price": 268.0},
                {"sku_id": "SKU-002", "location_id": "LKO-DS1", "price": 270.0},
                {"sku_id": "SKU-002", "location_id": "STP-DS1", "price": 272.0},
                {"sku_id": "SKU-002", "location_id": "HRD-DS1", "price": 274.0},
            ],
        )
        clust = recompute_clusters(conn, run_id=run2["run_id"], band_pct=2.5)
        dispatch_price_alerts(conn, run_id=run2["run_id"], price_changes=run2["changes"], previous_clusters=clust["previous_clusters"])

        # With max_agent_active_chats=1, first alert reply goes to primary agent, second balances to another agent
        h1 = process_inbound_message(
            conn, "919800001001", "Itna mehnga kyun hua?", wa_message_id="lb1", max_agent_active_chats=1
        )
        h2 = process_inbound_message(
            conn, "919800001002", "Rate kam karo bhaiya", wa_message_id="lb2", max_agent_active_chats=1
        )
        assert h1["state"] == "human_handover"
        assert h2["state"] == "human_handover"
        assert h2["handover"]["load_balanced"] is True
        assert h1["handover"]["agent_id"] != h2["handover"]["agent_id"]


def test_agent_console_tracks_unread_count_wait_time_and_24h_trends(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
            "VALUES ('RET-U1', '919800000099', 'Kisan Kendra', 'Ramesh', '225001', 'Barabanki', 'hi', 'SKU-001')"
        )
        recompute_clusters(conn, run_id=run1_id, band_pct=1.5)
        sync_retailer_clusters(conn)

        process_inbound_message(conn, "919800000099", "DAP ka rate", wa_message_id="u1")
        handover = process_inbound_message(conn, "919800000099", "3", wa_message_id="u2")
        agent_id = handover["handover"]["agent_id"]

        # Retailer sends another follow-up message while waiting -> unread_count increments to 2
        process_inbound_message(conn, "919800000099", "50 bag chahiye jaldi", wa_message_id="u3")
        console1 = get_agent_console_data(conn, agent_id=agent_id)
        item = next(q for q in console1["queue"] if q["retailer_id"] == "RET-U1")
        assert item["unread_count"] == 2
        assert item["waiting_since"] is not None
        assert item["wait_seconds"] >= 0
        assert len(item["live_prices"]) >= 1
        assert len(item["live_prices"][0]["trend"]) >= 1

        # Once agent replies, unread_count resets to 0
        send_agent_reply(conn, agent_id=agent_id, retailer_id="RET-U1", text="Ji bilkul, bhej rahe hain.")
        console2 = get_agent_console_data(conn, agent_id=agent_id)
        item2 = next(q for q in console2["queue"] if q["retailer_id"] == "RET-U1")
        assert item2["unread_count"] == 0


def test_second_handover_unread_count_and_focus_sku_priority(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        # RET-U2 prefers both SKU-001 (DAP) and SKU-002 (Urea); DAP comes first alphabetically,
        # so querying Urea (SKU-002) should place SKU-002 first in live_prices!
        conn.execute(
            "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
            "VALUES ('RET-U2', '919800000098', 'Verma Kendra', 'Anil', '225001', 'Barabanki', 'hi', 'SKU-001,SKU-002')"
        )
        recompute_clusters(conn, run_id=run1_id, band_pct=1.5)
        sync_retailer_clusters(conn)

        # First handover & agent resolves it
        h1 = process_inbound_message(conn, "919800000098", "Agent se baat karein", wa_message_id="m2-1")
        send_agent_reply(conn, h1["handover"]["agent_id"], "RET-U2", "Ji bataiye", resolve_handover=True)

        # Retailer now chats with bot about Urea (SKU-002) then asks for agent again
        process_inbound_message(conn, "919800000098", "Urea ka rate", wa_message_id="m2-2")
        h2 = process_inbound_message(conn, "919800000098", "3", wa_message_id="m2-3")

        console = get_agent_console_data(conn, agent_id=h2["handover"]["agent_id"])
        item = next(q for q in console["queue"] if q["retailer_id"] == "RET-U2")
        assert item["unread_count"] == 1
        assert item["live_prices"][0]["sku_id"] == "SKU-002"
