"""Money figures for voided and refunded sales.

Shared by the admin report and the mobile Reports screen so both show the
same numbers.

For one reversed sale:
- amount: what was handed back (or marked reversed) - the sale total.
- cost: what the goods and services cost, from the unit costs saved when the
  sale was made. Lines sold before costs were tracked have no cost.
- profit_lost: the profit the sale would have earned had it stood
  (line revenue minus cost, on costed lines only).
- stock_written_off: the cost of goods that did NOT go back on the shelf
  (a refund of unsellable goods). Services are never restocked, so their
  cost is not counted here.
- total_loss: profit_lost + stock_written_off, what the shop is worse off by
  compared with the sale standing.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from models import Sale, SaleItem, SaleReversal, SaleServiceItem

ZERO = Decimal("0")


@dataclass
class ReversalFigures:
    reversal: SaleReversal
    revenue: Decimal = ZERO  # line revenue after discount
    cost: Decimal = ZERO  # costed lines only
    covered_revenue: Decimal = ZERO  # revenue of costed lines
    goods_cost: Decimal = ZERO  # costed product lines only
    uncosted_lines: int = 0

    @property
    def costed(self) -> bool:
        return self.covered_revenue > 0 or (self.revenue == 0 and self.uncosted_lines == 0)

    @property
    def profit_lost(self) -> Decimal | None:
        return self.covered_revenue - self.cost if self.costed else None

    @property
    def stock_written_off(self) -> Decimal:
        return ZERO if self.reversal.restocked else self.goods_cost

    @property
    def total_loss(self) -> Decimal | None:
        profit = self.profit_lost
        return None if profit is None else profit + self.stock_written_off


def _line_totals(model, sale_ids_query):
    cost = model.unit_cost * model.quantity
    return (
        select(
            model.sale_id.label("sale_id"),
            func.coalesce(func.sum(model.line_total), 0).label("revenue"),
            func.coalesce(
                func.sum(case((model.unit_cost.is_not(None), cost), else_=0)), 0
            ).label("cost"),
            func.coalesce(
                func.sum(
                    case((model.unit_cost.is_not(None), model.line_total), else_=0)
                ),
                0,
            ).label("covered"),
            func.count(case((model.unit_cost.is_(None), 1))).label("uncosted"),
        )
        .where(model.sale_id.in_(sale_ids_query))
        .group_by(model.sale_id)
    )


def reversal_figures(
    db: Session, start_utc: datetime, end_utc: datetime, limit: int | None = None
) -> list[ReversalFigures]:
    """Figures for reversals recorded in [start_utc, end_utc), oldest first."""

    query = (
        select(SaleReversal)
        .where(SaleReversal.created_at >= start_utc, SaleReversal.created_at < end_utc)
        .order_by(SaleReversal.created_at.asc(), SaleReversal.id.asc())
    )

    if limit is not None:
        query = query.limit(limit)

    records = db.scalars(query).all()
    figures = {record.sale_id: ReversalFigures(record) for record in records}

    if not figures:
        return []

    ids = list(figures)

    for model, is_goods in ((SaleItem, True), (SaleServiceItem, False)):
        for row in db.execute(_line_totals(model, ids)):
            entry = figures[row.sale_id]
            entry.revenue += Decimal(row.revenue)
            entry.cost += Decimal(row.cost)
            entry.covered_revenue += Decimal(row.covered)
            entry.uncosted_lines += int(row.uncosted)

            if is_goods:
                entry.goods_cost += Decimal(row.cost)

    return list(figures.values())
