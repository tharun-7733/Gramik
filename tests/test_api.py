"""End-to-end API and WebSocket tests for the complete Gramik workflow."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_test_app(tmp_path):
    settings = Settings(
        database_path=tmp_path / "e2e.db",
        price_run_interval_seconds=0,
        cluster_band_pct=1.5,
        alert_threshold_pct=1.0,
        max_agent_active_chats=5,
        whatsapp_verify_token="test-verify-secret",
        whatsapp_provider="simulator",
        whatsapp_api_token="",
        whatsapp_phone_number_id="",
        app_host="127.0.0.1",
        app_port=8000,
    )
    return create_app(settings)


def test_full_end_to_end_flow_with_websocket(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        # 1. Health & seed verification
        health = client.get("/health")
        assert health.status_code == 200
        counts = health.json()["counts"]
        assert counts["products"] >= 25
        assert counts["locations"] == 4
        assert counts["retailers"] == 100
        assert counts["agents"] == 3
        assert counts["price_runs"] >= 24

        # 2. Webhook verification
        verify = client.get(
            "/webhook/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "test-verify-secret",
                "hub.challenge": "12345",
            },
        )
        assert verify.status_code == 200
        assert verify.text == "12345"

        bad_verify = client.get(
            "/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"},
        )
        assert bad_verify.status_code == 403

        # 3. WebSocket live updates + full flow
        with client.websocket_connect("/ws") as ws:
            ws.send_text("ping")
            assert ws.receive_json()["event"] == "pong"

            # Onboard a retailer in Barabanki and query DAP so they subscribe to Barabanki DAP cluster
            phone = "919988776655"
            for idx, text in enumerate(["Namaste", "1", "Tiwari Krishi Kendra", "225001", "DAP ka rate"]):
                resp = client.post(
                    "/webhook/whatsapp",
                    json={"from_phone": phone, "body": text, "wa_message_id": f"e2e-onb-{idx}"},
                )
                assert resp.status_code == 200
                ev = ws.receive_json()
                assert ev["event"] == "message_added"

            # Trigger a custom price run jumping Barabanki DAP by +5% -> should alert our retailer!
            clusters_resp = client.get("/api/clusters").json()["clusters"]
            dap_bbk = next(
                m["price"]
                for c in clusters_resp
                if c["sku_id"] == "SKU-001"
                for m in c["members"]
                if m["location_id"] == "BBK-DS1"
            )
            custom_rows = [
                {"sku_id": m_sku, "location_id": m["location_id"], "price": m["price"]}
                for c in clusters_resp
                for m_sku in [c["sku_id"]]
                for m in c["members"]
            ]
            for r in custom_rows:
                if r["sku_id"] == "SKU-001" and r["location_id"] == "BBK-DS1":
                    r["price"] = round(dap_bbk * 1.05)

            run_resp = client.post(
                "/api/price-runs/trigger",
                json={"run_key": "e2e-jump-1", "prices": custom_rows},
            )
            assert run_resp.status_code == 200
            run_data = run_resp.json()
            assert run_data["duplicate"] is False
            alerted_phones = {a["retailer_phone"] for a in run_data["alerts"]}
            assert phone in alerted_phones

            ev_run = ws.receive_json()
            assert ev_run["event"] == "price_run_completed"

            # Retailer chooses "2. Agent se baat karein" after receiving the price alert
            handover_resp = client.post(
                "/webhook/whatsapp",
                json={"from_phone": phone, "body": "2", "wa_message_id": "e2e-handover-1"},
            )
            assert handover_resp.status_code == 200
            result = handover_resp.json()["results"][0]
            assert result["state"] == "human_handover"
            assigned_agent_id = result["handover"]["agent_id"]

            # Agent sees retailer in queue with live prices & replies from console
            console = client.get("/api/agent/console", params={"agent_id": assigned_agent_id}).json()
            waiting_phones = {q["phone"] for q in console["queue"]}
            assert phone in waiting_phones
            ret_entry = next(q for q in console["queue"] if q["phone"] == phone)
            assert len(ret_entry["live_prices"]) >= 1

            reply_resp = client.post(
                "/api/agent/reply",
                json={
                    "agent_id": assigned_agent_id,
                    "retailer_id": ret_entry["retailer_id"],
                    "text": "Namaste Tiwari ji, aaj DAP Rs. 1,410 milega.",
                },
            )
            assert reply_resp.status_code == 200

            # Verify reply appears in WhatsApp message transcript
            chat = client.get(f"/api/retailers/{phone}/messages").json()
            bodies = [m["body"] for m in chat["messages"]]
            assert any("Rate update -" in b for b in bodies)
            assert any("jod rahe hain" in b for b in bodies)
            assert any("Agent (" in b and "Tiwari ji" in b for b in bodies)


def test_static_frontend_assets_are_served(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        index = client.get("/")
        assert index.status_code == 200
        assert "Gramik Price Clusters" in index.text

        css = client.get("/styles.css")
        assert css.status_code == 200
        assert "360" in css.text or "min-width: 760px" in css.text

        js = client.get("/app.js")
        assert js.status_code == 200
        assert "connectWebSocket" in js.text


def test_repeated_price_cycle_creates_no_duplicates(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        before_runs = client.get("/health").json()["counts"]["price_runs"]
        first = client.post(
            "/api/price-runs/trigger",
            json={"run_key": "idempotent-run-key", "shock_skus": 2},
        )
        assert first.status_code == 200
        assert first.json()["duplicate"] is False

        second = client.post(
            "/api/price-runs/trigger",
            json={"run_key": "idempotent-run-key", "shock_skus": 2},
        )
        assert second.status_code == 200
        assert second.json()["duplicate"] is True

        after_runs = client.get("/health").json()["counts"]["price_runs"]
        assert after_runs == before_runs + 1


def test_meta_webhook_format_and_status_callback_and_ui_features(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        # 1. Meta status-only callback returns 200 ok with processed=0
        status_cb = client.post(
            "/webhook/whatsapp",
            json={
                "object": "whatsapp_business_account",
                "entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}]}}]}],
            },
        )
        assert status_cb.status_code == 200
        assert status_cb.json()["processed"] == 0

        # 2. Full Meta Cloud API inbound message + duplicate retry
        meta_msg = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "gramik-wa",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "messages": [
                                    {
                                        "from": "919810000001",
                                        "id": "wamid.meta.dup.1",
                                        "timestamp": "1766000000",
                                        "type": "text",
                                        "text": {"body": "DAP ka rate"},
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        r1 = client.post("/webhook/whatsapp", json=meta_msg)
        assert r1.status_code == 200
        assert r1.json()["results"][0]["duplicate"] is False
        assert "DAP 50kg" in r1.json()["results"][0]["outbound"]["body"]

        r2 = client.post("/webhook/whatsapp", json=meta_msg)
        assert r2.status_code == 200
        assert r2.json()["results"][0]["duplicate"] is True

        # 3. Verify simulator JS includes Meta webhook builder, typing indicator, quick replies & switcher
        js = client.get("/app.js").text
        for symbol in (
            "buildMetaWebhookPayload",
            "showTypingIndicator",
            "extractNumberedQuickReplies",
            "waRetailerQuickSelect",
            "scrollChatToBottom",
        ):
            assert symbol in js


def test_three_panel_console_assets_and_live_ws_agent_updates(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        html = client.get("/").text
        assert "agent-three-panels" in html
        assert "1. Waiting Queue" in html
        assert "3. Cluster Prices &amp; 24h Trend" in html

        js = client.get("/app.js").text
        components_js = client.get("/components.js").text
        assert "unread-badge" in (js + components_js)
        assert "formatWaitDuration" in js

        with client.websocket_connect("/ws") as ws:
            # Retailer RET-002 triggers handover -> WS broadcasts message_added + agent_queue_updated
            resp = client.post(
                "/webhook/whatsapp",
                json={"from_phone": "919810000001", "body": "Agent se baat karein", "wa_message_id": "ws-3p-1"},
            )
            assert resp.status_code == 200
            ev1 = ws.receive_json()
            ev2 = ws.receive_json()
            assert {ev1["event"], ev2["event"]} == {"message_added", "agent_queue_updated"}


def test_dashboard_controls_filters_indicators_and_polish_assets(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        html = client.get("/").text
        assert "Run price update" in html
        assert "clusterDistrictChips" in html
        assert "collapsible-panel" in html
        assert "toastContainer" in html

        css = client.get("/styles.css").text
        assert "focus-visible" in css
        assert ".price-dir.up" in css
        assert ".price-dir.down" in css

        js = client.get("/app.js").text
        assert "renderPriceDirectionBadge" in js
        assert "showToast" in js
        assert "ArrowRight" in js

        # Verify district & search filtering on /api/clusters
        filtered = client.get("/api/clusters", params={"district": "Lucknow", "search": "DAP"}).json()["clusters"]
        assert len(filtered) >= 1
        assert all(any(m["district"] == "Lucknow" for m in c["members"]) for c in filtered)


def test_demo_walkthrough_split_view_and_alert_phone_link(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        html = client.get("/").text
        for elem_id in ("demoGuideBar", "btnDemoStep1", "btnDemoStep4", "waHelperHint"):
            assert elem_id in html

        js = client.get("/app.js").text
        assert "formatConvStateLabel" in js

        # Trigger a run and confirm alert_logs include retailer_phone for click-to-open chat
        client.post("/api/price-runs/trigger", json={"shock_skus": 6})
        runs = client.get("/api/price-runs").json()
        if runs["alert_logs"]:
            assert "retailer_phone" in runs["alert_logs"][0]


def test_newly_onboarded_retailer_appears_in_retailers_list_above_limit_100(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        new_phone = "919977665544"
        client.post(
            "/webhook/whatsapp",
            json={"from_phone": new_phone, "body": "Namaste", "wa_message_id": "new-101"},
        )
        retailers = client.get("/api/retailers").json()["retailers"]
        phones = {r["phone"] for r in retailers}
        assert new_phone in phones


def test_users_mapping_and_m1_m6_status_strip(tmp_path):
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        counts = client.get("/health").json()["counts"]
        for key in ("change_logs", "orders", "alerts_sent", "messages"):
            assert key in counts

        html = client.get("/").text
        assert "Retailer (WhatsApp)" in html
        assert "Human Agent" in html
        assert "System (M1–M6)" in html
        assert "m1m6Grid" in html
        assert "btnPanelOwnedClusters" in html
