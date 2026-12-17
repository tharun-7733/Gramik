"""Deterministic seed script: 28 SKUs, 4 UP districts, 100 retailers, 3 agents, 24 hourly runs."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
import sqlite3

from app.clustering import recompute_clusters, sync_retailer_clusters
from app.config import get_settings
from app.db import db_session, init_db
from app.pricing import generate_next_price_batch, ingest_price_run, round_agri_price
from app.routing import get_or_create_conversation, handover_to_agent, save_message

LOCATIONS = [
    {"id": "BBK-DS1", "name": "Barabanki Dark Store", "district": "Barabanki", "pin_prefixes": "225"},
    {"id": "LKO-DS1", "name": "Lucknow Dark Store", "district": "Lucknow", "pin_prefixes": "226"},
    {"id": "STP-DS1", "name": "Sitapur Dark Store", "district": "Sitapur", "pin_prefixes": "261"},
    {"id": "HRD-DS1", "name": "Hardoi Dark Store", "district": "Hardoi", "pin_prefixes": "241"},
]

AGENTS = [
    {"id": "AGT-1", "name": "Rajesh Kumar", "phone": "919811001001", "active": 1},
    {"id": "AGT-2", "name": "Priya Verma", "phone": "919811001002", "active": 1},
    {"id": "AGT-3", "name": "Amit Tiwari", "phone": "919811001003", "active": 1},
]

PRODUCTS = [
    ("SKU-001", "DAP 50kg", "dap,dap 50,iffco dap,khad,डीपी,डी ए पी", "Fertilisers", "IFFCO", "50kg", "bag", 1350),
    ("SKU-002", "Urea 45kg", "urea,neem urea,khad,यूरिया", "Fertilisers", "IFFCO", "45kg", "bag", 270),
    ("SKU-003", "MOP Potash 50kg", "mop,potash,muriate of potash,पोटाश", "Fertilisers", "IPL", "50kg", "bag", 1680),
    ("SKU-004", "NPK 12:32:16 50kg", "npk,12 32 16,mix khad,एनपीके", "Fertilisers", "IFFCO", "50kg", "bag", 1470),
    ("SKU-005", "SSP 50kg", "ssp,single super phosphate,सुपर", "Fertilisers", "Chambal", "50kg", "bag", 460),
    ("SKU-006", "NPK 20:20:0:13 50kg", "npk 20,20 20 0 13,aps", "Fertilisers", "Coromandel", "50kg", "bag", 1290),
    ("SKU-007", "Nano Urea 500ml", "nano urea,liquid urea,नैनो यूरिया", "Fertilisers", "IFFCO", "500ml", "bottle", 225),
    ("SKU-008", "Hybrid Wheat HD-2967 40kg", "wheat,gehu,gehun,hd 2967,गेहूं,beej", "Seeds", "Mahyco", "40kg", "bag", 1850),
    ("SKU-009", "Hybrid Maize P-3396 5kg", "maize,makka,pioneer makka,मक्का", "Seeds", "Pioneer", "5kg", "packet", 1420),
    ("SKU-010", "Mustard Pioneer 45S46 1kg", "mustard,sarson,sarso,45s46,सरसों", "Seeds", "Pioneer", "1kg", "packet", 780),
    ("SKU-011", "Paddy Arize 6444 Gold 3kg", "paddy,dhan,dhaan,arize,धान", "Seeds", "Bayer", "3kg", "packet", 1120),
    ("SKU-012", "Hybrid Bajra 86M86 1.5kg", "bajra,pearl millet,बाजरा", "Seeds", "Pioneer", "1.5kg", "packet", 620),
    ("SKU-013", "Potato Seed Kufri Bahar 50kg", "potato,aloo,aalu,kufri,आलू", "Seeds", "Gramik Select", "50kg", "bag", 1580),
    ("SKU-014", "Pea Seed Azad P-3 10kg", "pea,matar,azad matar,मटर", "Seeds", "Advanta", "10kg", "bag", 1260),
    ("SKU-015", "Roundup Glyphosate 1L", "roundup,glyphosate,ghas marne ki dawai,खरपतवार", "Crop Protection", "Bayer", "1L", "bottle", 495),
    ("SKU-016", "Amistar Top 250ml", "amistar,fungicide,fungi,फफूंद", "Crop Protection", "Syngenta", "250ml", "bottle", 920),
    ("SKU-017", "Coragen 60ml", "coragen,insecticide,keeda,sundi,कीटनाशक", "Crop Protection", "FMC", "60ml", "bottle", 860),
    ("SKU-018", "Chlorpyrifos 20% EC 1L", "chloro,chlorpyrifos,deemak,दीमक", "Crop Protection", "UPL", "1L", "bottle", 440),
    ("SKU-019", "Imidacloprid 17.8% SL 250ml", "imida,imidacloprid,confidor,mahoo,माहू", "Crop Protection", "Bayer", "250ml", "bottle", 385),
    ("SKU-020", "Mancozeb 75% WP 1kg", "mancozeb,m45,dithane,blight", "Crop Protection", "UPL", "1kg", "packet", 410),
    ("SKU-021", "Pendimethalin 30% EC 1L", "pendi,pendimethalin,stomp", "Crop Protection", "BASF", "1L", "bottle", 540),
    ("SKU-022", "Thiamethoxam 25% WG 250g", "thiamethoxam,actara,rass chusak", "Crop Protection", "Syngenta", "250g", "packet", 340),
    ("SKU-023", "Zinc Sulphate 33% 5kg", "zinc,zinc sulphate,जिंक", "Nutrition", "Coromandel", "5kg", "packet", 480),
    ("SKU-024", "Sulphur 90% WDG 3kg", "sulphur,sulfur,gandhak,सल्फर", "Nutrition", "Mahafeed", "3kg", "packet", 360),
    ("SKU-025", "Humic Acid 98% 1kg", "humic,humic acid,root booster", "Nutrition", "Aries Agro", "1kg", "packet", 520),
    ("SKU-026", "Boron 20% 1kg", "boron,borax,बोरॉन", "Nutrition", "Aries Agro", "1kg", "packet", 390),
    ("SKU-027", "NPK 19:19:19 Soluble 1kg", "19 19 19,water soluble,spray khad", "Nutrition", "Mahafeed", "1kg", "packet", 185),
    ("SKU-028", "Calcium Nitrate 25kg", "calcium nitrate,calcium,कैल्शियम", "Nutrition", "Yara", "25kg", "bag", 1180),
]

SHOP_PREFIXES = [
    "Sharma", "Verma", "Kisan", "Gupta", "Tiwari", "Yadav", "Patel", "Chaudhary",
    "Maurya", "Mishra", "Awadhi", "Annapurna", "Gramin", "Bharat", "Shukla",
    "Srivastava", "Rathore", "Singh", "Jaiswal", "Pandey", "Trivedi", "Dubey",
    "Bajpai", "Prakash", "Hariyali",
]
SHOP_SUFFIXES = [
    "Khad Bhandar", "Agro Kendra", "Beej Bhandar", "Krishi Seva Kendra",
]
OWNER_FIRST = [
    "Ramesh", "Suresh", "Dinesh", "Mahesh", "Anil", "Sunil", "Manoj", "Vinod",
    "Santosh", "Pankaj", "Alok", "Deepak", "Rakesh", "Mukesh", "Ashok", "Kamlesh",
    "Harish", "Rajendra", "Pradeep", "Narendra", "Vivek", "Ajay", "Sanjay", "Vijay", "Arvind",
]


def _seed_retailers(conn: sqlite3.Connection, rng: random.Random) -> None:
    sku_ids = [p[0] for p in PRODUCTS]
    core_skus = ["SKU-001", "SKU-002", "SKU-004", "SKU-010", "SKU-015"]

    for i in range(100):
        loc = LOCATIONS[i // 25]
        idx_in_dist = i % 25
        ret_id = f"RET-{i + 1:03d}"
        phone = f"91{9810000000 + i}"
        shop_name = f"{SHOP_PREFIXES[idx_in_dist]} {SHOP_SUFFIXES[i % len(SHOP_SUFFIXES)]}"
        owner_name = f"{OWNER_FIRST[idx_in_dist]} {SHOP_PREFIXES[(idx_in_dist + 3) % len(SHOP_PREFIXES)]}"
        pin_code = f"{loc['pin_prefixes']}{101 + idx_in_dist:03d}"
        language = "hi" if i % 4 != 3 else "en"

        # Ensure every retailer follows at least 2 core SKUs + 3 other SKUs
        picked_core = rng.sample(core_skus, 2)
        other_pool = [s for s in sku_ids if s not in picked_core]
        picked_extra = rng.sample(other_pool, 3)
        preferred = ",".join(sorted(set(picked_core + picked_extra)))

        conn.execute(
            """
            INSERT OR IGNORE INTO retailer (
                id, phone, shop_name, owner_name, pin_code, district, language, preferred_skus
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ret_id, phone, shop_name, owner_name, pin_code, loc["district"], language, preferred),
        )


def _seed_sample_handovers(conn: sqlite3.Connection) -> None:
    """Create 2 realistic waiting chats in the queue so the agent console is immediately testable."""
    samples = [
        (
            "RET-001",
            "SKU-001",
            "DAP 50kg ka 50 bag chahiye, rate thoda kam hoga?",
        ),
        (
            "RET-026",
            "SKU-010",
            "Mustard 45S46 30 packet Lucknow dark store se kab milega?",
        ),
    ]
    for ret_id, sku_id, query in samples:
        conv = get_or_create_conversation(conn, ret_id, default_state="bot")
        save_message(
            conn,
            conversation_id=conv["id"],
            retailer_id=ret_id,
            state="bot",
            direction="inbound",
            sender_type="retailer",
            body=query,
            wa_message_id=f"seed-in-{ret_id}",
        )
        assignment = handover_to_agent(
            conn,
            retailer_id=ret_id,
            sku_id=sku_id,
            reason="seed_demo_handover",
        )
        save_message(
            conn,
            conversation_id=conv["id"],
            retailer_id=ret_id,
            state="human_handover",
            direction="outbound",
            sender_type="bot",
            body=f"Aapko {assignment['agent_name']} se jod rahe hain. Wo jaldi reply karenge.",
            wa_message_id=f"seed-out-{ret_id}",
            agent_id=assignment["agent_id"],
        )


def seed_database(db_path: Path | str, reset: bool = False, runs: int = 24) -> dict[str, int]:
    """Populate the database with reference entities and 24 hourly price runs."""
    if reset and Path(db_path).exists():
        Path(db_path).unlink()

    init_db(db_path)

    with db_session(db_path) as conn:
        existing_products = conn.execute("SELECT COUNT(*) AS cnt FROM product").fetchone()["cnt"]
        existing_runs = conn.execute("SELECT COUNT(*) AS cnt FROM price_run").fetchone()["cnt"]
        if existing_products >= 25 and existing_runs >= runs:
            return {
                "products": existing_products,
                "locations": conn.execute("SELECT COUNT(*) AS cnt FROM location").fetchone()["cnt"],
                "retailers": conn.execute("SELECT COUNT(*) AS cnt FROM retailer").fetchone()["cnt"],
                "agents": conn.execute("SELECT COUNT(*) AS cnt FROM agent").fetchone()["cnt"],
                "price_runs": existing_runs,
                "clusters": conn.execute("SELECT COUNT(*) AS cnt FROM cluster").fetchone()["cnt"],
            }

        rng = random.Random(42)

        for prod in PRODUCTS:
            conn.execute(
                """
                INSERT OR IGNORE INTO product (
                    id, name, aliases, category, brand, pack_size, unit, stock_status, base_price
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Available', ?)
                """,
                prod,
            )

        for loc in LOCATIONS:
            conn.execute(
                "INSERT OR IGNORE INTO location (id, name, district, pin_prefixes) VALUES (?, ?, ?, ?)",
                (loc["id"], loc["name"], loc["district"], loc["pin_prefixes"]),
            )

        for ag in AGENTS:
            conn.execute(
                "INSERT OR IGNORE INTO agent (id, name, phone, active) VALUES (?, ?, ?, ?)",
                (ag["id"], ag["name"], ag["phone"], ag["active"]),
            )

        _seed_retailers(conn, rng)

        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        start_time = now - timedelta(hours=runs - 1)
        band_pct = get_settings().cluster_band_pct

        for run_idx in range(runs):
            ts = (start_time + timedelta(hours=run_idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
            run_key = f"seed-hour-{run_idx + 1:02d}"

            if run_idx == 0:
                batch = []
                for prod in PRODUCTS:
                    base = float(prod[7])
                    for loc in LOCATIONS:
                        # Seed slight district spread so multiple natural price bands form
                        offset = rng.uniform(-0.03, 0.03)
                        batch.append(
                            {
                                "sku_id": prod[0],
                                "location_id": loc["id"],
                                "price": round_agri_price(base * (1.0 + offset)),
                            }
                        )
            else:
                batch = generate_next_price_batch(conn, rng=rng, shock_skus=3)

            res = ingest_price_run(conn, run_key=run_key, rows=batch, recorded_at=ts, source="synthetic_seed")
            if not res["duplicate"]:
                recompute_clusters(conn, run_id=res["run_id"], band_pct=band_pct, recorded_at=ts)

        sync_retailer_clusters(conn)
        _seed_sample_handovers(conn)

        return {
            "products": len(PRODUCTS),
            "locations": len(LOCATIONS),
            "retailers": conn.execute("SELECT COUNT(*) AS cnt FROM retailer").fetchone()["cnt"],
            "agents": len(AGENTS),
            "price_runs": conn.execute("SELECT COUNT(*) AS cnt FROM price_run").fetchone()["cnt"],
            "clusters": conn.execute("SELECT COUNT(*) AS cnt FROM cluster").fetchone()["cnt"],
        }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Seed Gramik database with 24 hourly price runs.")
    parser.add_argument("--reset", action="store_true", help="Delete existing DB before seeding.")
    args = parser.parse_args()

    settings = get_settings()
    summary = seed_database(settings.database_path, reset=args.reset)
    print("Seeded database:", summary)
