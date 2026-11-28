"""Voids and refunds report for the mobile Reports screen."""

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from admin_report_routes import REASON_LABELS
from database import get_db
from models import Sale
from reversal_figures import ReversalFigures, reversal_figures
from sales_routes import REPORT_TIMEZONE, resolve_report_range, utc_midnight
from terminal_routes import require_admin_or_terminal

router = APIRouter(prefix="/api/reports", tags=["Reports"])

RECENT_LIMIT = 50


def _num(value) -> float:
    return float(Decimal(value or 0))


def _opt(value) -> float | None:
    return None if value is None else _num(value)


def _summary(figures: list[ReversalFigures]) -> dict:
    def kind(name: str) -> list[ReversalFigures]:
        return [f for f in figures if f.reversal.kind == name]

    costed = [f for f in figures if f.costed]

    return {
        "count": len(figures),
        "void_count": len(kind("void")),
        "refund_count": len(kind("refund")),
        "amount": _num(sum(f.reversal.amount for f in figures)),
        "void_amount": _num(sum(f.reversal.amount for f in kind("void"))),
        "refund_amount": _num(sum(f.reversal.amount for f in kind("refund"))),
        "cost": _num(sum(f.cost for f in costed)),
        "profit_lost": _num(sum(f.profit_lost for f in costed)),
        "stock_written_off": _num(sum(f.stock_written_off for f in costed)),
        "total_loss": _num(sum(f.total_loss for f in costed)),
        "restocked_count": sum(1 for f in figures if f.reversal.restocked),
        "not_restocked_count": sum(1 for f in figures if not f.reversal.restocked),
        "uncosted_count": len(figures) - len(costed),
    }


def _by_reason(figures: list[ReversalFigures]) -> list[dict]:
    groups: dict[str, dict] = {}

    for f in figures:
        code = f.reversal.reason_code
        group = groups.setdefault(
            code,
            {
                "reason": code,
                "label": REASON_LABELS.get(code, code),
                "count": 0,
                "amount": 0.0,
                "total_loss": 0.0,
            },
        )
        group["count"] += 1
        group["amount"] += _num(f.reversal.amount)
        group["total_loss"] += _num(f.total_loss) if f.costed else 0.0

    return sorted(groups.values(), key=lambda g: (-g["count"], -g["amount"]))


@router.get("/reversals", summary="Voids and refunds with profit impact")
def get_reversal_report(
    period: str = Query(
        default="monthly", pattern="^(daily|weekly|monthly|yearly|custom)$"
    ),
    report_date: date | None = Query(default=None, alias="date"),
    start_date: date | None = Query(default=None, alias="start"),
    end_date: date | None = Query(default=None, alias="end"),
    _authorized: object = Depends(require_admin_or_terminal),
    db: Session = Depends(get_db),
):
    selected = report_date or datetime.now(REPORT_TIMEZONE).date()
    window = resolve_report_range(period, selected, start_date, end_date)

    start_utc, end_utc = utc_midnight(window.start), utc_midnight(window.end)
    current = reversal_figures(db, start_utc, end_utc)
    previous = reversal_figures(
        db, utc_midnight(window.previous_start), utc_midnight(window.previous_end)
    )

    completed = db.execute(
        select(func.count(Sale.id), func.coalesce(func.sum(Sale.total), 0)).where(
            Sale.status == "completed",
            Sale.created_at >= start_utc,
            Sale.created_at < end_utc,
        )
    ).one()

    summary = _summary(current)
    prior = _summary(previous)

    return {
        "period": period,
        "period_start": window.start.isoformat(),
        "period_end_exclusive": window.end.isoformat(),
        "summary": summary,
        "previous": {
            "count": prior["count"],
            "amount": prior["amount"],
            "total_loss": prior["total_loss"],
        },
        "completed_count": int(completed[0]),
        "completed_revenue": _num(completed[1]),
        "by_reason": _by_reason(current),
        "recent": [
            {
                "transaction_code": f.reversal.transaction_code,
                "kind": f.reversal.kind,
                "reason": REASON_LABELS.get(f.reversal.reason_code, f.reversal.reason_code),
                "note": f.reversal.note,
                "amount": _num(f.reversal.amount),
                "cost": _opt(f.cost) if f.costed else None,
                "profit_lost": _opt(f.profit_lost),
                "stock_written_off": _num(f.stock_written_off),
                "total_loss": _opt(f.total_loss),
                "restocked": f.reversal.restocked,
                "requested_by": f.reversal.requested_by_username,
                "authorized_by": f.reversal.authorized_by_username,
                "created_at": f.reversal.created_at.isoformat(),
            }
            for f in reversed(current[-RECENT_LIMIT:])
        ],
        "recent_truncated": len(current) > RECENT_LIMIT,
        "definitions": (
            "Profit lost is the profit the sale would have earned. Written off "
            "is the cost of goods that did not return to stock. Sales made "
            "before costs were tracked are left out of the profit figures."
        ),
    }
