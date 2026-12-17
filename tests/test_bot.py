"""Tests for M4: WhatsApp Annexure A onboarding, rate query, order, and webhook parsing."""

from app.bot import parse_whatsapp_webhook_payload, process_inbound_message
from app.clustering import recompute_clusters
from app.db import db_session
from tests.conftest import seed_initial_prices


def test_webhook_parsers_support_meta_twilio_and_simulator():
    meta_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {"from": "919876543210", "id": "wamid.123", "type": "text", "text": {"body": "DAP ka rate"}}
                            ]
                        }
                    }
                ]
            }
        ]
    }
    parsed = parse_whatsapp_webhook_payload(meta_payload)
    assert len(parsed) == 1
    assert parsed[0]["from_phone"] == "919876543210"
    assert parsed[0]["body"] == "DAP ka rate"

    twilio_payload = {"From": "whatsapp:+919876543211", "Body": "Namaste", "MessageSid": "SM999"}
    parsed_t = parse_whatsapp_webhook_payload(twilio_payload)
    assert parsed_t[0]["from_phone"] == "919876543211"


def test_annexure_a_onboarding_rate_query_and_order_flow(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        recompute_clusters(conn, run_id=run1_id, band_pct=2.5)
        phone = "919900112233"

        r1 = process_inbound_message(conn, phone, "Namaste", wa_message_id="m1")
        assert "1. Hindi 2. English" in r1["outbound"]["body"]

        r2 = process_inbound_message(conn, phone, "1", wa_message_id="m2")
        assert "dukaan ka naam" in r2["outbound"]["body"].lower()

        r3 = process_inbound_message(conn, phone, "Sharma Khad Bhandar", wa_message_id="m3")
        assert "pin code" in r3["outbound"]["body"].lower()

        r4 = process_inbound_message(conn, phone, "225001", wa_message_id="m4")
        assert r4["state"] == "bot"
        assert "Barabanki" in r4["outbound"]["body"]

        # Rate query
        r5 = process_inbound_message(conn, phone, "DAP ka rate", wa_message_id="m5")
        body5 = r5["outbound"]["body"]
        assert "DAP 50kg - Rs. 1,345/bag" in body5
        assert "1. Order karein 2. Aur products 3. Agent se baat karein" in body5

        # Order flow
        r6 = process_inbound_message(conn, phone, "1", wa_message_id="m6")
        assert r6["outbound"]["body"] == "Kitne bag?"

        r7 = process_inbound_message(conn, phone, "20", wa_message_id="m7")
        assert "Cart: DAP 50kg x 20 = Rs. 26,900. 1. Confirm 2. Edit 3. Cancel" == r7["outbound"]["body"]

        r8 = process_inbound_message(conn, phone, "1", wa_message_id="m8")
        assert "Order #GRM-" in r8["outbound"]["body"]
        assert r8["order"] is not None

        r9 = process_inbound_message(conn, phone, "status", wa_message_id="m9")
        assert "DAP 50kg x 20" in r9["outbound"]["body"]

        # Duplicate wa_message_id is ignored
        dup = process_inbound_message(conn, phone, "status", wa_message_id="m9")
        assert dup["duplicate"] is True


def test_invalid_inputs_and_duplicates_have_no_dead_ends(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        recompute_clusters(conn, run_id=run1_id, band_pct=1.5)
        phone = "919911223344"

        # Invalid language choice -> re-prompts, then accepts 1
        process_inbound_message(conn, phone, "Namaste", wa_message_id="inv-1")
        bad_lang = process_inbound_message(conn, phone, "9", wa_message_id="inv-2")
        assert bad_lang["state"] == "onboarding_lang"
        assert "1. Hindi 2. English" in bad_lang["outbound"]["body"]
        process_inbound_message(conn, phone, "1", wa_message_id="inv-3")

        # Invalid short shop name -> re-prompts, then accepts valid name
        bad_shop = process_inbound_message(conn, phone, "A", wa_message_id="inv-4")
        assert bad_shop["state"] == "onboarding_shop"
        process_inbound_message(conn, phone, "Verma Agro", wa_message_id="inv-5")

        # Invalid pin -> re-prompts, then accepts 226001 (Lucknow)
        bad_pin = process_inbound_message(conn, phone, "1234", wa_message_id="inv-6")
        assert bad_pin["state"] == "onboarding_pin"
        good_pin = process_inbound_message(conn, phone, "226001", wa_message_id="inv-7")
        assert good_pin["state"] == "bot"
        assert "Lucknow" in good_pin["outbound"]["body"]

        # Greeting after onboarding stays in bot with menu (no accidental handover)
        greet = process_inbound_message(conn, phone, "Namaste", wa_message_id="inv-8")
        assert greet["state"] == "bot"
        assert "1. Aur products" in greet["outbound"]["body"]

        # Open product menu, try invalid number 9 -> stays helpful without dead end, then pick 1
        process_inbound_message(conn, phone, "1", wa_message_id="inv-9")
        bad_menu = process_inbound_message(conn, phone, "9", wa_message_id="inv-10")
        assert bad_menu["state"] == "bot"
        assert "1 se" in bad_menu["outbound"]["body"]
        picked = process_inbound_message(conn, phone, "1", wa_message_id="inv-11")
        assert "1. Order karein" in picked["outbound"]["body"]

        # Order flow: invalid qty -> re-prompts, edit qty, invalid confirm -> re-prompts, cancel -> back to bot
        process_inbound_message(conn, phone, "1", wa_message_id="inv-12")
        bad_qty = process_inbound_message(conn, phone, "bahut", wa_message_id="inv-13")
        assert bad_qty["state"] == "awaiting_qty"
        cart = process_inbound_message(conn, phone, "10", wa_message_id="inv-14")
        assert cart["state"] == "awaiting_confirm"
        bad_conf = process_inbound_message(conn, phone, "maybe", wa_message_id="inv-15")
        assert bad_conf["state"] == "awaiting_confirm"
        assert "1. Confirm 2. Edit 3. Cancel" in bad_conf["outbound"]["body"]
        edit = process_inbound_message(conn, phone, "2", wa_message_id="inv-16")
        assert edit["state"] == "awaiting_qty"
        cancel = process_inbound_message(conn, phone, "0", wa_message_id="inv-17")
        assert cancel["state"] == "bot"


def test_agent_escape_works_during_order_flow(db_path):
    run1_id = seed_initial_prices(db_path)
    with db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus) "
            "VALUES ('RET-E1', '919800000088', 'Gupta Agro', 'Gupta', '225001', 'Barabanki', 'hi', 'SKU-001')"
        )
        recompute_clusters(conn, run_id=run1_id, band_pct=1.5)
        process_inbound_message(conn, "919800000088", "DAP ka rate", wa_message_id="esc-1")
        process_inbound_message(conn, "919800000088", "1", wa_message_id="esc-2")  # awaiting_qty
        escaped = process_inbound_message(conn, "919800000088", "agent se baat karni hai", wa_message_id="esc-3")
        assert escaped["state"] == "human_handover"
        assert "jod rahe hain" in escaped["outbound"]["body"]
