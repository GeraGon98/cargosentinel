"""Create initial operational, commercial and risk schema.

Revision ID: 0001
Revises:
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def uuid_pk() -> sa.Column:
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    )


def created_at() -> sa.Column:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    op.create_table(
        "locations",
        uuid_pk(),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("country_code", sa.CHAR(2), nullable=False),
        sa.Column("latitude", sa.Numeric(9, 6)),
        sa.Column("longitude", sa.Numeric(9, 6)),
        created_at(),
        sa.CheckConstraint("type IN ('port', 'warehouse', 'city', 'airport')"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90"),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180"),
    )
    op.create_table(
        "carriers",
        uuid_pk(),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        created_at(),
    )
    op.create_table(
        "customers",
        uuid_pk(),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "service_tier",
            sa.Text(),
            nullable=False,
            server_default="standard",
        ),
        created_at(),
        sa.CheckConstraint("service_tier IN ('standard', 'priority', 'critical')"),
    )
    op.create_table(
        "products",
        uuid_pk(),
        sa.Column("sku", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("unit_weight_kg", sa.Numeric(10, 3), nullable=False),
        sa.Column("unit_value_usd", sa.Numeric(12, 2), nullable=False),
        sa.Column("risk_class", sa.Text(), nullable=False, server_default="standard"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        created_at(),
        sa.CheckConstraint("unit_weight_kg >= 0"),
        sa.CheckConstraint("unit_value_usd >= 0"),
        sa.CheckConstraint("risk_class IN ('standard', 'fragile', 'perishable', 'hazardous')"),
    )
    op.create_table(
        "routes",
        uuid_pk(),
        sa.Column(
            "origin_location_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("locations.id"),
            nullable=False,
        ),
        sa.Column(
            "destination_location_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("locations.id"),
            nullable=False,
        ),
        sa.Column(
            "carrier_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("carriers.id"),
            nullable=False,
        ),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("expected_transit_hours", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        created_at(),
        sa.CheckConstraint("mode IN ('sea', 'air', 'road', 'rail')"),
        sa.CheckConstraint("expected_transit_hours > 0"),
        sa.CheckConstraint("origin_location_id <> destination_location_id"),
    )
    op.create_table(
        "orders",
        uuid_pk(),
        sa.Column("reference", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "customer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("customers.id"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("promised_delivery_at", sa.DateTime(timezone=True)),
        created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'allocated', 'partially_shipped', 'completed', 'cancelled')"
        ),
    )
    op.create_table(
        "shipments",
        uuid_pk(),
        sa.Column("reference", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "route_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("routes.id"), nullable=False
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="planned"),
        sa.Column("departed_at", sa.DateTime(timezone=True)),
        sa.Column("estimated_arrival_at", sa.DateTime(timezone=True)),
        sa.Column("actual_arrival_at", sa.DateTime(timezone=True)),
        created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('planned', 'in_transit', 'delayed', 'delivered', 'cancelled')"
        ),
        sa.CheckConstraint(
            "actual_arrival_at IS NULL OR departed_at IS NULL OR actual_arrival_at >= departed_at"
        ),
    )
    op.create_table(
        "order_items",
        uuid_pk(),
        sa.Column(
            "order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id"), nullable=False
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id"),
            nullable=False,
        ),
        sa.Column("quantity_ordered", sa.Integer(), nullable=False),
        sa.Column("unit_price_usd", sa.Numeric(12, 2), nullable=False),
        created_at(),
        sa.CheckConstraint("quantity_ordered > 0"),
        sa.CheckConstraint("unit_price_usd >= 0"),
        sa.UniqueConstraint("order_id", "product_id"),
    )
    op.create_table(
        "shipment_allocations",
        uuid_pk(),
        sa.Column(
            "shipment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("shipments.id"),
            nullable=False,
        ),
        sa.Column(
            "order_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("order_items.id"),
            nullable=False,
        ),
        sa.Column("quantity_shipped", sa.Integer(), nullable=False),
        created_at(),
        sa.CheckConstraint("quantity_shipped > 0"),
        sa.UniqueConstraint("shipment_id", "order_item_id"),
    )
    op.create_table(
        "external_events",
        uuid_pk(),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_event_id", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("latitude", sa.Numeric(9, 6)),
        sa.Column("longitude", sa.Numeric(9, 6)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "raw_payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("category IN ('weather', 'earthquake', 'strike', 'closure', 'other')"),
        sa.CheckConstraint("severity IN ('low', 'medium', 'high', 'critical')"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90"),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180"),
        sa.UniqueConstraint("source", "source_event_id"),
    )
    op.create_table(
        "event_shipment_links",
        uuid_pk(),
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("external_events.id"),
            nullable=False,
        ),
        sa.Column(
            "shipment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("shipments.id"),
            nullable=False,
        ),
        sa.Column("match_method", sa.Text(), nullable=False),
        sa.Column("confidence_score", sa.Numeric(4, 3), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="candidate"),
        sa.Column("rationale", sa.Text(), nullable=False),
        created_at(),
        sa.CheckConstraint("match_method IN ('location_rule', 'entity_rule', 'manual')"),
        sa.CheckConstraint("confidence_score BETWEEN 0 AND 1"),
        sa.CheckConstraint("status IN ('candidate', 'confirmed', 'rejected')"),
        sa.UniqueConstraint("event_id", "shipment_id"),
    )

    op.create_index(
        "idx_routes_origin_destination", "routes", ["origin_location_id", "destination_location_id"]
    )
    op.create_index("idx_shipments_route_status", "shipments", ["route_id", "status"])
    op.create_index("idx_orders_customer_status", "orders", ["customer_id", "status"])
    op.create_index("idx_order_items_product", "order_items", ["product_id"])
    op.create_index(
        "idx_shipment_allocations_order_item", "shipment_allocations", ["order_item_id"]
    )
    op.create_index(
        "idx_external_events_occurred_at", "external_events", [sa.text("occurred_at DESC")]
    )
    op.create_index(
        "idx_event_shipment_links_shipment_status",
        "event_shipment_links",
        ["shipment_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_event_shipment_links_shipment_status", table_name="event_shipment_links")
    op.drop_index("idx_external_events_occurred_at", table_name="external_events")
    op.drop_index("idx_shipment_allocations_order_item", table_name="shipment_allocations")
    op.drop_index("idx_order_items_product", table_name="order_items")
    op.drop_index("idx_orders_customer_status", table_name="orders")
    op.drop_index("idx_shipments_route_status", table_name="shipments")
    op.drop_index("idx_routes_origin_destination", table_name="routes")

    op.drop_table("event_shipment_links")
    op.drop_table("external_events")
    op.drop_table("shipment_allocations")
    op.drop_table("order_items")
    op.drop_table("shipments")
    op.drop_table("orders")
    op.drop_table("routes")
    op.drop_table("products")
    op.drop_table("customers")
    op.drop_table("carriers")
    op.drop_table("locations")
