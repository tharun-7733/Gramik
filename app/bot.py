"""M4: WhatsApp webhook parser and Annexure A Hinglish/English bot state machine."""

from datetime import datetime, timezone
import re
import sqlite3
from typing import Any
import uuid

from app.alerts import format_display_time
from app.clustering import format_inr, sync_retailer_clusters
from app.pricing import utc_now_iso
from app.routing import (
    get_or_create_conversation,
    handover_to_agent,
    save_message,
    update_conversation,
)

PIN_PREFIX_TO_DISTRICT = {
    "225": "Barabanki",
    "226": "Lucknow",
    "261": "Sitapur",
    "241": "Hardoi",
}

FILLER_WORDS = {
    "ka", "ki", "ke", "rate", "rates", "price", "prices", "bhav", "daam", "dam",
    "kya", "hai", "hain", "aaj", "today", "batao", "btao", "bataye", "bhejo",
    "kitna", "kitne", "chahiye", "milega", "mil", "sakta", "please", "pls", "ji",
    "sir", "bhaiya", "check", "show", "give", "me", "for", "of", "the", "what", "is",
}


def normalize_phone(raw_phone: str) -> str:
    """Normalize phone strings (including Twilio 'whatsapp:+91...') to digits."""
    digits = re.sub(r"\D", "", raw_phone or "")
    if len(digits) == 10:
        return "91" + digits
    return digits


def parse_whatsapp_webhook_payload(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Extract normalized inbound messages from Simulator, Meta Cloud API, or Twilio payloads."""
    messages: list[dict[str, str]] = []

    # 1. Meta WhatsApp Cloud API format
    if "entry" in payload and isinstance(payload["entry"], list):
        for entry in payload["entry"]:
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    body = ""
                    if msg.get("type") == "text" or "text" in msg:
                        body = msg.get("text", {}).get("body", "")
                    elif "button" in msg:
                        body = msg.get("button", {}).get("text", "")
                    elif msg.get("type") == "interactive" or "interactive" in msg:
                        inter = msg.get("interactive", {})
                        reply_obj = inter.get("button_reply") or inter.get("list_reply") or {}
                        body = reply_obj.get("id") or reply_obj.get("title") or ""

                    raw_ts = str(msg.get("timestamp") or "").strip()
                    if raw_ts.isdigit():
                        ts_iso = datetime.fromtimestamp(int(raw_ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    else:
                        ts_iso = raw_ts or utc_now_iso()

                    if body:
                        messages.append(
                            {
                                "from_phone": normalize_phone(msg.get("from", "")),
                                "body": body.strip(),
                                "wa_message_id": msg.get("id") or f"meta-{uuid.uuid4().hex[:14]}",
                                "timestamp": ts_iso,
                            }
                        )
        return messages

    # 2. Twilio WhatsApp format
    if "From" in payload and "Body" in payload:
        messages.append(
            {
                "from_phone": normalize_phone(str(payload.get("From", ""))),
                "body": str(payload.get("Body", "")).strip(),
                "wa_message_id": str(payload.get("MessageSid") or f"twilio-{uuid.uuid4().hex[:12]}"),
                "timestamp": utc_now_iso(),
            }
        )
        return messages

    # 3. Direct simulator / standard JSON format
    if "from_phone" in payload and "body" in payload:
        messages.append(
            {
                "from_phone": normalize_phone(str(payload["from_phone"])),
                "body": str(payload["body"]).strip(),
                "wa_message_id": str(payload.get("wa_message_id") or f"sim-{uuid.uuid4().hex[:14]}"),
                "timestamp": str(payload.get("timestamp") or utc_now_iso()),
            }
        )
    return messages


def _find_or_create_retailer(conn: sqlite3.Connection, phone: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM retailer WHERE phone = ?", (phone,)).fetchone()
    if row:
        return dict(row)

    count = conn.execute("SELECT COUNT(*) AS cnt FROM retailer").fetchone()["cnt"]
    ret_id = f"RET-{count + 1:03d}"
    while conn.execute("SELECT 1 FROM retailer WHERE id = ?", (ret_id,)).fetchone():
        count += 1
        ret_id = f"RET-{count + 1:03d}"

    conn.execute(
        """
        INSERT INTO retailer (id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus)
        VALUES (?, ?, NULL, NULL, NULL, NULL, 'hi', '')
        """,
        (ret_id, phone),
    )
    row = conn.execute("SELECT * FROM retailer WHERE id = ?", (ret_id,)).fetchone()
    return dict(row)


def _match_product(conn: sqlite3.Connection, query: str) -> dict[str, Any] | None:
    """Match Hindi, Hinglish, or English product names and aliases cleanly."""
    clean = re.sub(r"[^\w\s\u0900-\u097F]", " ", query.lower()).strip()
    if not clean:
        return None

    tokens = [t for t in clean.split() if t not in FILLER_WORDS]
    search_phrase = " ".join(tokens) if tokens else clean
    if not search_phrase or len(search_phrase) < 2:
        return None

    products = [dict(r) for r in conn.execute("SELECT * FROM product ORDER BY id").fetchall()]
    best_score = 0.0
    best_product: dict[str, Any] | None = None

    for prod in products:
        aliases = [a.strip().lower() for a in prod["aliases"].split(",") if a.strip()]
        name_lower = prod["name"].lower()
        brand_lower = prod["brand"].lower()
        candidates = [name_lower] + aliases + [f"{brand_lower} {name_lower}"]

        score = 0.0
        for cand in candidates:
            if search_phrase == cand:
                score = max(score, 100.0)
            elif len(search_phrase) >= 2 and search_phrase in cand:
                score = max(score, 70.0 + len(search_phrase))
            elif len(cand) >= 2 and cand in search_phrase:
                score = max(score, 65.0 + len(cand))
            else:
                cand_tokens = set(cand.split())
                overlap = set(tokens) & cand_tokens
                if overlap:
                    score = max(score, 30.0 * len(overlap))

        if score > best_score:
            best_score = score
            best_product = prod

    return best_product if best_score >= 30.0 else None


def _get_retailer_price(
    conn: sqlite3.Connection,
    sku_id: str,
    district: str | None,
) -> dict[str, Any] | None:
    if district:
        row = conn.execute(
            """
            SELECT pc.price, pc.updated_at, pc.location_id, l.district, p.stock_status
            FROM price_current pc
            JOIN location l ON l.id = pc.location_id
            JOIN product p ON p.id = pc.sku_id
            WHERE pc.sku_id = ? AND l.district = ?
            LIMIT 1
            """,
            (sku_id, district),
        ).fetchone()
        if row:
            return dict(row)

    row = conn.execute(
        """
        SELECT pc.price, pc.updated_at, pc.location_id, l.district, p.stock_status
        FROM price_current pc
        JOIN location l ON l.id = pc.location_id
        JOIN product p ON p.id = pc.sku_id
        WHERE pc.sku_id = ?
        ORDER BY pc.price ASC
        LIMIT 1
        """,
        (sku_id,),
    ).fetchone()
    return dict(row) if row else None


def _record_preferred_sku(conn: sqlite3.Connection, retailer: dict[str, Any], sku_id: str) -> None:
    existing = [s.strip() for s in (retailer.get("preferred_skus") or "").split(",") if s.strip()]
    if sku_id not in existing:
        existing.append(sku_id)
        updated = ",".join(existing)
        conn.execute(
            "UPDATE retailer SET preferred_skus = ? WHERE id = ?",
            (updated, retailer["id"]),
        )
        retailer["preferred_skus"] = updated
        sync_retailer_clusters(conn)


def _format_rate_reply(
    product: dict[str, Any],
    price_info: dict[str, Any],
    lang: str,
) -> str:
    time_str = format_display_time(price_info["updated_at"])
    price_str = format_inr(price_info["price"])
    if lang == "en":
        return (
            f"{product['name']} - {price_str}/{product['unit']} - Stock: {price_info['stock_status']}\n"
            f"Rate updated: {time_str}\n"
            "1. Place order 2. More products 3. Talk to agent"
        )
    return (
        f"{product['name']} - {price_str}/{product['unit']} - Stock: {price_info['stock_status']}\n"
        f"Rate updated: {time_str}\n"
        "1. Order karein 2. Aur products 3. Agent se baat karein"
    )


def _format_product_menu(
    conn: sqlite3.Connection,
    district: str | None,
    lang: str,
) -> tuple[str, list[str]]:
    rows = conn.execute(
        """
        SELECT p.id, p.name, p.unit, pc.price
        FROM product p
        JOIN price_current pc ON pc.sku_id = p.id
        JOIN location l ON l.id = pc.location_id
        WHERE (? IS NULL OR l.district = ?)
        GROUP BY p.id
        ORDER BY p.id
        LIMIT 5
        """,
        (district, district),
    ).fetchall()
    lines = ["Aaj ke mukhya products:" if lang != "en" else "Today's top products:"]
    sku_ids: list[str] = []
    for idx, r in enumerate(rows, start=1):
        sku_ids.append(r["id"])
        lines.append(f"{idx}. {r['name']} - {format_inr(r['price'])}/{r['unit']}")
    lines.append(
        "Number chunein ya product ka naam likhein."
        if lang != "en"
        else "Reply with a number or type a product name."
    )
    return "\n".join(lines), sku_ids


def _format_latest_order_status(conn: sqlite3.Connection, retailer_id: str, lang: str) -> str:
    row = conn.execute(
        """
        SELECT o.order_id, o.status, o.total, o.created_at, p.name AS sku_name, oi.qty
        FROM orders o
        JOIN order_item oi ON oi.order_id = o.order_id
        JOIN product p ON p.id = oi.sku_id
        WHERE o.retailer_id = ?
        ORDER BY o.id DESC
        LIMIT 1
        """,
        (retailer_id,),
    ).fetchone()
    if not row:
        return (
            "Abhi koi order nahi hai. Rate dekhne ke liye product ka naam likhein."
            if lang != "en"
            else "No orders placed yet. Type a product name to check rates."
        )
    if lang == "en":
        return (
            f"Order #{row['order_id']}: {row['sku_name']} x {row['qty']} = {format_inr(row['total'])}\n"
            f"Status: {row['status']}\n"
            "Type a product name for more rates."
        )
    return (
        f"Order #{row['order_id']}: {row['sku_name']} x {row['qty']} = {format_inr(row['total'])}\n"
        f"Status: {row['status']}\n"
        "Naya rate dekhne ke liye product ka naam likhein."
    )


def _create_order(
    conn: sqlite3.Connection,
    retailer_id: str,
    sku_id: str,
    location_id: str | None,
    qty: int,
    unit_price: float,
) -> dict[str, Any]:
    total = round(qty * unit_price, 2)
    ts = utc_now_iso()
    last_id = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM orders").fetchone()["m"]
    order_code = f"GRM-{1024 + int(last_id)}"
    conn.execute(
        """
        INSERT INTO orders (order_id, retailer_id, status, total, created_at)
        VALUES (?, ?, 'placed', ?, ?)
        """,
        (order_code, retailer_id, total, ts),
    )
    conn.execute(
        """
        INSERT INTO order_item (order_id, sku_id, location_id, qty, unit_price)
        VALUES (?, ?, ?, ?, ?)
        """,
        (order_code, sku_id, location_id, qty, unit_price),
    )
    return {"order_id": order_code, "total": total, "status": "placed", "created_at": ts}


def _wants_human_agent(text_lower: str) -> bool:
    keywords = (
        "agent", "human", "person", "baat", "madad", "help",
        "call", "sahab", "support", "executive", "sales",
    )
    return any(k in text_lower for k in keywords)


def process_inbound_message(
    conn: sqlite3.Connection,
    from_phone: str,
    body: str,
    wa_message_id: str | None = None,
    timestamp: str | None = None,
    max_agent_active_chats: int = 5,
) -> dict[str, Any]:
    """Process one inbound WhatsApp message and return the bot/routing outcome."""
    phone = normalize_phone(from_phone)
    text = (body or "").strip()
    if not phone or not text:
        raise ValueError("Both from_phone and body are required")

    retailer = _find_or_create_retailer(conn, phone)
    default_state = "bot" if retailer.get("shop_name") and retailer.get("pin_code") else "onboarding_lang"
    conv = get_or_create_conversation(conn, retailer["id"], default_state=default_state)

    inbound_msg = save_message(
        conn,
        conversation_id=conv["id"],
        retailer_id=retailer["id"],
        state=conv["state"],
        direction="inbound",
        sender_type="retailer",
        body=text,
        wa_message_id=wa_message_id,
        agent_id=conv["agent_id"],
        timestamp=timestamp,
    )
    if inbound_msg is None:
        return {
            "duplicate": True,
            "retailer_id": retailer["id"],
            "state": conv["state"],
            "inbound": None,
            "outbound": None,
        }

    state = conv["state"]
    ctx = dict(conv["context"])
    lang = retailer.get("language") or "hi"
    lower = text.lower().strip()

    reply_text: str | None = None
    next_state = state
    next_agent_id = conv["agent_id"]
    handover_info: dict[str, Any] | None = None
    order_created: dict[str, Any] | None = None

    # 1. Onboarding: Language selection
    if state == "onboarding_lang":
        if not ctx.get("prompted_lang"):
            ctx["prompted_lang"] = True
            reply_text = "Gramik mein swagat hai! Language chunein: 1. Hindi 2. English"
        elif lower in {"1", "hindi", "hi"}:
            lang = "hi"
            conn.execute("UPDATE retailer SET language = 'hi' WHERE id = ?", (retailer["id"],))
            next_state = "onboarding_shop"
            reply_text = "Apni dukaan ka naam bhejein."
        elif lower in {"2", "english", "en"}:
            lang = "en"
            conn.execute("UPDATE retailer SET language = 'en' WHERE id = ?", (retailer["id"],))
            next_state = "onboarding_shop"
            reply_text = "Please send your shop name."
        else:
            reply_text = "Gramik mein swagat hai! Language chunein: 1. Hindi 2. English"

    # 2. Onboarding: Shop name
    elif state == "onboarding_shop":
        if len(text) < 2:
            reply_text = (
                "Kripya apni dukaan ka sahi naam bhejein."
                if lang != "en"
                else "Please send a valid shop name."
            )
        else:
            conn.execute(
                "UPDATE retailer SET shop_name = ?, owner_name = COALESCE(owner_name, ?) WHERE id = ?",
                (text, text.split()[0], retailer["id"]),
            )
            next_state = "onboarding_pin"
            reply_text = "Pin code bhejein." if lang != "en" else "Please send your 6-digit pin code."

    # 3. Onboarding: Pin code -> District mapping
    elif state == "onboarding_pin":
        pin_match = re.search(r"\b(\d{6})\b", text)
        if not pin_match:
            reply_text = (
                "Kripya 6 ank ka pin code bhejein (jaise: 225001)."
                if lang != "en"
                else "Please send a valid 6-digit pin code (e.g. 225001)."
            )
        else:
            pin = pin_match.group(1)
            district = PIN_PREFIX_TO_DISTRICT.get(pin[:3], "Barabanki")
            conn.execute(
                "UPDATE retailer SET pin_code = ?, district = ? WHERE id = ?",
                (pin, district, retailer["id"]),
            )
            retailer["pin_code"] = pin
            retailer["district"] = district
            sync_retailer_clusters(conn)
            next_state = "bot"
            if lang == "en":
                reply_text = (
                    f"Onboarding complete! {retailer['shop_name']} ({district}) is ready.\n"
                    "Send a product name (e.g. DAP rate) or choose:\n"
                    "1. View products 2. Talk to agent"
                )
            else:
                reply_text = (
                    f"Registration poora hua! {retailer['shop_name']} ({district}) jud gaya.\n"
                    "Rate ke liye product ka naam likhein (jaise: DAP ka rate) ya chunein:\n"
                    "1. Aur products 2. Agent se baat karein"
                )

    # 4. Human handover active state
    elif state == "human_handover":
        if lower in {"bot", "menu", "0", "back"}:
            next_state = "bot"
            next_agent_id = None
            reply_text = (
                "Aap bot menu mein wapas aa gaye hain. Product ka naam likhein (jaise: DAP ka rate)."
                if lang != "en"
                else "You are back in the bot menu. Type a product name (e.g. DAP rate)."
            )
        else:
            # Stay in human handover so the agent responds directly from console
            reply_text = None

    # 5. Order quantity input (Annexure A2)
    elif state == "awaiting_qty":
        if _wants_human_agent(lower):
            ctx.pop("pending_qty", None)
            ctx.pop("pending_total", None)
            handover_info = handover_to_agent(
                conn,
                retailer_id=retailer["id"],
                sku_id=ctx.get("active_sku_id"),
                max_active_chats=max_agent_active_chats,
                reason="order_qty_agent_escape",
            )
            next_state = "human_handover"
            next_agent_id = handover_info["agent_id"]
            reply_text = (
                f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                if lang != "en"
                else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
            )
        elif lower in {"0", "cancel", "nahi", "back", "ruk"}:
            next_state = "bot"
            reply_text = (
                "Order cancel ho gaya. Naya rate dekhne ke liye product ka naam likhein."
                if lang != "en"
                else "Order cancelled. Type a product name to check rates."
            )
        else:
            qty_match = re.search(r"\b(\d+)\b", text)
            qty = int(qty_match.group(1)) if qty_match else 0
            if qty <= 0 or qty > 10000:
                reply_text = (
                    "Kripya sahi sankhya bhejein (jaise: 20). Cancel ke liye 0 likhein."
                    if lang != "en"
                    else "Please enter a valid quantity (e.g. 20). Send 0 to cancel."
                )
            else:
                unit_price = float(ctx.get("active_unit_price", 0))
                sku_name = ctx.get("active_sku_name", "Product")
                total = qty * unit_price
                ctx["pending_qty"] = qty
                ctx["pending_total"] = total
                next_state = "awaiting_confirm"
                reply_text = f"Cart: {sku_name} x {qty} = {format_inr(total)}. 1. Confirm 2. Edit 3. Cancel"

    # 6. Order confirmation (Annexure A2)
    elif state == "awaiting_confirm":
        if _wants_human_agent(lower):
            ctx.pop("pending_qty", None)
            ctx.pop("pending_total", None)
            handover_info = handover_to_agent(
                conn,
                retailer_id=retailer["id"],
                sku_id=ctx.get("active_sku_id"),
                max_active_chats=max_agent_active_chats,
                reason="order_confirm_agent_escape",
            )
            next_state = "human_handover"
            next_agent_id = handover_info["agent_id"]
            reply_text = (
                f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                if lang != "en"
                else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
            )
        elif lower in {"1", "confirm", "haan", "ha", "yes", "ok"}:
            order_created = _create_order(
                conn,
                retailer_id=retailer["id"],
                sku_id=ctx["active_sku_id"],
                location_id=ctx.get("active_location_id"),
                qty=int(ctx["pending_qty"]),
                unit_price=float(ctx["active_unit_price"]),
            )
            ctx.pop("pending_qty", None)
            ctx.pop("pending_total", None)
            next_state = "bot"
            if lang == "en":
                reply_text = f"Order #{order_created['order_id']} placed. Type 'status' to check order status."
            else:
                reply_text = f"Order #{order_created['order_id']} place ho gaya. Status ke liye 'status' likhein."
        elif lower in {"2", "edit", "change"}:
            next_state = "awaiting_qty"
            unit = ctx.get("active_unit", "bag")
            reply_text = (
                f"Kitne {unit}?"
                if lang != "en"
                else f"How many {unit}s?"
            )
        elif lower in {"3", "cancel", "nahi", "no"}:
            ctx.pop("pending_qty", None)
            ctx.pop("pending_total", None)
            next_state = "bot"
            reply_text = (
                "Order cancel ho gaya. Naya rate dekhne ke liye product ka naam likhein."
                if lang != "en"
                else "Order cancelled. Type a product name to check rates."
            )
        else:
            sku_name = ctx.get("active_sku_name", "Product")
            qty = int(ctx.get("pending_qty", 1))
            total = float(ctx.get("pending_total", 0))
            reply_text = f"Cart: {sku_name} x {qty} = {format_inr(total)}. 1. Confirm 2. Edit 3. Cancel"

    # 7. Main bot state
    else:
        greetings = {"namaste", "namaskar", "hi", "hello", "hey", "menu", "start", "ram ram"}
        if lower in greetings:
            ctx.pop("awaiting_alert_reply", None)
            ctx.pop("last_menu", None)
            ctx.pop("active_sku_id", None)
            shop = retailer.get("shop_name") or "Retailer"
            if lang == "en":
                reply_text = (
                    f"Namaste {shop}! Type a product name (e.g. DAP rate) or choose:\n"
                    "1. View products 2. Talk to agent"
                )
            else:
                reply_text = (
                    f"Namaste {shop}! Product ka naam likhein (jaise: DAP ka rate) ya chunein:\n"
                    "1. Aur products 2. Agent se baat karein"
                )

        elif lower in {"status", "order status", "orders"}:
            reply_text = _format_latest_order_status(conn, retailer["id"], lang)

        elif _wants_human_agent(lower):
            ctx.pop("awaiting_alert_reply", None)
            handover_info = handover_to_agent(
                conn,
                retailer_id=retailer["id"],
                max_active_chats=max_agent_active_chats,
                reason="retailer_requested_agent",
            )
            next_state = "human_handover"
            next_agent_id = handover_info["agent_id"]
            reply_text = (
                f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                if lang != "en"
                else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
            )

        elif ctx.get("last_menu") == "product_list" and lower.isdigit():
            menu_skus = ctx.get("menu_skus", [])
            choice = int(lower)
            if 1 <= choice <= len(menu_skus):
                ctx.pop("last_menu", None)
                prod = dict(
                    conn.execute("SELECT * FROM product WHERE id = ?", (menu_skus[choice - 1],)).fetchone()
                )
                price_info = _get_retailer_price(conn, prod["id"], retailer.get("district"))
                if price_info:
                    _record_preferred_sku(conn, retailer, prod["id"])
                    ctx.update(
                        {
                            "active_sku_id": prod["id"],
                            "active_sku_name": prod["name"],
                            "active_unit": prod["unit"],
                            "active_unit_price": price_info["price"],
                            "active_location_id": price_info["location_id"],
                        }
                    )
                    reply_text = _format_rate_reply(prod, price_info, lang)
            if reply_text is None:
                n_items = max(1, len(menu_skus))
                reply_text = (
                    f"Kripya 1 se {n_items} ke beech number chunein ya product ka naam likhein."
                    if lang != "en"
                    else f"Please choose a number between 1 and {n_items}, or type a product name."
                )

        elif ctx.get("awaiting_alert_reply") and lower == "1" and ctx.get("last_alert_sku_id"):
            ctx.pop("awaiting_alert_reply", None)
            sku_id = ctx["last_alert_sku_id"]
            prod = dict(conn.execute("SELECT * FROM product WHERE id = ?", (sku_id,)).fetchone())
            price_info = _get_retailer_price(conn, sku_id, retailer.get("district"))
            if price_info:
                ctx.update(
                    {
                        "active_sku_id": prod["id"],
                        "active_sku_name": prod["name"],
                        "active_unit": prod["unit"],
                        "active_unit_price": price_info["price"],
                        "active_location_id": price_info["location_id"],
                    }
                )
                next_state = "awaiting_qty"
                reply_text = (
                    f"Kitne {prod['unit']}?"
                    if lang != "en"
                    else f"How many {prod['unit']}s?"
                )

        elif ctx.get("awaiting_alert_reply") and lower == "2":
            ctx.pop("awaiting_alert_reply", None)
            handover_info = handover_to_agent(
                conn,
                retailer_id=retailer["id"],
                cluster_id=ctx.get("last_alert_cluster_id"),
                sku_id=ctx.get("last_alert_sku_id"),
                max_active_chats=max_agent_active_chats,
                reason="alert_option_2",
            )
            next_state = "human_handover"
            next_agent_id = handover_info["agent_id"]
            reply_text = (
                f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                if lang != "en"
                else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
            )

        elif lower == "1" and ctx.get("active_sku_id"):
            ctx.pop("awaiting_alert_reply", None)
            next_state = "awaiting_qty"
            unit = ctx.get("active_unit", "bag")
            reply_text = f"Kitne {unit}?" if lang != "en" else f"How many {unit}s?"

        elif lower in {"1", "2"} and not ctx.get("active_sku_id"):
            if lower == "1":
                menu_text, sku_ids = _format_product_menu(conn, retailer.get("district"), lang)
                ctx["last_menu"] = "product_list"
                ctx["menu_skus"] = sku_ids
                reply_text = menu_text
            else:
                handover_info = handover_to_agent(
                    conn,
                    retailer_id=retailer["id"],
                    max_active_chats=max_agent_active_chats,
                    reason="menu_agent_option",
                )
                next_state = "human_handover"
                next_agent_id = handover_info["agent_id"]
                reply_text = (
                    f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                    if lang != "en"
                    else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
                )

        elif lower == "2" and ctx.get("active_sku_id"):
            ctx.pop("awaiting_alert_reply", None)
            menu_text, sku_ids = _format_product_menu(conn, retailer.get("district"), lang)
            ctx["last_menu"] = "product_list"
            ctx["menu_skus"] = sku_ids
            reply_text = menu_text

        elif lower == "3" and ctx.get("active_sku_id"):
            ctx.pop("awaiting_alert_reply", None)
            handover_info = handover_to_agent(
                conn,
                retailer_id=retailer["id"],
                sku_id=ctx.get("active_sku_id"),
                max_active_chats=max_agent_active_chats,
                reason="rate_menu_agent_option",
            )
            next_state = "human_handover"
            next_agent_id = handover_info["agent_id"]
            reply_text = (
                f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                if lang != "en"
                else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
            )

        else:
            matched = _match_product(conn, text)
            if matched:
                ctx.pop("awaiting_alert_reply", None)
                ctx.pop("last_menu", None)
                price_info = _get_retailer_price(conn, matched["id"], retailer.get("district"))
                if price_info:
                    _record_preferred_sku(conn, retailer, matched["id"])
                    ctx.update(
                        {
                            "active_sku_id": matched["id"],
                            "active_sku_name": matched["name"],
                            "active_unit": matched["unit"],
                            "active_unit_price": price_info["price"],
                            "active_location_id": price_info["location_id"],
                        }
                    )
                    reply_text = _format_rate_reply(matched, price_info, lang)

            if reply_text is None:
                # If retailer replied to a price alert or bot cannot answer -> handover (M6)
                reason = "reply_to_price_alert" if ctx.pop("awaiting_alert_reply", False) else "bot_fallback"
                handover_info = handover_to_agent(
                    conn,
                    retailer_id=retailer["id"],
                    cluster_id=ctx.get("last_alert_cluster_id"),
                    sku_id=ctx.get("active_sku_id") or ctx.get("last_alert_sku_id"),
                    max_active_chats=max_agent_active_chats,
                    reason=reason,
                )
                next_state = "human_handover"
                next_agent_id = handover_info["agent_id"]
                reply_text = (
                    f"Aapko {handover_info['agent_name']} se jod rahe hain. Wo jaldi reply karenge."
                    if lang != "en"
                    else f"Connecting you to {handover_info['agent_name']}. They will reply shortly."
                )

    if handover_info:
        if handover_info.get("cluster_id"):
            ctx["handover_cluster_id"] = handover_info["cluster_id"]
        ctx["handover_reason"] = ctx.get("handover_reason") or "handover"
        if "handover_start_msg_id" not in ctx:
            ctx["handover_start_msg_id"] = inbound_msg["id"]

    update_conversation(
        conn,
        conversation_id=conv["id"],
        state=next_state,
        context=ctx,
        agent_id=next_agent_id,
    )

    outbound_msg = None
    if reply_text is not None:
        outbound_msg = save_message(
            conn,
            conversation_id=conv["id"],
            retailer_id=retailer["id"],
            state=next_state,
            direction="outbound",
            sender_type="bot",
            body=reply_text,
            agent_id=next_agent_id,
        )

    return {
        "duplicate": False,
        "retailer_id": retailer["id"],
        "phone": phone,
        "state": next_state,
        "inbound": inbound_msg,
        "outbound": outbound_msg,
        "handover": handover_info,
        "order": order_created,
    }
