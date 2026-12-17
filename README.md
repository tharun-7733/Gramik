# Gramik · WhatsApp Price Clusters for B2B Agri-Input Trading

A live agri-input price database, dynamic price-band clustering engine, cluster-targeted WhatsApp price alert dispatcher, Annexure A WhatsApp bot, and human agent handover console.

---

## 1. What Was Built & Why

Agri-input prices across Uttar Pradesh dark stores shift frequently by brand, pack size, and district. This system solves manual 1-to-1 rate sharing by:

1. **Ingesting hourly (or demo-interval) price feeds** idempotently while keeping full historical price records (**M1**).
2. **Grouping SKU-location prices into dynamic price-band clusters** with readable labels, min/max/avg prices, and balanced human agent ownership (**M2**).
3. **Automatically re-clustering after every price run** and logging every `created`, `removed`, `range_changed`, and `member_moved` event (**M3**).
4. **Serving retailers inside a WhatsApp chat experience** (Hindi/Hinglish and English, short lines, numbered options, `Rs.` pricing) covering onboarding, rate queries, order placement, and status checks via a real-API-compatible webhook (**M4**).
5. **Sending anti-spam price alerts** only to retailers in affected clusters when prices move beyond a configurable threshold (**M5**).
6. **Routing handovers to the cluster's assigned human agent** (with load balancing if overloaded) and delivering console replies live back to WhatsApp over WebSockets (**M6**).

### Tech Stack
- **Backend**: Python 3.12, FastAPI, WebSockets, SQLite (`WAL` mode)
- **Frontend**: Plain HTML, CSS (mobile-first down to `360px`), and vanilla JavaScript (no frontend build step)
- **Tests**: `pytest` + FastAPI `TestClient`

---

## 2. How to Run in a Few Commands

```bash
# 1. Create virtual environment and install dependencies
uv venv --python 3.12
uv pip install -e ".[dev]"

# 2. Configure environment variables (safe defaults already in .env.example)
cp .env.example .env

# 3. Seed 28 SKUs, 4 UP districts, 100 retailers, 3 agents, and 24 hourly price runs
.venv/bin/python -m app.seed --reset

# 4. Run tests
.venv/bin/pytest -v

# 5. Start the server
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser.

---

## 3. Architecture

```text
+-----------------------+     every 120s / 2 min (demo) / 1h     +------------------------+
|  Hourly Price Feed /  | ----------------------------> |  pricing.py (M1)       |
|  Manual Trigger API   |                               |  price_current/history |
+-----------------------+                               +-----------+------------+
                                                                    |
                                                                    v
+-----------------------+     change > threshold        +------------------------+
|  alerts.py (M5)       | <---------------------------- |  clustering.py (M2/M3) |
|  Annexure A3 alerts   |                               |  SKU price-band groups |
+-----------+-----------+                               +-----------+------------+
            |                                                       |
            | WebSocket + message table                             | retailer_cluster
            v                                                       v
+-----------------------+     POST /webhook/whatsapp    +------------------------+
|  WhatsApp Simulator / | <---------------------------> |  bot.py (M4)           |
|  Meta / Twilio API    |                               |  Annexure A state mach |
+-----------------------+                               +-----------+------------+
                                                                    |
                                                                    | handover / fallback
                                                                    v
+-----------------------+     WebSocket live reply      +------------------------+
|  Human Agent Console  | <---------------------------> |  routing.py (M6)       |
|  (static/app.js)      |                               |  cluster agent + LB    |
+-----------------------+                               +------------------------+
```

### Module Separation
- `app/config.py` — Environment configuration (`.env` / `.env.example`, zero hardcoded secrets)
- `app/db.py` — SQLite schema & transactional connection helpers
- `app/pricing.py` — M1: Idempotent price ingestion, simulator, and 24h price history
- `app/clustering.py` — M2 & M3: SKU price-band clustering, cluster ID stabilization, change log, retailer sync
- `app/alerts.py` — M5: Threshold detection, Annexure A3 formatting, anti-spam `price_alert_log`
- `app/bot.py` — M4: Meta/Twilio/Simulator webhook parser and Annexure A Hinglish/English bot
- `app/routing.py` — M6: Cluster agent routing, overload balancing, agent console queries & replies
- `app/ws_manager.py` — Real-time WebSocket broadcaster
- `app/main.py` — FastAPI app, REST/webhook endpoints, and background price feed scheduler
- `app/seed.py` — Deterministic synthetic seed generator (28 SKUs, 4 UP districts, 100 retailers, 3 agents, 24 runs)
- `static/index.html`, `static/styles.css`, `static/components.js`, `static/app.js` — 360px-responsive plain HTML/CSS/JS UI (Retailer WhatsApp simulator, 3-panel Human Agent console, and System M1–M6 view)

---

## 4. Database Tables (SQLite)

| Table | Purpose |
|---|---|
| `product` | 28 agri-input SKUs (`id`, `name`, `aliases`, `category`, `brand`, `pack_size`, `unit`, `base_price`) |
| `location` | 4 UP district dark stores (`Barabanki`, `Lucknow`, `Sitapur`, `Hardoi`) |
| `price_run` | Each feed run with unique `run_key`, `started_at`, `finished_at`, `rows_in`, `rows_changed` |
| `price_current` | Latest price per `(sku_id, location_id)` |
| `price_history` | Append-only historical prices unique per `(sku_id, location_id, run_id)` |
| `cluster` | Active clusters with `label`, `method`, `min_price`, `max_price`, `avg_price`, `agent_id` |
| `cluster_member` | Mapping of each `(sku_id, location_id)` to its current `cluster_id` |
| `cluster_change_log` | Audit log of `created`, `removed`, `range_changed`, `member_moved` per run |
| `retailer` | 100+ retailers with phone, shop name, owner, pin code, district, language, preferred SKUs |
| `retailer_cluster` | Links each retailer to clusters matching their district and preferred SKUs |
| `agent` | 3 human sales agents (`Rajesh Kumar`, `Priya Verma`, `Amit Tiwari`) |
| `conversation` | Per-retailer bot/handover state (`onboarding_*`, `bot`, `awaiting_qty`, `awaiting_confirm`, `human_handover`) |
| `message` | Full WhatsApp message log deduplicated by unique `wa_message_id` |
| `orders` / `order_item` | Placed orders (`#GRM-1024+`) and line items |
| `price_alert_log` | Anti-spam record unique per `(run_id, cluster_id, retailer_id, sku_id)` |

---

## 5. How Clustering Works & Update Cadence

- **Method (`sku_price_band_v1`)**:
  1. Group `price_current` records by `sku_id`.
  2. Sort each SKU's district prices ascending.
  3. Merge contiguous district prices into the same cluster as long as both the total band spread and step gap remain within `price * CLUSTER_BAND_PCT / 100` (default `1.5%`, floored at Rs. 1).
  4. When one district spikes or drops beyond `1.5%`, it splits into its own cluster (e.g., `"DAP 50kg, Barabanki and Lucknow, Rs. 1,340-1,360"` vs `"DAP 50kg, Hardoi and Sitapur, Rs. 1,410-1,415"`).
  5. Across runs, candidate clusters are matched to previous `cluster_id`s by maximum `(sku_id, location_id)` overlap so cluster IDs and assigned agents remain stable while `range_changed`, `member_moved`, `created`, and `removed` events are accurately logged.
- **Update Frequency**:
  - Automatically recomputed immediately after every price run (`PRICE_RUN_INTERVAL_SECONDS=120` in `.env` for live demos; set to `3600` for production hourly cadence) and whenever triggered manually via `POST /api/price-runs/trigger`.

---

## 6. WhatsApp Chat Format (Annexure A)

- **Onboarding**:
  - `Gramik mein swagat hai! Language chunein: 1. Hindi 2. English` -> Shop name -> 6-digit Pin code -> District mapping & cluster subscription.
- **Rate Query**:
  - `DAP 50kg - Rs. 1,350/bag - Stock: Available`
  - `Rate updated: 10:00 AM`
  - `1. Order karein 2. Aur products 3. Agent se baat karein`
- **Order Flow**:
  - `Kitne bag?` -> `Cart: DAP 50kg x 20 = Rs. 27,000. 1. Confirm 2. Edit 3. Cancel` -> `Order #GRM-1024 place ho gaya. Status ke liye 'status' likhein.`
- **Cluster Price Alert**:
  - `Rate update - [cluster label]`
  - `DAP 50kg: Rs. [old] -> Rs. [new] ([+/- change])`
  - `1. Order karein 2. Agent se baat karein`
- **Human Handover**:
  - `Aapko [agent name] se jod rahe hain. Wo jaldi reply karenge.`
  - `Agent ([agent name]): ...`

Webhook endpoint `POST /webhook/whatsapp` accepts Simulator JSON, Meta Cloud API JSON, and Twilio WhatsApp form/JSON payloads, and `GET /webhook/whatsapp` handles Meta webhook verification.

---

## 7. Status, Known Limitations & AI Disclosure

### Done
- M1–M6 must-have modules complete and tested end-to-end
- Bonus features implemented: 24-hour price trend sparkline per cluster, Hindi/Hinglish keyword & alias understanding with safe handover fallback, and agent load balancing (`MAX_AGENT_ACTIVE_CHATS`)
- Responsive 360px plain HTML/CSS/JS UI with loading, empty, error, and success states and live WebSocket updates

### Not Done / Out of Scope
- Voice-note speech-to-text orders and price lock timers (optional bonus items)
- Real payments, production Meta WhatsApp Business verification, and delivery routing (explicitly out of scope)

### Known Limitations
- Pin code mapping covers the 4 seeded UP district prefixes (`225` Barabanki, `226` Lucknow, `261` Sitapur, `241` Hardoi); other 6-digit pin codes default to Barabanki dark store.
- Simulator mode stores outbound messages locally in SQLite and pushes to WebSockets instead of calling an external Meta/Twilio HTTP endpoint unless configured.

### Where AI Was Used
- AI coding assistance was used to structure the FastAPI modules, SQLite schema, deterministic seed data, responsive HTML/CSS/JS UI, and `pytest` test suite. All business rules, clustering logic, Annexure A templates, and end-to-end flows were verified directly against tests and live runs.
