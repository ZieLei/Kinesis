"""Admin back-office reports: figures, ranges and access."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import requires_database
from tests.test_pos_auth import admin_client as make_admin_client
from tests.test_product_archiving import add_product, sell
from tests.test_sale_reversal import pos, reverse  # noqa: F401


pytestmark = requires_database

KINDS = (
    "sales-summary",
    "transactions",
    "payments",
    "cashiers",
    "reversals",
    "activity",
    "stock-movements",
)


@pytest.fixture()
def admin_client(client_factory, db_session):
    return make_admin_client(client_factory, db_session)


def today():
    return datetime.now(ZoneInfo("Asia/Manila")).date()


def fetch(admin, kind, start=None, end=None):
    client, _csrf = admin
    day = today()
    return client.get(
        f"/api/admin/reports/{kind}",
        params={"start": (start or day).isoformat(), "end": (end or day).isoformat()},
    )


def test_every_report_is_empty_but_well_formed_without_data(admin_client):
    for kind in KINDS:
        response = fetch(admin_client, kind)
        assert response.status_code == 200, (kind, response.text)
        body = response.json()
        assert body["kind"] == kind
        assert body["rows"] == [] or kind == "activity"
        assert body["columns"] and not body["truncated"]


def test_sales_figures_and_reversals(pos, admin_client, db_session):
    client, headers = pos
    product = add_product(db_session, stock=10)

    assert sell(client, headers, product.id, code="TXN-RPT-A", quantity=2).status_code == 200
    assert sell(client, headers, product.id, code="TXN-RPT-B", quantity=1).status_code == 200
    assert reverse(client, headers, "TXN-RPT-B").status_code == 200

    summary = fetch(admin_client, "sales-summary").json()
    [row] = summary["rows"]
    assert (row["transactions"], row["total"]) == (1, 700.0)
    assert (row["reversed_count"], row["reversed_amount"]) == (1, 350.0)
    assert summary["totals"]["total"] == 700.0

    journal = fetch(admin_client, "transactions").json()
    assert {r["code"]: r["status"] for r in journal["rows"]} == {
        "TXN-RPT-A": "completed",
        "TXN-RPT-B": "voided",
    }
    assert journal["totals"]["total"] == 700.0

    [payment] = fetch(admin_client, "payments").json()["rows"]
    assert (payment["method"], payment["transactions"], payment["share"]) == ("cash", 1, 100.0)

    [cashier] = fetch(admin_client, "cashiers").json()["rows"]
    assert (cashier["transactions"], cashier["reversed_count"], cashier["average"]) == (1, 1, 700.0)

    [reversal] = fetch(admin_client, "reversals").json()["rows"]
    assert (reversal["code"], reversal["kind"], reversal["authorized_by"]) == ("TXN-RPT-B", "void", "boss")
    assert reversal["restocked"] == "Yes"

    movements = fetch(admin_client, "stock-movements").json()["rows"]
    assert [(m["type"], m["change"]) for m in movements] == [("Sale reversal", 1)]

    assert any(e["event"] == "sale.voided" for e in fetch(admin_client, "activity").json()["rows"])


def test_days_outside_the_range_are_excluded(pos, admin_client, db_session):
    client, headers = pos
    product = add_product(db_session)
    sell(client, headers, product.id)

    yesterday = today() - timedelta(days=1)
    body = fetch(admin_client, "sales-summary", start=yesterday - timedelta(days=3), end=yesterday).json()
    assert body["rows"] == []


def test_bad_requests_are_rejected(admin_client):
    day = today()
    assert fetch(admin_client, "nope").status_code == 404
    assert fetch(admin_client, "payments", start=day, end=day - timedelta(days=1)).status_code == 422
    assert fetch(admin_client, "payments", start=day - timedelta(days=800), end=day).status_code == 422


def test_reports_need_an_admin_session(client_factory):
    response = client_factory().get(
        "/api/admin/reports/payments",
        params={"start": date.today().isoformat(), "end": date.today().isoformat()},
    )
    assert response.status_code in (401, 403)


def test_reversal_profit_and_loss(pos, admin_client, db_session):
    client, headers = pos
    product = add_product(db_session, stock=10)
    product.average_cost = Decimal("200.00")
    db_session.commit()

    for code in ("TXN-PL-1", "TXN-PL-2", "TXN-PL-3"):
        assert sell(client, headers, product.id, code=code, quantity=2).status_code == 200

    assert reverse(client, headers, "TXN-PL-1").status_code == 200
    assert reverse(
        client, headers, "TXN-PL-2", kind="refund",
        reason_code="defective_item", return_to_stock=False,
    ).status_code == 200

    rows = {r["code"]: r for r in fetch(admin_client, "reversals").json()["rows"]}
    # 2 x 350 sold at cost 200: profit 300 per sale.
    assert (rows["TXN-PL-1"]["cost"], rows["TXN-PL-1"]["profit_lost"]) == (400.0, 300.0)
    assert (rows["TXN-PL-1"]["written_off"], rows["TXN-PL-1"]["total_loss"]) == (0.0, 300.0)
    assert (rows["TXN-PL-2"]["written_off"], rows["TXN-PL-2"]["total_loss"]) == (400.0, 700.0)

    day = today().isoformat()
    body = admin_client[0].get(
        "/api/reports/reversals",
        params={"period": "custom", "start": day, "end": day},
    ).json()
    summary = body["summary"]
    assert (summary["count"], summary["void_count"], summary["refund_count"]) == (2, 1, 1)
    assert (summary["profit_lost"], summary["stock_written_off"], summary["total_loss"]) == (600.0, 400.0, 1000.0)
    assert body["completed_count"] == 1
    assert [r["label"] for r in body["by_reason"]] == ["Cashier error", "Defective item"]
    assert len(body["recent"]) == 2
