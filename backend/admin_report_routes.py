"""Back-office reports for the admin page.

Every report returns the same shape (columns, rows, optional totals) for an
inclusive range of business-timezone dates, so the admin page can show,
print and export all of them with one piece of code.

Sale figures follow the rest of the app: a sale belongs to the day it was
made, "sales" means completed sales, and voided or refunded sales are
reported next to them instead of being subtracted.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Date as SQLDate
from sqlalchemy import cast, func, select
from sqlalchemy.orm import Session

from activity_models import ActivityEvent
from cashier_routes import require_admin_session
from database import get_db
from models import (
    InventoryReceipt,
    InventoryReceiptItem,
    Sale,
    SaleItem,
    SaleReversal,
    SaleServiceItem,
    StockAdjustment,
    Terminal,
)
from reversal_figures import reversal_figures
from sales_routes import MAX_CUSTOM_RANGE_DAYS, REPORT_TIMEZONE, utc_midnight


router = APIRouter(
    prefix="/api/admin/reports",
    tags=["Admin reports"],
)

# List reports stop here so one request cannot read a whole history.
ROW_LIMIT = 20_000

REASON_LABELS = {
    "customer_changed_mind": "Customer changed mind",
    "wrong_item": "Wrong item",
    "cashier_error": "Cashier error",
    "defective_item": "Defective item",
    "duplicate_sale": "Duplicate sale",
    "pricing_dispute": "Pricing dispute",
    "damaged": "Damaged",
    "lost": "Lost",
    "expired": "Expired",
    "count_correction": "Count correction",
    "sale_reversal": "Sale reversal",
    "other": "Other",
}


def _money(value) -> float:
    return float(Decimal(value or 0))


def _local(value: datetime | None) -> str | None:
    """A timestamp as business-timezone text, 'YYYY-MM-DD HH:MM:SS'."""

    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(REPORT_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")


def _column(key: str, label: str, kind: str = "text") -> dict:
    return {"key": key, "label": label, "type": kind}


def _range(start: date, end: date) -> tuple[datetime, datetime]:
    """UTC bounds of the inclusive local dates start..end."""

    if end < start:
        raise HTTPException(
            status_code=422,
            detail="The end date cannot be before the start date.",
        )

    if (end - start).days + 1 > MAX_CUSTOM_RANGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"Choose a range of at most {MAX_CUSTOM_RANGE_DAYS} days.",
        )

    return utc_midnight(start), utc_midnight(end + timedelta(days=1))


def _terminal_names(db: Session) -> dict[int, str]:
    return {
        terminal.id: terminal.name or terminal.device_id or f"Terminal {terminal.id}"
        for terminal in db.scalars(select(Terminal)).all()
    }


def _share(part: float, whole: float) -> float:
    return round(part / whole * 100, 1) if whole else 0.0


def _truncate(rows: list, limit: int = ROW_LIMIT) -> tuple[list, bool]:
    return rows[:limit], len(rows) > limit


# --------------------------------------------------
# Reports
# --------------------------------------------------


def sales_summary(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    day = cast(func.timezone(REPORT_TIMEZONE.key, Sale.created_at), SQLDate)

    completed = {
        row.day: row
        for row in db.execute(
            select(
                day.label("day"),
                func.count(Sale.id).label("count"),
                func.coalesce(func.sum(Sale.gross_subtotal), 0).label("gross"),
                func.coalesce(func.sum(Sale.discount_amount), 0).label("discount"),
                func.coalesce(func.sum(Sale.tax_amount), 0).label("tax"),
                func.coalesce(func.sum(Sale.total), 0).label("total"),
            )
            .where(
                Sale.status == "completed",
                Sale.created_at >= start_utc,
                Sale.created_at < end_utc,
            )
            .group_by(day)
        )
    }

    reversed_ = {
        row.day: row
        for row in db.execute(
            select(
                day.label("day"),
                func.count(Sale.id).label("count"),
                func.coalesce(func.sum(Sale.total), 0).label("total"),
            )
            .where(
                Sale.status.in_(("voided", "refunded")),
                Sale.created_at >= start_utc,
                Sale.created_at < end_utc,
            )
            .group_by(day)
        )
    }

    rows = []

    for key in sorted(set(completed) | set(reversed_)):
        sold = completed.get(key)
        undone = reversed_.get(key)
        count = int(sold.count) if sold else 0
        total = _money(sold.total) if sold else 0.0

        rows.append(
            {
                "date": key.isoformat(),
                "transactions": count,
                "gross": _money(sold.gross) if sold else 0.0,
                "discounts": _money(sold.discount) if sold else 0.0,
                "tax": _money(sold.tax) if sold else 0.0,
                "total": total,
                "average": round(total / count, 2) if count else 0.0,
                "reversed_count": int(undone.count) if undone else 0,
                "reversed_amount": _money(undone.total) if undone else 0.0,
            }
        )

    count = sum(row["transactions"] for row in rows)
    total = round(sum(row["total"] for row in rows), 2)

    return {
        "title": "Sales summary",
        "description": (
            "Completed sales per day. Voided and refunded sales are not in "
            "the sales figures; they are listed in the last two columns."
        ),
        "columns": [
            _column("date", "Date", "date"),
            _column("transactions", "Transactions", "int"),
            _column("gross", "Gross sales", "money"),
            _column("discounts", "Discounts", "money"),
            _column("tax", "Tax", "money"),
            _column("total", "Total sales", "money"),
            _column("average", "Average sale", "money"),
            _column("reversed_count", "Voids / refunds", "int"),
            _column("reversed_amount", "Voided / refunded", "money"),
        ],
        "rows": rows,
        "totals": {
            "date": "Total",
            "transactions": count,
            "gross": round(sum(row["gross"] for row in rows), 2),
            "discounts": round(sum(row["discounts"] for row in rows), 2),
            "tax": round(sum(row["tax"] for row in rows), 2),
            "total": total,
            "average": round(total / count, 2) if count else 0.0,
            "reversed_count": sum(row["reversed_count"] for row in rows),
            "reversed_amount": round(
                sum(row["reversed_amount"] for row in rows), 2
            ),
        },
        "truncated": False,
    }


def transactions(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    units = (
        select(func.coalesce(func.sum(SaleItem.quantity), 0))
        .where(SaleItem.sale_id == Sale.id)
        .scalar_subquery()
    )
    services = (
        select(func.coalesce(func.sum(SaleServiceItem.quantity), 0))
        .where(SaleServiceItem.sale_id == Sale.id)
        .scalar_subquery()
    )
    terminals = _terminal_names(db)

    result = db.execute(
        select(Sale, units.label("units"), services.label("services"))
        .where(Sale.created_at >= start_utc, Sale.created_at < end_utc)
        .order_by(Sale.created_at.asc(), Sale.id.asc())
        .limit(ROW_LIMIT + 1)
    ).all()

    rows = [
        {
            "time": _local(sale.created_at),
            "code": sale.transaction_code,
            "cashier": sale.cashier_display_name or sale.cashier_username or "",
            "terminal": terminals.get(sale.terminal_id, sale.terminal_device_id or ""),
            "payment": sale.payment_method,
            "reference": sale.reference_number or "",
            "units": int(unit_count),
            "services": int(service_count),
            "gross": _money(sale.gross_subtotal),
            "discount": _money(sale.discount_amount),
            "tax": _money(sale.tax_amount),
            "total": _money(sale.total),
            "status": sale.status,
        }
        for sale, unit_count, service_count in result
    ]

    rows, truncated = _truncate(rows)
    completed = [row for row in rows if row["status"] == "completed"]

    return {
        "title": "Transaction journal",
        "description": (
            "Every sale in the range with its status. Totals count completed "
            "sales only."
        ),
        "columns": [
            _column("time", "Date and time", "datetime"),
            _column("code", "Transaction"),
            _column("cashier", "Cashier"),
            _column("terminal", "Terminal"),
            _column("payment", "Payment"),
            _column("reference", "Reference"),
            _column("units", "Product units", "int"),
            _column("services", "Services", "int"),
            _column("gross", "Gross", "money"),
            _column("discount", "Discount", "money"),
            _column("tax", "Tax", "money"),
            _column("total", "Total", "money"),
            _column("status", "Status"),
        ],
        "rows": rows,
        "totals": {
            "time": "Completed sales",
            "units": sum(row["units"] for row in completed),
            "services": sum(row["services"] for row in completed),
            "gross": round(sum(row["gross"] for row in completed), 2),
            "discount": round(sum(row["discount"] for row in completed), 2),
            "tax": round(sum(row["tax"] for row in completed), 2),
            "total": round(sum(row["total"] for row in completed), 2),
        },
        "truncated": truncated,
    }


def payments(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    method = func.coalesce(Sale.payment_method, "unknown")

    grouped: dict[str, dict] = {}

    for row in db.execute(
        select(
            method.label("method"),
            Sale.status,
            func.count(Sale.id).label("count"),
            func.coalesce(func.sum(Sale.total), 0).label("total"),
        )
        .where(Sale.created_at >= start_utc, Sale.created_at < end_utc)
        .group_by(method, Sale.status)
    ):
        entry = grouped.setdefault(
            row.method,
            {
                "method": row.method,
                "transactions": 0,
                "total": 0.0,
                "reversed_count": 0,
                "reversed_amount": 0.0,
            },
        )

        if row.status == "completed":
            entry["transactions"] += int(row.count)
            entry["total"] += _money(row.total)
        else:
            entry["reversed_count"] += int(row.count)
            entry["reversed_amount"] += _money(row.total)

    rows = sorted(grouped.values(), key=lambda entry: entry["total"], reverse=True)
    whole = sum(entry["total"] for entry in rows)

    for entry in rows:
        entry["total"] = round(entry["total"], 2)
        entry["reversed_amount"] = round(entry["reversed_amount"], 2)
        entry["share"] = _share(entry["total"], whole)

    return {
        "title": "Payment breakdown",
        "description": (
            "Completed sales by payment method, with the voided and refunded "
            "sales for each."
        ),
        "columns": [
            _column("method", "Payment method"),
            _column("transactions", "Transactions", "int"),
            _column("total", "Total sales", "money"),
            _column("share", "Share of sales", "percent"),
            _column("reversed_count", "Voids / refunds", "int"),
            _column("reversed_amount", "Voided / refunded", "money"),
        ],
        "rows": rows,
        "totals": {
            "method": "Total",
            "transactions": sum(entry["transactions"] for entry in rows),
            "total": round(whole, 2),
            "share": 100.0 if whole else 0.0,
            "reversed_count": sum(entry["reversed_count"] for entry in rows),
            "reversed_amount": round(
                sum(entry["reversed_amount"] for entry in rows), 2
            ),
        },
        "truncated": False,
    }


def cashier_performance(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    # The name saved on the sale, so a renamed or removed cashier keeps
    # their history.
    name = func.coalesce(
        Sale.cashier_display_name, Sale.cashier_username, "(unknown)"
    )

    grouped: dict[str, dict] = {}

    for row in db.execute(
        select(
            name.label("cashier"),
            Sale.status,
            func.count(Sale.id).label("count"),
            func.coalesce(func.sum(Sale.total), 0).label("total"),
            func.coalesce(func.sum(Sale.discount_amount), 0).label("discount"),
        )
        .where(Sale.created_at >= start_utc, Sale.created_at < end_utc)
        .group_by(name, Sale.status)
    ):
        entry = grouped.setdefault(
            row.cashier,
            {
                "cashier": row.cashier,
                "transactions": 0,
                "total": 0.0,
                "discounts": 0.0,
                "reversed_count": 0,
                "reversed_amount": 0.0,
            },
        )

        if row.status == "completed":
            entry["transactions"] += int(row.count)
            entry["total"] += _money(row.total)
            entry["discounts"] += _money(row.discount)
        else:
            entry["reversed_count"] += int(row.count)
            entry["reversed_amount"] += _money(row.total)

    rows = sorted(grouped.values(), key=lambda entry: entry["total"], reverse=True)

    for entry in rows:
        entry["total"] = round(entry["total"], 2)
        entry["discounts"] = round(entry["discounts"], 2)
        entry["reversed_amount"] = round(entry["reversed_amount"], 2)
        entry["average"] = (
            round(entry["total"] / entry["transactions"], 2)
            if entry["transactions"]
            else 0.0
        )

    count = sum(entry["transactions"] for entry in rows)
    total = round(sum(entry["total"] for entry in rows), 2)

    return {
        "title": "Cashier performance",
        "description": (
            "Completed sales per cashier. Voids and refunds are counted "
            "against the cashier who made the original sale."
        ),
        "columns": [
            _column("cashier", "Cashier"),
            _column("transactions", "Transactions", "int"),
            _column("total", "Total sales", "money"),
            _column("average", "Average sale", "money"),
            _column("discounts", "Discounts given", "money"),
            _column("reversed_count", "Voids / refunds", "int"),
            _column("reversed_amount", "Voided / refunded", "money"),
        ],
        "rows": rows,
        "totals": {
            "cashier": "Total",
            "transactions": count,
            "total": total,
            "average": round(total / count, 2) if count else 0.0,
            "discounts": round(sum(entry["discounts"] for entry in rows), 2),
            "reversed_count": sum(entry["reversed_count"] for entry in rows),
            "reversed_amount": round(
                sum(entry["reversed_amount"] for entry in rows), 2
            ),
        },
        "truncated": False,
    }


def reversals(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    terminals = _terminal_names(db)

    figures = reversal_figures(db, start_utc, end_utc, ROW_LIMIT + 1)

    def optional(value) -> float | None:
        return None if value is None else _money(value)

    rows = []

    for entry in figures:
        record = entry.reversal

        rows.append(
            {
                "time": _local(record.created_at),
                "code": record.transaction_code,
                "kind": record.kind,
                "amount": _money(record.amount),
                "cost": _money(entry.cost) if entry.costed else None,
                "profit_lost": optional(entry.profit_lost),
                "written_off": _money(entry.stock_written_off),
                "total_loss": optional(entry.total_loss),
                "reason": REASON_LABELS.get(record.reason_code, record.reason_code),
                "note": record.note or "",
                "requested_by": record.requested_by_username or "",
                "authorized_by": record.authorized_by_username,
                "restocked": "Yes" if record.restocked else "No",
                "terminal": terminals.get(record.terminal_id, ""),
            }
        )

    rows, truncated = _truncate(rows)

    def total(key: str) -> float:
        return round(sum(row[key] or 0 for row in rows), 2)

    return {
        "title": "Voids and refunds",
        "description": (
            "Every reversed sale: who asked, who authorized it, why, and "
            "whether the goods went back into stock. Profit lost is the profit "
            "the sale would have earned; written off is the cost of goods that "
            "did not return to stock. Sales made before costs were tracked "
            "show no cost or profit."
        ),
        "columns": [
            _column("time", "Date and time", "datetime"),
            _column("code", "Transaction"),
            _column("kind", "Type"),
            _column("amount", "Amount", "money"),
            _column("cost", "Cost", "money"),
            _column("profit_lost", "Profit lost", "money"),
            _column("written_off", "Written off", "money"),
            _column("total_loss", "Total loss", "money"),
            _column("reason", "Reason"),
            _column("note", "Note"),
            _column("requested_by", "Requested by"),
            _column("authorized_by", "Authorized by"),
            _column("restocked", "Restocked"),
            _column("terminal", "Terminal"),
        ],
        "rows": rows,
        "totals": {
            "time": "Total",
            "amount": total("amount"),
            "cost": total("cost"),
            "profit_lost": total("profit_lost"),
            "written_off": total("written_off"),
            "total_loss": total("total_loss"),
        },
        "truncated": truncated,
    }


def activity_log(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    terminals = _terminal_names(db)

    events = db.scalars(
        select(ActivityEvent)
        .where(
            ActivityEvent.created_at >= start_utc,
            ActivityEvent.created_at < end_utc,
        )
        .order_by(ActivityEvent.created_at.asc(), ActivityEvent.id.asc())
        .limit(ROW_LIMIT + 1)
    ).all()

    rows = [
        {
            "time": _local(event.created_at),
            "severity": event.severity,
            "event": event.event_type,
            "actor_type": event.actor_type,
            "actor": event.actor_name or "",
            "terminal": terminals.get(event.terminal_id, ""),
            "summary": event.summary,
        }
        for event in events
    ]

    rows, truncated = _truncate(rows)

    return {
        "title": "Activity log",
        "description": (
            "Logins, sales, stock and settings changes, and other events "
            "recorded by the system."
        ),
        "columns": [
            _column("time", "Date and time", "datetime"),
            _column("severity", "Severity"),
            _column("event", "Event"),
            _column("actor_type", "Actor type"),
            _column("actor", "Actor"),
            _column("terminal", "Terminal"),
            _column("summary", "Summary"),
        ],
        "rows": rows,
        "totals": None,
        "truncated": truncated,
    }


def stock_movements(db: Session, start_utc: datetime, end_utc: datetime) -> dict:
    rows = []

    for item, receipt in db.execute(
        select(InventoryReceiptItem, InventoryReceipt)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptItem.receipt_id)
        .where(
            InventoryReceipt.received_at >= start_utc,
            InventoryReceipt.received_at < end_utc,
        )
        .limit(ROW_LIMIT + 1)
    ):
        detail = " · ".join(
            part
            for part in (receipt.supplier_name, receipt.reference_number, receipt.notes)
            if part
        )

        rows.append(
            {
                "_at": receipt.received_at,
                "time": _local(receipt.received_at),
                "product": item.product_name,
                "sku": item.sku or "",
                "type": "Stock received",
                "change": int(item.quantity),
                "before": None,
                "after": None,
                "unit_cost": _money(item.unit_cost),
                "by": "",
                "note": detail,
            }
        )

    for adjustment in db.scalars(
        select(StockAdjustment)
        .where(
            StockAdjustment.created_at >= start_utc,
            StockAdjustment.created_at < end_utc,
        )
        .limit(ROW_LIMIT + 1)
    ):
        rows.append(
            {
                "_at": adjustment.created_at,
                "time": _local(adjustment.created_at),
                "product": adjustment.product_name,
                "sku": adjustment.sku or "",
                "type": REASON_LABELS.get(adjustment.reason, adjustment.reason),
                "change": int(adjustment.quantity_change),
                "before": int(adjustment.stock_before),
                "after": int(adjustment.stock_after),
                "unit_cost": None,
                "by": adjustment.actor_name or "",
                "note": adjustment.note or "",
            }
        )

    rows.sort(key=lambda row: row["_at"])
    rows, truncated = _truncate(rows)

    for row in rows:
        del row["_at"]

    return {
        "title": "Stock movements",
        "description": (
            "Stock received and manual adjustments (damaged, lost, expired, "
            "count corrections, restocked returns). Sales are in the "
            "transaction journal."
        ),
        "columns": [
            _column("time", "Date and time", "datetime"),
            _column("product", "Product"),
            _column("sku", "SKU"),
            _column("type", "Movement"),
            _column("change", "Quantity change", "int"),
            _column("before", "Stock before", "int"),
            _column("after", "Stock after", "int"),
            _column("unit_cost", "Unit cost", "money"),
            _column("by", "By"),
            _column("note", "Note"),
        ],
        "rows": rows,
        "totals": None,
        "truncated": truncated,
    }


REPORTS: dict[str, Callable[[Session, datetime, datetime], dict]] = {
    "sales-summary": sales_summary,
    "transactions": transactions,
    "payments": payments,
    "cashiers": cashier_performance,
    "reversals": reversals,
    "activity": activity_log,
    "stock-movements": stock_movements,
}


@router.get("/{kind}")
def get_report(
    kind: str,
    start: date = Query(),
    end: date = Query(),
    _admin: object = Depends(require_admin_session),
    db: Session = Depends(get_db),
):
    build = REPORTS.get(kind)

    if build is None:
        raise HTTPException(status_code=404, detail="Unknown report.")

    start_utc, end_utc = _range(start, end)

    return {
        "kind": kind,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "timezone": REPORT_TIMEZONE.key,
        "generated_at": _local(datetime.now(timezone.utc)),
        "row_limit": ROW_LIMIT,
        **build(db, start_utc, end_utc),
    }
