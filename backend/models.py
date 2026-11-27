from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Product(Base):
    __tablename__ = "products"

    __table_args__ = (
        CheckConstraint(
            "average_cost IS NULL OR average_cost >= 0",
            name="ck_products_average_cost_nonnegative",
        ),
        Index(
            "ix_products_active",
            "id",
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    how_much_sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    image_path: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Moving weighted-average acquisition cost.
    # NULL means the existing inventory has not been costed yet.
    average_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 4),
        nullable=True,
    )

    # NULL = active. Archived products keep their stock and history but are
    # hidden from active inventory and cannot be sold.
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class Service(Base):
    __tablename__ = "services"

    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_services_price_nonnegative"),
        CheckConstraint(
            "estimated_cost IS NULL OR estimated_cost >= 0",
            name="ck_services_estimated_cost_nonnegative",
        ),
        # No two active services may share a name (ignoring case and edge
        # spaces). Archived services keep their name without blocking reuse.
        Index(
            "uq_services_active_name",
            text("lower(btrim(name))"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    description: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
        default="",
        server_default="",
    )
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    # Estimated labor and materials cost per service.
    # NULL means the service has not been costed.
    estimated_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 4),
        nullable=True,
    )

    # Set when the service is retired. Archived services cannot be sold but
    # stay on past sales and reports; an administrator can restore them.
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )


class Sale(Base):
    __tablename__ = "sales"

    __table_args__ = (
        CheckConstraint("subtotal >= 0", name="ck_sales_subtotal_nonnegative"),
        CheckConstraint(
            "gross_subtotal >= 0",
            name="ck_sales_gross_subtotal_nonnegative",
        ),
        CheckConstraint(
            "discount_amount >= 0",
            name="ck_sales_discount_amount_nonnegative",
        ),
        CheckConstraint(
            "discount_amount <= gross_subtotal",
            name="ck_sales_discount_not_above_gross_subtotal",
        ),
        CheckConstraint(
            "discount_percent >= 0 AND discount_percent <= 100",
            name="ck_sales_discount_percent_range",
        ),
        CheckConstraint(
            "tax_amount >= 0",
            name="ck_sales_tax_amount_nonnegative",
        ),
        CheckConstraint("total >= 0", name="ck_sales_total_nonnegative"),
        CheckConstraint(
            "amount_tendered >= total",
            name="ck_sales_amount_tendered_covers_total",
        ),
        CheckConstraint("change_due >= 0", name="ck_sales_change_nonnegative"),
        UniqueConstraint("reference_number", name="sales_reference_number_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    transaction_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        unique=True,
        index=True,
    )

    payment_method: Mapped[str] = mapped_column(String(32), nullable=False)

    reference_number: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="completed",
        server_default="completed",
        index=True,
    )

    # Subtotal after discount, before tax.
    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
    )

    # Original subtotal before discount, before tax.
    gross_subtotal: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    discount_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    # Supervisor identity is captured for audit purposes.
    # Username remains available even if the account is later deleted.
    discount_authorized_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "cashiers.id",
            ondelete="SET NULL",
            name="fk_sales_discount_authorized_by_cashiers",
        ),
        nullable=True,
        index=True,
    )

    discount_authorized_username: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    amount_tendered: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
    )

    change_due: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )

    cashier_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "cashiers.id",
            ondelete="SET NULL",
            name="fk_sales_cashier_id_cashiers",
        ),
        nullable=True,
        index=True,
    )

    terminal_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "terminals.id",
            ondelete="SET NULL",
            name="fk_sales_terminal_id_terminals",
        ),
        nullable=True,
        index=True,
    )

    cashier_username: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    cashier_display_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    terminal_device_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    settings_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )

    items: Mapped[list["SaleItem"]] = relationship(
        back_populates="sale",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SaleItem.id",
    )

    service_items: Mapped[list["SaleServiceItem"]] = relationship(
        back_populates="sale",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SaleServiceItem.id",
    )

    reversal: Mapped["SaleReversal | None"] = relationship(
        uselist=False,
        lazy="selectin",
        viewonly=True,
    )


class SaleItem(Base):
    __tablename__ = "sale_items"

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sale_items_quantity_positive"),
        CheckConstraint(
            "unit_price >= 0",
            name="ck_sale_items_unit_price_nonnegative",
        ),
        CheckConstraint(
            "line_total >= 0",
            name="ck_sale_items_line_total_nonnegative",
        ),
        CheckConstraint(
            "discount_amount >= 0",
            name="ck_sale_items_discount_amount_nonnegative",
        ),
        CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0",
            name="ck_sale_items_unit_cost_nonnegative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    sale_id: Mapped[int] = mapped_column(
        ForeignKey("sales.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    product_name: Mapped[str] = mapped_column(String(150), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    # Cost captured when the sale is completed.
    # Existing sales remain NULL because their historical cost is unknown.
    unit_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 4),
        nullable=True,
    )

    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    # Discount allocated to this line.
    # line_total is the final line revenue after discount.
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    sale: Mapped["Sale"] = relationship(back_populates="items")


class SaleServiceItem(Base):
    __tablename__ = "sale_service_items"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_sale_service_items_quantity_positive",
        ),
        CheckConstraint(
            "unit_price >= 0",
            name="ck_sale_service_items_unit_price_nonnegative",
        ),
        CheckConstraint(
            "line_total >= 0",
            name="ck_sale_service_items_line_total_nonnegative",
        ),
        CheckConstraint(
            "discount_amount >= 0",
            name="ck_sale_service_items_discount_amount_nonnegative",
        ),
        CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0",
            name="ck_sale_service_items_unit_cost_nonnegative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    sale_id: Mapped[int] = mapped_column(
        ForeignKey("sales.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    service_id: Mapped[int | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    service_name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(
        String(300),
        nullable=False,
        default="",
        server_default="",
    )

    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    unit_cost: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 4),
        nullable=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    # Discount allocated to this service line.
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    sale: Mapped["Sale"] = relationship(back_populates="service_items")


class InventoryReceipt(Base):
    __tablename__ = "inventory_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    reference_number: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
        index=True,
    )

    supplier_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)

    total_cost: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0.00"),
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    items: Mapped[list["InventoryReceiptItem"]] = relationship(
        back_populates="receipt",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="InventoryReceiptItem.id",
    )


class InventoryReceiptItem(Base):
    __tablename__ = "inventory_receipt_items"

    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="ck_inventory_receipt_items_quantity_positive",
        ),
        CheckConstraint(
            "unit_cost >= 0",
            name="ck_inventory_receipt_items_unit_cost_nonnegative",
        ),
        CheckConstraint(
            "line_total >= 0",
            name="ck_inventory_receipt_items_line_total_nonnegative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_receipts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    product_name: Mapped[str] = mapped_column(String(150), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)

    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    receipt: Mapped["InventoryReceipt"] = relationship(
        back_populates="items",
    )


class StockoutPeriod(Base):
    __tablename__ = "stockout_periods"

    __table_args__ = (
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="ck_stockout_periods_valid_dates",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    product_name: Mapped[str] = mapped_column(String(150), nullable=False)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )


STOCK_ADJUSTMENT_REASONS = (
    "damaged",
    "lost",
    "expired",
    "count_correction",
    "other",
)


class StockAdjustment(Base):
    """
    A manual stock change that is not a purchase or a sale: write-offs,
    disposal and stock-count corrections. Rows are append-only.
    """

    __tablename__ = "stock_adjustments"

    __table_args__ = (
        CheckConstraint(
            "quantity_change <> 0",
            name="ck_stock_adjustments_quantity_nonzero",
        ),
        CheckConstraint(
            "stock_after = stock_before + quantity_change",
            name="ck_stock_adjustments_arithmetic",
        ),
        CheckConstraint(
            "reason IN ('damaged', 'lost', 'expired', 'count_correction', "
            "'other', 'sale_reversal')",
            name="ck_stock_adjustments_reason",
        ),
        CheckConstraint(
            "reason <> 'other' OR note IS NOT NULL",
            name="ck_stock_adjustments_other_needs_note",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # Saved so the record stays readable if the product is renamed.
    product_name: Mapped[str] = mapped_column(String(150), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)

    quantity_change: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_before: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_after: Mapped[int] = mapped_column(Integer, nullable=False)

    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(100), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )


SALE_REVERSAL_KINDS = ("void", "refund")

SALE_REVERSAL_REASONS = (
    "customer_changed_mind",
    "wrong_item",
    "cashier_error",
    "defective_item",
    "duplicate_sale",
    "pricing_dispute",
    "other",
)


class SaleReversal(Base):
    """
    A full void or refund of one completed sale.

    The original sale and its lines are never edited (apart from the sale's
    status); this row records who reversed it, why, who authorized it and
    whether the goods went back into stock. At most one per sale.
    """

    __tablename__ = "sale_reversals"

    __table_args__ = (
        CheckConstraint(
            "kind IN ('void', 'refund')",
            name="ck_sale_reversals_kind",
        ),
        CheckConstraint(
            "reason_code IN ('customer_changed_mind', 'wrong_item', "
            "'cashier_error', 'defective_item', 'duplicate_sale', "
            "'pricing_dispute', 'other')",
            name="ck_sale_reversals_reason",
        ),
        CheckConstraint(
            "reason_code <> 'other' OR note IS NOT NULL",
            name="ck_sale_reversals_other_needs_note",
        ),
        CheckConstraint("amount >= 0", name="ck_sale_reversals_amount_nonnegative"),
        UniqueConstraint("sale_id", name="uq_sale_reversals_sale_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    sale_id: Mapped[int] = mapped_column(
        ForeignKey("sales.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Copied so the record stays readable on its own.
    transaction_code: Mapped[str] = mapped_column(String(32), nullable=False)

    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Amount given back (cash) or marked reversed (GCash): the sale total.
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    # False when returned goods are unsellable (for example defective).
    restocked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    requested_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "cashiers.id",
            ondelete="SET NULL",
            name="fk_sale_reversals_requested_by_cashiers",
        ),
        nullable=True,
    )
    requested_by_username: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )

    authorized_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "cashiers.id",
            ondelete="SET NULL",
            name="fk_sale_reversals_authorized_by_cashiers",
        ),
        nullable=True,
    )
    authorized_by_username: Mapped[str] = mapped_column(String(64), nullable=False)

    terminal_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "terminals.id",
            ondelete="SET NULL",
            name="fk_sale_reversals_terminal_id_terminals",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )


class Terminal(Base):
    __tablename__ = "terminals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    device_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False)
    device_type: Mapped[str] = mapped_column(String(60), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    app_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)

    # SHA-256 of the current device credential. NULL means the credential
    # was revoked and the device must be re-paired with a new QR code.
    session_token_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
        index=True,
    )

    # Rotation: a new credential is offered as "pending" and becomes current
    # the first time the device uses it. The replaced credential is accepted
    # for a short grace period; any later use is treated as theft.
    pending_token_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
        index=True,
    )

    previous_token_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
        index=True,
    )

    previous_token_valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    token_rotated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    # Set on every successful pairing. Browser CSRF tokens are bound to it,
    # so re-pairing a terminal invalidates previously issued CSRF tokens.
    paired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    maintenance_mode: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
        index=True,
    )

    last_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )


class TerminalPairingChallenge(Base):
    """
    Temporary, one-time credentials created by an administrator
    to pair a new or existing physical terminal.

    Only the SHA-256 digest of the pairing token is persisted.
    """

    __tablename__ = "terminal_pairing_challenges"

    __table_args__ = (
        CheckConstraint(
            "expires_at > created_at",
            name="ck_terminal_pairing_challenges_expiry",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class TerminalCommand(Base):
    __tablename__ = "terminal_commands"

    __table_args__ = (
        CheckConstraint(
            "command_type IN ('sync', 'broadcast')",
            name="ck_terminal_commands_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'acknowledged', 'failed')",
            name="ck_terminal_commands_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    terminal_id: Mapped[int] = mapped_column(
        ForeignKey("terminals.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    command_type: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[str | None] = mapped_column(String(250), nullable=True)

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
        index=True,
    )

    result_message: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
        index=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class AppSettings(Base):
    """
    Stores the single global Kinesis application settings document.

    The database constraint enforces one permitted record with ID 1.
    """

    __tablename__ = "app_settings"

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_app_settings_singleton"),
        CheckConstraint(
            "version >= 1",
            name="ck_app_settings_version_positive",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        default=1,
        server_default=text("1"),
    )

    settings: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )


class ScannerPhoto(Base):
    """
    A reference photo added from the administrator console for the Counter
    Scanner, with its embedding (float32 bytes) from the scanner model.

    The built-in references ship with the web build (ml/kinesis_ml/export.py);
    these are added on top and are served to POS terminals by
    GET /api/inventory/scanner-references. ``model_sha256`` records which
    model made the embedding, so photos can be re-embedded after the model
    changes (the image file is kept for that).
    """

    __tablename__ = "scanner_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    embedding: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    model_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
