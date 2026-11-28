#!/usr/bin/env python
"""
Top up the seeded test database with recent sales so the Today, This week
and This month reports have data. Nothing is wiped: sales are added from the
day after the last seeded sale up to now.

    KINESIS_ENV_FILE=~/.config/kinesis/kinesis.env \
    KINESIS_SEED_CONFIRM=kinesis_arch_test \
    python seed_recent_sales.py [--seed 20261128] [--per-day 9] [--from 2026-11-11]

Same guard rails as seed_test_data.py (exact "_test" database on the test
port). Sales go through the real POST /api/sales on the seeded terminals and
cashiers, then their timestamps are moved to the simulated time. The seeded
cashiers are switched on only for the run and their earlier active state is
restored; the seeded terminals get a fresh credential, as no real device uses
them. Products are only sold while stock stays above zero, so no stock-out
periods are needed.
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from seed_test_data import CASHIERS, EXPECTED_PORT, MANILA, SUPERVISOR, TERMINAL_USE, TERMINALS, guard, pick_time, poisson

UTC = timezone.utc


def run(args):
    from fastapi.testclient import TestClient
    from sqlalchemy import select, text

    import main as app_main
    from activity_models import ActivityEvent
    from auth.pos_auth import issue_terminal_credential
    from database import SessionLocal, engine
    from models import AppSettings, Product, Sale, Service, Terminal
    from sales_routes import calculate_discount, calculate_tax, round_cash_total

    db_name = guard()
    rng = random.Random(args.seed)
    now = datetime.now(UTC)
    today = now.astimezone(MANILA).date()
    db = SessionLocal()

    seed_terminal_ids = [t[0] for t in TERMINALS]
    if args.start:
        first_day = date.fromisoformat(args.start)
    else:
        last = db.scalar(
            select(Sale.created_at)
            .join(Terminal, Terminal.id == Sale.terminal_id)
            .where(Terminal.device_id.in_(seed_terminal_ids))
            .order_by(Sale.created_at.desc())
            .limit(1)
        )
        if last is None:
            sys.exit("No seeded sales found; run seed_test_data.py first.")
        first_day = last.astimezone(MANILA).date() + timedelta(days=1)

    if first_day > today:
        sys.exit(f"Nothing to add: seeded sales already reach {today}.")

    print(f"Target database: {db_name} (port {EXPECTED_PORT}); adding sales {first_day} .. {today} (until {now.astimezone(MANILA):%H:%M} today)")

    row = db.scalar(select(AppSettings).where(AppSettings.id == 1))
    cfg = row.settings if row else {}
    tax_rate = Decimal(str(cfg.get("taxRate", "0")))
    cash_rounding = Decimal(str(cfg.get("cashRounding", "0.01")))
    discount_limit = Decimal(str(cfg.get("discountLimit", "10")))

    # ---- accounts and terminals
    usernames = [c[0] for c in CASHIERS] + [SUPERVISOR[0]]
    pins = {c[0]: c[2] for c in CASHIERS}
    pins[SUPERVISOR[0]] = SUPERVISOR[2]
    with engine.begin() as c:
        cashier_rows = {r.username: r for r in c.execute(text("select id, username, display_name, is_active from cashiers where username = any(:u)"), {"u": usernames})}
    if set(cashier_rows) != set(usernames):
        sys.exit(f"Seeded cashiers missing: {sorted(set(usernames) - set(cashier_rows))}")
    was_active = {u: r.is_active for u, r in cashier_rows.items()}

    terminals = {t.device_id: t for t in db.scalars(select(Terminal).where(Terminal.device_id.in_(seed_terminal_ids)))}
    if set(terminals) != set(seed_terminal_ids):
        sys.exit("Seeded terminals missing.")
    terminals = [terminals[d] for d in seed_terminal_ids]
    kept_times = [(t.id, t.paired_at, t.token_rotated_at) for t in terminals]
    term_ids = [t.id for t in terminals]
    term_tokens = [issue_terminal_credential(t, now) for t in terminals]
    for t in terminals:
        t.is_enabled = True
        t.maintenance_mode = False
    db.commit()

    # ---- catalog: products that sold before, weighted by how often
    products = {
        p.id: {"id": p.id, "price": Decimal(p.price), "stock": p.stock, "pop": p.how_much_sold}
        for p in db.scalars(select(Product).where(Product.archived_at.is_(None), Product.how_much_sold > 0))
    }
    services = [{"id": s.id, "name": s.name, "price": Decimal(s.price)} for s in db.scalars(select(Service))]
    if not products:
        sys.exit("No products with sales history.")
    db.rollback()

    # ---- plan
    days = [first_day + timedelta(days=i) for i in range((today - first_day).days + 1)]
    planned = []
    for d in days:
        dow = [0.95, 0.95, 1.0, 1.05, 1.15, 1.45, 0.6][d.weekday()]
        payday = 1.35 if d.day in (14, 15, 16, 29, 30, 31, 1) else 1.0
        for _ in range(poisson(args.per_day * dow * payday * rng.uniform(0.8, 1.2), rng)):
            ts = pick_time(d, rng)
            if ts <= now - timedelta(minutes=5):
                planned.append(ts)
    planned.sort()
    print(f"Planned {len(planned)} sales over {len(days)} days.")

    sessions = {}
    client = TestClient(app_main.app, base_url="https://testserver")  # no lifespan: activity is written below

    def login(username, ti):
        resp = client.post("/api/cashier-auth/login", headers={"Authorization": f"Bearer {term_tokens[ti]}"}, json={"username": username, "pin": pins[username]})
        if resp.status_code != 200:
            raise RuntimeError(f"Login failed for {username}: {resp.status_code} {resp.text[:200]}")
        sessions[(username, ti)] = resp.json()["session_token"]
        return sessions[(username, ti)]

    def choose_cashier(ts):
        local = ts.astimezone(MANILA)
        if local.weekday() >= 5:
            names, weights = ["cashier_carla", "cashier_ana", SUPERVISOR[0], "cashier_ben"], [0.5, 0.3, 0.12, 0.08]
        elif local.hour < 13:
            names, weights = ["cashier_ana", "cashier_carla", SUPERVISOR[0], "cashier_ben"], [0.45, 0.25, 0.10, 0.20]
        else:
            names, weights = ["cashier_ben", "cashier_carla", "cashier_ana", SUPERVISOR[0]], [0.42, 0.30, 0.17, 0.11]
        u = rng.choices(names, weights=weights)[0]
        return u, rng.choice(TERMINAL_USE[u])

    def build_basket():
        items, svcs = [], []
        n_items = rng.choices([0, 1, 2, 3, 4], weights=[10, 45, 25, 13, 7])[0]
        pool = [p for p in products.values() if p["stock"] > 3]
        for _ in range(n_items):
            p = rng.choices(pool, weights=[x["pop"] for x in pool])[0] if pool else None
            if p is None or p["id"] in {i[0] for i in items}:
                continue
            qty = rng.choice([1, 1, 2, 3]) if p["price"] < 150 else 1
            items.append((p["id"], min(qty, p["stock"] - 1)))
        if services and (not items or rng.random() < 0.3):
            svcs.append((rng.choice(services)["id"], 1))
        return items, svcs

    sale_log, activity = [], []
    try:
        with engine.begin() as c:
            c.execute(text("update cashiers set is_active = true where username = any(:u)"), {"u": usernames})

        for ts in planned:
            items, svcs = build_basket()
            username, ti = choose_cashier(ts)
            gross = sum((products[pid]["price"] * q for pid, q in items), Decimal(0))
            gross += sum((next(s["price"] for s in services if s["id"] == sid) * q for sid, q in svcs), Decimal(0))
            discount = Decimal(rng.choices(["5", "10", "15"], weights=[55, 35, 10])[0]) if rng.random() < 0.11 else Decimal(0)
            if gross < 200 and discount > 5:
                discount = Decimal(5)
            subtotal = gross - calculate_discount(gross, discount)
            total_est = subtotal + calculate_tax(subtotal, tax_rate)
            payment = "gcash" if rng.random() < (0.4 if total_est >= 150 else 0.16) else "cash"

            body = {
                "transaction_code": f"KNS-{int(ts.timestamp() * 1000):x}-".upper() + "".join(rng.choice("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(12)),
                "payment_method": payment,
                "items": [{"product_id": pid, "quantity": q} for pid, q in items],
                "services": [{"service_id": sid, "quantity": q} for sid, q in svcs],
                "discount_percent": str(discount),
            }
            if discount > discount_limit:
                body["supervisor_username"] = SUPERVISOR[0]
                body["supervisor_pin"] = SUPERVISOR[2]
            if payment == "cash":
                total_cash = round_cash_total(total_est, cash_rounding)
                step = rng.choices([Decimal(50), Decimal(100), Decimal(500), Decimal(1000)], weights=[25, 35, 25, 15])[0]
                tendered = total_cash if rng.random() < 0.12 else (total_cash / step).to_integral_value(rounding="ROUND_CEILING") * step
                body["amount_tendered"] = str(tendered)
            else:
                body["reference_number"] = str(rng.randint(10**12, 10**13 - 1))

            for attempt in range(2):
                session = sessions.get((username, ti)) or login(username, ti)
                resp = client.post("/api/sales", headers={"Authorization": f"Bearer {term_tokens[ti]}", "X-Cashier-Session": session}, json=body)
                if resp.status_code == 401 and attempt == 0:
                    sessions.pop((username, ti), None)
                    continue
                break
            if resp.status_code != 200:
                raise RuntimeError(f"Sale rejected ({resp.status_code}) at {ts}: {resp.text[:300]}")

            sale = resp.json()
            for pid, q in items:
                products[pid]["stock"] -= q
            sale_log.append({"id": sale["id"], "ts": ts})
            cid = str(cashier_rows[username].id)
            activity.append(
                {
                    "event_type": "sale.completed", "severity": "info", "actor_type": "cashier", "actor_id": cid,
                    "actor_name": cashier_rows[username].display_name, "cashier_id": cid, "terminal_id": term_ids[ti],
                    "summary": f"Sale {sale['transaction_code']} completed",
                    "details": {"sale_id": sale["id"], "transaction_code": sale["transaction_code"], "payment_method": payment, "total": str(sale["total"]), "status": "completed"},
                    "created_at": ts,
                }
            )
    finally:
        with engine.begin() as c:
            for u, active in was_active.items():
                c.execute(text("update cashiers set is_active = :a where username = :u"), {"a": active, "u": u})
            c.execute(text("update cashier_sessions set revoked_at = now() where revoked_at is null and cashier_id = any(:ids)"), {"ids": [r.id for r in cashier_rows.values()]})
            c.execute(text("update terminals set paired_at = :p, token_rotated_at = :r where id = :id"), [{"id": i, "p": p, "r": r} for i, p, r in kept_times])
            if sale_log:
                c.execute(text("update sales set created_at = :ts where id = :id"), sale_log)
        db.add_all(ActivityEvent(**e) for e in activity)
        db.commit()

    print(f"Added {len(sale_log)} sales from {first_day} to {today}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20261128)
    parser.add_argument("--per-day", type=float, default=9.0, help="average sales per open day")
    parser.add_argument("--from", dest="start", help="first day to fill (default: day after the last seeded sale)")
    run(parser.parse_args())
